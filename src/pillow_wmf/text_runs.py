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
from .complex_text import lacks_letters, leaves_signs
from .constants import (
    ETO_GLYPH_INDEX,
    ETO_IGNORELANGUAGE,
    ETO_NUMERICSLOCAL,
    ETO_PDY,
    ETO_RTLREADING,
    GM_ADVANCED,
)
from .face_metrics import character_glyph
from .font_scaler import driver_matrix, fix
from .freetype_face import UnrealizedFont
from .mapping import round_half_away, rounded
from .numeric import float32, half_away, round_away
from .text_encoding import COMPLEX, DIGIT, NEUTRAL, language_flags, mixes_pages, single_byte_characters
from .text_layout import TextAlignment, TextLayout, shown_within
from .text_math import glyph_spaces, text_rotation
from .text_placement import break_places, layout_text, parallelogram, run_glyphs
from .text_realization import TextRealization
from .text_transform import (
    baseline_vector,
    decoration_areas,
    escapement_extents,
    escapement_unit,
    logical_extents,
    mirrored_advances,
    opaque_area,
    place_run,
    run_length,
    turned_advances,
)
from .turned_runs import paired_turn, reflected_run, transformed_run
from .vector_font import axis_scales, similarity


def substitutes_latin(face):
    """Whether the language pack draws western text of ``face`` as glyphs: its GSUB table has a Latin script."""
    return face.outline and "latn" in face.substituted_scripts


def _spaceless(face):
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
        every run. So does a face that substitutes Latin glyphs, unless its
        advances are whole pixels, as those of Windows' own text fonts are,
        and any other outline face with a run that has characters it lacks, or
        signs that Windows draws in a font of its own.
        The language pack reads the run right to left exactly when the DC's
        mirroring and the reading order differ.
        """
        if (
            not characters
            or options & (ETO_GLYPH_INDEX | ETO_IGNORELANGUAGE | ETO_PDY)
            or self.state.text_state.character_extra
        ):
            return False, False
        if self.plain_face is not None:
            return False, False
        reading = bool(options & ETO_RTLREADING or self.alignment.reading)
        tested = (
            COMPLEX | (DIGIT if options & ETO_NUMERICSLOCAL else 0) | (NEUTRAL if reading != self.mapping.rtl else 0)
        )
        flags = (language_flags(character) for character in characters)
        if (
            any(COMPLEX if flag is None else flag & tested for flag in flags)
            or _spaceless(face)
            or (substitutes_latin(face) and not face.whole_advances and face.turned is None)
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
        font = self.fonts.layout_font(
            request,
            face,
            font_scale,
            characters=characters,
            advanced=transform
            or (self.mapping.graphics_mode == GM_ADVANCED and not (face.vector and self._compatible_text())),
            aspect=self.font_aspect(request, face),
            compatible=compatible,
            reflect=reflection,
        )
        signs = self._font_signs() if face.outline else (1, 1)
        flipped = signs != (1, 1)
        # Reflected glyphs, outlines of a size that wraps and glyphs on their side can leave the run's cell.
        bounded = (
            flipped
            or reflection is not None
            or font.primary.outlines is not None
            or (face.turned is not None and face.truetype)
        )
        ansi_page = font_codepage(None, self.fonts.ansi_codepage)
        lay = partial(
            layout_text,
            font,
            x=origin[0],
            y=origin[1],
            alignment=run.alignment,
            opaque=self.state.opaque_background or bounded,
            max_pixels=self.max_bitmap_pixels,
            scale=along,
            extra=self.character_extra(face, run.advances),
            justification=self.state.text_state.justification,
            escapement=request.escapement,
            vertical_advances=run.vertical_advances,
            vertical_scale=across,
            language_pack=language_pack,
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
            whole_advances=face.whole_advances,
            ansi_run=characters is None or set(characters) <= single_byte_characters(ansi_page),
            mixed_run=characters is not None and mixes_pages(characters, ansi_page),
            covers_ink=face.turned is not None,
            coded=run.coded,
        )
        layout = lay(
            characters=characters,
            advances=run.advances,
            glyph_indices=run.glyph_indices,
        )
        if language_pack and not part and run.glyph_indices is None:
            layout = _opened_by_space(layout, lay, font, characters, run.advances, along)
        if run.turns == 0:
            # A reflected page draws raster text upright, but its cell as a turned run's.
            layout = transformed_run(layout, font.primary.bold, 0, *origin)
            if reflection is not None:
                layout = reflected_run(layout, reflection, *origin)
        if reflection is not None:
            # The glyphs show only within the run's box.
            return replace(
                layout,
                glyphs=shown_within(layout.glyphs, (), layout.background, 0),
                background=layout.background if self.state.opaque_background else None,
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
            background=layout.background if self.state.opaque_background else None,
        )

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
            if not alignment.moves:
                return layout
            position = (Fraction(sum(steps), 16) for steps in zip(fixed_origin, alignment.onward(end), strict=True))
            return replace(layout, position=tuple(position))
        # Each glyph's pixel rounds half up on the device: where the run goes back along its axis, that is half down
        # along the run.
        axis, back = turns % 2, turns in (1, 2)
        beyond = fixed_origin[axis] - origin[axis] * 16
        precise_origin = origin[0] + Fraction(-beyond - 1 if back else beyond, 16), origin[1]
        lay = partial(
            layout_text,
            font,
            x=origin[0],
            y=origin[1],
            alignment=alignment,
            opaque=self.state.opaque_background,
            precise_origin=precise_origin,
            reflected=True,
            max_pixels=self.max_bitmap_pixels,
            scale=along,
            extra=self.character_extra(face, run.advances),
            justification=self.state.text_state.justification,
            language_pack=language_pack,
            # So does a run turned to read down the device.
            extra_pixel_after=turns == 3,
        )
        layout = lay(
            characters=characters,
            advances=advances,
            glyph_indices=glyph_indices,
        )
        if language_pack and glyph_indices is None:
            layout = _opened_by_space(layout, lay, font, characters, advances, along)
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
        box = strike.oriented_box(widths, centres, (run.fixed_origin[0] + dx, run.fixed_origin[1] + dy))
        # GetTextExtentExPoint reports the cells' spans in logical units:
        # over a logical unit's device length along the glyph baseline and
        # along its vertical, whatever transform or stretch maps the run.
        low, high, top, bottom = strike.oriented_cells(widths, centres, bold=False)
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
                glyph = clipped.setdefault(id(glyph), replace(glyph, clip=clip))
            placed.append((left + glyph.bearing[0], top + glyph.bearing[1], glyph))
            # Each glyph carries its own rules from its pixel origin.
            for (rx, ry), along, across in rules[index] if rules else ():
                decorations.append(parallelogram(left * 16 + rx, top * 16 + ry, along, across))
        decorations = tuple(decorations)
        if not alignment.moves:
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
        request, face, characters, glyph_indices = run.request, run.face, run.characters, run.glyph_indices
        advances, vertical_advances, alignment = run.advances, run.vertical_advances, run.alignment
        text_state = self.state.text_state
        explicit_advances = bool(advances)
        compatible = self._compatible_text()
        upem = face.units_per_em
        if not self._glyphs_realize(request, face):
            raise UnrealizedFont("The driver cannot realize the turned font")
        stand_ins = self._stand_in_letters(request, face, characters) if glyph_indices is None else {}
        request, (m11, m12, m21, m22), em_width, notional_matrix = self._glyph_frame(request, face)
        font = self._transformed_font(request, face, notional_matrix)
        matrix, advance_matrix = font.matrix, font.advance_matrix
        if glyph_indices is None:
            letters = [
                stand_ins.get(character) or (font, character_glyph(face, character, self.fonts.missing_glyph))
                for character in characters
            ]
        else:
            letters = [(font, index) for index in glyph_indices]
        for drawn, index in letters:
            if drawn is font:
                face.check_outline(index if 0 <= index < len(face.design_advances) else 0)
        # The device baseline is the realized font's x axis; a logical unit
        # along it spans 1 / |W^-1 d| device units for its unit vector d.
        determinant = float(m11 * m22 - m12 * m21)

        def logical_unit(column_x, column_y):
            """The device image of a logical unit along a column of the font's matrix, and the unit's inverse length."""
            device_em = math.hypot(float(column_x), float(column_y)) * upem
            if not device_em or not determinant:
                return (1.0, 0.0), 1.0
            dx, dy = float(column_x) * upem / device_em, float(column_y) * upem / device_em
            length = math.hypot(
                (float(m22) * dx - float(m21) * dy) / determinant, (float(m11) * dy - float(m12) * dx) / determinant
            )
            return (dx / length, dy / length), length

        world_baseline, logical_length = logical_unit((advance_matrix or matrix)[0], (advance_matrix or matrix)[2])
        baseline = baseline_vector(advance_matrix or matrix, world_baseline)
        if advance_matrix is not None and not compatible:
            # GDI turns the escapement's own unit vector into the device.
            unit = escapement_unit(request.escapement, self._linear_transform())
            if unit is not None:
                baseline = unit[:2] + baseline[2:]
        side = baseline_vector((matrix[1], 0, matrix[3], 0), logical_unit(matrix[1], matrix[3])[0])
        scale = baseline[2]
        extra = round_half_away(float32(self.character_extra(face, advances) * scale))
        if explicit_advances:
            # Explicit advances take no break extra.
            spaces = [extra] * len(letters)
        else:
            count, justified = text_state.justification
            space = stand_ins.get(chr(face.break_character)) or (font, face.cmap.get(face.break_character))
            spaces = glyph_spaces(
                [drawn.glyph_advance(index)[0] for drawn, index in letters],
                [bool(index) and index == space[1] and drawn is space[0] for drawn, index in letters],
                extra,
                count,
                round_half_away(float32(justified * scale)),
            )
        rotating = bool(matrix[1] or matrix[2] or request.escapement % 3600)

        # Logical extents take the em width as realized in 28.4 device units
        # along the device baseline, converted back to logical units.
        def extent_em(drawn):
            column = drawn.advance_matrix or drawn.matrix
            length = math.hypot(float(column[0]), float(column[2])) * drawn.units_per_em
            if not length or not determinant:
                return abs(em_width)
            return Fraction(round_half_away(Fraction(length) * 16), 16) * Fraction(logical_length)

        apart, steps = spaces, baseline
        indexed = glyph_indices is not None and not advances
        # Glyph indexes, character extra and faces that go by whole pixels when level go by the letters' own device
        # advances, not whole logical units.
        measured = rotating and not advances and bool(extra or indexed or face.whole_advances)
        if measured:
            steps = *baseline[:2], 1.0
        if not advances and rotating and advance_matrix is None:
            if measured:
                advances = (0,) * len(letters)
                own = (drawn.advance_length(index) for drawn, index in letters)
                apart = [advance + space for advance, space in zip(own, spaces, strict=True)]
            else:
                advances, apart = turned_advances(letters, spaces, scale), None
        # A run that only scales, by its own widths, is decorated to a whole pixel.
        whole = not advances and not rotating
        if whole:
            unrounded = face.whole_advances or indexed
            advances, apart = mirrored_advances(letters, spaces, math.hypot(*world_baseline), unrounded)
        placed = place_run(
            font,
            letters,
            run.fixed_origin,
            alignment,
            advances=advances,
            vertical_advances=vertical_advances,
            baseline=steps,
            side=side,
            spaces=apart,
            # Windows rounds where the letters of a run with character extra start, and cuts where others do.
            start_rounding=(half_away if extra else int) if measured else None,
            max_pixels=self.max_bitmap_pixels,
        )

        def pixels(points):
            return tuple((Fraction(x, 16), Fraction(y, 16)) for x, y in points)

        protruding = characters is not None and (
            set(characters) <= single_byte_characters(font_codepage(None, self.fonts.ansi_codepage))
            or self._language_pack(run.options, characters, face)[0]
            or face.turned is not None
            and (not face.truetype or any(drawn.slanted_ink(index) for drawn, index in letters))
        )
        glyphs = placed.glyphs
        # The glyphs show only within the run's box.
        spacing = sum(spaces)
        stretched = bool(extra) and not explicit_advances
        cell = pixels(opaque_area(font, placed, letters, explicit=True, drawn=True, spacing=spacing))
        a, b, c, d = matrix
        baseline_axis = 0 if not (b or c) else 1 if not (a or d) else None
        # Another face's glyphs may be taller than the run's cell, and show whole, as upright.
        linked = [glyph for glyph, (drawn, _) in zip(glyphs, letters, strict=True) if drawn is not font]
        glyphs = shown_within(glyphs, glyphs, cell, baseline_axis, linked)
        background = (
            pixels(
                opaque_area(
                    font,
                    placed,
                    letters,
                    # As upright, the cell widens over protruding ink with explicit advances, for characters that the
                    # ANSI code page holds or the language pack draws, and in vertical faces of PostScript outlines.
                    explicit=stretched
                    or (
                        explicit_advances and face.whole_advances if self.measuring else explicit_advances or protruding
                    ),
                    drawn=not self.measuring or stretched,
                    recorded_scale=scale
                    if self.measuring and not explicit_advances and rotating and not stretched
                    else None,
                    spacing=spacing,
                )
            )
            if self.state.opaque_background
            else None
        )
        metrics = [
            m
            for m, on in ((face.underline_metrics, request.underline), (face.strikeout_metrics, request.strikeout))
            if on
        ]
        paired = letters if vertical_advances or advance_matrix is not None else ()
        decorations = tuple(
            pixels(area) for area in decoration_areas(font, placed, metrics, whole=whole, paired=paired)
        )
        position = fixed_position = None
        if alignment.moves:
            fixed_position = tuple(map(add, run.fixed_origin, alignment.onward(placed.advance)))
            position = self.mapping.text_end(fixed_position)
        reaches = length = None
        if advance_matrix is not None:
            reaches, length = escapement_extents(font, letters, baseline, spaces)
        elif matrix[1] or matrix[2]:  # Upside down a run is as long as its last extent, like a level one.
            length = run_length(font, letters, spaces)
        if reaches is not None:
            extents = [math.floor(Fraction(reach) / Fraction(scale) + Fraction(1, 2)) for reach in reaches]
        else:
            # A scale-only run in GM_ADVANCED takes its extents from the em it asks for, others, and those on
            # the pages in metric units or under a right-to-left layout, from the font driver.
            em = None if rotating or compatible or self._upward_page() or self.mapping.rtl else extent_em
            extents = logical_extents(letters, spaces, scale, em=em, rotating=rotating)
        glyph_scale = scale
        if advance_matrix is not None:
            # Widths follow the glyphs' own baseline, not the escapement.
            glyph_scale = math.hypot(float(matrix[0]), float(matrix[2])) * 16 * upem / float(em_width)
        widths = tuple(
            Fraction(drawn.glyph_advance(index, bold=not rotating)[0] + (16 if rotating and drawn.widened else 0))
            / Fraction(glyph_scale)
            for drawn, index in letters
        )
        # GM_COMPATIBLE converts the cell by the page's y scale, however the font turns.
        paged = self.mapping.graphics_mode != GM_ADVANCED and not self.mapping.rotated
        frame, upright = font.frame(), Fraction(16 * abs(m22) if paged else side[2] or 1)
        size = None
        if length is not None:
            lengths = length / Fraction(glyph_scale), (frame.ascent + frame.descent) / upright
            size = tuple(map(round_half_away, lengths))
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

    def _stand_in_letters(self, request, face, characters):
        """The font and glyph index of each character that another face draws for ``face``; see ``_stand_ins``."""
        letters, fonts = {}, {}
        for character, (stand_in, asked) in self._stand_ins(request, face, characters).items():
            if id(stand_in) not in fonts:
                framed, _, _, notional_matrix = self._glyph_frame(asked, stand_in)
                fonts[id(stand_in)] = self._transformed_font(framed, stand_in, notional_matrix)
            index = stand_in.cmap[ord(character)]
            stand_in.check_outline(index)
            letters[character] = fonts[id(stand_in)], index
        return letters

    def _transformed_font(self, request, face, notional_matrix):
        """The face as the font driver realizes it for ``_glyph_frame``'s request and matrix."""
        compatible = self._compatible_text()
        upem = face.units_per_em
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
