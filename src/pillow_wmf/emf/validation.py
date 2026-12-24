"""Native playback's size checks, which run before it plays a record.

GDI checks every record of a known type against the size that its counts and
fields imply. A record that fails ends playback: what was drawn before it
stays, and no later record plays. Data that a valid record addresses badly,
such as a bitmap outside the record, only makes that record fail.
"""

from collections.abc import Callable
from struct import unpack_from

from ..constants import ETO_NO_RECT, ETO_PDY, MM_ANISOTROPIC, MM_ISOTROPIC
from .constants import RecordType as R
from .records import ENVELOPE_SIZE, Record, UnknownRecord, record_type

ETO_SMALL_CHARS = 0x0200
RESERVED_107 = 107  # The one type without a name whose size is checked.


SCALING = {R.SCALEVIEWPORTEXTEX, R.SCALEWINDOWEXTEX}
WIDE = {R.EXTTEXTOUTW, R.POLYTEXTOUTW, R.SETICMPROFILEW}  # Their strings are UTF-16.


class Fields:
    """A record's DWORDs by their offset from the record start."""

    def __init__(self, kind: int, payload: bytes):
        self.unit = 2 if kind in WIDE else 1
        self.payload = payload
        self.size = ENVELOPE_SIZE + len(payload)

    def u32(self, offset: int) -> int:
        return unpack_from("<I", self.payload, offset - ENVELOPE_SIZE)[0]

    def u16(self, offset: int) -> int:
        return unpack_from("<H", self.payload, offset - ENVELOPE_SIZE)[0]

    def contains(self, offset: int, size: int) -> bool:
        return offset + max(size, 1) <= self.size

    def terminated(self, offset: int, limit: int, unit: int) -> bool:
        """Whether a string of ``unit``-byte characters ends within ``limit`` bytes."""
        data = self.payload[offset - ENVELOPE_SIZE :][:limit]
        return any(not any(data[i : i + unit]) for i in range(0, len(data) - unit + 1, unit))


def align(size: int) -> int:
    return size + 3 & ~3


def exactly(size: int):
    return size, lambda r: r.size == size


def at_least(size: int):
    return size, lambda r: True


def counted(base: int, count: int, each: int):
    """``base`` bytes, then as many ``each``-byte items as the DWORD at ``count`` says."""
    return base, lambda r: r.size == align(base + r.u32(count) * each)


def figures(point_size: int):
    """Poly-polygon counts: the figures may use fewer points than the total."""

    def check(r: Fields) -> bool:
        count, total = r.u32(0x18), r.u32(0x1C)
        return r.size == 0x20 + 4 * count + point_size * total and (
            sum(unpack_from(f"<{count}I", r.payload, 0x20 - ENVELOPE_SIZE)) <= total
        )

    return 0x20, check


def blocks(base: int, *sizes: int, aligned: bool = False, slack: int = 0):
    """``base`` bytes, then the blocks whose byte sizes are at ``sizes``."""

    def check(r: Fields) -> bool:
        total = base + sum(align(r.u32(at)) if aligned else r.u32(at) for at in sizes)
        return r.size in (total, total - slack)

    return base, check


def _text(r: Fields) -> bool:
    chars, text, advances = r.u32(0x2C), r.u32(0x30), r.u32(0x48)
    unit = r.unit
    each = (8 if r.u32(0x34) & ETO_PDY else 4) if advances else 0
    if align(0x4C + chars * (unit + each)) > r.size:
        return False
    return not chars or (r.contains(text, chars * unit) and (not advances or r.contains(advances, chars * each)))


def _poly_text(r: Fields) -> bool:
    count = r.u32(0x24)
    if r.size < (count + 1) * 0x28:
        return False
    for at in range(0x28, 0x28 * (count + 1), 0x28):
        chars, text, options, advances = r.u32(at + 8), r.u32(at + 12), r.u32(at + 16), r.u32(at + 36)
        if chars and not (
            r.contains(text, chars * r.unit) and r.contains(advances, chars * (8 if options & ETO_PDY else 4))
        ):
            return False
    return True


def _small_text(r: Fields) -> bool:
    options = r.u32(0x14)
    base = 0x24 if options & ETO_NO_RECT else 0x34
    return r.size == align(base + r.u32(0x10) * (1 if options & ETO_SMALL_CHARS else 2))


def _font(r: Fields) -> bool:
    if r.size in (0x68, 0x14C):
        return True
    return r.size >= 0x170 and r.u32(0x16C) <= 16 and r.size == 0x170 + 4 * r.u32(0x16C)


def _extended_pen(r: Fields) -> bool:
    entries = 4 * r.u32(0x30) if r.u32(0x1C) & 0xF == 7 else 0  # PS_USERSTYLE
    return 0x38 + entries + align(r.u32(0x10)) + align(r.u32(0x18)) - 4 <= r.size


def _gradient(r: Fields) -> bool:
    # Three words per shape are required even for rectangles, which use two.
    return r.size == 0x24 + 16 * r.u32(0x18) + 12 * r.u32(0x1C)


def _color_match(r: Fields) -> bool:
    name = r.u32(0x10)
    return r.size == align(0x18 + name + r.u32(0x14)) and (r.u32(8) != 1 or r.terminated(0x18, min(name, 520), 2))


def _color_space(r: Fields) -> bool:
    return r.size <= 0x154 and r.terminated(0x50, r.size - 0x50, 1)


def _color_space_w(r: Fields) -> bool:
    return 0x260 + r.u32(0x25C) + 3 & ~3 <= r.size and r.terminated(0x50, 520, 2)


def _profile(r: Fields) -> bool:
    name = r.u32(0x0C)
    if r.size != align(0x14 + name + r.u32(0x10)):
        return False
    return r.terminated(0x14, min(name, 520), 2) if r.unit == 2 else r.terminated(0x14, min(name, 260), 1)


def _named_escape(r: Fields) -> bool:
    name = r.u32(0x0C)
    return bool(name) and r.size == align(0x14 + name + r.u32(0x10)) and r.terminated(0x14, name, 2)


# By record type: the least size, then a check that may read that many bytes.
# Playback ignores OpenGL, pixel format and DeleteColorSpace records unchecked.
CHECKS: dict[int, tuple[int, Callable[[Fields], bool]]] = {
    R.HEADER: at_least(0x58),
    RESERVED_107: at_least(0x30),
    R.CREATEPEN: at_least(0x1C),
    R.COMMENT: at_least(0x0C),
    R.DRAWESCAPE: at_least(0x10),
    R.EXTESCAPE: at_least(0x10),
    R.STRETCHDIBITS: at_least(0x50),
    R.SETPIXELV: exactly(0x14),
    R.ANGLEARC: exactly(0x1C),
    R.ROUNDRECT: exactly(0x20),
    R.SETWORLDTRANSFORM: exactly(0x20),
    R.MODIFYWORLDTRANSFORM: exactly(0x24),
    R.POLYDRAW: counted(0x1C, 0x18, 9),
    R.POLYDRAW16: counted(0x1C, 0x18, 5),
    R.CREATEPALETTE: (0x10, lambda r: r.size >= 0x10 + 4 * r.u16(0x0E)),
    R.SETPALETTEENTRIES: counted(0x14, 0x10, 4),
    R.SETLINKEDUFIS: counted(0x14, 0x08, 8),
    R.SETCOLORADJUSTMENT: (0x20, lambda r: r.size == r.u16(8) + 8),
    R.EXTSELECTCLIPRGN: counted(0x10, 0x08, 1),
    R.FILLRGN: counted(0x20, 0x18, 1),
    R.FRAMERGN: counted(0x28, 0x18, 1),
    R.INVERTRGN: counted(0x1C, 0x18, 1),
    R.PAINTRGN: counted(0x1C, 0x18, 1),
    R.BITBLT: blocks(0x64, 0x58, 0x60),
    R.STRETCHBLT: blocks(0x6C, 0x58, 0x60),
    R.ALPHABLEND: blocks(0x6C, 0x58, 0x60),
    R.TRANSPARENTBLT: blocks(0x6C, 0x58, 0x60),
    R.MASKBLT: blocks(0x80, 0x58, 0x60, 0x74, 0x7C),
    R.PLGBLT: blocks(0x8C, 0x64, 0x6C, 0x80, 0x88),
    R.SETDIBITSTODEVICE: blocks(0x4C, 0x34, 0x3C, aligned=True),
    # The native structure ends with a DWORD that writers may leave out.
    R.CREATEMONOBRUSH: blocks(0x24, 0x14, 0x1C, aligned=True, slack=4),
    R.CREATEDIBPATTERNBRUSHPT: blocks(0x24, 0x14, 0x1C, aligned=True, slack=4),
    R.EXTCREATEPEN: (0x34, _extended_pen),
    R.EXTCREATEFONTINDIRECTW: (0x68, _font),
    R.EXTTEXTOUTA: (0x4C, _text),
    R.EXTTEXTOUTW: (0x4C, _text),
    R.POLYTEXTOUTA: (0x28, _poly_text),
    R.POLYTEXTOUTW: (0x28, _poly_text),
    R.SMALLTEXTOUT: (0x18, _small_text),
    R.GRADIENTFILL: (0x24, _gradient),
    R.COLORMATCHTOTARGETW: (0x18, _color_match),
    R.CREATECOLORSPACE: (0x51, _color_space),
    R.CREATECOLORSPACEW: (0x260, _color_space_w),
    R.SETICMPROFILEA: (0x14, _profile),
    R.SETICMPROFILEW: (0x14, _profile),
    R.NAMEDESCAPE: (0x14, _named_escape),
}
for _names, _check in (
    (
        "SAVEDC SETMETARGN REALIZEPALETTE BEGINPATH ENDPATH CLOSEFIGURE FLATTENPATH WIDENPATH ABORTPATH",
        exactly(0x08),
    ),
    (
        "SETMAPPERFLAGS SETMAPMODE SETBKMODE SETPOLYFILLMODE SETROP2 SETSTRETCHBLTMODE SETTEXTALIGN SETTEXTCOLOR "
        "SETBKCOLOR RESTOREDC SELECTOBJECT DELETEOBJECT SELECTPALETTE SETARCDIRECTION SETMITERLIMIT SELECTCLIPPATH "
        "SETICMMODE SETCOLORSPACE SETLAYOUT",
        at_least(0x0C),
    ),
    (
        "SETWINDOWEXTEX SETWINDOWORGEX SETVIEWPORTEXTEX SETVIEWPORTORGEX SETBRUSHORGEX OFFSETCLIPRGN MOVETOEX LINETO "
        "RESIZEPALETTE SETTEXTJUSTIFICATION FORCEUFIMAPPING",
        exactly(0x10),
    ),
    (
        "EXCLUDECLIPRECT INTERSECTCLIPRECT SCALEVIEWPORTEXTEX SCALEWINDOWEXTEX CREATEBRUSHINDIRECT ELLIPSE RECTANGLE "
        "EXTFLOODFILL FILLPATH STROKEANDFILLPATH STROKEPATH COLORCORRECTPALETTE",
        exactly(0x18),
    ),
    ("ARC CHORD PIE ARCTO", exactly(0x28)),
    ("POLYBEZIER POLYGON POLYLINE POLYBEZIERTO POLYLINETO", counted(0x1C, 0x18, 8)),
    ("POLYBEZIER16 POLYGON16 POLYLINE16 POLYBEZIERTO16 POLYLINETO16", counted(0x1C, 0x18, 4)),
    ("POLYPOLYLINE POLYPOLYGON", figures(8)),
    ("POLYPOLYLINE16 POLYPOLYGON16", figures(4)),
):
    CHECKS.update(dict.fromkeys((R[name] for name in _names.split()), _check))


def accepted(record: Record | UnknownRecord, map_mode: int = MM_ANISOTROPIC) -> bool:
    """Whether native playback's size check passes the record, so that playback continues.

    The fixed map modes ignore extent scaling before its size is checked.
    """
    kind = record_type(record)
    if kind not in CHECKS or (kind in SCALING and map_mode < MM_ISOTROPIC):
        return True
    least, check = CHECKS[kind]
    fields = Fields(kind, record.data if isinstance(record, UnknownRecord) else record.body())
    return fields.size >= least and check(fields)
