"""The texts of an EMF in a WMF made of it."""

import struct
from contextlib import contextmanager, suppress
from dataclasses import replace
from fractions import Fraction
from functools import partial
from itertools import accumulate, pairwise
from math import hypot
from unicodedata import normalize

from ..bidi import reorders, zero_width
from ..bitmap_font import OEM_CHARSET
from ..clip import PolygonRegion
from ..constants import (
    ETO_CLIPPED,
    ETO_IGNORELANGUAGE,
    ETO_NO_RECT,
    ETO_OPAQUE,
    ETO_PDY,
    ETO_RTLREADING,
    GM_COMPATIBLE,
    OPAQUE,
    RGN_AND,
    TA_CENTER,
    TA_RIGHT,
    TA_RTLREADING,
    TA_UPDATECP,
    TRANSPARENT,
    WINDING,
)
from ..emf.text import ExtTextOutRecord
from ..emf.text_fitting import distances, fitted_advances
from ..gdi import Call, UnsupportedOperation
from ..mapping import Mapping, round_half_away
from ..objects import GlyphIndices, UnicodeText
from ..raster import RasterContext
from ..text_layout import TextLayout
from ..text_preparation import TurnedRectangle
from . import fixed, variable
from .conversion_letters import DRIFT, Letters, Run, bare, clip_to, codepage, pen, whole_point
from .conversion_reach import COARSE, LEAST, MOST, reached
from .conversion_units import LARGEST_CLIP
from .similar_characters import similar_characters


def _steps(advances, options):
    """How far the text goes on after each letter, across and up."""
    if options & ETO_PDY:
        return list(zip(advances[::2], advances[1::2], strict=False))
    return [(advance, 0) for advance in advances]


class Texts:
    """Writes the texts that calls draw in a DC."""

    def __init__(self, dc):
        self.dc = dc
        self.letters = Letters(dc)

    def write_as_windows(self, a):
        text, options, given = a["text"], a["options"], a["advances"]
        record = self.dc.record
        if isinstance(record, ExtTextOutRecord):
            options |= record.options & ETO_NO_RECT
            if not given and self.dc.nested:
                with suppress(UnsupportedOperation):
                    given = self.dc.measure_text(a, as_windows=True)[1]
                if not any(given):
                    return
            elif not given:  # Windows takes the start of the record for them, where the offset of none leads to.
                count = record.chars * (2 if options & ETO_PDY else 1)
                given = struct.unpack(f"<{count}i", record.to_bytes()[: 4 * count].ljust(4 * count, b"\0"))
        else:
            options &= ~ETO_IGNORELANGUAGE  # It is only for what draws a PolyTextOut.
        steps = _steps(given, options)
        data, steps = self._encoded(text, steps, self._page())
        x, y = a["x"], a["y"]
        moved = self.dc.state.text_state.alignment & TA_UPDATECP
        if not reached(self.dc.places.at(sum(across for across, _ in steps), 0)):
            return
        if moved:
            layout, _ = self.dc.prepare_text(a | {"advances": given})
            start = self.dc.started()
            x, y = self.dc.mapping.text_end(self.dc._start_point())
        rectangle = None
        if a["rectangle"] is not None and options & (ETO_OPAQUE | ETO_CLIPPED):
            rectangle = self._box(a["rectangle"])
        if options & ETO_PDY:  # Windows takes the numbers one by one from the pairs.
            steps = [(value, 0) for step in steps for value in step][: len(steps)]
        by_letter = self.dc.mapping.rotated and steps
        alignment, length = self.dc.state.text_state.alignment, sum(across for across, _ in steps)
        from_right = by_letter and alignment & TA_RIGHT
        if from_right:  # It puts each letter where it would be from the left.
            x -= length // 2 if alignment & TA_CENTER == TA_CENTER else length
            self.dc.write(fixed.SetTextAlign(alignment & ~TA_CENTER))
        places = [self.dc.places.at(x + across, y) for across in accumulate((across for across, _ in steps), initial=0)]
        if moved and not from_right:
            places[0] = start
        if by_letter:
            for index, (left, top) in enumerate(places[:-1]):
                self.dc.write(variable.ExtTextOut(left, top, data[index : index + 1], options, rectangle))
        else:
            advances = tuple(after - before for (before, _), (after, _) in pairwise(places))
            self.dc.write(variable.ExtTextOut(*places[0], data, options, rectangle, advances))
        if from_right:
            self.dc.write(fixed.SetTextAlign(alignment))
        if moved:
            self.dc.position = None  # Windows writes the next one also where it is that from before the text.
            self.dc.state.text_ended(layout.position, layout.fixed_position)

    def write(self, a):
        """Write a text whose letters are where the EMF has them, on a line that turns as its does."""
        text, options = a["text"], a["options"]
        state = self.dc.state.text_state
        layout = None
        try:
            layout, rectangle = self.dc.prepare_text(a)
        except UnsupportedOperation:
            rectangle = a["rectangle"]
        if layout == TextLayout() and rectangle is None:
            return  # GDI can't make the font or fails otherwise.
        self._laid_out = layout is not None
        steps = _steps(a["advances"], options)
        if steps and state.character_extra:
            extra = self._extra(steps)
            steps = [(across + extra, up) for across, up in steps]
        x, y = a["x"], a["y"]
        moved = state.alignment & TA_UPDATECP
        if moved:
            x, y = self._start(a)
            self.dc.started(self.dc.places.at(x, y))
        form, along, lost = self.dc.fitting_font(partial(self.letters.borrows, text, self._page()))
        if lost or not self._reached(x, y, steps, form):
            polygons = self.letters.of_text(a | {"x": x, "y": y}, layout)
            coarser = not lost and self.dc.units.fineness > COARSE
            if polygons is not None and not (coarser and self._in_picture(polygons)):
                self._outlined(a, layout, polygons, options, rectangle)
                return
            if (lost or self.dc.units.fineness == 1) and layout is not None:
                self._pictured(layout, moved)
                return
        for reason in lost:
            self.dc.lose(reason)
        page = self._page()
        if form.charset == OEM_CHARSET and isinstance(text, UnicodeText) and not text.text.isascii():
            face = self.letters.face()
            if face is not None and not face.outline:
                page = 437
            else:  # The code page of OEM text is up to who plays the file, more than that of others.
                form = replace(form, charset=0)
        self.dc.show_font(form)
        lacked = self._lacked(text, page)
        if lacked and layout is not None and (face := self.letters.face()) is not None and not face.outline:
            self._pictured(layout, moved)
            return
        if lacked and (charset := self.letters.charset_of_all(text.text, lacked)) is not None:
            page, lacked = codepage(charset), ()
            form = replace(form, charset=charset)
            self.dc.show_font(form)
        if not steps:
            measured = [(advance, 0) for advance in self.dc.measure_text(a | {"options": a["options"] & ~ETO_PDY})[1]]
            spaced = any(state.justification) or state.character_extra
            rotated = self.dc.mapping.rotated or self.dc.places.warped
            if lacked or spaced or rotated or self._strays(a, layout, form):
                steps = measured
                if layout is not None and self.dc.units.fineness == 1 and not self._reached(x, y, steps, form):
                    self._pictured(layout, moved)
                    return
        placed = a | {"x": x, "y": y}
        runs, apart, rest = (), (), layout
        if lacked and not lost and (unseen := self._unseen(placed, lacked, steps, form, page, along, layout)):
            form, page, text, steps = unseen
            self.dc.show_font(form)
        elif lacked:
            found = self._apart(placed, lacked, steps, form, along, layout)
            if found is None:
                self._pictured(layout, moved)
                return
            runs, glyphs = found
            apart = {place for run in runs for place in range(run.start, run.end)}
            if layout is not None:
                kept = (glyph for place, glyph in enumerate(layout.glyphs) if place not in glyphs)
                rest = replace(layout, glyphs=tuple(kept))
        data, steps = self._encoded(text, steps, page, apart)
        left, top = self.dc.places.at(x, y)
        written = variable.ExtTextOut(left, top, data, options, None, self._spaced(x, y, steps, along, options))
        strays = False
        if layout is not None and not lost and _storable(form):
            written, played = self._fitted(form, written, rest)
            if written is None:  # A player has other letters for it.
                polygons = self.letters.of_text(placed, layout)
                if polygons is None:
                    self._pictured(layout, moved)
                else:
                    self._outlined(a, layout, polygons, options, rectangle)
                return
            strays = self._background_strays(layout, played)
        with self._ground(a, options, rectangle) as (options, box):
            written = replace(written, options=options, rectangle=box)
            if strays:
                with self._boxed(options, box):
                    self._draw_background(layout)
                clipped = options & ETO_CLIPPED
                written = replace(written, options=options & ~ETO_OPAQUE, rectangle=box if clipped else None)
                self.dc.write(fixed.SetBkMode(TRANSPARENT))
            self.dc.write(written)
            if runs:
                self.letters.draw(runs, form, options, box)
            if strays:
                self.dc.write(fixed.SetBkMode(OPAQUE))
        if moved:
            self.dc.position = None  # The letters of a WMF end somewhere near.
            if layout is None:
                self.dc.lose("Where the text ends is not known")
            else:
                self.dc.state.text_ended(layout.position, layout.fixed_position)

    def _outlined(self, a, layout, polygons, options, rectangle):
        """Draw a text as these polygons, and leave the current position that it does."""
        with self._ground(a, options, rectangle) as (options, box):
            self._draw_outlines(polygons, layout, options, box)
        if self.dc.state.text_state.alignment & TA_UPDATECP:
            self.dc.position = None
            self.dc.state.text_ended(layout.position, layout.fixed_position)

    def _pictured(self, layout, moved):
        """Hold a text as pixels that a WMF can't write, in a font that has no outlines."""
        self.dc.picture()
        if moved:
            self.dc.state.text_ended(layout.position, layout.fixed_position)

    def _box(self, rectangle):
        left, top, right, bottom = rectangle
        return *self.dc.places.at(left, top), *self.dc.places.at(right, bottom)

    def _start(self, a):
        """The logical point where a text starts that goes on from the current position. It may be a broken one."""
        mapping = self.dc.mapping
        x, y = mapping.text_end(self.dc._start_point())
        m11, m12, m21, m22 = mapping.device_world[:4]
        area = m11 * m22 - m12 * m21
        try:
            point = self.dc._text_preparation().current_point(a)
        except UnsupportedOperation:
            return x, y
        if not area:
            return x, y
        right, down = ((to - by) / 16 for to, by in zip(point, mapping.fixed_point(x, y), strict=True))
        return x + (right * m22 - down * m21) / area, y + (down * m11 - right * m12) / area

    @contextmanager
    def _ground(self, a, options, rectangle):
        """Fill or clip to a rectangle that is turned, and give the options for the text and the box of any other."""
        dc, box, clipped = self.dc, None, False
        if a["rectangle"] is not None and options & (ETO_OPAQUE | ETO_CLIPPED):
            if isinstance(rectangle, TurnedRectangle) and not _square(rectangle.corners):
                outline = PolygonRegion((rectangle.corners,), WINDING).clipped(LARGEST_CLIP)
                if options & ETO_OPAQUE:
                    dc.fill_pixels(outline, dc.state.background_color)
                if options & ETO_CLIPPED:
                    clipped = True
                    dc.write(fixed.SaveDC())
                    dc.write_clip(dc.state.clip.combine(outline, RGN_AND, LARGEST_CLIP))
                options &= ~(ETO_OPAQUE | ETO_CLIPPED)
            else:
                box = tuple(
                    max(LEAST, min(value, MOST)) for value in self._box(a["rectangle"])
                )  # The picture is nearer.
        yield options, box
        if clipped:
            dc.write(fixed.RestoreDC(-1))

    def _reached(self, x, y, steps, form):
        """Whether a WMF has numbers for the size and the places of a text."""
        advances = self._advances(x, y, steps, single=False)
        return reached((form.height, form.width), self.dc.places.at(x, y), advances)

    def _in_picture(self, polygons):
        left, top, right, bottom = self.dc.units.box(*self.dc._bounds)
        for polygon in polygons:
            across, down = zip(*polygon, strict=True)
            if min(across) < right and max(across) > left and min(down) < bottom and max(down) > top:
                return True
        return False

    @contextmanager
    def _boxed(self, options, box):
        """Fill the box of a text, or clip to it."""
        dc = self.dc
        if options & ETO_OPAQUE and box is not None:
            dc.write(variable.ExtTextOut(*box[:2], b"", ETO_OPAQUE, box))
        clipped = options & ETO_CLIPPED and box is not None
        if clipped:
            dc.write(fixed.SaveDC())
            dc.write(clip_to(box))
        yield
        if clipped:
            dc.write(fixed.RestoreDC(-1))

    def _draw_background(self, layout):
        corners = tuple(map(whole_point, map(self.dc.units.exact, layout.background)))
        self.letters.fill((corners,), self.dc.state.background_color)

    def _draw_outlines(self, polygons, layout, options, box):
        """Draw a text whose letters are these polygons, with its background."""
        with self._boxed(options, box):
            if layout.background:
                self._draw_background(layout)
            if polygons:
                self.letters.fill(polygons, self.dc.state.text_color, thin=True)

    def _background_strays(self, layout, played):
        """Whether the background that a player gives the text lies elsewhere than that of its ``layout``."""
        if not (layout.background and self.dc.state.opaque_background):
            return False
        if len(played.background or ()) != len(layout.background):
            return True
        corners = zip(sorted(played.background), sorted(layout.background), strict=True)
        return any(max(abs(x - left), abs(y - top)) > DRIFT for (x, y), (left, top) in corners)

    def _fitted(self, form, written, layout, alignment=None):
        """A text of the WMF with its letters where the ``layout`` has them, and how a player lays it out.

        The text is None if a player has other letters for it, or can't have them there.
        """
        options = written.options & ~(ETO_OPAQUE | ETO_CLIPPED)
        layouts = {}

        def play(x, y, advances):
            call = Call.unchecked("ext_text_out", x=x, y=y, text=written.text, options=options, advances=advances)
            return self._played(form, dict(call.arguments), alignment)

        def replay(advances):
            layouts[advances] = play(written.x, written.y, advances)
            return replace(layouts[advances], background=None)

        layout = replace(layout, background=None)
        advances = written.advances
        if advances:
            unit = 1 / float(max(self.dc.units.per_pixel))
            advances, _ = fitted_advances(layout, replay, advances, unit, step=2 if options & ETO_PDY else 1)
        else:
            replay(advances)
        played = layouts[advances]
        if not layout.glyphs:
            return replace(written, advances=advances), played
        found = distances(layout, played)
        if found is None:
            return None, played
        if _farthest(found) > DRIFT:  # All of them may lie beside their places.
            middle = [(min(each) + max(each)) / 2 for each in zip(*found, strict=True)]
            if _farthest([[value - by for value, by in zip(each, middle, strict=True)] for each in found]) > 2 * DRIFT:
                return None, played
            zero, moved = self.dc.units.exact((0, 0)), self.dc.units.exact(middle)
            x, y = whole_point(at - to + by for at, to, by in zip((written.x, written.y), moved, zero, strict=True))
            written, played = replace(written, x=x, y=y), play(x, y, advances)
        return replace(written, advances=advances), played

    def _upward(self):
        page = self.dc.units.page
        return page is not None and page.upward

    def _page(self):
        font = self.dc.state.text_state.font
        return codepage(font.charset if font else 0)

    def _lacked(self, text, page):
        """The places in a text of the characters that the code page of its font doesn't have."""
        if not isinstance(text, UnicodeText):
            return ()
        if page is not None:
            return [place for place, character in enumerate(text.text) if _exact(character, page) is None]
        face = self.letters.face()
        if face is None or self.dc.fonts.symbolic(face):
            return ()
        # A font of letters stands in for one of symbols, and draws them.
        return [place for place, character in enumerate(text.text) if ord(character) >> 8 not in (0, 0xF0)]

    def _unseen(self, a, lacked, steps, form, page, along, layout):
        """The text without marks that never show, if a WMF lacks no more than those, with its font, code page and steps.

        They are left out, or blanks without an advance stand for them. The result is None if neither leaves the letters
        in their order, or if more than marks lack.
        """
        text = a["text"].text
        marks = {place for place in lacked if zero_width(text[place])}
        if not marks or layout is None or not _storable(form):
            return None
        blanked = "".join(" " if place in marks else letter for place, letter in enumerate(text))
        if letters := [place for place in lacked if place not in marks]:
            charset = self.letters.charset_of_all(blanked, letters)
            if charset is None:
                return None
            form, page = replace(form, charset=charset), codepage(charset)
        spread = []
        for place, (across, up) in enumerate(steps):
            if place not in marks:
                spread.append((across, up))
            elif spread:  # The letter before has its advance.
                spread[-1] = spread[-1][0] + across, spread[-1][1] + up
            elif across or up:
                break  # The line starts with a gap.
        bare_text = "".join(letter for place, letter in enumerate(text) if place not in marks)
        for shown, each in ((bare_text, spread), (blanked, steps)):
            if not shown or len(each) != len(shown):
                continue
            shown = UnicodeText(shown)
            data, each = self._encoded(shown, each, page)
            advances = self._spaced(a["x"], a["y"], each, along, a["options"])
            written = variable.ExtTextOut(*self.dc.places.at(a["x"], a["y"]), data, a["options"], None, advances)
            if self._fitted(form, written, layout)[0] is not None:
                return form, page, shown, each
        return None

    def _apart(self, a, lacked, steps, form, along, layout):
        """The runs of a text that are drawn apart from it, as the code page of its font lacks letters in them.

        The second result are the places of their glyphs in the ``layout``.
        """
        text, options = a["text"].text, a["options"]
        pens = self.letters.pens(self._line(a["x"], a["y"], steps, along))
        reads_right = options & ETO_RTLREADING or self.dc.state.text_state.alignment & TA_RTLREADING
        whole = Run(0, len(text), None)
        ordered = options & ETO_IGNORELANGUAGE or not reorders(text, bool(reads_right))
        runs = self.letters.runs(text, lacked, options) if ordered else [whole]
        if layout is None:
            glyphs = [()] * len(runs)
        elif (glyphs := self._glyphs_of(a, runs, layout)) is None:
            runs, glyphs = [whole], [range(len(layout.glyphs))]
        found, outlined = [], set()
        for run, places in zip(runs, glyphs, strict=True):
            part = slice(run.start, run.end)
            run = replace(run, text=text[part], place=pens[run.start])
            if run.charset is not None:
                data, spread = self._encoded(UnicodeText(run.text), steps[part], codepage(run.charset))
                if places and not self.letters.covers(run.charset):
                    run = replace(run, place=self.dc.units.exact(pen(layout.glyphs[places[0]])), based=True)
                start = a["x"] + sum(across for across, _ in steps[: run.start])
                run = replace(run, data=data, advances=self._spaced(start, a["y"], spread, along, options))
                if (fitted := self._fitted_run(run, form, options, layout, places)) is not None:
                    found.append(fitted)
                    continue
            found.append(replace(run, charset=None))
            outlined.update(places)
        if outlined:
            lines = options & ETO_PDY and layout.decorations  # Each letter has its own then, and a blank none.
            if lines:
                found, outlined = [whole], set(range(len(layout.glyphs)))
            outlines = self.letters.of_text(a, layout, None if lines else outlined)
            if outlines is None:
                return None
            found[0] = replace(found[0], outlines=found[0].outlines + outlines)
            if lines:
                return found, outlined
        return found, {place for places in glyphs for place in places}

    def _glyphs_of(self, a, runs, layout):
        """The places of the glyphs that each of these runs has in the layout of a text, or None if that isn't known."""
        text, size = a["text"].text, 2 if a["options"] & ETO_PDY else 1
        ends = {0: 0, len(text): len(layout.glyphs)}
        for end in {end for run in runs for end in (run.start, run.end)} - ends.keys():
            part = a | {"text": UnicodeText(text[:end]), "advances": a["advances"][: end * size], "rectangle": None}
            part["options"] &= ~(ETO_OPAQUE | ETO_CLIPPED)
            glyphs = self.dc.prepare_text(part)[0].glyphs
            if _indexes(glyphs) != _indexes(layout.glyphs[: len(glyphs)]):
                return None
            ends[end] = len(glyphs)
        return [range(ends[run.start], ends[run.end]) for run in runs]

    def _fitted_run(self, run, form, options, layout, places):
        """A run with its letters where the layout has them, or None if those of its font are others."""
        font = bare(form, options, charset=run.charset)
        if layout is None or not _storable(font):
            return run
        written = variable.ExtTextOut(*whole_point(run.place), run.data, options, None, run.advances)
        wanted = TextLayout(glyphs=layout.glyphs[places.start : places.stop])
        written, _ = self._fitted(font, written, wanted, self.letters.alignment(run))
        if written is None:
            return None
        if (written.x, written.y) != whole_point(run.place):
            run = replace(run, place=(written.x, written.y))
        return replace(run, advances=written.advances)

    def _line(self, x, y, steps, along):
        """Where each letter of a line would start if that started at this point, and where it would end."""
        sums = [(0, 0), *accumulate(steps, lambda sums, step: (sums[0] + step[0], sums[1] + step[1]))]
        if along is None:
            # The line rises on the device, whichever way the page counts.
            sign = 1 if self.dc.mapping.device_world[3] < 0 else -1
            return [self.dc.places.at(x + across, y + sign * up) for across, up in sums]
        (left, top), length = self.dc.places.at(x, y), hypot(*along)
        (right, down), (wide, high) = along, map(float, self.dc.units.per_pixel)
        if self._upward():
            high = -high
        return (
            [
                (left + (across * right + up * down) * wide, top + (across * down - up * right) * high)
                for across, up in sums
            ]
            if length
            else [(left, top)] * len(sums)
        )

    def _extra(self, advances):
        """What the space between letters adds to these advances. A WMF's font would always add it."""
        preparation = self.dc._text_preparation()
        try:
            _, face, _ = preparation.device_em()
        except UnsupportedOperation:
            return 0
        return preparation.character_extra(face, advances)

    def _strays(self, a, layout, form):
        """Whether the letters of a line without advances lie elsewhere with the WMF's font, which rounds them anew."""
        if layout is None or not _storable(form):
            return False
        x, y = self.dc.places.at(a["x"], a["y"])
        placed = self._played(form, a | {"x": x, "y": y, "options": 0})
        if len(placed.glyphs) != len(layout.glyphs):
            return True
        return any(
            abs(pen(ours)[0] - pen(theirs)[0]) > DRIFT
            for ours, theirs in zip(placed.glyphs, layout.glyphs, strict=True)
        )

    def _played(self, form, a, alignment=None):
        """The layout of a text of the WMF with this font."""
        page = self.dc.units.page or Mapping(
            window_extent=(self.dc.units.fineness,) * 2, viewport_extent=(1, 1), device=self.dc.units.device
        )
        state = self.dc.state.snapshot()
        state.mapping = replace(page, graphics_mode=GM_COMPATIBLE)
        context = RasterContext.measuring(state, fonts=self.dc.fonts)
        context.set_text_character_extra(0)
        context.select_object(context.create_font(form))
        context.set_text_alignment(state.text_state.alignment & ~TA_UPDATECP if alignment is None else alignment)
        return context.prepare_text(a | {"rectangle": None}, cutting=False)[0]

    def _spaced(self, x, y, steps, along, options):
        """The advances of a line, or of a part of it that starts here."""
        if along is None:
            return self._advances(x, y, steps, single=not options & ETO_PDY)
        return self._lengths(steps, along, options)

    def _lengths(self, steps, along, options):
        """The advances along a line that is turned, and away from it."""
        length = hypot(*along) * float(self.dc.units.per_pixel[0])
        ends = [(0, 0), *accumulate(steps, lambda sums, step: (sums[0] + step[0], sums[1] + step[1]))]
        ends = [tuple(round_half_away(Fraction(value * length)) for value in end) for end in ends]
        rounded = [value for start, end in pairwise(ends) for value in (end[0] - start[0], end[1] - start[1])]
        return tuple(rounded if options & ETO_PDY else rounded[::2])

    def _encoded(self, text, steps, page, apart=()):
        """The bytes of the text in a code page, and an advance for each. Blanks stand for letters drawn ``apart``."""
        if isinstance(text, GlyphIndices) and self.dc.as_windows:  # Windows takes them for characters.
            text = UnicodeText("".join(map(chr, text.indices)))
        elif isinstance(text, GlyphIndices):
            return b"".join(index.to_bytes(2, "little") for index in text.indices), steps + [(0, 0)] * len(steps)
        if not isinstance(text, UnicodeText):
            return text.data, steps
        data, spread, lost = bytearray(), [], []
        for index, character in enumerate(text.text):
            code = b" " if index in apart else _character(character, page, as_windows=self.dc.as_windows)
            if code is None:
                lost.append(character)
                code = b"??" if ord(character) > 0xFFFF else b"?"
            data += code
            if index < len(steps):
                # A character of two bytes has all of its advance on the first.
                spread += [steps[index], *[(0, 0)] * (len(code) - 1)]
        if lost and not self.dc.as_windows and self._laid_out:
            self.dc.picture()  # With the box that the font has for them.
        elif lost and not self.dc.as_windows:
            self.dc.lose(f"The code page of the font has no {ascii(''.join(lost))}")
        return bytes(data), spread

    def _advances(self, x, y, steps, *, single):
        """The advances in the units of the WMF, so that each character starts where it would."""
        places = self._line(x, y, steps, None)
        up = 1 if self._upward() else -1
        rounded = [value for start, end in pairwise(places) for value in (end[0] - start[0], (end[1] - start[1]) * up)]
        return tuple(rounded[::2] if single else rounded)


def _indexes(glyphs):
    return [glyph.index for *_, glyph in glyphs]


def _farthest(distances):
    return max((max(map(abs, each)) for each in distances), default=0)


def _storable(form):
    """Whether the size of a font has numbers in a WMF."""
    return max(abs(form.height), abs(form.width)) <= 0x7FFF


def _square(corners):
    (x0, y0), (x1, y1), (x2, y2), _ = corners
    return x0 == x1 and y1 == y2 or y0 == y1 and x1 == x2


def _exact(character, page):
    """A character in a code page, or None."""
    try:
        return character.encode(f"cp{page}")
    except UnicodeEncodeError:
        return None


def _character(character, page, *, as_windows=False):
    """A character in a code page, or one that stands for the same, or None."""
    code = ord(character)
    if page is None:
        return bytes((code & 0xFF if code >> 8 == 0xF0 or not (code >> 8 or as_windows) else 0,))
    data = _exact(character, page)
    if data is None and as_windows:
        similar = similar_characters(page)
        return bytes((similar[character],)) if character in similar else None
    return _exact(normalize("NFKD", character)[:1], page) if data is None else data
