"""Laying out one run: upright, turned with a raster font, along a vector font's escapement, or through a transform."""

from __future__ import annotations

import math
from dataclasses import replace
from fractions import Fraction
from functools import partial
from itertools import accumulate
from operator import add

from .bitmap import DEFAULT_MAX_BITMAP_PIXELS
from .bitmap_font import CodedGlyphs, font_codepage
from .complex_text import is_one_item, lacks_letters, leaves_signs
from .constants import (
    ETO_GLYPH_INDEX,
    ETO_IGNORELANGUAGE,
    ETO_NUMERICSLOCAL,
    ETO_PDY,
    ETO_RTLREADING,
    GM_ADVANCED,
)
from .face_metrics import character_glyph
from .font_scaler import driver_matrix, without_traces
from .freetype_face import UnrealizedFont
from .linked_font import paper_of_links, tops_aligned
from .mapping import round_half_away, rounded
from .numeric import float32, round_away
from .text_encoding import COMPLEX, DIGIT, NEUTRAL, language_flags, single_byte_characters
from .text_layout import TextAlignment, TextLayout, shown_within
from .text_math import glyph_spaces, text_rotation
from .text_placement import break_places, layout_text, parallelogram, run_glyphs
from .text_realization import TextRealization
from .text_transform import (
    decoration_areas,
    drawn_area,
    escapement_extents,
    escapement_unit,
    logical_extents,
    logical_scale,
    logical_unit,
    own_advances,
    place_run,
    recorded_area,
    run_length,
)
from .turned_runs import paired_turn, reflected_run, transformed_run
from .vector_font import axis_scales, similarity


def substitutes_latin(face):
    """Whether the language pack draws western text of ``face`` as glyphs: its GSUB table has a Latin script."""
    return face.outline and "latn" in face.substituted_scripts


def has_latin_rules(face):
    """Whether the language pack takes western text of ``face``: one of its layout tables has a Latin script."""
    return face is not None and face.outline and "latn" in face.layout_scripts


def spaceless(face):
    """Whether a raster face of a charset the language pack shapes has no code as low as the space."""
    return face.raster and face.scripted and min(strike.first_char for strike in face.strikes) > 0x20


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
    space = lay(characters=" ", advances=(total,))
    glyphs = space.glyphs if space.background is not None or space.decorations else ()
    return replace(layout, glyphs=glyphs + layout.glyphs, background=space.background, decorations=space.decorations)


class TextRuns(TextRealization):
    """A text call's ways to place characters or glyph indices that it draws in one part."""

    @property
    def alignment(self):
        return TextAlignment.read(self.state.text_state.alignment, self.mapping.rtl)

    def _language_pack(self, options, characters, face=None):
        """Whether GDI hands a run to the language pack, and whether the run reads right to left there.

        It does unless the run is glyph indices, paired advances or carries
        character extra, and then only when a character needs it: complex
        characters always, ASCII digits with ETO_NUMERICSLOCAL, and neutrals
        when the DC's mirroring differs from the reading order. A raster face
        of a single-byte charset whose codes start past the space hands it
        every run. So does an outline face, unless its advances are whole
        pixels, as those of Windows' own text fonts are; that shows where the
        face has layout rules for Latin or the run is of several items, which
        are measured one by one. Any other outline face hands it a run that
        has characters it lacks, or signs that Windows draws in a font of its
        own.
        The language pack reads the run right to left exactly when the DC's
        mirroring and the reading order differ.
        """
        if (
            not characters
            or options & (ETO_GLYPH_INDEX | ETO_IGNORELANGUAGE | ETO_PDY)
            or self.state.text_state.character_extra
            or self.plain_face is not None
        ):
            return False, False
        reading = bool(options & ETO_RTLREADING or self.alignment.reading)
        tested = (
            COMPLEX | (DIGIT if options & ETO_NUMERICSLOCAL else 0) | (NEUTRAL if reading != self.mapping.rtl else 0)
        )
        flags = (language_flags(character) for character in characters)
        if (
            any(COMPLEX if flag is None else flag & tested for flag in flags)
            or spaceless(face)
            or (
                face is not None
                and face.outline
                and not face.whole_advances
                and ((has_latin_rules(face) and face.turned is None) or not is_one_item(characters))
            )
            or (face is not None and (lacks_letters(characters, face) or leaves_signs(characters, face)))
        ):
            return True, reading != self.mapping.rtl
        return False, False

    def character_extra(self, face, advances):
        """The character extra a run takes: explicit advances take it in GM_COMPATIBLE only, and never a vector font's."""
        if advances and (face.vector or not self._compatible_text()):
            return 0
        return self.state.text_state.character_extra

    def _vector_reflection(self, request, face):
        """The signs (x, y) of an upright compatible vector run's font transform on the device; None if upright.

        A metafile record's font scales replace the page's in GDI's font
        transform, which keeps their signs and is then mapped through the
        world-to-device transform, page reflection included.
        """
        if not face.vector or self.font_xform is None or not all(self.font_xform):
            return None
        if request.escapement % 3600 or request.orientation % 3600 or self.mapping.rotated:
            return None
        m11, _, _, m22 = self._linear_transform()
        signs = tuple(
            -1 if (scale < 0) != (axis < 0) else 1 for scale, axis in zip(self.font_xform, (m11, m22), strict=True)
        )
        return None if signs == (1, 1) else signs

    def _laid_out(self, run, font, scale, *, language_pack, opened=True, **options):
        """A run laid out in a raster, vector or upright font, ``scale`` pixels to a logical unit.

        ``opened`` lets the language pack open it with a space.
        """
        x, y = run.pixel
        lay = partial(
            layout_text,
            font,
            x=x,
            y=y,
            alignment=run.alignment,
            max_pixels=self.max_bitmap_pixels,
            scale=scale,
            extra=self.character_extra(run.face, run.advances),
            justification=self.state.text_state.justification,
            language_pack=language_pack,
            **options,
        )
        layout = lay(characters=run.characters, advances=run.advances, glyph_indices=run.glyph_indices)
        if language_pack and opened and run.glyph_indices is None:
            layout = _opened_by_space(layout, lay, font, run.characters, run.advances, scale)
        return layout

    def _upright_text(self, run, part=False, language_pack=True):
        """Lay out a run as mapped: no turn, or upright on a reflected page (``turns`` zero).

        ``part`` marks a part of a run, which the language pack does not
        open with a space as it does a whole one.
        """
        request, face, characters = run.request, run.face, run.characters
        origin, precise_origin = run.pixel, run.precise_origin
        sx, sy = self.mapping.linear_scale
        # A GM_ADVANCED vector run is laid out in logical units and placed
        # through the world-to-device transform, but in device pixels where
        # it lies along an axis.
        transform, compatible = self.vector_transform() if face.vector else (None, False)
        reference = None
        if transform is not None:
            sx = sy = 1
            reference, precise_origin = precise_origin, None
            if not compatible:
                sx, sy = axis_scales(request, transform) or (1, 1)
        along, across = (abs(sx), abs(sy)) if transform else self.baseline_scales(request)
        reflection = self._vector_reflection(request, face) if transform is None else None
        font_scale = abs(sx), abs(sy)
        if face.vector:
            # A vector font's strokes turn with the run, an outline font's turn before the page stretches them.
            font_scale = along, across
        signs = self._font_signs() if face.outline else (1, 1)
        flipped = signs != (1, 1)
        font = self.fonts.layout_font(
            request,
            face,
            font_scale,
            characters=characters,
            advanced=transform
            or (self.mapping.graphics_mode == GM_ADVANCED and not (face.vector and self._compatible_text())),
            aspect=self.font_aspect(request, face),
            compatible=compatible,
            reflect=signs if flipped else reflection,
        )
        # Reflected glyphs, outlines of a size that wraps and glyphs on their side can leave the run's cell. A stroke of a
        # vector font can by a pixel, which shows where no paper is drawn.
        cut_at_paper = face.vector and self.state.opaque_background
        bounded = (
            flipped
            or reflection is not None
            or font.primary.outlines is not None
            or (face.turned is not None and face.truetype)
            or cut_at_paper
        )
        ansi_page = font_codepage(None, self.fonts.ansi_codepage)
        one_item = is_one_item(characters or "")
        layout = self._laid_out(
            run,
            font,
            along,
            language_pack=language_pack,
            opened=not part,
            opaque=self.state.opaque_background or bounded,
            escapement=request.escapement,
            vertical_advances=run.vertical_advances,
            vertical_scale=across,
            mirrored_layout=self.mapping.rtl,
            # An upright raster run on a horizontally reflected page centres
            # an odd width with its extra pixel after the reference point.
            extra_pixel_after=run.turns == 0 and sx < 0,
            precise_origin=precise_origin,
            reflected=(sx < 0 or sy < 0) and not self._upward_page(),
            upended=signs[1] < 0,
            reference=reference,
            device_run=(
                self.mapping.graphics_mode == GM_ADVANCED
                and transform is None
                and self.font_xform is None
                and abs(sx) != abs(sy)
            ),
            measured=self.measuring,
            grows=not self.mapping.rotated and min(self.mapping.linear_scale) > 0,
            part=part,
            whole_advances=run.whole_advances,
            ansi_run=characters is None or set(characters) <= single_byte_characters(ansi_page),
            covers_ink=face.turned is not None or one_item,
            in_items=run.by_item and not one_item and face.turned is None,
            coded=run.coded,
        )
        if run.turns == 0:
            # A reflected page draws raster text upright, but its cell as a turned run's.
            layout = transformed_run(layout, font.primary.bold, 0, *origin)
            if reflection is not None:
                layout = reflected_run(layout, reflection, *origin)
        if reflection is not None:
            # The glyphs show only within the run's box.
            return replace(
                layout,
                glyphs=self._cut(layout.glyphs, (), layout.background, 0),
                background=layout.background if self.state.opaque_background else None,
            )
        if not bounded:
            return layout
        glyphs = layout.glyphs
        if flipped:
            # Each glyph reflects about its origin, but the run keeps its
            # direction and its cell.
            glyphs = [(x, y, glyph.reflected(*(sign < 0 for sign in signs))) for x, y, glyph in layout.glyphs]
        baseline = None if request.escapement % 900 else request.escapement // 900 % 2
        return replace(
            layout,
            glyphs=self._cut(glyphs, () if cut_at_paper else layout.glyphs, layout.background, baseline),
            background=layout.background if self.state.opaque_background else None,
        )

    def _cut(self, glyphs, *box):
        return shown_within(glyphs, *box) if self.cutting else tuple(glyphs)

    def _turned_raster_text(self, run, language_pack=True):
        """Lay a raster run out upright at its device scale, then turn it about its reference point."""
        request, face, characters, glyph_indices = run.request, run.face, run.characters, run.glyph_indices
        advances, vertical_advances, alignment = run.advances, run.vertical_advances, run.alignment
        origin, fixed_origin, turns = run.pixel, run.fixed_origin, run.turns % 4
        m11, m12, m21, m22 = (Fraction(value) for value in self._linear_transform())
        scale = (abs(m11 or m12), abs(m21 or m22))
        # The run advances along its escapement, but the strike is that of upright text.
        along, across_run = scale if request.escapement % 1800 == 0 else scale[::-1]
        font = self.fonts.layout_font(
            request,
            face,
            scale,
            characters=characters,
            advanced=True,
            aspect=self.font_aspect(request, face),
        )
        if vertical_advances:
            glyphs = run_glyphs(font, characters, glyph_indices, self.max_bitmap_pixels, raw=True)
            across, down = (accumulate(values, initial=0) for values in (advances, vertical_advances))
            pens = [(rounded(u * along * 16), rounded(-v * across_run * 16)) for u, v in zip(across, down, strict=True)]
            opaque = self.state.opaque_background
            layout, end = paired_turn(font.primary, glyphs, pens, turns, fixed_origin, alignment, opaque)
            if not alignment.updates:
                return layout
            position = (Fraction(sum(steps), 16) for steps in zip(fixed_origin, alignment.onward(end), strict=True))
            return replace(layout, position=tuple(position))
        # Each glyph's pixel rounds half up on the device: where the run goes back along its axis, that is half down
        # along the run.
        axis, back = turns % 2, turns in (1, 2)
        beyond = fixed_origin[axis] - origin[axis] * 16
        precise_origin = origin[0] + Fraction(-beyond - 1 if back else beyond, 16), origin[1]
        layout = self._laid_out(
            run,
            font,
            along,
            language_pack=language_pack,
            opaque=self.state.opaque_background,
            precise_origin=precise_origin,
            reflected=True,
            # So does a run turned to read down the device.
            extra_pixel_after=turns == 3,
        )
        return transformed_run(layout, font.primary.bold, turns, *origin)

    def _oriented_vector_text(self, run):
        """Lay out a vector run whose glyphs turn by the orientation as it advances along the escapement.

        Each glyph sits at a whole pixel: its 28.4 cell origin from the
        reference point's 28.4 device position, rounded. TA_UPDATECP moves
        the 28.4 position by the run's advance; the logical current position
        is the device pixel it lies in.
        """
        request, face, characters, glyph_indices = run.request, run.face, run.characters, run.glyph_indices
        advances, vertical_advances, alignment = run.advances, run.vertical_advances, run.alignment
        text_state = self.state.text_state
        opaque = self.state.opaque_background
        sx, sy = self.mapping.linear_scale
        transform, compatible = self.vector_transform()
        font = self.fonts.layout_font(
            request,
            face,
            (abs(sx), abs(sy)),
            characters=characters,
            advanced=transform or False,
            aspect=self.font_aspect(request, face),
            compatible=compatible,
        )
        strike = font.primary
        raw = bool(vertical_advances or text_state.character_extra)
        glyphs = run_glyphs(strike, characters, glyph_indices, self.max_bitmap_pixels, raw=raw)
        # Spacing and explicit advances scale as for upright text, through
        # the layout's scale (logical units under GM_ADVANCED, otherwise the
        # smaller axis's scale).
        scale = 1 if transform else min(abs(Fraction(sx)), abs(Fraction(sy)))
        similar = similarity(transform) if transform else None
        if similar is not None:
            # A run laid out at the device scale spaces by it too.
            scale = similar[0]
        extra = self.character_extra(face, advances)
        steps = spacing = None
        if advances:
            steps = [(value + extra) * scale * 16 for value in advances]
        else:
            count, justified = text_state.justification
            spacing = glyph_spaces(
                [glyph.advance * 16 for glyph in glyphs],
                break_places(font, characters, glyph_indices),
                round_half_away(extra * scale * 16),
                count,
                round_half_away(justified * scale * 16),
            )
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
        extents = tuple(round_away(float32(pen * inverse)) for pen in pens)
        box = strike.oriented_box(
            widths, centres, (run.fixed_origin[0] + dx, run.fixed_origin[1] + dy), paired=rises is not None
        )
        # GetTextExtentExPoint reports the cells' spans in logical units:
        # over a logical unit's device length along the glyph baseline and
        # along its vertical, whatever transform or stretch maps the run.
        low, high, top, bottom = strike.oriented_cells(widths, centres)
        size = tuple(
            round_away(float32(float32(span) * float32(1 / (16 * float(scale) * float(unit)))))
            for span, unit in zip((high - low, top - bottom), strike.oriented_units(), strict=True)
        )
        background = box if opaque else None
        # Glyphs turned by right angles draw only within the run's whole-pixel box.
        clip = box[0] + box[2] if all(isinstance(value, int) for corner in box for value in corner) else None
        x, y = run.fixed_origin
        placed, decorations, clipped = [], [], {}
        rules = strike.oriented_rules(widths) if strike.rules else ()
        for index, (glyph, (dx, dy)) in enumerate(zip(glyphs, origins, strict=True)):
            left, top = (x + dx + 8) >> 4, (y + dy + 8) >> 4
            if clip is not None:
                # The copies of one glyph stay one object, which is drawn once in a place.
                glyph = clipped.setdefault(id(glyph), glyph.changed(clip=clip))
            placed.append((left, top, glyph))
            # Each glyph carries its own rules from its pixel origin.
            for (rx, ry), along, across in rules[index] if rules else ():
                decorations.append(parallelogram(left * 16 + rx, top * 16 + ry, along, across))
        decorations = tuple(decorations)
        if not alignment.updates:
            return TextLayout(tuple(placed), background, decorations=decorations, extents=extents, size=size)
        end = x + advance[0], y + advance[1]
        position = self.mapping.text_end(end)
        return TextLayout(
            tuple(placed),
            background,
            decorations=decorations,
            position=position,
            fixed_position=end,
            extents=extents,
            size=size,
        )

    def _transformed_text(self, run):
        """Realize and place a run from its 28.4 origin through its full notional-to-device matrix.

        See ``text_transform``.
        """
        request, face, alignment, explicit = run.request, run.face, run.alignment, bool(run.advances)
        if not self._glyphs_realize(request, face):
            raise UnrealizedFont("The driver cannot realize the turned font")
        stand_ins = self._stand_in_letters(request, face, run.characters) if run.glyph_indices is None else {}
        request, linear, em_width, notional_matrix = self._glyph_frame(request, face)
        font = self._transformed_font(request, face, notional_matrix)
        letters = self._letters(run, font, stand_ins)
        matrix, upem = font.matrix, face.units_per_em
        # The device baseline is the realized font's x axis.
        along = (font.advance_matrix or matrix)[::2]
        direction = font.unit(*along)
        unit, logical_length = logical_unit(along, linear, direction)
        baseline = *direction, logical_scale(unit)
        if font.advance_matrix is not None and not self._compatible_text():
            # GDI turns the escapement's own unit vector into the device.
            turned = escapement_unit(request.escapement, self._linear_transform())
            if turned is not None:
                baseline = turned[:2] + baseline[2:]
        up = font.unit(*matrix[1::2])
        side = *up, logical_scale(logical_unit(matrix[1::2], linear, up)[0])
        scale = baseline[2]
        extra = round_half_away(float32(self.character_extra(face, run.advances) * scale))
        spaces = self._letter_spaces(run, font, letters, stand_ins, extra, scale)
        rotating = bool(matrix[1] or matrix[2] or request.escapement % 3600)
        placing = {"advances": run.advances, "baseline": baseline, "spaces": spaces}
        if not explicit:
            # Glyph indexes go by the letters' own device advances too, not whole logical units.
            whole, indices = run.whole_advances, run.glyph_indices is not None
            placing |= own_advances(
                font,
                letters,
                spaces,
                baseline,
                unit,
                logical_length,
                rotating=rotating,
                extra=extra,
                whole=whole,
                indices=indices,
            )
        placed = place_run(
            font,
            letters,
            run.fixed_origin,
            alignment,
            vertical_advances=run.vertical_advances,
            side=side,
            measuring=self.measuring,
            max_pixels=self.max_bitmap_pixels,
            **placing,
        )

        def pixels(points):
            return tuple((Fraction(x, 16), Fraction(y, 16)) for x, y in points)

        # The glyphs show only within the run's box.
        cell = drawn_area(font, placed, letters, explicit=True)
        a, b, c, d = matrix
        baseline_axis = 0 if not (b or c) else 1 if not (a or d) else None
        # Another face's glyphs may be taller than the run's cell, and show whole, as upright.
        glyphs, linked = placed.glyphs, ()
        if stand_ins:
            if self.fonts.named_links:
                glyphs = tops_aligned(glyphs, letters, font)
            linked = [glyph for glyph, (drawn, _) in zip(glyphs, letters, strict=True) if drawn is not font]
        glyphs = self._cut(glyphs, glyphs, pixels(cell), baseline_axis, linked)
        background = None
        if self.state.opaque_background:
            if self.measuring and (explicit or not extra):
                logical = {} if explicit or not rotating else {"scale": scale, "spacing": sum(spaces)}
                # Text that the language pack lays out has a box of its steps alone.
                direct = run.whole_advances or bool(self.state.text_state.character_extra)
                cell = recorded_area(font, placed, letters, explicit=explicit and direct, **logical)
            elif not (explicit or extra or self._covers_ink(run, letters)):
                cell = drawn_area(font, placed, letters, explicit=False)
            if linked and self.fonts.named_links:
                cell = paper_of_links(cell, letters, font, level=baseline_axis is not None)
            background = pixels(cell)
        rules = (face.underline_metrics, request.underline), (face.strikeout_metrics, request.strikeout)
        decorations = decoration_areas(
            font,
            placed,
            [metrics for metrics, on in rules if on],
            # A run that only scales, by its own widths, is decorated to a whole pixel.
            whole=not explicit and not rotating,
            paired=letters if run.vertical_advances or font.advance_matrix is not None else (),
        )
        position = fixed_position = None
        if alignment.updates:
            fixed_position = tuple(map(add, run.fixed_origin, alignment.onward(placed.advance)))
            position = self.mapping.text_end(fixed_position)

        # Logical extents take the em width as realized in 28.4 device units
        # along the device baseline, converted back to logical units.
        def extent_em(drawn):
            column = (drawn.advance_matrix or drawn.matrix)[::2]
            length = math.hypot(*map(float, column)) * drawn.units_per_em
            if not length or not logical_length:
                return abs(em_width)
            return Fraction(round_half_away(Fraction(length) * 16), 16) * Fraction(logical_length)

        glyph_scale, length = scale, None
        if font.advance_matrix is not None:
            reaches, length = escapement_extents(font, letters, baseline, spaces)
            extents = [math.floor(Fraction(reach) / Fraction(scale) + Fraction(1, 2)) for reach in reaches]
            # Widths follow the glyphs' own baseline, not the escapement.
            glyph_scale = math.hypot(float(a), float(c)) * 16 * upem / float(em_width)
        else:
            if b or c:  # Upside down a run is as long as its last extent, like a level one.
                length = run_length(font, letters, spaces)
            # A scale-only run in GM_ADVANCED takes its extents from the em it asks for, others, and those on
            # the pages in metric units or under a right-to-left layout, from the font driver.
            driven = rotating or self._compatible_text() or self._upward_page() or self.mapping.rtl
            extents = logical_extents(letters, spaces, scale, em=None if driven else extent_em, rotating=rotating)
        widths = tuple(
            Fraction(drawn.glyph_advance(index, bold=not rotating)[0] + (16 if rotating and drawn.widened else 0))
            / Fraction(glyph_scale)
            for drawn, index in letters
        )
        # GM_COMPATIBLE converts the cell by the page's y scale, however the font turns.
        paged = self.mapping.graphics_mode != GM_ADVANCED and not self.mapping.rotated
        frame, upright = font.frame(), Fraction(16 * abs(linear[3]) if paged else side[2] or 1)
        size = None
        if length is not None:
            lengths = length / Fraction(glyph_scale), (frame.ascent + frame.descent) / upright
            size = tuple(map(round_half_away, lengths))
        return TextLayout(
            glyphs,
            background,
            position,
            tuple(map(pixels, decorations)),
            fixed_position,
            tuple(extents),
            widths=widths,
            size=size,
            cell=(frame.ascent / upright, frame.descent / upright),
        )

    def _letters(self, run, font, stand_ins):
        """The font and glyph index that draw each letter of a run; ``font`` draws those that ``stand_ins`` don't."""
        if run.glyph_indices is not None:
            return [(font, index) for index in run.glyph_indices]
        return [
            stand_ins.get(character) or (font, character_glyph(run.face, character, self.fonts.missing_glyph))
            for character in run.characters
        ]

    def _letter_spaces(self, run, font, letters, stand_ins, extra, scale):
        """The 28.4 lengths that character extra and justification add after each letter."""
        if run.advances:
            # Explicit advances take no break extra.
            return [extra] * len(letters)
        count, justified = self.state.text_state.justification
        code = run.face.break_character
        space = stand_ins.get(chr(code)) or (font, run.face.cmap.get(code))
        return glyph_spaces(
            [drawn.glyph_advance(index)[0] for drawn, index in letters],
            [bool(index) and index == space[1] and drawn is space[0] for drawn, index in letters],
            extra,
            count,
            round_half_away(float32(justified * scale)),
        )

    def _covers_ink(self, run, letters):
        """Whether the cell of a run without explicit advances widens over protruding ink, as upright.

        It does for a text of one item, and in vertical faces of PostScript outlines.
        """
        characters, face = run.characters, run.face
        return characters is not None and (
            is_one_item(characters)
            or face.turned is not None
            and (not face.truetype or any(drawn.slanted_ink(index) for drawn, index in letters))
        )

    def _stand_in_letters(self, request, face, characters):
        """The font and glyph index of each character that another face draws for ``face``; see ``_stand_ins``."""
        letters, fonts = {}, {}
        for character, (stand_in, asked) in self._stand_ins(request, face, characters).items():
            if id(stand_in) not in fonts:
                framed, _, _, notional_matrix = self._glyph_frame(asked, stand_in)
                fonts[id(stand_in)] = self._transformed_font(framed, stand_in, notional_matrix)
            letters[character] = fonts[id(stand_in)], stand_in.cmap[ord(character)]
        return letters

    def _transformed_font(self, request, face, notional_matrix):
        """The face as the font driver realizes it for ``_glyph_frame``'s request and matrix."""
        orientation = self._glyph_angle(request)
        advance_matrix = (
            notional_matrix(request.escapement, text_rotation) if orientation != request.escapement else None
        )
        matrix, enlargement, blank = driver_matrix(
            without_traces(notional_matrix(orientation)), face.units_per_em, postscript=not face.truetype
        )
        if advance_matrix and enlargement != 1:
            advance_matrix = tuple(value * enlargement for value in advance_matrix)
        unit_matrix = None
        if not self._compatible_text() and enlargement == 1 and not blank and all(matrix):
            unit_matrix = self._driver_transform(request, face, orientation)
        return face.through(
            matrix,
            quality=request.quality,
            advance_matrix=advance_matrix,
            unit_matrix=unit_matrix,
            reversed_escapement=advance_matrix is not None and (request.escapement - orientation) % 3600 == 1800,
            synthetic_bold=face.emboldened(request.weight),
            synthetic_italic=bool(request.italic) and not face.italic,
            blank=blank,
            # The table is not asked about a cell that hangs upside down, nor about its em; see ``_logical_em``.
            proportional=request.height > 0 and matrix[3] > 0,
        )
