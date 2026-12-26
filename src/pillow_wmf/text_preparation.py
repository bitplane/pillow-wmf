"""Laying out one text call as GDI does: which font, which order and which placement it takes."""

from __future__ import annotations

import math
from dataclasses import replace
from itertools import chain

from .bitmap_font import is_control
from .borrowed_fonts import borrowed_fonts
from .budget import charge_bitmap_work, hold_memory
from .complex_text import ComplexRun, Strike, has_complex, lacking, takes_letters, takes_signs
from .constants import (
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
    TA_CENTER,
    TEXT_OPTIONS,
)
from .dbcs import DecodedText, collapse_advances
from .freetype_face import UnrealizedFont
from .gdi import InvalidOperation
from .geometry import DevicePath
from .language_pack_text import LanguagePackText, blank_positions, script_runs, with_blanks, without_blanks
from .limits import CHARACTER_BYTES
from .mapping import rounded
from .objects import EncodedText, GlyphIndices, UnicodeText
from .position import CurrentPosition
from .text_layout import TextLayout, TextRun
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
    for x, y, glyph in layout.glyphs:
        x, y = 16 * x, 16 * y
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


def accepted_texts(texts):
    """What PolyTextOut draws of its texts, each as ExtTextOut would: none from the first on that it rejects.

    The language pack gets none of them.
    """
    for text in texts:
        if text.options & ~TEXT_OPTIONS or text.options & ETO_PDY and text.text and not text.advances:
            return
        yield replace(text, options=text.options | ETO_IGNORELANGUAGE)


class TextPreparation(LanguagePackText):
    """Lays out or measures one text call."""

    def prepare(self, args):
        """A text call's layout, and the device box of its rectangle or None."""
        options, rectangle = args.get("options", 0), args.get("rectangle")
        if options & ~TEXT_OPTIONS:
            return TextLayout(), None  # GDI fails text output with options it neither uses nor ignores.
        if options & (ETO_OPAQUE | ETO_CLIPPED) and rectangle is None:
            raise InvalidOperation("Text output options require a rectangle")
        if rectangle is not None:
            rectangle = self._device_rectangle(rectangle)
        if options & ETO_PDY and args["text"] and not args.get("advances"):
            return TextLayout(), None  # GDI fails paired output without its advances.
        try:
            return self._layout(args, self.alignment), rectangle
        except UnrealizedFont:
            return TextLayout(), None  # GDI fails text output in a font it cannot realize.

    def language_pack_draws(self, args):
        """Whether GDI hands a text call to the language pack."""
        if not args["text"]:
            return False
        try:
            request, face, _ = self._selected()
        except UnrealizedFont:
            return False
        return self._language_pack(args.get("options", 0), self._text(args, request, face)[0], face)[0]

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

    def current_point(self, args):
        """The 28.4 point where a text that updates the current position starts."""
        origin, point = self._reference_point(args, True)
        return self.mapping.fixed_point(*origin) if self._starts_whole(args) else point

    def _starts_whole(self, args):
        request, face, _ = self._selected()
        characters = self._text(args, request, face)[0]
        return self._language_pack(args.get("options", 0), characters, face)[0] and not self.measuring and face.outline

    def _layout(self, args, alignment):
        """Lay out a call's run; ``UnrealizedFont`` where GDI cannot realize its font."""
        if not args["text"]:
            return TextLayout()
        hold_memory(CHARACTER_BYTES * len(args["text"]))
        options = args.get("options", 0)
        request, face, turns = self._selected()
        vector = face.vector
        oriented = vector and (request.escapement - request.orientation) % 3600
        origin, fixed_origin = self._reference_point(args, alignment.updates)
        characters, glyph_indices, advances, vertical_advances = self._text(args, request, face)
        if self.plain_face is None:  # Else this is a part of a text.
            charge_bitmap_work(CHARACTER_WORK * len(characters or glyph_indices or ()))
        explicit = bool(advances)
        language_pack, reversed_reading = self._language_pack(options, characters, face)
        if language_pack and not self.measuring and face.outline:
            # It asks for the current position and starts there; GDI gives it whole logical units.
            # A recording DC goes on from the exact one.
            fixed_origin = self.mapping.fixed_point(*origin)
        run = TextRun(
            request,
            face,
            characters,
            glyph_indices,
            # RTL layout swaps reference edges, not glyph masks or byte order.
            alignment.mirrored(self.mapping.rtl),
            origin,
            fixed_origin,
            advances,
            vertical_advances,
            options,
            isinstance(args["text"], EncodedText) and self.mapping.graphics_mode != GM_ADVANCED,
            turns,
        )
        analysed = language_pack and self._analysed(face)
        shaped = analysed and (
            has_complex(characters, face, explicit)
            or takes_signs(characters, request, face, self.fonts)
            or takes_letters(characters, request, face, self.fonts)
            or self._takes_default(characters, request, face)
        )
        if self.borrowing and language_pack:
            borrowed = borrowed_fonts(self, run, reversed_reading, analysed, shaped)
            layout = replace(self, borrowing=False)._layout(args, alignment)
            return replace(layout, borrowed=borrowed)
        if shaped:
            return self._complex_text(args, run, reversed_reading)
        if oriented and language_pack and self.measuring:
            return self._recorded_language_pack_text(run, reversed_reading)
        if oriented and language_pack and not explicit:
            run = replace(run, advances=self._measured_advances(run))
        # GDI places outline text off the axes in one way, in either graphics mode.
        general = turns is None and not vector and bool(self.general_text(request) or request.escapement % 900)
        if analysed and self.measuring and explicit:
            # The language pack draws blanks for these, whatever glyphs the font has for them.
            run = replace(run, characters=with_blanks(run.characters, blank_positions(face, run.characters)))
        if analysed and self.measuring and not explicit:
            # A recording DC bounds what the language pack draws.
            background = replace(self, measuring=False)._layout(args, alignment).background
            layout = self._single_text(run, general)
            extents = self._language_pack_extents(run, general) or layout.extents
            level = face.raster and background and not (run.turns or general)
            # A font without a space would take that from another face.
            spaced = level and all(one.first_char <= 0x20 <= one.last_char for one in face.strikes)
            if spaced and not self._read(run, reversed_reading, False)[1]:
                background = self._unslanted(run, background)
            return replace(layout, extents=extents, background=background)
        analysed, parted = analysed and not self.measuring, False
        if analysed:
            for lack in lacking(characters, face):
                self.fonts.report_unshaped(request, face, lack)
            run, parted = self._read(run, reversed_reading, fitted=explicit or not oriented)
            if not run.characters:
                return TextLayout()
        if parted and oriented:
            return self._multi_part_vector_text(run, explicit)
        if parted:
            return self._multi_part_text(run, general)
        if not vector and not run.advances and (run.blanks or any(one.glyphs for one in run.runs)):
            # Uniscribe places the runs it passes as glyphs by its own advances.
            run = replace(run, advances=tuple(self._placed_widths(run, general)[0]))
        if run.blanks and vector and not oriented and not run.advances:
            # Placed by its glyphs' own advances, the run goes without its blanks.
            run = without_blanks(run)
        if (run.advances or oriented) and any(one.backward for one in run.runs):
            run = self._read_leftward(run, measured=oriented and not explicit)
        if oriented:
            return self._oriented_vector_text(run)
        # An outline face shapes its control characters with character extra too.
        shaped_run = language_pack or face.outline
        if turns:
            return self._single_text(run, general, shaped_run)
        parted = general or request.escapement % 3600 or face.turned is not None
        # Level text of a raster face goes by the same widths either way.
        if not vector and (parted or face.outline) and analysed and not run.runs:
            # Left to right, the language pack draws each script's characters in a part of their own,
            # and those of a single script in one call.
            runs, blanks = script_runs(face, run.characters), blank_positions(face, run.characters)
            run = replace(run, characters=with_blanks(run.characters, blanks), runs=tuple(runs), blanks=blanks)
            if len(runs) > 1:
                return self._multi_part_text(run, general)
            if not run.advances and (blanks or any(one.glyphs for one in runs)):
                run = replace(run, advances=tuple(self._placed_widths(run, general)[0]))
        return self._single_text(run, general, shaped_run)

    def _unslanted(self, run, background):
        """The bounds of a raster run that the language pack draws in one part.

        They are those of a space over the run's width, whose slant reaches no
        further than from its own cell.
        """
        space = self._part(run, " ", run.origin, (), run.alignment)
        upright = replace(space, request=replace(space.request, italic=0))
        lone, plain = (self._single_text(one, False).background for one in (space, upright))
        slant = max(x for x, _ in lone) - max(x for x, _ in plain)
        spanned = tuple((x - slant * (x == max(x for x, _ in background)), y) for x, y in background)
        return max(spanned, lone, key=lambda box: max(x for x, _ in box) - min(x for x, _ in box))

    def _single_text(self, run, general, shaped_run=True):
        """Lay out a run that is drawn in one call, its glyphs along its orientation."""
        if run.turns:
            layout = self._turned_raster_text(run, shaped_run)
            # The current position is the turned run's end on the page.
            return self._moved(run, layout, exact=bool(run.vertical_advances))
        if general:
            return self._transformed_text(run)
        layout = self._upright_text(run, self.plain_face is not None, shaped_run)
        # A vector run laid out through a transform starts from the exact 28.4 point.
        return self._moved(run, layout, exact=run.face.vector and self.vector_transform()[0] is not None)

    def _moved(self, run, layout, exact):
        """Carry a layout's current position from the pixel it was laid out at to the run's 28.4 reference point.

        An ``exact`` layout was laid out at the reference point itself.
        """
        if layout.position is None:
            return layout
        points = zip(run.fixed_origin, layout.position, run.precise_origin if exact else run.pixel, strict=True)
        moved = tuple(start + rounded((end - laid) * 16) for start, end, laid in points)
        return replace(layout, position=self.mapping.text_end(moved), fixed_position=moved)

    def _reference_point(self, args, updates):
        """Where the run starts: the logical point and its 28.4 device position."""
        logical = args["x"], args["y"]
        if updates:
            logical, current = self.state.position, self.state.current
            if current.device is not None:
                return logical, current.device
        return logical, self.mapping.fixed_point(*logical)

    def _text(self, args, request, face):
        """The run's characters or glyph indices, the other of them None, with an advance and a rise for each."""
        text, advances, rises = args["text"], args.get("advances", ()), ()
        if args.get("options", 0) & ETO_PDY:
            advances, rises = advances[::2], advances[1::2]
        if isinstance(text, GlyphIndices):
            if any(values and len(values) != len(text.indices) for values in (advances, rises)):
                raise InvalidOperation("Text advance count must match the glyph count")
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

    def _takes_default(self, characters, request, face):
        """Whether a text has letters that a bitmap or vector font lacks, among them its default character."""
        if face.outline or not face.scripted:
            return False
        found = Strike(self, self._logical_font(request, face), face).cmap
        return not all(is_control(one) or ord(one) in found for one in characters)

    def _complex_text(self, args, run, reversed_reading):
        """Lay out a run that needs shaping. It takes the DC's own font and alignment; its parts map them."""
        request, origin = self._logical_font(self._current_font(), run.face), tuple(map(math.floor, run.origin))
        shaped = ComplexRun(
            self, replace(run, request=request, origin=origin, alignment=self.alignment), reversed_reading
        )
        if not self.measuring:
            return shaped.layout()
        layout = shaped.measure()
        if not run.advances and run.options & (ETO_RTLREADING | ETO_NUMERICSLOCAL | ETO_NUMERICSLATIN):
            # The recorded advances are GetTextExtentExPoint's, which knows no options.
            layout = replace(layout, extents=self._layout({**args, "options": 0}, self.alignment).extents)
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
        text_state = replace(self.state.text_state, font=strike.request)
        state = replace(self.state, text_state=text_state, current=CurrentPosition(point, None))
        x, y = point
        args = {"x": x, "y": y, "text": text, "options": options, "advances": advances}
        return replace(self, state=state, plain_face=strike.face)._layout(args, alignment)

    def measure(self, args, *, as_windows=False, spaced=False):
        """What a recording DC derives from text output.

        Returns the UTF-16 text, the logical advance of each character (the
        explicit advances when given, with ETO_PDY each followed by its rise),
        the exclusive device box the run covers, and the logical and 28.4
        current position it leaves. With ``as_windows`` come the fonts that the
        language pack makes for what the text's own lacks (``borrowed_fonts``).
        ``spaced`` adds the character extra to explicit advances, as
        GM_COMPATIBLE does: a replay doesn't know of it.
        """
        # The covered box is the opaque cell.
        state = replace(self.state, background_mode=OPAQUE)
        layout, _ = replace(self, measuring=True, cutting=False, borrowing=as_windows, state=state).prepare(args)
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
        if advances and spaced and not self._resolve_font(self._current_font()).vector:
            step, extra = 1 + bool(args.get("options", 0) & ETO_PDY), self.state.text_state.character_extra
            advances = tuple(value + extra * (i % step == 0) for i, value in enumerate(advances))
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
            edges = zip(layout.background, (*layout.background[1:], layout.background[0]), strict=True)
            square = all(x == u or y == v for (x, y), (u, v) in edges)
            parallelogram = not square or (vector and not keeps_axes(self._linear_transform()))
            # A parallelogram counts its 28.4 bounds widened by two pixels.
            wider = 2 if layout.glyphs and parallelogram else 0
            low, high = ([limit(axis) for axis in (xs, ys)] for limit in (min, max))
            box = (*(math.floor(value) - wider for value in low), *(math.ceil(value) + wider for value in high))
        position, fixed_position = layout.position, layout.fixed_position
        if as_windows and position is not None and layout.extents and not args.get("advances"):
            position, fixed_position = self._recorded_end(
                args, characters, position, fixed_position, layout.extents[-1]
            )
        return characters, advances, box, position, fixed_position, layout.borrowed

    def _recorded_end(self, args, characters, end, fixed_end, length):
        """Where a recording DC leaves the current position.

        Plain outline text along an axis moves it by the whole width that is
        reported, to a logical point. Other text ends where it does when drawn.
        """
        request, text_state = self._current_font(), self.state.text_state
        face = self._resolve_font(request)
        if (
            not face.outline
            or face.turned is not None
            or request.escapement % 900
            or (request.escapement - request.orientation) % 3600
            or text_state.character_extra
            or any(text_state.justification)
            or self.alignment.horizontal == TA_CENTER
            or has_complex(characters, face, False)
        ):
            return end, fixed_end
        start = list(self._reference_point(args, True)[0])
        axis = request.escapement // 900 % 2
        start[axis] += math.copysign(length, end[axis] - start[axis])
        return tuple(start), None
