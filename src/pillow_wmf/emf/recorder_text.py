"""The EMF records of text."""

import struct
from dataclasses import replace
from fractions import Fraction

from ..budget import recalling
from ..constants import (
    ETO_CLIPPED,
    ETO_GLYPH_INDEX,
    ETO_IGNORELANGUAGE,
    ETO_OPAQUE,
    ETO_PDY,
    GM_ADVANCED,
    GM_COMPATIBLE,
)
from ..gdi import Call
from ..mapping import IDENTITY_TRANSFORM, Mapping
from ..numeric import float32
from ..objects import EncodedText, GlyphIndices, UnicodeText
from ..raster import RasterContext
from ..world import multiply
from . import fixed, text, variable
from .objects import FONT_EXTENSION, log_font
from .recorder_base import RecorderBase
from .recorder_bounds import box_around, clipped_box, common_box, pixel_at, pixels_within, united
from .recorder_paths import follow_text
from .recorder_state import EMPTY_BOX, RecordingState, Rect
from .recorder_state_records import written_reading
from .text_fitting import distances, fitted_advances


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

    def _as_replayed(self, state, a, drawn, units, advances):
        """The options and advances with which a replay, which is in GM_ADVANCED, places the letters as they are
        ``drawn``, and the current position that it leaves."""
        given = a.get("options", 0)
        packed = self._text_context(state).language_pack_draws(a)
        pixels = float(max(map(abs, state.mapping.linear_scale)))
        played = IDENTITY_TRANSFORM if self._stretched(state) else self.played
        world = multiply(tuple(map(float32, state.mapping.device_world)), played)
        if not pixels or world is None:
            return given, advances, drawn.position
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
            return given | more, *fitted_advances(drawn, replay, advances, pixels, step=step)

        packed_again = context.language_pack_draws(a) and not packed
        found = replayed(ETO_IGNORELANGUAGE if packed_again else 0)
        if packed_again and distances(drawn, found[2]) is None:
            # On a turned line a font may show control characters that only the language pack leaves out.
            other = replayed()
            if distances(drawn, other[2]) is not None:
                found = other
        given, advances, layout = found
        return given, advances, layout.position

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
        units, advances, box, position, fixed_position, borrowed = self._text_context(state).measure_text(
            a, as_windows=self._as_windows, spaced=self._as_drawn
        )
        end = position
        if self._as_drawn and advances and state.mapping.graphics_mode == GM_COMPATIBLE:
            drawn, _ = self._text_context(state).prepare_text(a, cutting=False)
            options, advances, end = self._as_replayed(state, a, drawn, units, advances)
            position, fixed_position = drawn.position, drawn.fixed_position
        # Text in a path paints nothing and records no bounds.
        bounds = None if state.recording_path else clipped_box(state, self._text_box(state, a, box))
        # Only the header has the bounds of a text that the language pack takes another font for.
        written = None if borrowed else bounds
        records.append(self._text_record(state, a["x"], a["y"], units, options, rectangle, advances, written))
        if position is not None and end not in (None, position):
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
