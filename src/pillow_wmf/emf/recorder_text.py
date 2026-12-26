"""The EMF records of text."""

import struct
from dataclasses import replace
from fractions import Fraction
from statistics import median

from ..budget import recalling
from ..constants import (
    BS_SOLID,
    ETO_CLIPPED,
    ETO_GLYPH_INDEX,
    ETO_IGNORELANGUAGE,
    ETO_OPAQUE,
    ETO_PDY,
    GM_ADVANCED,
    GM_COMPATIBLE,
    MM_ANISOTROPIC,
    NULL_PEN,
    R2_COPYPEN,
    STOCK_OBJECT,
    TA_UPDATECP,
    TRANSPARENT,
)
from ..gdi import Call
from ..mapping import Mapping
from ..numeric import float32
from ..objects import EncodedText, GlyphIndices, UnicodeText
from ..raster import RasterContext
from ..world import multiply
from . import fixed, text, variable
from .objects import FONT_EXTENSION, log_font
from .recorder_base import RecorderBase
from .recorder_bounds import box_around, clipped_box, common_box, pixel_at, pixels_within, united
from .recorder_fineness import coarser, coarser_text, refined_point
from .recorder_paths import follow_text
from .recorder_state import EMPTY_BOX, RecordingState, Rect
from .recorder_state_records import written_reading
from .text_fitting import distances, fitted_advances, resized, strays

SIXTEENTHS = 16
ASTRAY = (
    1.5  # How many pixels away a replay may put a letter or an edge of the background before it is written otherwise.
)


class Texts(RecorderBase):
    """Records text with the advances that its fonts give it."""

    def _record_text_out(self, a, state, records):
        self._record_ext_text_out({**a, "options": 0, "rectangle": None, "advances": ()}, state, records)

    def _text_scales(self, state: RecordingState) -> tuple[float, float]:
        """A GM_COMPATIBLE record's font transform: 0.01 mm per logical unit on the reference device."""
        if self._font_xform is not None:
            if all(self._font_xform):
                return self._font_xform  # A played record keeps what it has.
        elif state.mapping.graphics_mode == GM_ADVANCED:
            return 0.0, 0.0
        # The page transform alone: a world transform left from GM_ADVANCED
        # still places the text but does not enter the scales.
        mapping = state.mapping
        rounded = self.scale_rounding
        sx, sy = (rounded(Fraction(v, w)) for w, v in zip(*mapping.extents, strict=True))
        if mapping.rtl:
            sx = -sx  # A mirrored DC's page runs leftward.
        (px, py), (mx, my) = self.device.pixels, self.device.millimetres
        if self._as_drawn:
            # Playback stretches letters by the ratio of the scales. A WMF's letters aren't stretched,
            # so the shape of the device's pixels, which aren't quite square, must not enter.
            py, my = px, mx
        across, down = rounded(rounded(sx * 100) * mx), rounded(rounded(sy * 100) * my)
        return rounded(Fraction(across) / px), rounded(Fraction(down) / py)

    def _text_record(self, state, x, y, units, options, rectangle, advances, bounds):
        data = b"".join(ord(unit).to_bytes(2, "little") for unit in units)
        data += bytes(-len(data) % 4)
        # A font of no size, or of one past any range, gives no advances.
        dx_offset = 0x4C + len(data) if advances or not units else 0
        data += b"".join(struct.pack("<i", value) for value in advances)
        return text.ExtTextOutW(
            bounds or EMPTY_BOX,
            state.mapping.graphics_mode if self._font_xform is None else GM_COMPATIBLE,
            *self._text_scales(state),
            x,
            y,
            len(units),
            0x4C,
            options,
            tuple(rectangle) if options & (ETO_OPAQUE | ETO_CLIPPED) else EMPTY_BOX,
            dx_offset,
            data,
        )

    def _own_page(self, state, a):
        """The state and arguments of a text on the page as the WMF has it, whose units GDI rounds some widths to."""
        fineness = state.mapping.fineness
        if fineness == 1:
            return state, a
        made = not state.font_index & STOCK_OBJECT
        texts, current = coarser_text(state.text_state, fineness, font=made), state.current
        if current.logical is not None:
            current = replace(current, logical=coarser(current.logical, fineness))
        page = replace(state.mapping, fineness=1)
        a = a | {key: a[key] // fineness for key in ("x", "y")}
        a |= {key: coarser(a[key], fineness) for key in ("rectangle", "advances") if a.get(key)}
        return replace(state.snapshot(), mapping=page, text_state=texts, current=current), a

    def _played_world(self, state):
        """The world transform that playback puts the page in, from the extents that are written, or None if it can't.

        That of a page that is stretched to undo what the frame does can be a last bit away from the page's own, which
        moves words that are read from the right by a pixel.
        """
        mapping = state.mapping
        if self._stretched(state):
            window, viewport = self._written_extents(state)
            origin = mapping.origin
            mapping = replace(
                mapping, window_extent=window, viewport_extent=viewport, window_origin=origin, fineness=1, pixel=(1, 1)
            )
        return multiply(tuple(map(float32, mapping.device_world)), self.played)

    def _as_replayed(self, state, a, drawn, units, advances, *, letters=False):
        """The options and advances with which a replay, which is in GM_ADVANCED, places the letters as they are
        ``drawn``, or only the ``letters`` and not the background, and its layout, if it is known."""
        given = a.get("options", 0)
        packed = self._text_context(state).language_pack_draws(a)
        pixels = float(max(map(abs, state.mapping.linear_scale)))
        world = self._played_world(state)
        if not pixels or world is None:
            return given, advances, None
        # Playback has the page in its world transform, no layout, and no record of the extra spacing.
        alignment, options = written_reading(state, given)
        lettering = replace(state.text_state, alignment=alignment, character_extra=0)
        mapping = Mapping.pixels(world=world, graphics_mode=GM_ADVANCED, device=state.mapping.device)
        context = RasterContext.measuring(
            replace(state.snapshot(), path=None, recording_path=False, mapping=mapping, text_state=lettering),
            fonts=self.fonts,
        )
        context.set_font_xform(*self._text_scales(state))
        a = a | {"text": UnicodeText(units), "options": options, "advances": advances}

        def replayed(more=0):
            def replay(advances):
                return context.prepare_text(a | {"options": options | more, "advances": advances}, cutting=False)[0]

            step = 2 if options & ETO_PDY else 1
            # Larger units may have to do on the first try, after which the page is made finer.
            near = 1 if state.mapping.fineness == 1 and pixels > 1 else 0
            return given | more, *fitted_advances(
                drawn, replay, advances, pixels, step=step, near=near, letters=letters
            )

        packed_again = context.language_pack_draws(a) and not packed
        found = replayed(ETO_IGNORELANGUAGE if packed_again else 0)
        if packed_again and distances(drawn, found[2]) is None:
            # On a turned line a font may show control characters that only the language pack leaves out.
            other = replayed()
            if distances(drawn, other[2]) is not None:
                found = other
        return found

    def _on_plain_page(self, state, a, drawn, units, advances, missed):
        """The records of a text on a page that isn't turned over, if that has its letters nearer to where they are
        ``drawn`` than ``missed``.

        GDI turns no letters over with the page, but a replay has the page in its world transform. There a font
        without outlines gives way to another, and so it does with an angle, by which GDI doesn't turn it. What has no
        size, as control characters and the slant of a background, then lies on the other side.
        """
        mapping, texts = state.mapping, state.text_state
        if mapping.rotated or state.recording_path:
            return None
        font = texts.font
        turned = min(mapping.linear_scale) < 0 or mapping.rtl
        alignment, options = written_reading(state, a.get("options", 0))
        updates, alignment = alignment & TA_UPDATECP, alignment & ~TA_UPDATECP
        x, y = state.position if updates else (a["x"], a["y"])
        place = mapping.device_point(x, y)
        window, viewport = (tuple(map(abs, extent)) for extent in mapping.extents)
        plain = replace(
            mapping,
            mode=MM_ANISOTROPIC,
            window_extent=window,
            window_origin=(0, 0),
            viewport_extent=viewport,
            viewport_origin=place,
            layout=0,
            fineness=1,
            pixel=(1, 1),
            unsquared=False,
            metric=False,
        )
        fonts = [font]
        if font is not None and (font.escapement or font.orientation):
            fonts.append(replace(font, escapement=0, orientation=0))
            if turned:
                fonts.append(replace(font, escapement=-font.escapement, orientation=-font.orientation))
        # The rectangle is written by its pixels, which another origin or direction of the page could move.
        cut, filled = options & ETO_CLIPPED, options & ETO_OPAQUE
        options &= ~(ETO_CLIPPED | ETO_OPAQUE)
        content = a | {"x": 0, "y": 0, "options": options, "rectangle": None}
        # Another page isn't worth a single pixel, nor is one on which the letters lie far off as well.
        best, missed = None, min(missed / 2, 5 * ASTRAY)
        for request in fonts:
            other = replace(state.snapshot(), mapping=plain)
            other.text_state = replace(texts, alignment=alignment, font=request)
            found = self._as_replayed(other, content, drawn, units, advances, letters=True)
            misses = distances(drawn, found[2], blank=False) if found[2] is not None else None
            if misses:
                # What most letters miss, as by another alignment, the page makes up for.
                across, down = (round(median(column)) for column in zip(*misses, strict=True))
                if across or down:
                    x, y = place
                    other.mapping = replace(plain, viewport_origin=(x - across, y - down))
                    found = self._as_replayed(other, content, drawn, units, advances, letters=True)
            astray = strays(drawn, found[2], ends=False)
            if astray < missed:
                best, missed = (other, *found), astray
            if missed <= ASTRAY:
                break
        if best is None:
            return None
        other, options, advances, layout = best
        apart = strays(drawn, layout) > ASTRAY  # The background and the lines, which are then written as polygons.
        if apart:
            other.background_mode = TRANSPARENT
            if drawn.decorations:
                request = replace(other.text_state.font, underline=False, strikeout=False)
                other.text_state = replace(other.text_state, font=request)
        window, viewport = self._written_extents(other)
        records = [fixed.SaveDC()]
        if mapping.rtl:
            records.append(fixed.SetLayout(0))
        records.append(fixed.SetMapMode(MM_ANISOTROPIC))
        if a.get("rectangle") is not None and (cut or filled):
            left, top, right, bottom = self._text_rectangle(state, a["rectangle"]) or (0, 0, -1, -1)
            corners = (left, top), (right + 1, top), (right + 1, bottom + 1), (left, bottom + 1)
            if cut:
                records += self._pixel_page(state)
                records.append(fixed.IntersectClipRect(*(value * SIXTEENTHS for value in corners[0] + corners[2])))
            if filled:
                records += self._filled(state, [corners], state.background)
        records += [
            fixed.SetWindowExtEx(*window),
            fixed.SetViewportExtEx(*viewport),
            fixed.SetWindowOrgEx(0, 0),
            fixed.SetViewportOrgEx(*other.mapping.viewport_origin),
            fixed.SetTextAlign(other.text_state.alignment),
        ]
        slot = None
        if other.text_state.font is not font:
            slot, state.file = state.file.slot_taken()
            made = log_font(other.text_state.font)
            records += variable.ExtCreateFontIndirectW(slot, made, FONT_EXTENSION), fixed.SelectObject(slot)
        written = self._text_record(other, 0, 0, units, options, None, advances, None)
        if apart:
            records.append(fixed.SetBkMode(TRANSPARENT))
            if drawn.background and state.opaque_background:
                records += self._filled(state, [drawn.background], state.background)
            records += [written, *self._filled(state, drawn.decorations, state.foreground)]
        else:
            records.append(written)
        records.append(fixed.RestoreDC(-1))
        if slot is not None:
            records.append(fixed.DeleteObject(slot))
            state.file = replace(state.file, free=(*state.file.free, slot))
        return records

    def _pixel_page(self, state):
        """The records of a page in sixteenths of the pixels of the device."""
        page = Mapping.pixels(device=self.device, surface_width=state.mapping.surface_width)
        window, viewport = self._written_extents(replace(state.snapshot(), mapping=page))
        return [
            fixed.SetWindowExtEx(*(size * SIXTEENTHS for size in window)),
            fixed.SetViewportExtEx(*viewport),
            fixed.SetWindowOrgEx(0, 0),
            fixed.SetViewportOrgEx(0, 0),
        ]

    def _filled(self, state, polygons, color):
        """The records that fill polygons, whose corners are in pixels of the device."""
        if not polygons:
            return []
        slot, file = state.file.slot_taken()
        state.file = replace(file, free=(*file.free, slot))
        corners = [tuple(tuple(round(value * SIXTEENTHS) for value in corner) for corner in each) for each in polygons]
        return [
            fixed.SaveDC(),
            *self._pixel_page(state),
            fixed.SetROP2(R2_COPYPEN),
            fixed.SelectObject(STOCK_OBJECT | NULL_PEN),
            fixed.CreateBrushIndirect(slot, BS_SOLID, color, 0),
            fixed.SelectObject(slot),
            *(variable.Polygon(EMPTY_BOX, each) for each in corners),
            fixed.RestoreDC(-1),
            fixed.DeleteObject(slot),
        ]

    def _text_rectangle(self, state, rectangle) -> Rect | None:
        """A text rectangle as the inclusive device box it fills."""
        return pixels_within(box_around(state.mapping.device_point(*point) for point in (rectangle[:2], rectangle[2:])))

    def _text_box(self, state, a, box) -> Rect | None:
        """The pixels of a text and its rectangle, of which ``box`` is what the text covers."""
        options, rectangle = a.get("options", 0), a.get("rectangle")
        bounds = None
        if box is not None:
            left, top = pixel_at(box[:2])
            bounds = (left, top, left + box[2] - box[0] - 1, top + box[3] - box[1] - 1)
        if options & ETO_CLIPPED and rectangle is not None:
            clip = self._text_rectangle(state, rectangle)
            bounds = common_box(bounds, clip) if bounds is not None and clip is not None else None
        if options & ETO_OPAQUE and rectangle is not None:
            bounds = united(bounds, self._text_rectangle(state, rectangle))
        return bounds

    def _record_poly_text_out(self, a, state, records):
        with recalling(self._recent):
            self._record_poly_text(a, state, records)

    def _record_poly_text(self, a, state, records):
        """Windows writes a text record for each, and gives the last the bounds of all.

        It writes the texts from a rejected one on too, which a replay draws, and
        has the language pack draw them. They are kept as they were drawn, unless
        it is ``as_windows``.
        """
        from ..text_preparation import accepted_texts

        accepted, bounds, written = list(accepted_texts(a["texts"])), None, []
        for index, given in enumerate(a["texts"] if self._as_windows else accepted):
            drawn = index < len(accepted)
            # One that is rejected has the measures of a plain text.
            plain = ETO_GLYPH_INDEX | (ETO_PDY if given.advances else 0)
            measured = vars(accepted[index] if drawn else replace(given, options=given.options & plain))
            options = a["texts"][index].options
            state.use_transform("ext_text_out")
            state.realize_font()
            context = self._text_context(state)
            if state.recording_path and drawn:
                follow_text(Call("ext_text_out", tuple(measured.items())), state, self._text_context)
            if not self._as_windows and context.language_pack_draws(measured | {"options": options}):
                options |= ETO_IGNORELANGUAGE
            units, advances, box, position, fixed_position, _ = context.measure_text(
                measured, as_windows=self._as_windows
            )
            if self._as_windows and isinstance(given.text, GlyphIndices) and not given.advances:
                # Windows takes the indices for characters here, and keeps their widths, not those that it draws.
                characters = measured | {"text": UnicodeText(units), "options": 0}
                advances = context.measure_text(characters, as_windows=True)[1]
            if options & ETO_PDY and len(advances) < 2 * len(units):
                advances += (0,) * len(units)  # Whatever Windows finds there.
            written.append((given.x, given.y, units, options, given.rectangle or EMPTY_BOX, advances))
            if drawn:
                bounds = united(bounds, self._text_box(state, measured, box))
                state.text_ended(position, fixed_position)
        if not written:
            return
        bounds = None if state.recording_path else clipped_box(state, bounds)
        *others, last = written
        records.extend(self._text_record(state, *arguments, None) for arguments in others)
        records.append(self._text_record(state, *last, bounds))
        self._settle(state, bounds)

    def _record_ext_text_out(self, a, state, records):
        with recalling(self._recent):
            self._record_text(a, state, records)

    def _record_text(self, a, state, records):
        content, options = a["text"], a.get("options", 0)
        rectangle, advances = a.get("rectangle"), tuple(a.get("advances", ()))
        opaque = self._text_rectangle(state, rectangle) if rectangle is not None and options & ETO_OPAQUE else None
        # Windows writes no record of glyphs that a string of bytes names, though its header has their bounds.
        unwritten = self._as_windows and isinstance(content, GlyphIndices) and content.encoded
        records = [] if unwritten else records
        if not content:
            if opaque is not None:
                bounds = clipped_box(state, opaque)
                if not isinstance(content, EncodedText):
                    # GDI records the empty call of a wide string, then fills the rectangle as glyph output.
                    records.append(self._text_record(state, a["x"], a["y"], "", options, rectangle, (), None))
                    options |= ETO_GLYPH_INDEX
                records.append(self._text_record(state, a["x"], a["y"], "", options, rectangle, (), bounds))
                self._settle(state, bounds)  # The rectangle is painted, even inside a path bracket.
            return
        if options & ETO_PDY and not advances:
            return  # The call fails.
        own, own_a = self._own_page(state, a)
        units, advances, box, position, fixed_position, borrowed = self._text_context(own).measure_text(
            own_a, as_windows=self._as_windows, spaced=self._as_drawn
        )
        fineness = state.mapping.fineness
        advances, position = tuple(value * fineness for value in advances), refined_point(position, fineness)
        end, instead, layout = position, None, None
        if self._as_drawn and advances and state.mapping.graphics_mode == GM_COMPATIBLE:
            drawn, _ = self._text_context(own).prepare_text(own_a, cutting=False)
            position, fixed_position = refined_point(drawn.position, fineness), drawn.fixed_position
            options, advances, layout = self._as_replayed(state, a, drawn, units, advances)
            if strays(drawn, layout, ends=False) > ASTRAY and any(unit < " " for unit in units):
                # A font can show control characters where the language pack, which leaves them out, has no part in a
                # replay. A space of the same width is as blank, and where a line can be read from as well.
                spaced = "".join(" " if unit < " " else unit for unit in units)
                found = self._as_replayed(state, a, drawn, spaced, advances)
                if strays(drawn, found[2], ends=False) < strays(drawn, layout, ends=False):
                    units, (options, advances, layout) = spaced, found
            if layout is not None:
                end = layout.position
                # Between units larger than a pixel no advance puts some letters where they are.
                self._place_letters_finer(state, strays(drawn, layout, ends=False))
                self.resized += resized(drawn, layout)
                missed = strays(drawn, layout)
                if missed > ASTRAY:
                    instead = self._on_plain_page(state, a, drawn, units, advances, missed)
        # Text in a path paints nothing and records no bounds.
        bounds = None if state.recording_path else clipped_box(state, self._text_box(state, a, box))
        # Only the header has the bounds of a text that the language pack takes another font for.
        written = None if borrowed else bounds
        if instead is not None:
            records += instead
        else:
            records.append(self._text_record(state, a["x"], a["y"], units, options, rectangle, advances, written))
        if self._as_drawn and fixed_position is not None:
            if instead is not None or layout is None or layout.fixed_position != fixed_position:
                there = self._move_near(state, fixed_position, records)
                self._missed_end = None if there else fixed_position
        elif position is not None and (instead is not None or end != position):
            records.append(fixed.MoveToEx(*position))
        self._settle(state, bounds)
        self._record_borrowed_fonts(state, borrowed, records)
        state.text_ended(position, fixed_position)

    def _record_borrowed_fonts(self, state, steps, records):
        """Fonts that the language pack makes and deletes itself, in the slots that the file has free."""
        slots, file = {0: state.font_index}, state.file
        for step in steps:
            if step.request is not None:
                slots[step.number], file = file.slot_taken()
                records.append(
                    variable.ExtCreateFontIndirectW(slots[step.number], log_font(step.request), FONT_EXTENSION)
                )
            elif step.deleted:
                records.append(fixed.DeleteObject(slots[step.number]))
                file = replace(file, free=(*file.free, slots[step.number]))
            else:
                records.append(fixed.SelectObject(slots[step.number]))
        state.file = file
