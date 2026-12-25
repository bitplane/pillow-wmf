"""The header of the EMF+ records in an EMF, without ``emfplus``: importing that takes as long as a small drawing."""

from struct import unpack_from
from typing import NamedTuple

from .constants import RecordType
from .records import record_type
from .variable import Comment

HEADER_RECORD = 0x4001  # EmfPlusHeader.
VERSION_SIGNATURE = 0xDBC01000  # The upper 20 bits of every graphics version, 2.2.2.19

STATE_RECORDS = frozenset(
    {
        RecordType.EOF,
        RecordType.MODIFYWORLDTRANSFORM,
        RecordType.MOVETOEX,
        RecordType.RESTOREDC,
        RecordType.SAVEDC,
        RecordType.SELECTOBJECT,
        RecordType.SELECTPALETTE,
        RecordType.SETBKCOLOR,
        RecordType.SETBKMODE,
        RecordType.SETBRUSHORGEX,
        RecordType.SETICMMODE,
        RecordType.SETLAYOUT,
        RecordType.SETMAPMODE,
        RecordType.SETMITERLIMIT,
        RecordType.SETPOLYFILLMODE,
        RecordType.SETROP2,
        RecordType.SETSTRETCHBLTMODE,
        RecordType.SETTEXTALIGN,
        RecordType.SETTEXTCOLOR,
        RecordType.SETVIEWPORTEXTEX,
        RecordType.SETVIEWPORTORGEX,
        RecordType.SETWINDOWEXTEX,
        RecordType.SETWINDOWORGEX,
        RecordType.SETWORLDTRANSFORM,
    }
)


class PlusHeader(NamedTuple):
    """The fields of an ``emfplus`` header record."""

    version: int
    device_flags: int
    dpi_x: int
    dpi_y: int
    dual: bool
    reserved_flags: int


def version_accepted(version: int) -> bool:
    """Every revision under the EMF+ signature will do."""
    return version & 0xFFFFF000 == VERSION_SIGNATURE


def plus_header(metafile) -> PlusHeader | None:
    """The EMF+ header that makes GDI+ play an ``emf.Metafile`` as EMF+, or None.

    It must be the first record of an EMF+ comment right after the EMF header.
    """
    # GDI+ looks past the comment's own size here, so this reads the body.
    record = metafile.records[0] if metafile.records else None
    body = record.body() if getattr(record, "emf_plus", False) else b""
    if len(body) < 36:
        return None
    kind, flags, size, data_size, *fields = unpack_from("<HHII2I2i", body, 8)
    header = PlusHeader(*fields, dual=bool(flags & 1), reserved_flags=flags & ~1)
    valid = kind == HEADER_RECORD and size >= 28 and data_size == size - 12
    valid = valid and version_accepted(header.version) and header.dpi_x > 0 and header.dpi_y > 0
    return header if valid else None


def has_fallback(metafile) -> bool:
    """Whether GDI may draw something of a file with EMF+ records. The header of some says so of a file without any."""
    header = plus_header(metafile)
    return header is None or (header.dual and any(_may_draw(record) for record in metafile.records))


def _may_draw(record) -> bool:
    from .player import embedded_metafile

    if isinstance(record, Comment):
        return not record.emf_plus and embedded_metafile(record) is not None
    return record_type(record) not in STATE_RECORDS
