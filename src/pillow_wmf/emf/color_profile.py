"""The ICC profile of a picture that is one bitmap, in the header of that bitmap.

Windows only uses it if colour management is on, which it is not when an EMF starts to play.
"""

import struct
from dataclasses import replace

from ..binary import FormatError
from ..constants import SRCCOPY
from ..dib_header import INFO_SIZE, Compression, DIBHeader, with_fields
from .bitmaps import AlphaBlend, SetDIBitsToDevice, StretchDIBits
from .constants import RecordType
from .file import Metafile
from .records import record_type

V5_SIZE = 124
MASKS_SIZE = 12  # After a shorter header, and where a longer one has fields for them.
COLOR_SPACE, INTENT = 56, 108
PROFILE = struct.Struct("<II")  # Where it is from the start of the header, and its size.
PROFILE_FIELDS = 112
PROFILE_EMBEDDED = 0x4D424544
LCS_GM_IMAGES = 4

DRAWS = StretchDIBits, AlphaBlend, SetDIBitsToDevice
# These say where and how the bitmap is drawn, and neither draw nor change its colours.
PLACES = frozenset(
    {
        RecordType.SETSTRETCHBLTMODE,
        RecordType.SETBRUSHORGEX,
        RecordType.SETMAPMODE,
        RecordType.SETWINDOWEXTEX,
        RecordType.SETWINDOWORGEX,
        RecordType.SETVIEWPORTEXTEX,
        RecordType.SETVIEWPORTORGEX,
        RecordType.SETWORLDTRANSFORM,
        RecordType.MODIFYWORLDTRANSFORM,
        RecordType.SAVEDC,
        RecordType.RESTOREDC,
        RecordType.COMMENT,
        RecordType.EOF,
    }
)


def is_rgb(profile: bytes) -> bool:
    """Whether a profile is for the colours that a bitmap has."""
    return profile[16:20] == b"RGB "


def _picture(metafile: Metafile):
    """The record that draws the only bitmap of a metafile, if it draws nothing else."""
    found = None
    for record in metafile.records:
        if isinstance(record, DRAWS) and getattr(record, "rop", SRCCOPY) == SRCCOPY and found is None:
            found = record
        elif record_type(record) not in PLACES:
            return None
    return found


def with_profile(metafile: Metafile, profile: bytes) -> Metafile:
    """The metafile, which draws one bitmap, with a profile in the header of that. The pixels stay as they are."""
    record = _picture(metafile)
    info, bits = record.bitmap_info, record.bits
    fields = INFO_SIZE + MASKS_SIZE * (DIBHeader.read(info).compression == Compression.BITFIELDS)
    header = bytearray(with_fields(info[:fields], size=V5_SIZE).ljust(V5_SIZE, b"\0"))
    table = info[fields:]
    struct.pack_into("<I", header, COLOR_SPACE, PROFILE_EMBEDDED)
    struct.pack_into("<I", header, INTENT, LCS_GM_IMAGES)
    # After the bits, as in a packed bitmap, and one of them, or the size of an AlphaBlend is not what Windows checks.
    PROFILE.pack_into(header, PROFILE_FIELDS, V5_SIZE + len(table) + len(bits), len(profile))
    start, size = record.data_offset(), V5_SIZE + len(table)
    bits += profile + bytes(-len(profile) % 4)
    changed = replace(
        record,
        bitmap_offset=start,
        bitmap_size=size,
        bits_offset=start + size,
        bits_size=len(bits),
        data=b"".join((header, table, bits)),
    )
    records = tuple(changed if other is record else other for other in metafile.records)
    return replace(metafile, records=records)


def profile_of(metafile: Metafile) -> bytes | None:
    """The profile that the colours of the whole picture have, if the file holds it."""
    record = _picture(metafile)
    if record is None or record.bitmap_size < V5_SIZE:
        return None
    try:
        header = record.record_bytes(record.bitmap_offset, V5_SIZE)
        if DIBHeader.read(header).size != V5_SIZE:
            return None
        if struct.unpack_from("<I", header, COLOR_SPACE)[0] != PROFILE_EMBEDDED:
            return None
        offset, size = PROFILE.unpack_from(header, PROFILE_FIELDS)
        profile = record.record_bytes(record.bitmap_offset + offset, size)
    except FormatError:
        return None
    return profile if is_rgb(profile) else None
