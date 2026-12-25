"""Record GDI calls into EMF the way a native enhanced-metafile DC does.

Unlike the WMF recorder, which writes one record per call, an EMF recording
DC is emulated: Windows rewrites some calls as it records them, and the
header summarizes the drawing.

- Objects are written lazily. A created pen, brush, font or palette gets its
  creation record and the 1-based slot freed last, or a new one, when it is first
  selected; an object that is never selected never appears, nor does its
  deletion. Stock objects are selected as ``0x80000000 | index``.
- In GM_COMPATIBLE, box shapes become lower-right inclusive: the right and
  bottom edges are mapped to device pixels, moved in by one, and mapped
  back.
- Point records use their 16-bit forms whenever every coordinate fits.
- Records with a bounds field, and the header, carry inclusive device
  bounds. Regions are written inline as region data, never as objects.

The recording DC starts in MM_TEXT and GM_COMPATIBLE on ``device``. Text
records as EMR_EXTTEXTOUTW, measured with the recorder's fonts.

``Recorder`` is put together from classes for the objects, the text, the
figures and the bitmaps, each in a module ``recorder_...``. They share the DC
in ``recorder_base``.
"""

from __future__ import annotations

import struct
from dataclasses import replace
from fractions import Fraction

from ..constants import BLACK_PEN, NULL_BRUSH, NULL_PEN
from ..gdi import InvalidOperation
from ..mapping import Mapping, round_half_away
from ..numeric import float32, int32
from . import fixed, system, variable
from .constants import PublicComment, public_comment
from .file import Metafile
from .objects import FONT_EXTENSION
from .recorder_base import RECORDING_DEVICE
from .recorder_bitmaps import Bitmaps
from .recorder_bounds import box_around, device_pixel, reversed_box
from .recorder_objects import Objects
from .recorder_shapes import Shapes
from .recorder_state import EMPTY_BOX, Rect
from .recorder_text import Texts
from .records import ENVELOPE_SIZE

__all__ = ["BLACK_PEN", "FONT_EXTENSION", "NULL_BRUSH", "NULL_PEN", "RECORDING_DEVICE", "Recorder"]


ICM_MODES = 1, 2, 4  # ICM_OFF, ICM_ON and ICM_DONE_OUTSIDEDC: the others ask, or fail.


def _terminated(name: str) -> bytes:
    return f"{name}\0".encode("utf-16-le", "surrogatepass")


def _padding(size: int) -> bytes:
    return bytes(-size % 4)


class Recorder(Objects, Texts, Shapes, Bitmaps):
    """A recording DC emulator producing native-shaped EMF records.

    Explicit palette entries, which draw black, stay explicit. With
    ``as_windows`` they don't, as when Windows records, and a replay draws them
    in their colours. It then also leaves out brushes of 16 and 32 bits with
    DIB_PAL_INDICES, and the bounds of such a transfer of 32 bits and of text that
    another font draws in part, and the frame of a huge picture wraps.

    Windows has no record for the texts of ``poly_text_out``: each is one of
    ExtTextOut. With ``as_windows`` they are all written as they were given,
    also those that weren't drawn, and Hebrew and Arabic draw in another order.
    Without it they draw as the call did.

    Of an EMF that is played into it, it copies EMF+ records and those of unknown
    types with ``as_windows``, wherever the picture is placed. Without it they are
    reported as lost.

    A right-to-left layout mirrors the page at ``page_width`` pixels. That is
    the width of the device, where playback mirrors it, unless given: then the
    page is written so that it plays as the calls draw it, which takes another
    origin, arc direction, text alignment and reading order than Windows writes.
    What Windows' records lose is then written another way, such as changes of
    the selected palette, or raises ``UnsupportedOperation``.
    """

    def _record_escape(self, a, state, records):
        pass  # An EMF DC records no escape, MFCOMMENT included; comments come from GdiComment.

    def _record_gdi_comment(self, a, state, records):
        data = a["data"]
        if self._as_windows:
            kind = public_comment(data)
            if kind == PublicComment.WINDOWS_METAFILE:
                return
            if kind == PublicComment.MULTIFORMATS and len(data) >= 28:
                # GDI counts the rectangle that the formats fill as drawn on.
                corners = struct.unpack_from("<4i", data, 8)
                left, top, right, bottom = box_around(device_pixel(state, *corners[at : at + 2]) for at in (0, 2))
                self._draw(state, (left, top, right - 1, bottom - 1))
        records.append(variable.Comment(data))

    def _record_set_icm_mode(self, a, state, records):
        if a["mode"] in ICM_MODES:
            records.append(fixed.SetICMMode(a["mode"]))

    def _record_set_icm_profile(self, a, state, records):
        profile = a["profile"]
        if not profile:
            return
        if isinstance(profile, str):
            kind, name = system.SetICMProfileW, _terminated(profile)
        else:
            kind, name = system.SetICMProfileA, profile + b"\0"
        records.append(kind(0, name, trailing=_padding(len(name))))

    def _record_set_pixel_format(self, a, state, records):
        if len(a["descriptor"]) != system.PIXELFORMATDESCRIPTOR_SIZE:
            raise ValueError("A PIXELFORMATDESCRIPTOR has 40 bytes")
        records.append(system.PixelFormat(a["descriptor"]))

    def _record_add_gls_record(self, a, state, records):
        bounds, data = a["bounds"], a["data"]
        kind, given = (system.GlsRecord, ()) if bounds is None else (system.GlsBoundedRecord, (bounds,))
        records.append(kind(*given, data, trailing=_padding(len(data))))

    def _record_named_escape(self, a, state, records):
        driver, data = _terminated(a["driver"]), a["data"]
        records.append(
            system.NamedEscape(a["escape_function"], driver, data, trailing=_padding(len(driver) + len(data)))
        )

    def _record_set_mapper_flags(self, a, state, records):
        pass  # A recording DC keeps no mapper flags.

    def _record_set_font_xform(self, a, state, records):
        """Playback's scales for the font of one record. A recording DC derives its own unless it ``keeps_font_scales``."""
        if self.keeps_font_scales and a["x_scale"] is not None:
            self._font_xform = float32(a["x_scale"]), float32(a["y_scale"])
        else:
            self._font_xform = None

    @property
    def mapping(self) -> Mapping:
        return self._state.mapping

    @property
    def bounds(self) -> Rect:
        """The inclusive device bounds of everything recorded, or (0, 0, -1, -1)."""
        return self._bounds(self._state) or EMPTY_BOX

    def frame(self, box: Rect | None = None) -> Rect:
        """The picture frame of an inclusive box of pixels, in 0.01 mm. Native recording derives it from the bounds.

        A frame has 32 bits, and ends there for a box that goes further. With
        ``as_windows`` a hundred times a pixel wraps instead, from 21,474,837 on.
        That can reverse the frame, which then doesn't play.
        """
        frame = []
        for value, size, pixels in zip(
            self.bounds if box is None else box, self.device.millimetres * 2, self.device.pixels * 2, strict=True
        ):
            hundred = int32(value * 100) if self._as_windows else value * 100
            edge = round_half_away(Fraction(hundred * size, pixels))
            frame.append(max(-1 << 31, min(edge, (1 << 31) - 1)))
        return tuple(frame)

    @property
    def palette_colors(self) -> tuple[tuple[int, int, int, int], ...]:
        """The entries of all palettes, which the last record has."""
        return tuple(self._state.file.colours)

    def metafile(self, *, frame: Rect | None = None, description: str | None = None) -> Metafile:
        saves = len(self._saved)
        result = Metafile.build(
            (
                *self.records,
                *((fixed.RestoreDC(-saves),) if saves else ()),  # Closing the DC undoes the saves it still holds.
                variable.Eof(self.palette_colors),
            ),
            bounds=self.bounds,
            frame=self.frame() if frame is None else frame,
            device=self.device,
            description=description,
        )
        if frame is not None and reversed_box(frame) and not result.header.empty:
            raise InvalidOperation("frame must not be reversed")
        extra = bytearray(result.header.extra)
        extra[:12] = struct.pack("<3I", *self._opengl_fields(result))
        if self.micrometres is not None:
            extra[12:20] = struct.pack("<2i", *self.micrometres)
        return replace(result, header=replace(result.header, extra=bytes(extra)))

    @staticmethod
    def _opengl_fields(metafile: Metafile) -> tuple[int, int, int]:
        """What the header says of OpenGL: the size and the place of the pixel format, and if there are commands."""
        size = offset = 0
        for index, record in enumerate(metafile.records):
            if isinstance(record, system.PixelFormat):
                before = sum(len(earlier.to_bytes()) for earlier in metafile.records[:index])
                size, offset = len(record.descriptor), metafile.header.record_size + before + ENVELOPE_SIZE
        commands = any(isinstance(record, system.GlsRecord | system.GlsBoundedRecord) for record in metafile.records)
        return size, offset, commands

    def to_bytes(self, *, frame: Rect | None = None, description: str | None = None) -> bytes:
        return self.metafile(frame=frame, description=description).to_bytes()
