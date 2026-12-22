"""Laying out one text call as GDI does: the font it takes, the language pack's part in it, and its placement."""

from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass, replace
from fractions import Fraction
from functools import partial
from itertools import accumulate, compress, groupby, pairwise

from .arabic_text import HANGUL, ArabicRun, has_arabic, itemize_letters
from .bidi import Run, combining, level_runs, mirrored, reorders, visual_runs, zero_width
from .bitmap import DEFAULT_MAX_BITMAP_PIXELS
from .bitmap_font import (
    BitmapFontFace,
    CodedGlyphs,
    UnrealizedFont,
    font_codepage,
    paired_turn,
    quarter_turns,
    reflected_run,
    transformed_run,
)
from .constants import (
    ASPECT_FILTERING,
    ETO_CLIPPED,
    ETO_GLYPH_INDEX,
    ETO_IGNORELANGUAGE,
    ETO_NUMERICSLATIN,
    ETO_NUMERICSLOCAL,
    ETO_OPAQUE,
    ETO_PDY,
    ETO_RTLREADING,
    GM_ADVANCED,
    OPAQUE,
    TA_RTLREADING,
    TA_UPDATECP,
    TRANSPARENT,
)
from .dbcs import DecodedText, collapse_advances
from .font import default_em_height, driver_matrix, simulates_bold
from .font_scaler import fix
from .gdi import InvalidOperation, UnsupportedOperation
from .mapping import CONVERSION_LIMIT, IDENTITY_TRANSFORM, _round_half_away, rounded
from .numeric import float32
from .objects import EncodedText, GlyphIndices, UnicodeText
from .raster_state import DrawingState
from .text import DEFAULT_FONT, FontCollection, StockFont
from .text_encoding import COMPLEX, DIGIT, NEUTRAL, language_flags, single_byte_characters
from .text_layout import TextLayout, shown_within
from .text_math import glyph_rotation, text_rotation
from .text_placement import layout_text
from .text_transform import (
    TransformedFont,
    baseline_vector,
    decoration_areas,
    device_box,
    escapement_extents,
    escapement_unit,
    fills_outlines,
    font_transform,
    opaque_area,
    pixels_per_em,
    place_run,
    realizes,
    realizes_bitmap,
    run_length,
)
from .vector_font import _round_away, similarity


def _mul_div(number, numerator, denominator):
    """Windows MulDiv: the product over the denominator, rounded half away from zero."""
    return _round_away(Fraction(number * numerator, denominator))


def _spaceless(face):
    """Whether a raster face of a charset the language pack shapes has no code as low as the space."""
    return (
        isinstance(face, BitmapFontFace)
        and not face.vector
        and face.scripted
        and min(strike.first_char for strike in face.strikes) > 0x20
    )


def _opened_by_space(layout, lay, font, characters, advances, scale):
    """A raster or vector run the language pack draws item by item, its box and rules those of a space before it.

    The space is as wide as the run and opens it where the background is
    opaque or the font has rules. Only control characters split such a run
    here.
    """
    strike = font.primary
    if not isinstance(strike, CodedGlyphs) or not strike.splits(characters):
        return layout
    total = sum(advances) or rounded(
        sum(glyph.advance for glyph in font.shape(characters, DEFAULT_MAX_BITMAP_PIXELS)) / Fraction(scale)
    )
    if total <= 0:
        return layout
    space = lay(text=b" ", advances=(total,), characters=" ", byte_lengths=(1,))
    glyphs = space.glyphs if space.background is not None or space.decorations else ()
    return replace(layout, glyphs=glyphs + layout.glyphs, background=space.background, decorations=space.decorations)


def _reading_steps(advances, widths, backward):
    """Steps placing each glyph read right to left at the far end of its cell, and the lead before the first.

    The language pack gives each glyph its advance; a glyph read right to
    left draws its own width short of its cell's far end. Uniscribe passes
    those placements to ExtTextOut as advances between the glyphs; where
    the first glyph moves, it draws the font's blank glyph first with the
    lead as its advance. The steps keep the advances' total.
    """
    pens, pen = [], 0
    for advance, width, reverse in zip(advances, widths, backward, strict=True):
        pens.append(pen + (advance - width if reverse else 0))
        pen += advance
    steps = [after - here for here, after in zip(pens, (*pens[1:], pen), strict=True)]
    return pens[0], steps


# The charsets of raster and vector faces whose text Uniscribe does not analyse.
_UNANALYSED_CHARSETS = frozenset((2, 128, 129, 130, 134, 136, 255))


def _drawn_apart(face):
    """Whether the language pack draws a run of ``face`` alone, whatever lies beside it.

    It does Thaana, which has an engine of its own, control characters the
    face lacks, which take a fallback face, and western text read left to
    right in a face without an OpenType Latin script, which it passes to GDI
    as characters rather than glyphs. Runs holding Arabic are laid out by
    :mod:`pillow_wmf.arabic_text`.
    """
    latin = None

    def apart(text, backward, control):
        nonlocal latin
        if control:
            return isinstance(face, BitmapFontFace) or not all(face.cmap.get(ord(character)) for character in text)
        kinds = {unicodedata.bidirectional(character) for character in text}
        if "AL" in kinds:
            return True
        if backward or "AN" in kinds:
            return False
        if latin is None:
            latin = not isinstance(face, BitmapFontFace) and "latn" in face.layout_scripts
        return not latin

    return apart


def _script_runs(face, characters):
    """The runs of a script each that the language pack draws ``characters`` in, left to right, each in its own part."""
    apart, runs = _drawn_apart(face), []
    for _, clusters, control in level_runs(characters, False):
        members = [index for cluster in clusters for index in cluster.indices]
        for script, indices in [(None, members)] if control else itemize_letters(characters, members):
            text = "".join(characters[index] for index in indices)
            # Hangul and the complex scripts have shaping engines of their own, whatever tables the face has.
            shaped = script == HANGUL or any(language_flags(character) == COMPLEX for character in text)
            glyphs = shaped or not apart(text, False, control)
            runs.append(Run(False, tuple(indices), len(runs), glyphs=glyphs, control=control))
    return runs


def _read_characters(characters, runs):
    """The characters whose glyphs Uniscribe draws: one read right to left takes its mirrored partner's.

    U+206A stops that until U+206B.
    """
    result = list(characters)
    if "\u206a" in characters:
        swaps, swapping = [], True
        for character in characters:
            swapping = character == "\u206b" or swapping and character != "\u206a"
            swaps.append(swapping)
    else:
        swaps = [True] * len(characters)
    for run in runs:
        for index in run.indices if run.backward else ():
            if swaps[index]:
                result[index] = mirrored(characters[index])
    return result


def _without(blanks, characters, runs):
    """A run's characters and runs less the positions in ``blanks``."""
    kept = [index for index in range(len(characters)) if index not in blanks]
    moved = {index: position for position, index in enumerate(kept)}
    runs = [replace(run, indices=tuple(moved[index] for index in run.indices if index in moved)) for run in runs]
    return "".join(characters[index] for index in kept), [run for run in runs if run.indices]


def _clipped(x, y, glyph, clip):
    """A glyph placed at (x, y), its mask cropped to the pixel rectangle ``clip`` if any."""
    if clip is None or not glyph.pixels:
        return x, y, glyph
    width, height = glyph.size
    left, top = max(clip[0] - x, 0), max(clip[1] - y, 0)
    right, bottom = min(clip[2] - x, width), min(clip[3] - y, height)
    if (left, top, right, bottom) == (0, 0, width, height):
        return x, y, glyph
    if right <= left or bottom <= top:
        return x, y, replace(glyph, size=(0, 0), pixels=b"")
    channels = glyph.channels
    rows = (
        glyph.pixels[(row * width + left) * channels : (row * width + right) * channels] for row in range(top, bottom)
    )
    return x + left, y + top, replace(glyph, size=(right - left, bottom - top), pixels=b"".join(rows))


class TurnedRectangle(tuple):
    """A text rectangle's exclusive device box, with the 28.4 parallelogram a rotating transform makes of it.

    GDI fills the parallelogram for ETO_OPAQUE. For ETO_CLIPPED it clips the
    run to the parallelogram's region instead, the opaque box with it.
    """

    corners: tuple[tuple[int, int], ...]

    def __new__(cls, box, corners):
        rectangle = super().__new__(cls, box)
        rectangle.corners = corners
        return rectangle


@dataclass(frozen=True)
class TextPreparation:
    """Inputs from the current DC, valid during one text call.

    ``state`` is read, never changed: a part of the run laid out under other
    settings has a preparation of its own, with those in its state.
    """

    state: DrawingState
    fonts: FontCollection
    max_bitmap_pixels: int
    # A metafile text record's font transform.
    font_xform: tuple[float, float] | None = None
    # Whether a recording DC measures the text.
    measuring: bool = False
    # The face of a part of a run the language pack has laid out.
    plain_face: object = None

    @property
    def mapping(self):
        return self.state.mapping

    def transparent(self):
        """The same call without a background, for the parts drawn over one that spans the run."""
        return replace(self, state=replace(self.state, background_mode=TRANSPARENT))

    def prepare(self, args):
        try:
            return self._prepare_realized(args)
        except UnrealizedFont:
            return TextLayout(), None  # GDI fails text output in a font it cannot realize.

    def _turned_rectangle(self, rectangle):
        """A text rectangle under a rotating or shearing transform: the parallelogram of its corners.

        GDI maps the lower-left, upper-left and upper-right corners to 28.4
        together and completes the parallelogram from them. Its device box
        runs from the floor of the least coordinate to the ceiling of the
        greatest.
        """
        left, top, right, bottom = rectangle
        first, second, third = self.mapping.fixed_points(((left, bottom), (left, top), (right, top)))
        corners = (first, second, third, (third[0] - second[0] + first[0], third[1] - second[1] + first[1]))
        xs, ys = ([corner[axis] for corner in corners] for axis in (0, 1))
        shift = 1 if self.mapping.rtl else 0
        box = (min(xs) // 16 + shift, min(ys) // 16, -(-max(xs) // 16) + shift, -(-max(ys) // 16))
        return TurnedRectangle(box, corners)

    def _prepare_realized(self, args):
        options = args.get("options", 0)
        # Reading order and numeral substitution do not alter our supported
        # left-to-right code pages. Arabic/Hebrew remain explicit boundaries.
        if options & ~(
            ETO_OPAQUE
            | ETO_CLIPPED
            | ETO_RTLREADING
            | ETO_NUMERICSLOCAL
            | ETO_NUMERICSLATIN
            | ETO_GLYPH_INDEX
            | ETO_IGNORELANGUAGE
            | ETO_PDY
        ):
            # GDI fails text output with options it neither uses nor ignores.
            return TextLayout(), None
        rectangle = args.get("rectangle")
        if options & (ETO_OPAQUE | ETO_CLIPPED) and rectangle is None:
            raise InvalidOperation("Text output options require a rectangle")
        sx, sy = self.mapping.linear_scale
        if rectangle is not None and self.mapping.rotated:
            rectangle = self._turned_rectangle(rectangle)
        elif rectangle is not None:
            rectangle = (*self.mapping.device_point(*rectangle[:2]), *self.mapping.device_point(*rectangle[2:]))
            left, top, right, bottom = rectangle
            rectangle = min(left, right), min(top, bottom), max(left, right), max(top, bottom)
            if self.mapping.rtl:
                rectangle = rectangle[0] + 1, rectangle[1], rectangle[2] + 1, rectangle[3]
        if not args["text"]:
            return TextLayout(), rectangle
        if options & ETO_PDY and not args.get("advances"):
            return TextLayout(), None  # GDI fails paired output without its advances.
        request = self._current_font()
        face = self.plain_face or self.fonts.resolve(request, scale=(abs(sx), abs(sy)))
        if self._ignores_width(request, face):
            request = replace(request, width=0)
        if not (self.mapping.identity or self.mapping.inverts) or not self._font_realizes(request, face):
            # Not even the opaque rectangle is drawn, nor any other part of the
            # run. Realizing any font takes the device-to-world matrix unless
            # world-to-device is the identity.
            raise UnrealizedFont("GDI cannot realize the font")
        # Quarter turns of a raster run, zero for a reflected compatible page;
        # None draws it as mapped.
        turns = None
        vector = getattr(face, "vector", False)
        oriented = vector and (request.escapement - request.orientation) % 3600
        if vector and self.vector_transform() == (None, False):
            if oriented and sx < 0:
                # The glyphs stay upright on the device, but the run advances
                # along the escapement as the page maps it: reflected across,
                # or turned half round where both axes reflect.
                escapement, orientation = request.escapement, request.orientation
                if sy < 0:
                    request = replace(request, escapement=(1800 + escapement) % 3600)
                else:
                    request = replace(request, escapement=(1800 - escapement) % 3600, orientation=-orientation % 3600)
                if oriented == 1800:
                    # Against its glyphs a run stays, however the page maps them.
                    request = replace(request, escapement=(request.orientation + 1800) % 3600)
            elif sx * sy < 0:
                # A reflected page draws the run unreflected, turned the other way.
                request = replace(request, escapement=-request.escapement, orientation=-request.orientation)
            if (sx < 0 or sy < 0) and not request.escapement % 3600:
                turns = 0
        raster = isinstance(face, BitmapFontFace) and not face.vector
        if raster:
            if self.mapping.graphics_mode == GM_ADVANCED:
                turns = quarter_turns(*self._linear_transform())
                if turns is None:
                    # GDI realizes an outline face where a raster one cannot follow.
                    face = self.fonts.resolve(request, outline=True)
                elif not turns:
                    turns = None
            elif sx < 0 or sy < 0:
                turns = 0
        if isinstance(face, BitmapFontFace) and not face.vector:
            scale = abs(sx), abs(sy)
            if turns:
                m11, m12, m21, m22 = self._linear_transform()
                scale = abs(m11 or m12), abs(m21 or m22)
            if isinstance(request, StockFont):
                scale = 1, 1
            square = bool(self.state.text_state.mapper_flags & ASPECT_FILTERING)
            face = self.fonts.nearest_strikes(request, face, scale, square=square)
            if self.font_xform is not None and request.orientation % 900 and not self._world_identity():
                # A metafile record's font transform keeps the orientation where the world scales.
                face = None
            if face is None:
                # Nor does GDI's mapper keep a face with no strike near the request.
                face = self.fonts.resolve(request, outline=True)
                turns = None
        if isinstance(face, BitmapFontFace) and not face.vector:
            # Raster text is never rotated by escapement or orientation.
            request = replace(request, escapement=0, orientation=0)
        elif raster and not self._font_realizes(request, face):
            raise UnrealizedFont("GDI cannot realize the outline face standing in for a raster one")
        if sx * sy < 0 and not vector:
            request = replace(request, escapement=-request.escapement)
        # Mapper flags constrain physical-font selection, not drawing with an
        # already explicitly supplied TrueType face. Retain them in DC state.
        update = self.state.text_state.alignment & TA_UPDATECP
        origin = self.state.position if update else (args["x"], args["y"])
        logical_origin = origin
        continued = self.state.text_position
        if update and continued is not None and continued[0] == self.state.position:
            fixed_origin = continued[1]
            origin = tuple((value + 8) >> 4 for value in fixed_origin)
        else:
            fixed_origin = self.mapping.fixed_point(*origin)
            origin = self.mapping.device_point(*origin)
        precise_origin = tuple(Fraction(value, 16) for value in fixed_origin)
        alignment = self.state.text_state.alignment
        # RTL layout swaps reference edges, not glyph masks or byte order.
        if self.mapping.rtl and alignment & 6 != 6:
            alignment ^= 2
        text = args["text"]
        glyph_indices = text.indices if isinstance(text, GlyphIndices) else None
        unicode = text.text if isinstance(text, UnicodeText) else None
        if unicode is not None and self.fonts.symbolic(face):
            unicode = self.fonts.symbol_text(face, unicode)
        # Unicode text has one advance per code unit; stand-in bytes keep the
        # layout's one-byte-per-character spans.
        data = text.data if isinstance(text, EncodedText) else bytes(len(unicode or ""))
        advances = args.get("advances", ())
        vertical_advances = ()
        if options & ETO_PDY and not advances:
            # Paired displacement output requires explicit advances.
            return TextLayout(), None
        if options & ETO_PDY and advances:
            vertical_advances = advances[1::2]
            advances = advances[::2]
        if unicode is not None:
            decoded = DecodedText.single_byte(unicode)
        else:
            decoded = self.fonts.decode_run(request, face, data) if glyph_indices is None else None
        characters = decoded.text if decoded is not None else None
        if decoded is not None:
            # GDI turns bytes and their advances into characters before it lays anything out.
            advances, vertical_advances = (
                collapse_advances(values, decoded.byte_lengths, byte_indexed=decoded.byte_indexed_advances)
                for values in (advances, vertical_advances)
            )
            decoded, data = DecodedText.single_byte(characters), bytes(len(characters))
        language_pack, reversed_reading = self._language_pack(options, characters, face)
        if language_pack and has_arabic(characters) and self._analysed(face):
            # The run takes the DC's own font and alignment; its parts map them.
            run = ArabicRun(
                self,
                self._current_font(),
                face,
                characters,
                reversed_reading,
                tuple(map(math.floor, logical_origin)),
                self.state.text_state.alignment,
                options,
                advances,
            )
            if not self.measuring:
                return run.layout(), rectangle
            layout = run.measure()
            if not advances and options & (ETO_RTLREADING | ETO_NUMERICSLOCAL | ETO_NUMERICSLATIN):
                # The recorded advances are GetTextExtentExPoint's, which knows no options.
                plain, _ = self.prepare({**args, "options": 0, "rectangle": None})
                layout = replace(layout, extents=plain.extents)
            return layout, rectangle
        if oriented:
            explicit = bool(advances)
            if language_pack and self.measuring:
                layout = self._recorded_language_pack_text(
                    request,
                    face,
                    characters,
                    reversed_reading,
                    logical_origin,
                    fixed_origin,
                    alignment,
                    advances,
                )
                return layout, rectangle
            if language_pack and not advances:
                # The language pack measures the run as GetTextExtentExPoint
                # does (break extra included) and draws it with the
                # differences of those extents as explicit advances.
                shown = [not self._analysed(face) or not zero_width(character) for character in characters]
                extents = ()
                if any(shown):
                    text = "".join(compress(characters, shown))
                    extents = self._oriented_vector_text(request, face, text, None, fixed_origin, alignment, ()).extents
                steps = (b - a for a, b in pairwise((0, *extents)))
                advances = tuple(next(steps) if drawn else 0 for drawn in shown)
        # Runs the language pack reorders, left to right: whether each reads
        # right to left, its characters' positions, and the part it is drawn in.
        runs, parted, blanks = None, False, frozenset()
        # A recording DC records the run in its logical order.
        analysed = language_pack and not self.measuring and self._analysed(face)
        if analysed and reorders(characters, reversed_reading):
            found, whole = visual_runs(characters, reversed_reading, apart=_drawn_apart(face))
            advances = self._fitted_advances(request, face, characters, found, advances)
            parted = not whole
            order = [index for run in found for index in run.indices]
            advances = tuple(advances[index] for index in order) if advances else advances
            swapped = _read_characters(characters, found)
            characters = "".join(swapped[index] for index in order)
            runs, position = [], 0
            for run in found:
                runs.append(replace(run, indices=tuple(range(position, position + len(run.indices)))))
                position += len(run.indices)
            # Formatting characters draw the font's blank glyph without its
            # advance; explicit advances still space them.
            blanks = frozenset(index for index, character in enumerate(characters) if zero_width(character))
            characters = "".join(" " if index in blanks else character for index, character in enumerate(characters))
            decoded = DecodedText.single_byte(characters)
            data = bytes(len(characters))
        elif analysed and any(zero_width(c) or combining(c) for c in characters):
            # Left to right, formatting characters keep only an explicit advance.
            if advances:
                if not oriented or explicit:
                    found, _ = visual_runs(characters, False)
                    advances = self._fitted_advances(request, face, characters, found, advances)
                characters = "".join(" " if zero_width(character) else character for character in characters)
                decoded, data = DecodedText.single_byte(characters), bytes(len(characters))
            else:
                shown = [not zero_width(character) for character in characters]
                characters = "".join(compress(characters, shown))
                if not characters:
                    return TextLayout(), rectangle
                decoded, data = DecodedText.single_byte(characters), bytes(len(characters))
        if oriented and parted:
            layout = self._multi_part_vector_text(
                request, face, characters, runs, blanks, logical_origin, fixed_origin, alignment, advances, explicit
            )
            return layout, rectangle
        backward = runs is not None and any(run.backward for run in runs)
        transformed = bool(turns) or self.mapping.rotated or (not vector and self.general_text(request))
        if parted:
            general = transformed and not turns and not vector
            layout = self._multi_part_text(
                request, face, characters, runs, blanks, logical_origin, alignment, advances, options, turns, general
            )
            return layout, rectangle
        glyph_runs = runs is not None and any(run.glyphs for run in runs)
        if (glyph_runs or blanks) and not vector and not advances:
            # Uniscribe places the runs it passes as glyphs by its own advances.
            advances = tuple(self._reading_widths(request, face, characters, runs, blanks))
        if blanks and vector and not oriented and not advances:
            # Placed by its glyphs' own advances, the run goes without its blanks.
            characters, runs = _without(blanks, characters, runs)
            decoded, data, blanks = DecodedText.single_byte(characters), bytes(len(characters)), frozenset()
        if backward and (advances and not oriented or oriented and language_pack):
            # Glyphs read right to left in a lone part, drawn in one call
            # under the run's own alignment, or in a vector run whose parts
            # line up along its baseline.
            font_widths = self._reading_widths(request, face, characters, runs, blanks)
            if oriented and not explicit:
                advances = tuple(font_widths)
            leftward = [False] * len(characters)
            for run in runs:
                for index in run.indices:
                    leftward[index] = run.far
            lead, steps = _reading_steps(advances, font_widths, leftward)
            advances = tuple(steps)
            if lead:
                characters = " " + characters
                decoded, data = DecodedText.single_byte(characters), bytes(len(characters))
                advances = (lead, *advances)
        if oriented:
            layout = self._oriented_vector_text(
                request, face, characters, glyph_indices, fixed_origin, alignment, advances, vertical_advances
            )
            return layout, rectangle
        # An outline face shapes its control characters with character extra too.
        shaped_run = language_pack or not isinstance(face, BitmapFontFace)
        if turns:
            layout = self._turned_raster_text(
                request,
                face,
                data,
                decoded,
                glyph_indices,
                origin,
                fixed_origin,
                turns,
                alignment,
                advances,
                vertical_advances,
                shaped_run,
            )
            if layout.position is not None:
                # The current position is the turned run's end on the page.
                moved = tuple(
                    start + math.floor((end - pixel) * 16)
                    for start, end, pixel in zip(
                        fixed_origin,
                        layout.position,
                        [Fraction(value, 16) for value in fixed_origin] if vertical_advances else origin,
                        strict=True,
                    )
                )
                position = tuple(map(math.floor, self.mapping.logical_from_fixed(*moved)))
                return replace(layout, position=position, fixed_position=moved), rectangle
        elif not vector and self.general_text(request):
            if analysed and runs is None:
                # Left to right, the language pack draws each script's characters in a part of their own,
                # and those of a single script in one call.
                runs = _script_runs(face, characters)
                if len(runs) > 1:
                    layout = self._multi_part_text(
                        request,
                        face,
                        characters,
                        runs,
                        blanks,
                        logical_origin,
                        alignment,
                        advances,
                        options,
                        turns,
                        True,
                    )
                    return layout, rectangle
                if not advances and any(run.glyphs for run in runs):
                    advances = tuple(self._transformed_widths(request, face, characters, runs, blanks, options)[0])
            layout = self._transformed_text(
                request, face, characters, glyph_indices, fixed_origin, alignment, advances, options, vertical_advances
            )
            return layout, rectangle
        else:
            layout = self._upright_text(
                request,
                face,
                data,
                decoded,
                glyph_indices,
                origin,
                alignment,
                advances,
                vertical_advances,
                turns,
                precise_origin,
                self.plain_face is not None,
                shaped_run,
            )
        if layout.position is not None:
            layout = replace(
                layout,
                position=self.mapping.advance_logical_position(self.state.position, origin, layout.position),
                fixed_position=tuple(
                    start + math.floor((end - pixel) * 16)
                    for start, end, pixel in zip(fixed_origin, layout.position, origin, strict=True)
                ),
            )
            if vector and request.escapement % 900:
                # A slanted vector run's logical current position is the device
                # pixel its 28.4 position lies in.
                layout = replace(
                    layout,
                    position=self.mapping.logical_from_fixed(*(value >> 4 << 4 for value in layout.fixed_position)),
                )
        return layout, rectangle

    def plain_text(self, point, text, strike, alignment, advances=(), rises=None):
        """Lay out characters or glyph indices as they stand at a logical point, in a given face.

        ``strike`` holds the font request and the face. ``rises`` are paired
        vertical advances. A font that cannot be realized fails the run it is part of.
        """
        options = ETO_GLYPH_INDEX if isinstance(text, GlyphIndices) else 0
        advances = tuple(advances)
        if rises is not None:
            options |= ETO_PDY
            advances = tuple(value for pair in zip(advances, rises, strict=True) for value in pair)
        text_state = replace(self.state.text_state, alignment=alignment, font=strike.request)
        state = replace(self.state, text_state=text_state, position=point, text_position=None)
        x, y = point
        args = {"x": x, "y": y, "text": text, "options": options, "advances": advances}
        return replace(self, state=state, plain_face=strike.face)._prepare_realized(args)[0]

    def _upright_text(
        self,
        request,
        face,
        data,
        decoded,
        glyph_indices,
        origin,
        alignment,
        advances,
        vertical_advances,
        turns,
        precise_origin,
        parts=False,
        language_pack=True,
    ):
        """Lay out a run as mapped: no turn, or upright on a reflected page (``turns`` zero).

        ``parts`` marks a part of a run, which the language pack does not
        open with a space as it does a whole one.
        """
        sx, sy = self.mapping.linear_scale
        characters = decoded.text if decoded is not None else None
        # A GM_ADVANCED vector run is laid out in logical units and placed
        # through the world-to-device transform.
        transform, compatible = self.vector_transform() if getattr(face, "vector", False) else (None, False)
        reference = None
        if transform is not None:
            sx = sy = 1
            reference, precise_origin = precise_origin, None
        reflection = self._vector_reflection(request, face) if transform is None else None
        font = self.fonts.layout_font(
            request,
            face,
            (1, 1) if isinstance(request, StockFont) else (abs(sx), abs(sy)),
            characters=characters,
            advanced=transform
            or (
                self.mapping.graphics_mode == GM_ADVANCED
                and not (getattr(face, "vector", False) and self._compatible_text())
            ),
            aspect=self.font_aspect(),
            compatible=compatible,
            reflect=reflection,
        )
        signs = (1, 1) if isinstance(face, BitmapFontFace) else self._font_signs()
        flipped = signs != (1, 1)
        # Reflected glyphs, and outlines of a size that wraps, can leave the run's cell.
        strike = getattr(font, "primary", None)
        bounded = flipped or reflection is not None or getattr(strike, "outlines", None) is not None
        lay = partial(
            layout_text,
            font,
            x=origin[0],
            y=origin[1],
            alignment=alignment,
            opaque=self.state.background_mode == OPAQUE or bounded,
            max_pixels=self.max_bitmap_pixels,
            scale=abs(sx),
            extra=self._character_extra(advances),
            justification=self.state.text_state.justification,
            escapement=request.escapement,
            vertical_advances=vertical_advances,
            vertical_scale=abs(sy),
            language_pack=language_pack,
            mirrored_layout=self.mapping.rtl,
            # An upright raster run on a horizontally reflected page centres
            # an odd width with its extra pixel after the reference point.
            extra_pixel_after=turns == 0 and sx < 0,
            precise_origin=precise_origin,
            reflected=sx < 0 or sy < 0,
            reference=reference,
            device_run=(
                self.mapping.graphics_mode == GM_ADVANCED
                and transform is None
                and self.font_xform is None
                and abs(sx) != abs(sy)
            ),
            measured=self.measuring,
            whole_advances=getattr(face, "whole_advances", False),
            # GDI rounds the logical extent of a run whose characters the
            # ANSI code page holds, and floors any other's.
            ansi_run=characters is not None
            and set(characters) <= single_byte_characters(font_codepage(None, self.fonts.ansi_codepage)),
        )
        layout = lay(
            text=data,
            advances=advances,
            characters=characters,
            glyph_indices=glyph_indices,
        )
        if language_pack and not parts and glyph_indices is None:
            layout = _opened_by_space(layout, lay, font, characters, advances, abs(sx))
        if turns == 0:
            # A reflected page draws raster text upright, but its cell as a turned run's.
            layout = transformed_run(layout, font.primary.bold, 0, *origin)
            if reflection is not None:
                layout = reflected_run(layout, reflection, *origin)
        if reflection is not None:
            # The glyphs show only within the run's box.
            return replace(
                layout,
                glyphs=shown_within(layout.glyphs, (), layout.background, 0),
                background=layout.background if self.state.background_mode == OPAQUE else None,
            )
        if not bounded:
            return layout
        glyphs = layout.glyphs
        if flipped:
            # Each glyph reflects about its origin, but the run keeps its
            # direction and its cell.
            glyphs = []
            for left, top, glyph in layout.glyphs:
                reflection = glyph.reflected(*(sign < 0 for sign in signs))
                pen = left - glyph.bearing[0], top - glyph.bearing[1]
                glyphs.append((pen[0] + reflection.bearing[0], pen[1] + reflection.bearing[1], reflection))
        baseline = None if request.escapement % 900 else request.escapement // 900 % 2
        return replace(
            layout,
            glyphs=shown_within(glyphs, layout.glyphs, layout.background, baseline),
            background=layout.background if self.state.background_mode == OPAQUE else None,
        )

    def _oriented_vector_text(
        self, request, face, characters, glyph_indices, fixed_origin, alignment, advances, vertical_advances=()
    ):
        """Lay out a vector run whose glyphs turn by the orientation as it advances along the escapement.

        Each glyph sits at a whole pixel: its 28.4 cell origin from the
        reference point's 28.4 device position, rounded. TA_UPDATECP moves
        the 28.4 position by the run's advance; the logical current position
        is the device pixel it lies in.
        """
        text_state = self.state.text_state
        opaque = self.state.background_mode == OPAQUE
        # A centred run leaves the current position where it is.
        update = alignment & TA_UPDATECP and alignment & 6 != 6
        sx, sy = self.mapping.linear_scale
        transform, compatible = self.vector_transform()
        font = self.fonts.layout_font(
            request,
            face,
            (1, 1) if isinstance(request, StockFont) else (abs(sx), abs(sy)),
            characters=characters,
            advanced=transform or False,
            aspect=self.font_aspect(),
            compatible=compatible,
        )
        strike = font.primary
        limit = self.max_bitmap_pixels
        raw = bool(vertical_advances or text_state.character_extra)
        if glyph_indices is None:
            glyphs = strike.shape(characters, limit, raw=raw)
        else:
            glyphs = tuple(strike.glyph_index(index, limit) for index in glyph_indices)
        # Spacing scales as for upright text, explicit advances and character
        # extra through the layout's scale (logical units under GM_ADVANCED,
        # otherwise the smaller axis's scale) and break extra in 16.16 with
        # each break's share truncated.
        scale = 1 if transform else min(abs(Fraction(sx)), abs(Fraction(sy)))
        similar = similarity(transform) if transform else None
        if similar is not None:
            # A run laid out at the device scale spaces by it too.
            scale = similar[0]
        extra = text_state.character_extra
        count = len(glyphs)
        if advances and len(advances) != count:
            raise InvalidOperation("Text advance count must match the byte count")
        steps = spacing = None
        if advances:
            steps = [(value + extra) * scale * 16 for value in advances]
        else:
            break_count, break_extra = text_state.justification
            step = int(Fraction(break_extra * scale * 65536, break_count)) if break_count > 0 else 0
            spacing = []
            for index in range(count):
                added = int(extra * scale * 65536)
                if glyph_indices is None and ord(characters[index]) == font.break_character:
                    added += step
                spacing.append(Fraction(added, 4096))
        rises = [value * scale * 16 for value in vertical_advances] if vertical_advances else None
        widths = strike.design_widths(characters, glyph_indices, raw=raw)
        frame = []
        origins, advance = strike.oriented_origins(
            widths, alignment, spacing=spacing, steps=steps, rises=rises, frame=frame
        )
        (dx, dy), centres, pens, unit = frame
        # GetTextExtentExPoint, and so a metafile, reports each glyph's pen
        # along the escapement in logical units.
        inverse = float32(1 / float32(unit * float(scale)))
        extents = tuple(_round_away(float32(pen * inverse)) for pen in pens)
        box = strike.oriented_box(widths, centres, (fixed_origin[0] + dx, fixed_origin[1] + dy))
        # GetTextExtentExPoint reports the cells' spans in logical units:
        # over a logical unit's device length along the glyph baseline and
        # along its vertical, whatever transform or stretch maps the run.
        low, high, top, bottom = strike.oriented_cells(widths, centres, bold=False)
        size = tuple(
            _round_away(float32(float32(span) * float32(1 / (16 * float(scale) * float(unit)))))
            for span, unit in zip((high - low, top - bottom), strike.oriented_units(), strict=True)
        )
        background = box if opaque else None
        # Glyphs turned by right angles draw only within the run's whole-pixel box.
        clip = box[0] + box[2] if all(isinstance(value, int) for corner in box for value in corner) else None
        x, y = fixed_origin
        placed, decorations = [], []
        rules = strike.oriented_rules(widths) if strike.rules else ()
        for index, (glyph, (dx, dy)) in enumerate(zip(glyphs, origins, strict=True)):
            left, top = (x + dx + 8) >> 4, (y + dy + 8) >> 4
            placed.append(_clipped(left + glyph.bearing[0], top + glyph.bearing[1], glyph, clip))
            # Each glyph carries its own rules from its pixel origin.
            for (rx, ry), (ax, ay), (tx, ty) in rules[index] if rules else ():
                px, py = left * 16 + rx, top * 16 + ry
                corners = ((px, py), (px + ax, py + ay), (px + ax + tx, py + ay + ty), (px + tx, py + ty))
                decorations.append(tuple((Fraction(cx, 16), Fraction(cy, 16)) for cx, cy in corners))
        decorations = tuple(decorations)
        if not update:
            return TextLayout(tuple(placed), background, decorations=decorations, extents=extents, size=size)
        end = x + advance[0], y + advance[1]
        position = self.mapping.logical_from_fixed(*(value >> 4 << 4 for value in end))
        return TextLayout(
            tuple(placed),
            background,
            decorations=decorations,
            position=position,
            fixed_position=end,
            extents=extents,
            size=size,
        )

    def _language_pack_width(self, request, face, characters, runs, advances, explicit, vertical, blanks=frozenset()):
        """The width W of a turned run the language pack draws, and each glyph's advance.

        Explicit advances fit each part to them, and W is their sum.
        Otherwise the language pack advances glyphs that read right to left
        by their character widths, others by the measured advances, and W
        sums the right-to-left parts' advances and, for each other part,
        the width GetTextExtentExPoint reports for it alone.
        """
        widths = list(advances) or [0] * len(characters)
        if explicit:
            return sum(advances), widths
        font_widths = self._vector_character_widths(request, face, characters, blanks)
        total = 0
        for run in runs:
            if run.backward:
                for index in run.indices:
                    widths[index] = font_widths[index]
                total += sum(font_widths[index] for index in run.indices)
            else:
                text = "".join(characters[index] for index in run.indices if index not in blanks)
                if not text:
                    continue
                alone = self._oriented_vector_text(
                    request,
                    face,
                    text,
                    None,
                    self.mapping.fixed_point(0, 0),
                    vertical,
                    (),
                )
                total += alone.size[0]
        return total, widths

    def _recorded_language_pack_text(
        self, request, face, characters, reversed_reading, origin, fixed_origin, alignment, advances
    ):
        """What a recording DC reports for a turned run the language pack draws.

        The metafile DC accumulates bounds only from the language pack's
        space of the run's width W: its cell at the reference point under
        the alignment the DC holds (TA_LEFT as TA_RIGHT on a mirrored DC),
        whatever the background mode. On a mirrored DC the advances recorded
        are the language pack's, glyphs read right to left taking their
        character widths. TA_UPDATECP moves the current position as the
        language pack does when drawing.
        """
        held = alignment & ~(TA_UPDATECP | TA_RTLREADING)
        layout = self._oriented_vector_text(request, face, characters, None, fixed_origin, held, advances)
        runs = [Run(False, tuple(range(len(characters))), 0)]
        if reorders(characters, reversed_reading):
            runs = visual_runs(characters, reversed_reading, apart=_drawn_apart(face))[0]
        vertical = alignment & ~(6 | TA_UPDATECP | TA_RTLREADING)
        explicit = bool(advances)
        measured = advances or tuple(b - a for a, b in zip((0, *layout.extents), layout.extents, strict=False))
        total, widths = self._language_pack_width(request, face, characters, runs, measured, explicit, vertical)
        if self.mapping.rtl and not explicit:
            # GetTextExtentExPoint measures through the language pack on a
            # mirrored DC: glyphs read right to left by their character widths.
            layout = replace(layout, extents=tuple(accumulate(widths)))
        position = None
        if alignment & TA_UPDATECP:
            position = self._language_pack_position(request, face, origin, alignment, total)
        space = self._oriented_vector_text(request, face, " ", None, fixed_origin, held, (total,))
        return replace(layout, background=space.background, position=position, fixed_position=None)

    def _language_pack_position(self, request, face, origin, alignment, total):
        """The logical current position the language pack's space of width W leaves; a centred run leaves it."""
        if alignment & 6 == 6:
            return origin
        return self._oriented_vector_text(
            request, face, " ", None, self.mapping.fixed_point(*origin), alignment & ~TA_RTLREADING, (total,)
        ).position

    def _language_pack_end(self, request, face, total, vertical):
        """The logical end vector of the language pack's space of width W, as GetCurrentPositionEx reports it."""
        measured = self._oriented_vector_text(
            request, face, " ", None, self.mapping.fixed_point(0, 0), vertical | TA_UPDATECP, (total,)
        )
        # GetCurrentPositionEx floors the exact logical point of the 28.4 position.
        return tuple(math.floor(value) for value in self.mapping.logical_from_fixed(*measured.fixed_position))

    def _multi_part_vector_text(
        self, request, face, characters, runs, blanks, origin, fixed_origin, alignment, advances, explicit
    ):
        """Lay out a turned vector run that the language pack draws in parts (see ``visual_runs``).

        The language pack draws a space whose advance is the run's total
        width W, under the run's alignment: it paints the background and
        carries the run's rules. It measures
        the run's end vector as the current position that space leaves from
        the logical origin, then draws each part transparently from the
        start by MulDiv(offset, end, W), where offset is the advance of the
        parts before it, in logical units. ``explicit`` says whether the
        advances were given to the call rather than measured.

        Where W is zero every part starts at the run's start. Where it is
        negative the space instead covers the glyph cells: from the pen
        before the last glyph, if that lies behind the start, to the
        furthest cell end.
        """
        vertical = alignment & ~(6 | TA_UPDATECP | TA_RTLREADING)
        total, widths = self._language_pack_width(request, face, characters, runs, advances, explicit, vertical, blanks)
        font_widths = self._vector_character_widths(request, face, characters, blanks)

        def draw(preparation, text, x, y, aligned, steps):
            return preparation._oriented_vector_text(
                request, face, text, None, self.mapping.fixed_point(x, y), aligned, tuple(steps)
            )

        end = self._language_pack_end(request, face, total, vertical)
        if not any(end):
            # GDI takes a vanishing end for a run along the x axis.
            end = total, 0
        # The space under the run carries its background and its rules.
        cell, space_origin = total, fixed_origin
        if total < 0:
            pens = list(accumulate(advances, initial=0))[:-1]
            behind = min(0, pens[-1])
            # Native boxes reach one unit past the glyphs' character widths.
            cell = max(pen + width for pen, width in zip(pens, font_widths, strict=True)) - behind + 1
            if not alignment & TA_UPDATECP:
                space_origin = self.mapping.fixed_point(origin[0] + behind, origin[1])
        space = self._oriented_vector_text(request, face, " ", None, space_origin, alignment, (cell,))
        glyphs, decorations, _ = self._parts(
            draw, characters, runs, widths, font_widths, total, end, origin, alignment, explicit
        )
        position = None
        if alignment & TA_UPDATECP:
            position = self._language_pack_position(request, face, origin, alignment, total)
        return TextLayout(glyphs, space.background, position=position, decorations=space.decorations + decorations)

    def _parts(
        self, draw, characters, runs, widths, font_widths, total, end, origin, alignment, explicit=True, mirrored=False
    ):
        """The glyphs and rules of a run's parts, drawn transparently by ``draw``, and the logical start of the run.

        A run without a width draws every part at its start. ``mirrored``
        right aligns each part from the run's end, as on a mirrored DC.
        """
        vertical = alignment & ~(6 | TA_UPDATECP | TA_RTLREADING)
        end_x, end_y = end
        start_x, start_y = origin
        if alignment & 6 == 2:
            start_x, start_y = start_x - end_x, start_y - end_y
        elif alignment & 6 == 6:
            start_x, start_y = start_x - int(end_x / 2), start_y - int(end_y / 2)
        transparent = self.transparent()
        glyphs, decorations, offset = (), (), 0
        first_x, first_y = start_x, start_y
        if mirrored:
            first_x, first_y, end_x, end_y = start_x + end_x, start_y + end_y, -end_x, -end_y
            vertical |= 2
        for _, group in groupby(runs, key=lambda run: run.part):
            placed = [(index, run.far) for run in group for index in run.indices]
            text = "".join(characters[index] for index, _ in placed)
            steps = [widths[index] for index, _ in placed]
            across = sum(steps)
            if explicit and any(far for _, far in placed):
                lead, steps = _reading_steps(
                    steps, [font_widths[index] for index, _ in placed], [far for _, far in placed]
                )
                if lead:
                    text, steps = " " + text, [lead, *steps]
            x, y = first_x, first_y
            if total:
                x, y = x + _mul_div(offset, end_x, total), y + _mul_div(offset, end_y, total)
            part = draw(transparent, text, x, y, vertical, steps)
            glyphs += part.glyphs
            decorations += part.decorations
            offset += across
        return glyphs, decorations, (start_x, start_y)

    def _multi_part_text(
        self, request, face, characters, runs, blanks, origin, alignment, advances, options, turns, general
    ):
        """Lay out a run that the language pack draws in parts.

        The language pack works as for ``_multi_part_vector_text``, in
        logical units: the mapping takes its space and each part alone.
        ``general`` draws an outline run through a transform, ``turns`` a
        raster one by quarter turns; others lie along the page.
        """
        if general:
            widths, total = self._transformed_widths(request, face, characters, runs, blanks, options)
        else:
            widths = self._reading_widths(request, face, characters, runs, blanks)
            total = sum(widths)
        cells = advances or tuple(widths)
        if advances:
            total = sum(advances)
        # A mirrored DC holds the alignment's edges swapped; the language pack works in its own.
        swap = 2 if self.mapping.rtl else 0

        def draw(preparation, text, x, y, aligned, steps):
            aligned ^= 0 if aligned & 6 == 6 else swap
            fixed_origin, start, steps = self.mapping.fixed_point(x, y), self.mapping.device_point(x, y), tuple(steps)
            if general:
                return preparation._transformed_text(
                    request, face, text, None, fixed_origin, aligned, steps, options, ()
                )
            run = request, face, bytes(len(text)), DecodedText.single_byte(text), None, start
            if turns:
                return preparation._turned_raster_text(*run, fixed_origin, turns, aligned, steps, (), True)
            precise_origin = tuple(Fraction(value, 16) for value in fixed_origin)
            return preparation._upright_text(*run, aligned, steps, (), turns, precise_origin, True)

        held = alignment ^ (0 if alignment & 6 == 6 else swap)
        vertical = held & ~(6 | TA_UPDATECP | TA_RTLREADING)
        if general or turns:
            measured = draw(self, " ", 0, 0, vertical | TA_UPDATECP, (total,))
            # GetCurrentPositionEx maps back the whole pixel the space leaves it in.
            pixel = measured.position
            if measured.fixed_position is not None:
                pixel = (value >> 4 for value in measured.fixed_position)
            end = self.mapping.device_logical_point(*(math.floor(value) for value in pixel))
        else:
            end = self.mapping.device_logical_point(self.mapping.fixed_point(total, 0)[0] >> 4, 0)[0], 0
        if not any(end):
            # GDI takes a vanishing end for a run along the x axis.
            end = total, 0
        glyphs, decorations, start = self._parts(
            draw, characters, runs, cells, widths, total, end, origin, held, True, bool(swap)
        )
        space = draw(self, " ", *origin, held & ~TA_UPDATECP, (total,))
        position = fixed = None
        if alignment & TA_UPDATECP:
            if held & 6 == 0:
                position = start[0] + end[0], start[1] + end[1]
            else:
                position = start if held & 6 == 2 else origin
            fixed = self.mapping.fixed_point(*position)
        return TextLayout(glyphs, space.background, position, space.decorations + decorations, fixed)

    def _transformed_widths(self, request, face, characters, runs, blanks, options):
        """Each character's logical advance, as ``_reading_widths`` gives it, in an outline font under a transform,
        and the run's width.

        Such a font's glyphs advance by 28.4 fractions of a pixel, or by whole
        ones where the transform only scales and mirrors, and by one more in
        simulated bold. GDI reports the extents of a run it measures from
        their sums; Uniscribe caches each glyph's logical width truncated,
        and maps the running totals of a run it places to whole pixels and
        back. The width sums what each run measures alone: along an
        escapement apart from the orientation, GDI gives its glyphs' ink
        rather than their advances.
        """
        scale = abs(Fraction(self.mapping.linear_scale[0]))
        em = Fraction(self._logical_em(request, face)[1]) / face.units_per_em
        _, m12, m21, _ = self._linear_transform()
        steps = 16 if m12 or m21 or request.orientation % 3600 else 1
        pixel = em * scale
        if steps == 1:
            pixel = Fraction(rounded(pixel * 65536), 65536)  # The driver's 16.16 scale, as it advances glyphs.
        bold = simulates_bold(face.weight, request.weight)
        widths, width = [0] * len(characters), 0
        for run in runs:
            indices = [index for index in run.indices if index not in blanks]
            if not indices:
                continue
            if run.glyphs:
                total, ends = 0, []
                for index in reversed(indices) if run.backward else indices:
                    units = face.design_advances.get(face.cmap.get(ord(characters[index]), 0), 0)
                    pixels = Fraction(rounded(units * pixel * steps), steps) + (bold if units else 0)
                    total += math.trunc(pixels / scale)
                    ends.append(_round_away(_round_away(total * scale) / scale))
                if run.backward:
                    indices.reverse()
                width += ends[-1]
            else:
                text = "".join(characters[index] for index in indices)
                origin = self.mapping.fixed_point(0, 0)
                measured = self._transformed_text(request, face, text, None, origin, 24, (), options, ())
                ends = measured.extents
                width += measured.size[0] if measured.size is not None else ends[-1]
            for index, (before, after) in zip(indices, pairwise((0, *ends)), strict=True):
                widths[index] = after - before
        return widths, width

    def _analysed(self, face):
        """Whether Uniscribe analyses a face's text: symbol, OEM and double-byte raster faces read left to right."""
        if self.fonts.symbolic(face):
            return False
        return not (isinstance(face, BitmapFontFace) and face.charset in _UNANALYSED_CHARSETS)

    def _fitted_advances(self, request, face, characters, runs, advances):
        """Explicit advances as Uniscribe shares them out among a run's glyphs.

        A combining mark's advance goes to the character it joins, less the
        mark's own width, which the mark keeps. A formatting character within
        a run passes its advance on to the next character of the run; after
        the last one, a positive rest goes to the last glyph.
        """
        fitted = list(advances)
        for run in runs if advances else ():
            base, passed = None, 0
            for index in sorted(run.indices) if not run.control else ():
                character = characters[index]
                if base is not None and combining(character):
                    (width,) = self._reading_widths(request, face, character, [Run(True, (0,), 0)])
                    fitted[base] += advances[index] - width
                    fitted[index] = width
                elif zero_width(character):
                    base, passed, fitted[index] = None, passed + advances[index], 0
                else:
                    base = index
                    fitted[index], passed = advances[index] + passed, 0
            if passed > 0:
                fitted[max(run.indices)] += passed
        return tuple(fitted)

    def _reading_widths(self, request, face, characters, runs, blanks=frozenset()):
        """Each character's logical advance as Uniscribe places the language pack's runs, by visual position.

        A vector face takes GetCharWidth's widths. Otherwise the language
        pack places each run whole, not item by item as ScriptStringAnalyse
        does. A run it passes to GDI as characters takes the differences of
        the extents GDI reports along it: GDI converts device widths to
        logical units through the single-precision inverse of the page scale,
        rounded half away from zero.

        A run it passes as glyphs takes Uniscribe's own placement. It caches
        each glyph's logical width from GDI's ABC widths, converted as GDI
        converts them: a TrueType glyph's advance, truncated; a raster
        glyph's cell, the advance plus the font's overhang (the italic slant
        and the bold pixel), rounded, less the overhang rounded. Along the
        run, in reading order, it maps the running total of those widths to
        whole device pixels and back to logical units, each by MulDiv; the
        advances are the differences. The positions in ``blanks`` draw without
        an advance.
        """
        if getattr(face, "vector", False):
            return self._vector_character_widths(request, face, characters, blanks)
        sx, sy = self.mapping.linear_scale
        font = self.fonts.layout_font(
            replace(request, escapement=0, orientation=0),
            face,
            (1, 1) if isinstance(request, StockFont) else (abs(sx), abs(sy)),
            characters=characters,
            advanced=self.mapping.graphics_mode == GM_ADVANCED,
            aspect=self.font_aspect(),
        )
        scale = abs(Fraction(sx))
        inverse = float32(1 / float32(float(scale)))

        def logical(device):
            value = float32(float(device) * inverse)
            # A width too large to convert, under a vanishing scale, converts to nothing.
            return _round_away(value) if math.isfinite(value) else 0

        advances = [
            0 if index in blanks else glyph.advance
            for index, glyph in enumerate(font.shape(characters, self.max_bitmap_pixels))
        ]
        if isinstance(face, BitmapFontFace):
            overhang = sum(font.background_overhang)
            cached = [
                0 if index in blanks else logical(advance + overhang) - logical(overhang)
                for index, advance in enumerate(advances)
            ]
        else:
            cached = [math.trunc(float32(float(advance) * inverse)) for advance in advances]
        widths = [0] * len(characters)
        for run in runs:
            total = placed = 0
            for index in reversed(run.indices) if run.backward else run.indices:
                if run.glyphs:
                    total += cached[index]
                    end = _round_away(_round_away(total * scale) / scale)
                else:
                    total += advances[index]
                    end = logical(total)
                widths[index], placed = end - placed, end
        return widths

    def _vector_character_widths(self, request, face, characters, blanks=frozenset()):
        """Each character's logical width, as GetCharWidth reports it: the upright advance over the page scale.

        GM_ADVANCED realizes the font in logical units, whatever the world
        transform.
        """
        upright = replace(request, escapement=0, orientation=0)
        if self._compatible_text():
            sx, sy = self.mapping.linear_scale
            strike = self.fonts.layout_font(upright, face, (abs(sx), abs(sy)), characters=characters).primary
            scale = abs(Fraction(sx))
        else:
            strike = self.fonts.layout_font(upright, face, (1, 1), characters=characters, advanced=(1, 0, 0, 1)).primary
            scale = 1
        return [
            0 if index in blanks else rounded(Fraction(strike.advance(width)) / scale)
            for index, width in enumerate(strike.design_widths(characters))
        ]

    def _turned_raster_text(
        self,
        request,
        face,
        data,
        decoded,
        glyph_indices,
        origin,
        fixed_origin,
        turns,
        alignment,
        advances,
        vertical_advances,
        language_pack,
    ):
        """Lay a raster run out upright at its device scale, then turn it about its reference point."""
        m11, m12, m21, m22 = (Fraction(value) for value in self._linear_transform())
        scale = (abs(m11 or m12), abs(m21 or m22))
        characters = decoded.text if decoded is not None else None
        font = self.fonts.layout_font(
            request,
            face,
            (1, 1) if isinstance(request, StockFont) else scale,
            characters=characters,
            advanced=True,
            aspect=self.font_aspect(),
        )
        if vertical_advances:
            if glyph_indices is None:
                glyphs = font.shape(characters, self.max_bitmap_pixels, raw=True)
            else:
                glyphs = [font.glyph_index(index, self.max_bitmap_pixels) for index in glyph_indices]
            if not len(advances) == len(vertical_advances) == len(glyphs):
                raise InvalidOperation("Text advance count must match the glyph count")
            across, down = (accumulate(values, initial=0) for values in (advances, vertical_advances))
            pens = [
                (rounded(u * scale[0] * 16), rounded(-v * scale[1] * 16)) for u, v in zip(across, down, strict=True)
            ]
            opaque = self.state.background_mode == OPAQUE
            layout, end = paired_turn(font.primary, glyphs, pens, turns, fixed_origin, alignment, opaque)
            if not alignment & TA_UPDATECP or alignment & 6 == 6:
                return layout
            sign = -1 if alignment & 6 else 1
            return replace(
                layout,
                position=tuple(
                    Fraction(value + sign * step, 16) for value, step in zip(fixed_origin, end, strict=True)
                ),
            )
        lay = partial(
            layout_text,
            font,
            x=origin[0],
            y=origin[1],
            alignment=alignment,
            opaque=self.state.background_mode == OPAQUE,
            max_pixels=self.max_bitmap_pixels,
            scale=scale[0],
            extra=self.state.text_state.character_extra,
            justification=self.state.text_state.justification,
            language_pack=language_pack,
            # So does a run turned to read down the device.
            extra_pixel_after=turns == 3,
        )
        layout = lay(
            text=data,
            advances=advances,
            characters=characters,
            glyph_indices=glyph_indices,
        )
        if language_pack and glyph_indices is None:
            layout = _opened_by_space(layout, lay, font, characters, advances, scale[0])
        return transformed_run(layout, font.primary.bold, turns, *origin)

    def _current_font(self):
        """The selected font; a collection's configured default, or System, stands in for none."""
        return self.fonts.realized_request(self.state.text_state.font or self.fonts.default_font or DEFAULT_FONT)

    def _resolve_font(self, request):
        """The face drawing ``request`` at the current mapping's scale."""
        sx, sy = self.mapping.linear_scale
        return self.fonts.resolve(request, scale=(abs(sx), abs(sy)))

    def _ignores_width(self, request, face) -> bool:
        """Whether text in an outline font drops its requested width; see ``FontFace.ignores_width``."""
        if not request.width or isinstance(face, BitmapFontFace):
            return False
        if face.average_width < 0:
            return True  # In either graphics mode; see ``FontFace``.
        if not self._compatible_text():
            return False  # An average width of 0 then draws no text; see ``_font_realizes``.
        scales = self.font_xform if self.font_xform and all(self.font_xform) else self.mapping.linear_scale
        return all(map(math.isfinite, scales)) and face.ignores_width(request, scales)

    def _font_realizes(self, request, face) -> bool:
        """Whether GDI can realize the font, here and through the current transform; see ``realizes``.

        A raster font only needs a transform that is finite, and a vector
        font one that its design grid can scale by in 16.16.
        """
        scales = (*self._linear_transform(), *(self.font_xform or ()))
        if not all(map(math.isfinite, scales)):
            return False
        if isinstance(request, StockFont):
            return True
        m11, m12, m21, m22 = scales[:4]
        if isinstance(face, BitmapFontFace):
            if not face.vector:
                return True
            font = face.font_for(request.pitch_and_family)
            height = abs(request.height) / font.pixel_height
            width = abs(request.width) / max(1, font.average_width) or height
            return max(abs(m11) * width, abs(m12) * width, abs(m21) * height, abs(m22) * height) < 2**15
        if not face.draws_text or request.width and not face.average_width:
            return False  # See ``FontFace``.
        if request.height > 0:
            height = request.height / (face.ascent + face.descent)
        elif request.height < 0:
            height = -request.height / face.units_per_em
        else:
            height = float(default_em_height(m21, m22)) / face.units_per_em
        if request.width and face.average_width > 0:
            width = abs(request.width) / face.average_width
        else:
            aspect = self.font_aspect()
            if not aspect:
                return False
            width = float(min(aspect, CONVERSION_LIMIT)) * height
        matrix = (m11 * width, m21 * height, m12 * width, m22 * height)
        if not realizes(face.bounds, matrix):
            return False
        # The rasterizer keeps the em in whole pixels as the size of a signed
        # 16-bit number, and realizes none that wraps to 0 or -32768. The
        # driver enlarges a shorter em than 2 pixels before it gets there.
        em = math.floor(math.hypot(matrix[1], matrix[3]) * face.units_per_em + 0.5)
        if em >= 32768 and not em % 32768:
            return False
        return self._glyphs_realize(request, face)

    def _driver_transform(self, request, face, orientation):
        """The float32 notional-to-device matrix GDI hands the font driver; see ``font_transform``.

        GDI leaves the world-to-device matrix out where the world transform
        and the page are both the identity.
        """
        world_to_device = None if self.mapping.identity else self._linear_transform()
        return font_transform(
            request.height,
            request.width,
            orientation,
            face.units_per_em,
            face.ascent + face.descent,
            face.average_width,
            world_to_device,
        )

    def _linear_transform(self):
        """The world-to-device linear part (m11, m12, m21, m22), page scaling included."""
        if self.mapping.rotated:
            return self.mapping.device_world[:4]
        (sx, _), (sy, _) = self.mapping._transform()
        return (sx, 0.0, 0.0, sy)

    def _world_identity(self):
        return tuple(self.mapping.world[:4]) == (1, 0, 0, 1)

    def _compatible_text(self):
        """Whether text lays out as in GM_COMPATIBLE: in that mode, or from a compatible metafile record."""
        return self.mapping.graphics_mode != GM_ADVANCED or self.font_xform is not None

    def _language_pack(self, options, characters, face=None):
        """Whether GDI hands a run to the language pack, and whether the run reads right to left there.

        It does unless the run is glyph indices, paired advances or carries
        character extra, and then only when a character needs it: complex
        characters always, ASCII digits with ETO_NUMERICSLOCAL, and neutrals
        when the DC's mirroring differs from the reading order. A raster face
        of a single-byte charset whose codes start past the space hands it
        every run. The language pack reads the run right to left exactly when
        the DC's mirroring and the reading order differ.
        """
        if (
            not characters
            or options & (ETO_GLYPH_INDEX | ETO_IGNORELANGUAGE | ETO_PDY)
            or self.state.text_state.character_extra
        ):
            return False, False
        if self.plain_face is not None:
            return False, False
        reading = bool(options & ETO_RTLREADING or self.state.text_state.alignment & TA_RTLREADING)
        tested = (
            COMPLEX | (DIGIT if options & ETO_NUMERICSLOCAL else 0) | (NEUTRAL if reading != self.mapping.rtl else 0)
        )
        flags = (language_flags(character) for character in characters)
        if any(COMPLEX if flag is None else flag & tested for flag in flags) or _spaceless(face):
            return True, reading != self.mapping.rtl
        return False, False

    def _character_extra(self, advances):
        """The character extra a run takes: GM_ADVANCED adds none to explicit advances."""
        return 0 if advances and not self._compatible_text() else self.state.text_state.character_extra

    def _vector_reflection(self, request, face):
        """The signs (x, y) of an upright compatible vector run's font transform on the device; None if upright.

        A metafile record's font scales replace the page's in GDI's font
        transform, which keeps their signs and is then mapped through the
        world-to-device transform, page reflection included.
        """
        if not getattr(face, "vector", False) or self.font_xform is None or not all(self.font_xform):
            return None
        if request.escapement % 3600 or request.orientation % 3600 or self.mapping.rotated:
            return None
        m11, _, _, m22 = self._linear_transform()
        signs = tuple(
            -1 if (scale < 0) != (axis < 0) else 1 for scale, axis in zip(self.font_xform, (m11, m22), strict=True)
        )
        return None if signs == (1, 1) else signs

    def vector_transform(self):
        """The transform a vector run is laid out through, if any, and whether it keeps GM_COMPATIBLE's aspect.

        GM_ADVANCED lays the run out in logical units through the world
        transform. GM_COMPATIBLE does too when the page turns or shears,
        keeping the font's aspect; otherwise it lays out at the device scale.
        """
        if not self._compatible_text():
            return self._linear_transform(), False
        if self.mapping.rotated:
            return self._linear_transform(), True
        return None, False

    def general_text(self, request):
        """GM_ADVANCED text whose font transform is not a positive scale takes general placement.

        So does escaped GM_COMPATIBLE text under a world transform left from
        GM_ADVANCED, which the mode switch keeps, and every escaped part of a
        run the language pack has laid out.
        """
        if self.mapping.graphics_mode != GM_ADVANCED:
            return bool(
                request.escapement % 3600
                and (self.plain_face is not None or self.mapping.world[:4] != IDENTITY_TRANSFORM[:4])
            )
        m11, m12, m21, m22 = self._linear_transform()
        return bool(m12 or m21 or m11 < 0 or m22 < 0 or request.escapement % 3600 or request.orientation % 3600)

    def _logical_em(self, request, face):
        """The height and width of an outline font's em in logical units, under a transform."""
        upem = face.units_per_em
        _, _, m21, m22 = (Fraction(value) for value in self._linear_transform())
        if request.height < 0:
            em_height = Fraction(-request.height)
        elif request.height > 0:
            em_height = Fraction(request.height * upem, face.ascent + face.descent)
            em_height = Fraction(int(em_height * 65536), 65536)
        else:
            # The default height is a 16 pixel em on the device's y axis,
            # rounded to whole logical units.
            em_height = default_em_height(m21, m22)
        if request.width and not self._ignores_width(request, face):
            em_width = Fraction(abs(request.width) * upem, face.average_width)
        else:
            em_width = em_height * self.font_aspect()
        return em_height, em_width

    def _glyph_frame(self, request, face):
        """The request as an outline run lays it out, the linear transform it is laid out through, the em's logical
        width and ``notional_matrix(angle, rotation=glyph_rotation, em_width=...)``, notional units to device pixels
        with the em turned by an angle.
        """
        compatible = self.font_xform is not None or self.mapping.graphics_mode != GM_ADVANCED
        upem = face.units_per_em
        m11, m12, m21, m22 = (Fraction(value) for value in self._linear_transform())
        if self.mapping.graphics_mode != GM_ADVANCED and self.mapping.world[:4] == IDENTITY_TRANSFORM[:4]:
            # A reflected page or a mirrored DC turns a GM_COMPATIBLE run the
            # other way, which its escapement already allows for.
            m11, m22 = abs(m11), abs(m22)
        em_height, em_width = self._logical_em(request, face)
        signs = self._font_signs()
        em_width, em_height = em_width * signs[0], em_height * signs[1]
        if signs[0] != signs[1]:
            # GDI takes a record's text as mirrored by its font transform, not
            # by the world transform, and turns mirrored text the other way.
            request = replace(request, escapement=-request.escapement)

        def notional_matrix(angle, rotation=glyph_rotation, em_width=em_width):
            if compatible:
                # A compatible-mode font rotates by its escapement in device
                # space, after the world transform scales it.
                # The device angle is the requested one, mirrored or not.
                mirrored = m11 * m22 - m12 * m21 < 0
                sine, cosine = (Fraction(value) for value in rotation(-angle if mirrored else angle))
                t11, t12 = m11 * em_width / upem, -m21 * em_height / upem
                t21, t22 = m12 * em_width / upem, -m22 * em_height / upem
                return (
                    cosine * t11 + sine * t21,
                    cosine * t12 + sine * t22,
                    cosine * t21 - sine * t11,
                    cosine * t22 - sine * t12,
                )
            # Notional (u, v), y up, to logical (x, y), y down, rotated by the angle.
            sine, cosine = rotation(angle)
            l11, l12 = em_width / upem * Fraction(cosine), -em_height / upem * Fraction(sine)
            l21, l22 = -em_width / upem * Fraction(sine), -em_height / upem * Fraction(cosine)
            return (
                m11 * l11 + m21 * l21,
                m11 * l12 + m21 * l22,
                m12 * l11 + m22 * l21,
                m12 * l12 + m22 * l22,
            )

        # GM_ADVANCED rotates glyphs by the orientation and lays the baseline
        # along the escapement; compatible records use the escapement for both.
        if not compatible and m11 * m22 - m12 * m21 < 0:
            # The world transform mirrors GM_ADVANCED angles itself; undo the
            # compatible-mode reflection of the escapement.
            request = replace(request, escapement=-request.escapement)
        return request, (m11, m12, m21, m22), em_width, notional_matrix

    def _glyphs_realize(self, request, face) -> bool:
        """Whether the TrueType driver realizes an outline font as turned by its orientation (escapement in
        GM_COMPATIBLE).

        The matrix is judged as ``realizes`` and ``realizes_bitmap`` do. GDI
        refuses a stretched font, too, whose unstretched counterpart (the
        same font with no requested width) the driver would refuse by its
        bitmap; such text draws nothing either.
        """
        compatible = self.font_xform is not None or self.mapping.graphics_mode != GM_ADVANCED
        request, (m11, _, _, m22), em_width, notional_matrix = self._glyph_frame(request, face)
        angle = request.escapement if compatible else request.orientation
        oblique = bool(request.italic) and not face.italic

        def driven(em_width):
            # An entry that vanishes in the font driver's 16.16 is none, so
            # that a quarter turn not quite exact still lies along the axes.
            return tuple(value if fix(value) else 0 for value in notional_matrix(angle, em_width=em_width))

        matrix = driven(em_width)
        if not realizes(face.bounds, matrix) or not realizes_bitmap(face, matrix, oblique=oblique):
            return False
        if request.width and not self._ignores_width(request, face):
            if self.mapping.graphics_mode != GM_ADVANCED and self.mapping.world[:4] == IDENTITY_TRANSFORM[:4]:
                # A compatible-mode font without a width is as wide as it is
                # tall on the device, whatever the page's aspect.
                plain_width, _ = self._logical_em(request, face)
                plain_width *= abs(m22 / m11)
            else:
                _, plain_width = self._logical_em(replace(request, width=0), face)
            plain = driven(plain_width * self._font_signs()[0])
            if realizes(face.bounds, plain) and not realizes_bitmap(face, plain, oblique=oblique):
                return False
        return True

    def _transformed_text(
        self, request, face, characters, glyph_indices, fixed_origin, alignment, advances, options, vertical_advances
    ):
        """Realize and place a run from its 28.4 origin through its full notional-to-device matrix.

        See ``text_transform``.
        """
        text_state = self.state.text_state
        explicit_advances = bool(advances)
        compatible = self.font_xform is not None or self.mapping.graphics_mode != GM_ADVANCED
        upem = face.units_per_em
        if not self._glyphs_realize(request, face):
            raise UnrealizedFont("The driver cannot realize the turned font")
        request, (m11, m12, m21, m22), em_width, notional_matrix = self._glyph_frame(request, face)
        orientation = request.escapement if compatible else request.orientation
        matrix = notional_matrix(orientation)
        advance_matrix = (
            notional_matrix(request.escapement, text_rotation) if orientation != request.escapement else None
        )
        # An entry that vanishes in the font driver's 16.16 is none, so that a
        # quarter turn that is not quite exact still lies along the device axes.
        matrix = tuple(value if fix(value) else 0 for value in matrix)
        matrix, enlargement, blank = driver_matrix(matrix, upem)
        if advance_matrix and enlargement != 1:
            advance_matrix = tuple(value * enlargement for value in advance_matrix)
        unit_matrix = None
        if not compatible and enlargement == 1 and not blank and all(matrix):
            unit_matrix = self._driver_transform(request, face, orientation)
        sine, cosine = text_rotation(request.escapement)
        upright, quarter = not (matrix[1] or matrix[2]), not (matrix[0] or matrix[3])
        quality = request.quality
        if quality == 4 and not face.smoothed_in_gray(pixels_per_em(matrix[1], matrix[3], upem)):
            quality = 3
        font = TransformedFont(
            face.data,
            face.index,
            matrix,
            upem,
            # Vertical alignment takes the Windows cell along the device axes,
            # and the font-wide outline bounds off them.
            *((face.ascent, face.descent) if upright or quarter else face.outline_cell),
            face.design_advances,
            quality=quality,
            ink_spans=face.ink_spans,
            ink_heights=face.ink_heights,
            advance_matrix=advance_matrix,
            unit_matrix=unit_matrix,
            reversed_escapement=advance_matrix is not None and (request.escapement - orientation) % 3600 == 1800,
            oblique=bool(request.italic) and not face.italic,
            embolden=simulates_bold(face.weight, request.weight),
            blank=blank,
            # A quarter turn bounds its bitmaps by the Windows cell.
            bounds=(face.bounds[0], -face.descent, face.bounds[2], face.ascent) if quarter else face.bounds,
            outlined=fills_outlines(device_box(face.bounds, matrix), quality),
            device_metrics=face.device_metrics if face.rounds_scales else None,
            average_width=face.average_width,
            composites=face.composites,
            strike=face.strike(
                matrix,
                quality=quality,
                italic=bool(request.italic) and not face.italic,
                bold=simulates_bold(face.weight, request.weight),
            ),
            cleartype_rows=face.cleartype_rows(
                pixels_per_em(matrix[1], matrix[3], upem),
                square=pixels_per_em(matrix[0], matrix[2], upem) == pixels_per_em(matrix[1], matrix[3], upem),
            ),
        )
        if glyph_indices is None:
            indices = []
            for character in characters:
                codepoint = ord(character)
                index = face.cmap.get(codepoint, 0)
                if not index and face.symbol and 0xF000 <= codepoint <= 0xF0FF:
                    index = face.cmap.get(codepoint - 0xF000, 0)
                if not index and self.fonts.missing_glyph == "error":
                    raise UnsupportedOperation(f"Missing glyph for U+{codepoint:04X}")
                indices.append(index)
        else:
            indices = list(glyph_indices)
        for index in indices:
            face.check_outline(index if 0 <= index < len(face.design_advances) else 0)
        # The device baseline is the realized font's x axis; a logical unit
        # along it spans 1 / |W^-1 d| device units for its unit vector d.
        column_x, column_y = (advance_matrix or matrix)[0], (advance_matrix or matrix)[2]
        device_em = math.hypot(float(column_x), float(column_y)) * upem
        determinant = float(m11 * m22 - m12 * m21)
        if device_em and determinant:
            dx, dy = float(column_x) * upem / device_em, float(column_y) * upem / device_em
            logical_length = math.hypot(
                (float(m22) * dx - float(m21) * dy) / determinant, (float(m11) * dy - float(m12) * dx) / determinant
            )
        else:
            logical_length = 1.0
        world_baseline = (dx / logical_length, dy / logical_length) if device_em and determinant else (1.0, 0.0)
        baseline = baseline_vector(advance_matrix or matrix, world_baseline)
        if advance_matrix is not None and not compatible:
            # GDI turns the escapement's own unit vector into the device.
            unit = escapement_unit(request.escapement, self._linear_transform())
            if unit is not None:
                baseline = unit[:2] + baseline[2:]
        world_side = (
            -float(m11) * float(sine) - float(m21) * float(cosine),
            -float(m12) * float(sine) - float(m22) * float(cosine),
        )
        side = baseline_vector((matrix[1], 0, matrix[3], 0), world_side)
        scale = baseline[2]
        extra = _round_half_away(float32(self._character_extra(advances) * scale))
        # Explicit advances take no break extra.
        break_count, break_total = (0, 0) if explicit_advances else text_state.justification
        break_extra = int(_round_half_away(float32(break_total * scale)) / break_count) if break_count > 0 else 0
        breaks = tuple(
            number for number, index in enumerate(indices) if index and index == face.cmap.get(face.break_character)
        )
        rotating = bool(matrix[1] or matrix[2] or request.escapement % 3600)
        # Logical extents take the em width as realized in 28.4 device units
        # along the device baseline, converted back to logical units.
        extent_em = (
            Fraction(_round_half_away(Fraction(device_em) * 16), 16) * Fraction(logical_length)
            if device_em and determinant
            else abs(em_width)
        )
        if not advances and rotating and advance_matrix is None:
            # Rotated or sheared glyphs take their logical extents: the 28.4
            # device advances (fxD) accumulated, converted to logical units
            # and rounded half up.
            logical, previous, bold, device = [], 0, 0, 0
            for index in indices:
                bold += 1 if font.embolden and face.design_advances.get(index, 0) else 0
                device += font.glyph_advance(index, bold=False)[0]
                position = _round_half_away(Fraction(device + 16 * bold) / Fraction(scale))
                logical.append(position - previous)
                previous = position
            advances = tuple(logical)
        if not advances and not rotating:
            # A mirroring scale places glyphs as GDI's scale-only path does: the
            # whole-pixel device advances accumulate and each origin rounds to
            # a logical unit.
            device_total, logical, previous = 0, [], 0
            for index in indices:
                ax, ay = font.advance(index)
                device_total += Fraction(round(math.hypot(ax, ay)) >> 32, 16)
                position = _round_half_away(device_total / Fraction(math.hypot(*world_baseline)))
                logical.append(position - previous)
                previous = position
            advances = tuple(logical)
        run = place_run(
            font,
            indices,
            fixed_origin,
            alignment,
            advances=advances,
            vertical_advances=vertical_advances,
            baseline=baseline,
            side=side,
            extra=extra,
            break_extra=break_extra,
            breaks=breaks,
            max_pixels=self.max_bitmap_pixels,
        )

        def pixels(points):
            return tuple((Fraction(x, 16), Fraction(y, 16)) for x, y in points)

        protruding = characters is not None and (
            set(characters) <= single_byte_characters(font_codepage(None, self.fonts.ansi_codepage))
            or self._language_pack(options, characters, face)[0]
        )
        glyphs = run.glyphs
        # The glyphs show only within the run's box.
        spacing = text_state.character_extra * len(indices)
        cell = pixels(opaque_area(font, run, indices, explicit=True, drawn=True, spacing=spacing))
        a, b, c, d = matrix
        baseline_axis = 0 if not (b or c) else 1 if not (a or d) else None
        glyphs = shown_within(glyphs, glyphs, cell, baseline_axis)
        background = (
            pixels(
                opaque_area(
                    font,
                    run,
                    indices,
                    # As upright, the cell widens over protruding ink with explicit advances, or for characters
                    # that the ANSI code page holds or the language pack draws.
                    explicit=(bool(explicit_advances) or protruding) and not self.measuring,
                    drawn=not self.measuring,
                    recorded_scale=scale if self.measuring and not explicit_advances and rotating else None,
                    spacing=text_state.character_extra * len(indices),
                )
            )
            if self.state.background_mode == OPAQUE
            else None
        )
        metrics = [
            m
            for m, on in ((face.underline_metrics, request.underline), (face.strikeout_metrics, request.strikeout))
            if on
        ]
        decorations = tuple(pixels(area) for area in decoration_areas(font, run, metrics))
        position = fixed_position = None
        if alignment & TA_UPDATECP and alignment & 6 != 6:
            # The current position moves by the run's advance, back for TA_RIGHT.
            sign = -1 if alignment & 6 == 2 else 1
            fixed_position = tuple(start + sign * step for start, step in zip(fixed_origin, run.advance, strict=True))
            position = self.mapping.logical_from_fixed(*fixed_position)
        # Logical extents follow the notional widths at the logical em, rounded
        # half up. Rotated text records its accumulated fxD in logical units instead.
        total, extents, device, spaced, bold = 0, [], 0, 0, Fraction(0)
        spacings = [extra + (break_extra if place in breaks else 0) for place in range(len(indices))]
        reaches = length = None
        if advance_matrix is not None:
            reaches, length = escapement_extents(font, indices, baseline, spacings)
        elif rotating:
            length = run_length(font, indices, spacings)
        for place, index in enumerate(indices):
            units = face.design_advances.get(index, 0)
            total += units
            # A rotating run adds simulated bold's pixel itself.
            device += font.glyph_advance(index, bold=not rotating)[0]
            if font.embolden and units and reaches is None and (rotating or not compatible):
                # Simulated bold widens each glyph by a device pixel, which a whole-pixel advance holds already,
                # as does each glyph's reach.
                bold += 16 / Fraction(scale)
            if reaches is not None:
                extent = Fraction(reaches[place]) / Fraction(scale)
            elif rotating or compatible:
                extent = Fraction(device) / Fraction(scale)
            else:
                # A pixel's 16.16 fraction for each unit of the em, which takes an exact half pixel down or up.
                pixels = Fraction(_round_half_away(Fraction(extent_em) * Fraction(scale) / 16 / upem * 65536), 65536)
                extent = total * pixels * 16 / Fraction(scale)
            if reaches is None:
                spaced += spacings[place]
                extent += Fraction(spaced) / Fraction(scale)
            extents.append(math.floor(extent + bold + Fraction(1, 2)))
        glyph_scale = scale
        if advance_matrix is not None:
            # Widths follow the glyphs' own baseline, not the escapement.
            glyph_scale = math.hypot(float(matrix[0]), float(matrix[2])) * 16 * upem / float(em_width)
        widths = tuple(
            Fraction(font.glyph_advance(index, bold=not rotating)[0] + (16 if rotating and font.embolden else 0))
            / Fraction(glyph_scale)
            for index in indices
        )
        # GM_COMPATIBLE converts the cell by the page's y scale, however the font turns.
        paged = self.mapping.graphics_mode != GM_ADVANCED and not self.mapping.rotated
        frame, upright = font.frame(), Fraction(16 * abs(m22) if paged else side[2] or 1)
        size = None
        if length is not None:
            lengths = length / Fraction(glyph_scale), (frame.ascent + frame.descent) / upright
            size = tuple(map(_round_half_away, lengths))
        return TextLayout(
            glyphs,
            background,
            position,
            decorations,
            fixed_position,
            tuple(extents),
            widths=widths,
            size=size,
            cell=(frame.ascent / upright, frame.descent / upright),
        )

    def measure(self, args):
        """What a recording DC derives from text output.

        Returns the UTF-16 text, the logical advance of each character (the
        explicit advances when given), the exclusive device box the run
        covers, and the logical and 28.4 current position it leaves.
        """
        # The covered box is the opaque cell.
        layout, _ = replace(self, measuring=True, state=replace(self.state, background_mode=OPAQUE)).prepare(args)
        text = args["text"]
        if isinstance(text, EncodedText):
            request = self._current_font()
            characters = self.fonts.recorded_text(request, self._resolve_font(request), text.data)
        elif isinstance(text, UnicodeText):
            characters = text.text
        else:
            characters = "".join(map(chr, text.indices))
        extents = layout.extents
        advances = tuple(b - a for a, b in zip((0, *extents), extents, strict=False))
        box = None
        if layout.background:
            xs = [x for x, _ in layout.background]
            ys = [y for _, y in layout.background]
            request = self._current_font()
            vector = getattr(self._resolve_font(request), "vector", False)
            # A vector run under a turning or shearing transform counts as
            # a parallelogram even where its box lies square on the device.
            square = len(set(xs)) <= 2 and len(set(ys)) <= 2
            parallelogram = not square or (vector and self.mapping.rotated)
            if layout.glyphs and parallelogram:
                # A parallelogram counts its 28.4 bounds widened by two pixels.
                box = (
                    math.floor(min(xs)) - 2,
                    math.floor(min(ys)) - 2,
                    math.ceil(max(xs)) + 2,
                    math.ceil(max(ys)) + 2,
                )
            else:
                box = (math.floor(min(xs)), math.floor(min(ys)), math.ceil(max(xs)), math.ceil(max(ys)))
        return characters, advances, box, layout.position, layout.fixed_position

    def font_aspect(self):
        """A metafile text record's font transform stretches the width by its y over x scale."""
        if self.font_xform is None:
            return 1
        x_scale, y_scale = self.font_xform
        if not x_scale or not y_scale:
            return 1
        return Fraction(abs(y_scale)) / Fraction(abs(x_scale))

    def _font_signs(self):
        """The signs of a metafile text record's font transform, which reflect its glyphs."""
        if self.font_xform is None or not all(self.font_xform):
            return 1, 1
        return tuple(-1 if scale < 0 else 1 for scale in self.font_xform)
