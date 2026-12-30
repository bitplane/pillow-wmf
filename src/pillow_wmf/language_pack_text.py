"""Text that GDI hands to the language pack: its order, its advances, and the parts it is drawn in."""

from __future__ import annotations

import math
import unicodedata
from dataclasses import replace
from fractions import Fraction
from itertools import accumulate, compress, groupby, pairwise
from operator import add, sub

from .bidi import Run, combining, mirrored, reorders, visual_runs, zero_width
from .bitmap_font import is_control
from .character_scripts import CONTROL, EMOJI, HANGUL, SIGN
from .complex_text import text_items
from .constants import (
    GM_ADVANCED,
    TA_CENTER,
    TRANSPARENT,
)
from .mapping import round_half_away, rounded
from .numeric import float32, mul_div, round_away, unscaled
from .text_encoding import COMPLEX, SEPARATORS, blank_control, language_flags
from .text_layout import TextAlignment, TextLayout, carried_space
from .text_math import glyph_spaces
from .text_placement import break_places
from .text_runs import TextRuns, substitutes_latin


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
_TOP_LEFT = TextAlignment()
_WESTERN_SCRIPTS = {"CYRILLIC": "cyrl", "GREEK": "grek"}


def _drawn_apart(face):
    """Whether the language pack draws a run of ``face`` alone, whatever lies beside it.

    It does Thaana, which has an engine of its own, separators, control
    characters the face lacks, which take a fallback face, and western text
    read left to right in a face whose GSUB table has no Latin script, which
    it passes to GDI as characters rather than glyphs. Runs whose script needs it
    are shaped by :mod:`pillow_wmf.complex_text`.
    """
    latin = None

    def apart(text, backward, control):
        nonlocal latin
        if control:
            return not face.outline or any(
                character in SEPARATORS or not face.cmap.get(ord(character)) for character in text
            )
        kinds = {unicodedata.bidirectional(character) for character in text}
        if "AL" in kinds:
            return True
        if backward or "AN" in kinds:
            return False
        if latin is None:
            latin = substitutes_latin(face)
        return not latin

    return apart


def blank_positions(face, characters):
    """The positions of the characters that draw a face's blank glyph, without an advance of their own."""
    controls = face.cmap if face.outline else {}
    return frozenset(
        index
        for index, character in enumerate(characters)
        if zero_width(character) or controls and blank_control(character, controls)
    )


def with_blanks(characters, blanks):
    """The characters with a space, the font's blank glyph, at each position in ``blanks``."""
    return "".join(" " if index in blanks else character for index, character in enumerate(characters))


def _substitutes(face, script):
    """Whether a face's GSUB table has a western script of its own; others count as Latin."""
    tag = _WESTERN_SCRIPTS.get(script)
    return tag is None or tag in face.substituted_scripts


def drawn_runs(face, characters, reversed_reading):
    """The runs in which the language pack draws a text, from left to right."""
    if reorders(characters, reversed_reading):
        return visual_runs(characters, reversed_reading, apart=_drawn_apart(face))[0]
    return script_runs(face, characters)


def script_runs(face, characters):
    """The runs that the language pack draws ``characters`` in, left to right, each in its own part.

    Each is of one script, but neighbours that Uniscribe passes as glyphs
    without shaping them, such as Latin beside Greek, are one.
    """
    apart, runs, joins = _drawn_apart(face), [], False
    for script, indices, _ in text_items(characters):
        control = script == CONTROL
        text = "".join(characters[index] for index in indices)
        # Hangul and the complex scripts have shaping engines of their own, whatever tables the face has.
        # A formatting character among western letters needs none.
        shaped = script == HANGUL or any(
            language_flags(character) == COMPLEX and not zero_width(character) for character in text
        )
        # A vertical face's characters get their glyphs from GDI, which knows its other forms.
        # Signs of no script go as glyphs in any outline face.
        glyphs = (
            shaped
            or face.turned is None
            and (
                script in (SIGN, EMOJI)
                and face.outline
                or _substitutes(face, script)
                and not apart(text, False, control)
            )
        )
        joined, joins = joins, glyphs and not shaped and not control
        if joined and joins:
            runs[-1] = replace(runs[-1], indices=runs[-1].indices + tuple(indices))
        else:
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


def without_blanks(run):
    """A run less its ``blanks``."""
    kept = [index for index in range(len(run.characters)) if index not in run.blanks]
    moved = {index: position for position, index in enumerate(kept)}
    runs = [replace(one, indices=tuple(moved[index] for index in one.indices if index in moved)) for one in run.runs]
    characters = "".join(run.characters[index] for index in kept)
    return replace(run, characters=characters, runs=tuple(one for one in runs if one.indices), blanks=frozenset())


class LanguagePackText(TextRuns):
    """A text call's runs as the language pack draws them. Those of scripts that need shaping are in ``complex_text``."""

    def _analysed(self, face):
        """Whether Uniscribe analyses a face's text: symbol, OEM and double-byte raster faces read left to right."""
        if self.fonts.symbolic(face):
            return False
        return face.outline or face.charset not in _UNANALYSED_CHARSETS

    def _part(self, run, text, point=(0, 0), advances=(), alignment=_TOP_LEFT):
        """``text`` drawn alone from a logical point, as ``run`` is."""
        fixed_origin = self.mapping.fixed_point(*point)
        return replace(
            run, characters=text, advances=tuple(advances), alignment=alignment, origin=point, fixed_origin=fixed_origin
        )

    def _read(self, run, reversed_reading, fitted):
        """A run as the language pack reorders it, and whether it draws that in more than one part.

        The characters are then from left to right with their advances, and
        formatting characters among them draw the font's blank glyph.
        ``fitted`` is false for advances that it measured itself.
        """
        face, characters, advances = run.face, run.characters, run.advances
        if reorders(characters, reversed_reading):
            found, whole = visual_runs(characters, reversed_reading, apart=_drawn_apart(face))
            advances = self._fitted_advances(run, reversed_reading)
            order = [index for one in found for index in one.indices]
            advances = tuple(advances[index] for index in order) if advances else advances
            swapped = _read_characters(characters, found)
            characters = "".join(swapped[index] for index in order)
            runs, position = [], 0
            for one in found:
                runs.append(replace(one, indices=tuple(range(position, position + len(one.indices)))))
                position += len(one.indices)
            # Formatting characters and separators draw the font's blank glyph
            # without its advance; explicit advances still space them.
            blanks = blank_positions(face, characters)
            characters = with_blanks(characters, blanks)
            return replace(run, characters=characters, advances=advances, runs=tuple(runs), blanks=blanks), not whole
        if any(zero_width(character) or combining(character) for character in characters):
            # Left to right, formatting characters keep only an explicit advance.
            if advances and fitted:
                advances = self._fitted_advances(run, False)
            if face.outline and not advances:
                # GDI measures them, so they stay for ``_reading_widths``.
                return run, False
            blank = " " if advances else ""
            characters = "".join(blank if zero_width(character) else character for character in characters)
        return replace(run, characters=characters, advances=advances), False

    def _read_leftward(self, run, measured):
        """A run that holds glyphs read right to left but is drawn in one call, as that draws it.

        That is a lone part, under the run's own alignment, or a vector run
        whose parts line up along its baseline. Where its advances are
        ``measured`` the glyphs advance by their own widths. Explicit ones are
        set against the widths of the turned font, not of the level one.
        """
        if measured:
            font_widths, _ = self._reading_widths(run)
        else:
            turned = not run.face.vector and run.request.escapement % 900
            font_widths, _ = self.unjustified()._placed_widths(run, turned)
        leftward = [False] * len(run.characters)
        for one in run.runs:
            for index in one.indices:
                leftward[index] = one.far
        lead, steps = _reading_steps(font_widths if measured else run.advances, font_widths, leftward)
        if lead:
            return replace(run, characters=" " + run.characters, advances=(lead, *steps))
        return replace(run, advances=tuple(steps))

    def _fitted_advances(self, run, reversed_reading):
        """Explicit advances as Uniscribe shares them out among a run's glyphs.

        A combining mark's advance goes to the character it joins, less the
        mark's own width, which the mark keeps. A formatting character within
        an item of one script passes its advance on to the next character of
        the item; after the last one, a positive rest goes to the last glyph.
        """
        advances, fitted = run.advances, list(run.advances)
        for script, indices, _ in text_items(run.characters, reversed_reading) if advances else ():
            if script == CONTROL:
                continue
            base, passed = None, 0
            for index in indices:
                character = run.characters[index]
                if base is not None and combining(character):
                    one = replace(run, characters=character, runs=(Run(True, (0,), 0),))
                    (width,), _ = self._reading_widths(one)
                    fitted[base] += advances[index] - width
                    fitted[index] = width
                elif zero_width(character):
                    base, passed, fitted[index] = None, passed + advances[index], 0
                else:
                    base = index
                    fitted[index], passed = advances[index] + passed, 0
            if passed > 0:
                fitted[indices[-1]] += passed
        return tuple(fitted)

    def _measured_advances(self, run):
        """The advances the language pack draws a turned run with where the call gives none.

        It measures the run as GetTextExtentExPoint does (break extra
        included) and takes the differences of those extents.
        """
        shown = [not self._analysed(run.face) or not zero_width(character) for character in run.characters]
        extents = ()
        if any(shown):
            text = "".join(compress(run.characters, shown))
            extents = self._oriented_vector_text(replace(run, characters=text)).extents
        steps = (b - a for a, b in pairwise((0, *extents)))
        return tuple(next(steps) if drawn else 0 for drawn in shown)

    def _placed_widths(self, run, general):
        """Each character's logical advance and the run's width, as the language pack places it by itself.

        Its font's advances are whole pixels unless a ``general`` transform or a baseline off the axes turns it; a
        metafile's record in GM_COMPATIBLE keeps them at right angles.
        """
        if general and (not self._compatible_text() or self.mapping.rotated or run.request.escapement % 900):
            return self._transformed_widths(run)
        return self._reading_widths(run)

    def _language_pack_extents(self, run, general):
        """What GetTextExtentExPoint reports along a run that the language pack takes, or None.

        It measures the characters as text output without options: a run that
        only its reading order hands to the language pack is none of these.
        """
        characters, face = run.characters, run.face
        taken, reversed_reading = self._language_pack(0, characters, face)
        if not taken:
            return None
        strike = self._vector_strike(run)[0] if face.vector else None
        if strike and strike.scripted and not all(is_control(c) or strike.finds(c) for c in characters):
            # The widths below are the face's own, not those of the face that stands in for a lack.
            return None
        order = range(len(characters))
        if reorders(characters, reversed_reading):
            found, _ = visual_runs(characters, reversed_reading, apart=_drawn_apart(face))
            order = [index for one in found for index in one.indices]
            read, _ = self._read(replace(run, advances=()), reversed_reading, fitted=False)
        else:
            blanks = blank_positions(face, characters)
            runs = tuple(script_runs(face, characters))
            read = replace(run, characters=with_blanks(characters, blanks), advances=(), runs=runs, blanks=blanks)
        widths = self._placed_widths(read, general)[0]
        if read.face.vector and (run.request.escapement - run.request.orientation) % 3600:
            for one in read.runs:
                indices = [index for index in one.indices if index not in read.blanks]
                if indices and not one.glyphs:
                    # GDI measures these characters as it draws them, off their own baseline.
                    part = self._part(read, "".join(read.characters[index] for index in indices))
                    ends = self._oriented_vector_text(part).extents
                    for index, (before, after) in zip(indices, pairwise((0, *ends)), strict=True):
                        widths[index] = after - before
        placed = dict(zip(order, widths, strict=True))
        return tuple(accumulate(placed[index] for index in range(len(characters))))

    def _reading_widths(self, run):
        """Each character's logical advance as Uniscribe places the language pack's runs, by visual position,
        and the run's width.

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
        whole device pixels of the page and back to logical units, each by
        MulDiv; the advances are the differences. The positions in ``blanks`` draw without
        an advance. GDI measures along the baseline, Uniscribe by the page's
        horizontal scale even where the run is turned.

        Justification widens the breaks that GDI measures, by 28.4 units, and
        none of those that go as glyphs.
        Along the page GDI reports the extents of characters, whose breaks it
        widened, from the whole pixels they are drawn at, the last one from those
        the run fills; the run's own width keeps the fraction.
        """
        request, face, characters, blanks = run.request, run.face, run.characters, run.blanks
        if face.vector:
            strike, scale = self._vector_strike(run)
            advances = [
                0 if index in blanks else Fraction(strike.advance(width))
                for index, width in enumerate(strike.design_widths(characters))
            ]
            spaces = self._break_shares(strike, characters, [advance * 16 for advance in advances], scale * 16)
            widths = self._vector_character_widths(run)
            for one in run.runs:
                if not one.glyphs:
                    steps = accumulate(advances[index] + Fraction(spaces[index], 16) for index in one.indices)
                    ends = (rounded(step / scale) for step in steps)
                    for index, (before, after) in zip(one.indices, pairwise((0, *ends)), strict=True):
                        widths[index] = after - before
            return widths, sum(widths)
        sx, sy = self.mapping.linear_scale
        # The advances of glyphs on their side round otherwise at a quarter turn.
        measured = request if face.turned is not None and not request.escapement % 900 else None
        font = self.fonts.layout_font(
            measured or replace(request, escapement=0, orientation=0),
            face,
            (abs(sx), abs(sy)),
            characters=characters,
            advanced=self.mapping.graphics_mode == GM_ADVANCED,
            aspect=self.font_aspect(request, face),
        )
        # Uniscribe knows nothing of a world transform, through which metafiles' records are played.
        page = abs(Fraction(self.mapping.page_scale[0]))
        along, _ = self.baseline_scales(request)

        def logical(device):
            return round_away(unscaled(device, along))

        advances = [glyph.advance for glyph in font.shape(characters, self.max_bitmap_pixels)]
        if face.outline and request.escapement % 1800:
            # The size of a linked font goes by that of the turned one, not of the upright one.
            for index, letter in enumerate(map(self._stand_in_letters(request, face, characters).get, characters)):
                if letter:
                    drawn, glyph = letter
                    advances[index] = rounded(Fraction(drawn.glyph_advance(glyph)[0], 16))
        if face.raster:
            overhang = sum(font.background_overhang)
            cached = [
                0 if index in blanks else logical(advance + overhang) - logical(overhang)
                for index, advance in enumerate(advances)
            ]
        else:
            inverse = self.pixel_units(request)
            cached = [math.trunc(float32(advance * inverse)) for advance in advances]
        level = not (request.escapement % 3600 or self.mapping.rotated) and min(sx, sy) > 0
        spaces = self._break_shares(font, characters, [advance * 16 for advance in advances], along * 16)
        widths, width = [0] * len(characters), 0
        for one in run.runs:
            total = placed = end = 0
            for index in reversed(one.indices) if one.backward else one.indices:
                if one.glyphs:
                    total += cached[index]
                    end = round_away(round_away(total * page) / page)
                else:
                    total += advances[index] + Fraction(spaces[index], 16)
                    whole = total
                    if level:
                        whole = math.floor(total) if index == one.indices[-1] else rounded(total)
                    end = logical(whole)
                widths[index], placed = end - placed, end
            width += end if one.glyphs else logical(total)
        # GDI measures the blanks that go as characters like spaces, breaks and all, and Uniscribe takes that off again.
        for index in blanks:
            width, widths[index] = width - widths[index], 0
        return widths, width

    def _break_shares(self, font, characters, widths, scale=1):
        """What justification adds to each character's width, in whole units of ``scale`` to a logical one."""
        count, justified = self.state.text_state.justification
        breaks = break_places(font, characters, None)
        return glyph_spaces(widths, breaks, 0, count, round_half_away(justified * Fraction(scale)))

    def _vector_strike(self, run):
        """The vector font that measures a run's characters, and the device pixels of a logical unit there.

        It is the turned font where its glyphs turn with the baseline, and
        the upright one where they do not. GM_ADVANCED measures the upright
        font, in whole pixels of a page that is not turned, and in logical
        units under any other transform.
        """
        request, face, characters = run.request, run.face, run.characters
        upright = replace(request, escapement=0, orientation=0)
        if self._compatible_text():
            sx, sy = self.mapping.linear_scale
            measured = upright if (request.escapement - request.orientation) % 3600 else request
            font = self.fonts.layout_font(measured, face, (abs(sx), abs(sy)), characters=characters)
            return font.primary, abs(Fraction(sx))
        across, down = (1, 1) if self.mapping.rotated else (abs(scale) for scale in self.mapping.linear_scale)
        transform = tuple(map(float, (across, 0, 0, down)))
        font = self.fonts.layout_font(upright, face, (1, 1), characters=characters, advanced=transform)
        return font.primary, across

    def _vector_character_widths(self, run):
        """Each character's logical width, as GetCharWidth reports it: the advance over the page scale."""
        characters = run.characters
        strike, scale = self._vector_strike(run)
        widths = [
            0 if index in run.blanks else rounded(Fraction(strike.advance(width)) / scale)
            for index, width in enumerate(strike.design_widths(characters))
        ]
        return list(map(add, widths, self._break_shares(strike, characters, widths)))

    def _transformed_widths(self, run):
        """Each character's logical advance, as ``_reading_widths`` gives it, in an outline font under a transform,
        and the run's width.

        Such a font's glyphs advance by 28.4 fractions of a pixel, or by whole
        ones where the transform only scales and mirrors, and by one more in
        simulated bold. GDI reports the extents of a run it measures from
        their sums; Uniscribe caches each glyph's logical width truncated,
        and maps the running totals of a run it places to whole pixels and
        back, but not those of one read right to left. The width sums what
        each run measures alone: along an escapement apart from the
        orientation, GDI gives its glyphs' ink rather than their advances.
        """
        request, face, characters, blanks = run.request, run.face, run.characters, run.blanks
        scale, page = (abs(Fraction(scales[0])) for scales in (self.mapping.linear_scale, self.mapping.page_scale))
        inverse = self.pixel_units(request)
        _, m12, m21, _ = self._linear_transform()
        steps = 16 if m12 or m21 or request.orientation % 1800 else 1
        # GM_ADVANCED measures a turned letter along its own baseline.
        along = steps == 16 and self.mapping.graphics_mode == GM_ADVANCED

        def measure(face, request):
            """The pixels a unit of the face spans, and those simulated bold adds."""
            pixel = Fraction(self._logical_em(request, face)[1]) / face.units_per_em * scale
            if steps == 1:
                pixel = Fraction(rounded(pixel * 65536), 65536)  # The driver's 16.16 scale, as it advances glyphs.
            return pixel, face.emboldened(request.weight)

        glyphs = "".join(
            characters[index] for one in run.runs if one.glyphs for index in one.indices if index not in blanks
        )
        stand_ins = self._stand_ins(request, face, glyphs)
        measures = {id(drawn): measure(drawn, asked) for drawn, asked in ((face, request), *stand_ins.values())}
        widths, width = [0] * len(characters), 0
        for one in run.runs:
            # GDI measures the blanks among characters like spaces.
            indices = [index for index in one.indices if index not in blanks or not one.glyphs]
            if not indices:
                continue
            if one.glyphs:
                total, ends = 0, []
                for index in reversed(indices) if one.backward else indices:
                    drawn, _ = stand_ins.get(characters[index], (face, request))
                    pixel, bold = measures[id(drawn)]
                    units = drawn.design_advances.get(drawn.cmap.get(ord(characters[index]), 0), 0)
                    pixels = Fraction(rounded(units * pixel * steps), steps) + (bold if units else 0)
                    if along:
                        total += math.trunc(self._transformed_text(self._part(run, characters[index])).widths[0])
                    else:
                        total += math.trunc(float32(float(pixels) * inverse))
                    ends.append(total if one.backward else round_away(round_away(total * page) / page))
                if one.backward:
                    indices.reverse()
                advances = [after - before for before, after in pairwise((0, *ends))]
                spaces = self._break_shares(face, [characters[index] for index in indices], advances)
                ends = [end + space for end, space in zip(ends, accumulate(spaces), strict=True)]
                width += ends[-1]
            else:
                text = "".join(characters[index] for index in indices)
                measured = self._transformed_text(self._part(run, text))
                if measured.size is not None:
                    ends = measured.extents
                    width += measured.size[0]
                else:
                    # Along the page, the whole pixels its glyphs advance by, as the run is drawn.
                    pixels = [round(advance * scale) for advance in measured.widths]
                    spaces = self._break_shares(face, text, [advance * 16 for advance in pixels], scale * 16)
                    pixels = accumulate(
                        advance + Fraction(space, 16) for advance, space in zip(pixels, spaces, strict=True)
                    )
                    ends = [round_away(unscaled(end, scale)) for end in pixels]
                    width += ends[-1]
            for index, (before, after) in zip(indices, pairwise((0, *ends)), strict=True):
                widths[index] = after - before
        for index in blanks:
            width, widths[index] = width - widths[index], 0
        return widths, width

    def _language_pack_width(self, run, explicit):
        """The width W of a turned run the language pack draws, and each glyph's advance.

        Explicit advances fit each part to them, and W is their sum.
        Otherwise the language pack advances glyphs that read right to left
        by their character widths, others by the measured advances, and W
        sums the right-to-left parts' advances and, for each other part,
        the width GetTextExtentExPoint reports for it alone.
        """
        widths = list(run.advances) or [0] * len(run.characters)
        if explicit:
            return sum(run.advances), widths
        font_widths = self._vector_character_widths(run)
        total = 0
        for one in run.runs:
            if one.backward:
                for index in one.indices:
                    widths[index] = font_widths[index]
                total += sum(font_widths[index] for index in one.indices)
            else:
                text = "".join(run.characters[index] for index in one.indices if index not in run.blanks)
                if text:
                    total += self._oriented_vector_text(self._part(run, text)).size[0]
        return total, widths

    def _language_pack_position(self, run, total):
        """The logical current position the language pack's space of width W leaves; a centred run leaves it."""
        if run.alignment.horizontal == TA_CENTER:
            return run.origin
        return self._oriented_vector_text(self._part(run, " ", run.origin, (total,), run.alignment)).position

    def measured_end(self, point):
        """The current position GDI reports after text that ends at a 28.4 point: a path keeps it between pixels."""
        return self.mapping.fixed_logical_point(*point) if self.state.recording_path else self.mapping.text_end(point)

    def _language_pack_end(self, run, total):
        """The logical end vector of the language pack's space of width W, as GetCurrentPositionEx reports it."""
        # A mirrored DC holds TA_LEFT as TA_RIGHT, so there the space moves the position the other way.
        held, sign = TextAlignment(updates=True).mirrored(self.mapping.rtl), -1 if self.mapping.rtl else 1
        measured = self._oriented_vector_text(self._part(run, " ", advances=(total,), alignment=held))
        return tuple(sign * value for value in self.measured_end(measured.fixed_position))

    def _recorded_language_pack_text(self, run, reversed_reading):
        """What a recording DC reports for a turned run the language pack draws.

        The metafile DC accumulates bounds only from the language pack's
        space of the run's width W: its cell at the reference point under
        the alignment the DC holds (TA_LEFT as TA_RIGHT on a mirrored DC),
        whatever the background mode. On a mirrored DC the advances recorded
        are the language pack's, glyphs read right to left taking their
        character widths. TA_UPDATECP moves the current position as the
        language pack does when drawing.
        """
        layout, explicit = self._oriented_vector_text(run), bool(run.advances)
        runs = (Run(False, tuple(range(len(run.characters))), 0),)
        if reorders(run.characters, reversed_reading):
            runs = tuple(visual_runs(run.characters, reversed_reading, apart=_drawn_apart(run.face))[0])
        measured = run.advances or tuple(b - a for a, b in zip((0, *layout.extents), layout.extents, strict=False))
        total, widths = self._language_pack_width(replace(run, runs=runs, advances=measured), explicit)
        if not explicit:
            layout = replace(layout, extents=self._language_pack_extents(run, False) or layout.extents)
        position = None
        if run.alignment.updates:
            position = self._language_pack_position(run, total)
        space = self._oriented_vector_text(replace(run, characters=" ", advances=(total,)))
        return replace(layout, background=space.background, position=position, fixed_position=None)

    def transparent(self):
        """The same call without a background, for the parts drawn over one that spans the run."""
        return replace(self, state=replace(self.state, background_mode=TRANSPARENT))

    def unjustified(self):
        """The same call without break extra, which explicit advances take none of."""
        text_state = self.state.text_state
        if not any(text_state.justification):
            return self
        return replace(self, state=replace(self.state, text_state=replace(text_state, justification=(0, 0))))

    def _multi_part_text(self, run, general):
        """Lay out a run that the language pack draws in parts.

        The language pack works as for ``_multi_part_vector_text``, in
        logical units: the mapping takes its space and each part alone.
        ``general`` draws an outline run through a transform, the run's
        ``turns`` a raster one by quarter turns; others lie along the page.
        A centred run, too, leaves the current position in whole logical units.
        """
        widths, total = (self.unjustified() if run.advances else self)._placed_widths(run, general)
        cells = run.advances or tuple(widths)
        if run.advances:
            total = sum(run.advances)
        # A mirrored DC holds the alignment's edges swapped; the language pack works in its own.
        rtl, origin = self.mapping.rtl, run.origin
        alignment = run.alignment.mirrored(rtl)

        def draw(preparation, part):
            if general:
                return preparation._transformed_text(part)
            return preparation._turned_raster_text(part) if run.turns else preparation._upright_text(part, part=True)

        turned = general or run.turns or run.request.escapement % 3600
        if turned:
            held = TextAlignment(updates=True).mirrored(rtl)
            measured = draw(self, self._part(run, " ", advances=(total,), alignment=held))
            # GetCurrentPositionEx maps back the whole pixel the space leaves it in.
            point = measured.fixed_position or tuple(math.floor(value) << 4 for value in measured.position)
            end = self.measured_end(point)
        else:
            end = self.measured_end((self.mapping.fixed_point(total, 0)[0], 0))[0], 0
        if not any(end):
            # GDI takes a vanishing end for a run along the x axis.
            end = total, 0
        glyphs, parts, decorations = self._parts(
            draw, replace(run, alignment=alignment), cells, widths, total, end, mirrored=rtl
        )
        x, cell = carried_space(origin[0], total, widths, cells)
        space = draw(self, self._part(run, " ", (x, origin[1]), (cell,), run.alignment))
        position = None
        if alignment.updates:
            position = end if alignment.half_centered else tuple(map(add, origin, alignment.onward(end)))
        if self.state.opaque_background:
            # Without paper to paint GDI leaves the space out, and its rules with it.
            decorations = space.decorations + decorations
            if any(any(glyph.size) for *_, glyph in space.glyphs):
                # A space with ink, as a bitmap font can have.
                glyphs, parts = space.glyphs + glyphs, (len(space.glyphs), *parts)
        return TextLayout(glyphs, space.background, position, decorations, parts=parts)

    def _multi_part_vector_text(self, run, explicit):
        """Lay out a turned vector run that the language pack draws in parts (see ``visual_runs``).

        The language pack draws a space whose advance is the run's total
        width W, under the run's alignment: it paints the background and
        carries the run's rules. It measures
        the run's end vector as the current position that space leaves from
        the logical origin, then draws each part transparently from the
        start by MulDiv(offset, end, W), where offset is the advance of the
        parts before it, in logical units. ``explicit`` says whether the
        advances were given to the call rather than measured.

        Where W is zero every part starts at the run's start; for a negative
        one see ``carried_space``.
        """
        total, widths = self._language_pack_width(run, explicit)
        font_widths = self.unjustified()._vector_character_widths(run)
        end = self._language_pack_end(run, total)
        if not any(end):
            # GDI takes a vanishing end for a run along the x axis.
            end = total, 0
        # The space under the run carries its background and its rules.
        cell, space_origin = total, run.fixed_origin
        if total < 0:
            # Native boxes reach one unit past the glyphs' character widths.
            x, cell = carried_space(run.origin[0], total, font_widths, run.advances, margin=1)
            if not run.alignment.updates:
                space_origin = self.mapping.fixed_point(x, run.origin[1])
        space = self._oriented_vector_text(replace(run, characters=" ", advances=(cell,), fixed_origin=space_origin))
        glyphs, parts, decorations = self._parts(
            TextRuns._oriented_vector_text, run, widths, font_widths, total, end, explicit
        )
        position = None
        if run.alignment.updates:
            position = end if run.alignment.half_centered else self._language_pack_position(run, total)
        return TextLayout(glyphs, space.background, position, space.decorations + decorations, parts=parts)

    def _parts(self, draw, run, widths, font_widths, total, end, explicit=True, mirrored=False):
        """The glyphs of a run's parts, drawn transparently by ``draw``, how many each has, and their rules.

        A run without a width draws every part at its start. ``mirrored``
        right aligns each part from the run's end, as on a mirrored DC.
        """
        end_x, end_y = end
        first_x, first_y = map(sub, run.origin, run.alignment.of_parts.back(end))
        transparent = self.transparent()
        glyphs, parts, decorations, offset = [], [], [], 0
        if mirrored:
            first_x, first_y, end_x, end_y = first_x + end_x, first_y + end_y, -end_x, -end_y
        aligned = TextAlignment(vertical=run.alignment.vertical)
        for _, group in groupby(run.runs, key=lambda one: one.part):
            placed = [(index, one.far) for one in group for index in one.indices]
            text = "".join(run.characters[index] for index, _ in placed)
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
                x, y = x + mul_div(offset, end_x, total), y + mul_div(offset, end_y, total)
            part = draw(transparent, self._part(run, text, (x, y), steps, aligned))
            glyphs += part.glyphs
            parts.append(len(part.glyphs))
            decorations += part.decorations
            offset += across
        return tuple(glyphs), tuple(parts), tuple(decorations)
