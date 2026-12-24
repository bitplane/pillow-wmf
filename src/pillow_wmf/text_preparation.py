"""Laying out one text call as GDI does: which font, which order and which placement it takes."""

from __future__ import annotations

import math
from dataclasses import replace
from fractions import Fraction
from itertools import chain

from .budget import charge_bitmap_work
from .complex_text import ComplexRun, has_complex, lacking
from .constants import (
    ETO_CLIPPED,
    ETO_GLYPH_INDEX,
    ETO_IGNORELANGUAGE,
    ETO_NUMERICSLATIN,
    ETO_NUMERICSLOCAL,
    ETO_OPAQUE,
    ETO_PDY,
    ETO_RTLREADING,
    OPAQUE,
    TA_BASELINE,
    TA_BOTTOM,
    TA_CENTER,
    TA_RIGHT,
    TA_UPDATECP,
)
from .dbcs import DecodedText, collapse_advances
from .freetype_face import UnrealizedFont
from .gdi import InvalidOperation
from .geometry import DevicePath
from .language_pack_text import LanguagePackText, blank_positions, script_runs, with_blanks, without_blanks
from .mapping import rounded
from .objects import EncodedText, GlyphIndices, UnicodeText
from .position import CurrentPosition
from .text_layout import TextLayout
from .vector_font import keeps_axes

CHARACTER_WORK = 2000  # Of a character of a text, in units of ``charge_bitmap_work``.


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


def text_path_figures(layout, rectangle, options, *, outlines=True):
    """The figures text adds to an open path, in 28.4 device units, in GDI's order.

    The ETO_OPAQUE rectangle comes first, then in OPAQUE background mode the
    run's background, each closed from its top-left corner clockwise; a
    turned rectangle is its parallelogram, from its lower-left corner. Unless
    ``outlines`` is false, as on a recording DC, each glyph follows from its
    pixel origin: an outline font's closed contours, a vector font's open
    strokes; then the underline and strikeout. None where the call fails:
    clipped text, and a raster font's glyphs, which have no outlines.
    Nothing is painted.
    """

    def polygon(points):
        return DevicePath.polyline([(int(16 * x), int(16 * y)) for x, y in points], closed=True)

    if options & ETO_CLIPPED:
        return None
    figures = []
    if options & ETO_OPAQUE and isinstance(rectangle, TurnedRectangle):
        figures.append(DevicePath.polyline(rectangle.corners, closed=True))
    elif options & ETO_OPAQUE and rectangle is not None:
        left, top, right, bottom = rectangle
        figures.append(polygon(((left, top), (right, top), (right, bottom), (left, bottom))))
    if layout.background is not None:
        figures.append(polygon(layout.background))
    if not outlines:
        return figures
    placed = set()
    for left, top, glyph in layout.glyphs:
        x, y = 16 * (left - glyph.bearing[0]), 16 * (top - glyph.bearing[1])
        if (x, y, id(glyph)) in placed:
            continue  # The copies of a glyph drawn in one place are one.
        placed.add((x, y, id(glyph)))
        if glyph.path_source is not None:
            for (sx, sy), commands, closed in glyph.path_source.path_figures(glyph.index):
                moved = tuple(tuple((px + x, py + y) for px, py in command) for command in commands)
                figures.append(DevicePath(moved or (((sx + x, sy + y),) * 2,), closed=closed))
        elif glyph.pixels.strip(b"\0") or glyph.outline:
            return None  # A glyph without outlines fails the call.
    figures += [polygon(contour) for contour in layout.decorations]
    return figures


def _moved(fixed_origin, pixels, position):
    """A 28.4 reference point moved as far as a run's position lies from the pixel it was laid out at."""
    return tuple(
        start + rounded((end - pixel) * 16) for start, end, pixel in zip(fixed_origin, position, pixels, strict=True)
    )


# The options that GDI uses or ignores. Reading order and numeral substitution
# do not alter left-to-right code pages.
_TEXT_OPTIONS = (
    ETO_OPAQUE
    | ETO_CLIPPED
    | ETO_RTLREADING
    | ETO_NUMERICSLOCAL
    | ETO_NUMERICSLATIN
    | ETO_GLYPH_INDEX
    | ETO_IGNORELANGUAGE
    | ETO_PDY
)


class TextPreparation(LanguagePackText):
    """Lays out or measures one text call."""

    def prepare(self, args):
        """A text call's layout, and the device box of its rectangle or None."""
        options, rectangle = args.get("options", 0), args.get("rectangle")
        if options & ~_TEXT_OPTIONS:
            return TextLayout(), None  # GDI fails text output with options it neither uses nor ignores.
        if options & (ETO_OPAQUE | ETO_CLIPPED) and rectangle is None:
            raise InvalidOperation("Text output options require a rectangle")
        if rectangle is not None:
            rectangle = self._device_rectangle(rectangle)
        if options & ETO_PDY and args["text"] and not args.get("advances"):
            return TextLayout(), None  # GDI fails paired output without its advances.
        try:
            return self._layout(args), rectangle
        except UnrealizedFont:
            return TextLayout(), None  # GDI fails text output in a font it cannot realize.

    def _device_rectangle(self, rectangle):
        """The exclusive device box of a text rectangle."""
        if self.mapping.rotated:
            return self._turned_rectangle(rectangle)
        left, top, right, bottom = (
            *self.mapping.device_point(*rectangle[:2]),
            *self.mapping.device_point(*rectangle[2:]),
        )
        shift = 1 if self.mapping.rtl else 0
        return min(left, right) + shift, min(top, bottom), max(left, right) + shift, max(top, bottom)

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

    def _layout(self, args):
        """Lay out a call's run; ``UnrealizedFont`` where GDI cannot realize its font."""
        if not args["text"]:
            return TextLayout()
        options = args.get("options", 0)
        request, face, turns = self._selected()
        vector = face.vector
        oriented = vector and (request.escapement - request.orientation) % 3600
        logical_origin, origin, fixed_origin = self._reference_point(args)
        alignment = self._alignment()
        # RTL layout swaps reference edges, not glyph masks or byte order.
        if self.mapping.rtl and alignment & 6 != 6:
            alignment ^= 2
        characters, glyph_indices, advances, vertical_advances = self._text(args, request, face)
        if self.plain_face is None:  # Else this is a part of a text.
            charge_bitmap_work(CHARACTER_WORK * len(characters or glyph_indices or ()))
        explicit = bool(advances)
        coded = isinstance(args["text"], EncodedText)
        language_pack, reversed_reading = self._language_pack(options, characters, face, coded)
        if language_pack and not self.measuring and face.outline:
            # It asks for the current position and starts there; GDI gives it whole logical units.
            # A recording DC goes on from the exact one.
            origin, fixed_origin = self.mapping.device_point(*logical_origin), self.mapping.fixed_point(*logical_origin)
        analysed = language_pack and self._analysed(face)
        # A recording DC measures letters that do not join as any others.
        if analysed and has_complex(characters, None if self.measuring else face, explicit):
            return self._complex_text(args, face, characters, reversed_reading, logical_origin, advances)
        if oriented and language_pack and self.measuring:
            return self._recorded_language_pack_text(
                request, face, characters, reversed_reading, logical_origin, fixed_origin, alignment, advances
            )
        if oriented and language_pack and not advances:
            advances = self._measured_advances(request, face, characters, fixed_origin, alignment)
        # A recording DC records the run in its logical order.
        analysed = analysed and not self.measuring
        runs, blanks, parted = None, frozenset(), False
        if analysed:
            for lack in lacking(characters, face) if face.outline else ():
                self.fonts.report_unshaped(request, face, lack)
            characters, advances, runs, blanks, parted = self._read(
                request, face, characters, reversed_reading, advances, fitted=explicit or not oriented
            )
            if not characters:
                return TextLayout()
        if parted and oriented:
            return self._multi_part_vector_text(
                request, face, characters, runs, blanks, logical_origin, fixed_origin, alignment, advances, explicit
            )
        if parted:
            general = turns is None and not vector and (self.mapping.rotated or self.general_text(request))
            return self._multi_part_text(
                request, face, characters, runs, blanks, logical_origin, alignment, advances, options, turns, general
            )
        if not vector and not advances and (blanks or any(run.glyphs for run in runs or ())):
            # Uniscribe places the runs it passes as glyphs by its own advances.
            advances = tuple(self._reading_widths(request, face, characters, runs, blanks))
        if blanks and vector and not oriented and not advances:
            # Placed by its glyphs' own advances, the run goes without its blanks.
            characters, runs = without_blanks(blanks, characters, runs)
            blanks = frozenset()
        if (advances or oriented) and any(run.backward for run in runs or ()):
            characters, advances = self._read_leftward(
                request, face, characters, runs, blanks, advances if explicit or not oriented else None
            )
        if oriented:
            return self._oriented_vector_text(
                request, face, characters, glyph_indices, fixed_origin, alignment, advances, vertical_advances
            )
        # An outline face shapes its control characters with character extra too.
        shaped_run = language_pack or face.outline
        if turns:
            layout = self._turned_raster_text(
                request,
                face,
                characters,
                glyph_indices,
                origin,
                fixed_origin,
                turns,
                alignment,
                advances,
                vertical_advances,
                shaped_run,
            )
            if layout.position is None:
                return layout
            # The current position is the turned run's end on the page.
            pixels = [Fraction(value, 16) for value in fixed_origin] if vertical_advances else origin
            moved = _moved(fixed_origin, pixels, layout.position)
            return replace(layout, position=self.mapping.text_end(moved), fixed_position=moved)
        # GDI places outline text off the axes in one way, in either graphics mode.
        general = turns is None and not vector and bool(self.general_text(request) or request.escapement % 900)
        parted = general or request.escapement % 3600 or face.turned is not None
        # Level text of a raster face goes by the same widths either way.
        measured = parted or face.outline and not advances
        if not vector and measured and analysed and runs is None:
            # Left to right, the language pack draws each script's characters in a part of their own,
            # and those of a single script in one call.
            runs = script_runs(face, characters)
            blanks = blank_positions(face, characters)
            characters = with_blanks(characters, blanks)
            if len(runs) > 1:
                return self._multi_part_text(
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
                    general,
                )
            if not advances and (blanks or any(run.glyphs for run in runs)):
                if general:
                    advances = tuple(self._transformed_widths(request, face, characters, runs, blanks, options)[0])
                else:
                    advances = tuple(self._reading_widths(request, face, characters, runs, blanks))
        if general:
            return self._transformed_text(
                request, face, characters, glyph_indices, fixed_origin, alignment, advances, options, vertical_advances
            )
        layout = self._upright_text(
            request,
            face,
            characters,
            glyph_indices,
            origin,
            alignment,
            advances,
            vertical_advances,
            turns,
            tuple(Fraction(value, 16) for value in fixed_origin),
            self.plain_face is not None,
            shaped_run,
        )
        if layout.position is None:
            return layout
        # A vector run laid out through a transform starts from the exact 28.4 point.
        exact = vector and self.vector_transform()[0] is not None
        moved = _moved(
            fixed_origin, [Fraction(value, 16) for value in fixed_origin] if exact else origin, layout.position
        )
        return replace(layout, position=self.mapping.text_end(moved), fixed_position=moved)

    def _alignment(self):
        """The DC's text alignment, where whatever lays out a run finds TA_RIGHT, TA_CENTER, TA_BOTTOM, TA_BASELINE
        or neither of a pair.

        TA_CENTER and TA_BASELINE are two bits each. Without the one it shares with TA_BOTTOM, TA_BASELINE stays what
        it is; without the one it shares with TA_RIGHT, TA_CENTER becomes TA_RIGHT, except in an RTL layout.
        """
        alignment = self.state.text_state.alignment
        if alignment & TA_BASELINE == TA_BASELINE ^ TA_BOTTOM:
            alignment |= TA_BASELINE
        if self.half_centered:
            alignment ^= TA_RIGHT if self.mapping.rtl else TA_CENTER
        return alignment

    @property
    def half_centered(self) -> bool:
        """Whether the alignment has TA_CENTER without the bit it shares with TA_RIGHT.

        The language pack knows no such alignment. It places the parts of a run as for TA_LEFT, over the box GDI draws
        by its own reading, and TA_UPDATECP leaves the current position where it measured the run: at the end of one
        that starts from the logical origin.
        """
        return self.state.text_state.alignment & TA_CENTER == TA_CENTER ^ TA_RIGHT

    def _reference_point(self, args):
        """Where the run starts: the logical point, its pixel, and its 28.4 device position."""
        text_state = self.state.text_state
        logical = args["x"], args["y"]
        if text_state.alignment & TA_UPDATECP:
            logical, current = self.state.position, self.state.current
            if current.device is not None:
                return logical, tuple((value + 8) >> 4 for value in current.device), current.device
        return logical, self.mapping.device_point(*logical), self.mapping.fixed_point(*logical)

    def _text(self, args, request, face):
        """The run's characters or glyph indices, the other of them None, with an advance and a rise for each."""
        text, advances, rises = args["text"], args.get("advances", ()), ()
        if args.get("options", 0) & ETO_PDY:
            advances, rises = advances[::2], advances[1::2]
        if isinstance(text, GlyphIndices):
            return None, text.indices, advances, rises
        if isinstance(text, UnicodeText):
            # Unicode text has one advance per code unit.
            characters = self.fonts.symbol_text(face, text.text) if self.fonts.symbolic(face) else text.text
            decoded = DecodedText.single_byte(characters)
        else:
            decoded = self.fonts.decode_run(request, face, text.data)
        # GDI turns bytes and their advances into characters before it lays anything out.
        advances, rises = (
            collapse_advances(values, decoded.byte_lengths, byte_indexed=decoded.byte_indexed_advances)
            for values in (advances, rises)
        )
        return decoded.text, None, advances, rises

    def _complex_text(self, args, face, characters, reversed_reading, origin, advances):
        """Lay out a run that needs shaping. It takes the DC's own font and alignment; its parts map them."""
        options = args.get("options", 0)
        run = ComplexRun(
            self,
            self._logical_font(self._current_font(), face),
            face,
            characters,
            reversed_reading,
            tuple(map(math.floor, origin)),
            self._alignment(),
            options,
            advances,
        )
        if not self.measuring:
            return run.layout()
        layout = run.measure()
        if not advances and options & (ETO_RTLREADING | ETO_NUMERICSLOCAL | ETO_NUMERICSLATIN):
            # The recorded advances are GetTextExtentExPoint's, which knows no options.
            layout = replace(layout, extents=self._layout({**args, "options": 0}).extents)
        return layout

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
        state = replace(self.state, text_state=text_state, current=CurrentPosition(point, None))
        x, y = point
        args = {"x": x, "y": y, "text": text, "options": options, "advances": advances}
        return replace(self, state=state, plain_face=strike.face)._layout(args)

    def measure(self, args):
        """What a recording DC derives from text output.

        Returns the UTF-16 text, the logical advance of each character (the
        explicit advances when given, with ETO_PDY each followed by its rise),
        the exclusive device box the run covers, and the logical and 28.4
        current position it leaves.
        """
        # The covered box is the opaque cell.
        layout, _ = replace(self, measuring=True, state=replace(self.state, background_mode=OPAQUE)).prepare(args)
        text, advances = args["text"], tuple(args.get("advances", ()))
        if isinstance(text, EncodedText):
            request = self._current_font()
            face = self._resolve_font(request)
            characters = self.fonts.recorded_text(request, face, text.data)
            if advances:
                _, _, advances, rises = self._text(args, request, face)
                if rises:
                    advances = tuple(chain.from_iterable(zip(advances, rises, strict=True)))
        elif isinstance(text, UnicodeText):
            characters = text.text
        else:
            characters = "".join(map(chr, text.indices))
        if not advances:
            extents = layout.extents
            advances = tuple(b - a for a, b in zip((0, *extents), extents, strict=False))
        box = None
        if layout.background:
            xs = [x for x, _ in layout.background]
            ys = [y for _, y in layout.background]
            request = self._current_font()
            vector = self._resolve_font(request).vector
            # A vector run under a transform that turns or shears off the
            # axes counts as a parallelogram even where its box lies square.
            square = len(set(xs)) <= 2 and len(set(ys)) <= 2
            parallelogram = not square or (vector and not keeps_axes(self._linear_transform()))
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
