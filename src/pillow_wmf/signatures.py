"""What the start of a file tells of its format.

Pillow asks for every image that it opens, of any format, so this module loads
none of those that read the files.
"""

import struct

from . import compress_exe, compressed, document_pictures
from .constants import MM_ANISOTROPIC, MM_TEXT

EMF_SIGNATURE = 0x464D4520  # " EMF", MS-EMF 2.1.14 FormatSignature.ENHMETA_SIGNATURE

PLACEABLE_KEY = b"\xd7\xcd\xc6\x9a"
# The type and the size of the header, and for type 0, where they say little, the version too.
WMF_SIGNATURES = (
    PLACEABLE_KEY,
    b"\x01\x00\x09\x00",
    b"\x02\x00\x09\x00",
    b"\x00\x00\x09\x00\x00\x01",
    b"\x00\x00\x09\x00\x00\x03",
)

SPOOL_VERSION = 0x00010000
# The version, the size with the names after it, and the offsets of those of the document and of the port.
SPOOL_HEADER = struct.Struct("<4I")

SPOOL_LIST_HEADER_SIZE = 8
# What the record is, a byte that is said to be always 2, and the size of the whole record.
SPOOL_LIST_RECORD = struct.Struct("<3sBI")
DEVMODE, START_DOCUMENT, START_PAGE, METAFILE, END_PAGE, END = b"\5\0\0", b"STD", b"STP", b"FTM", b"ENP", b"END"
SPOOL_LIST_KINDS = frozenset((DEVMODE, START_DOCUMENT, START_PAGE, METAFILE, END_PAGE, END))

CF_METAFILEPICT, CF_ENHMETAFILE = 3, 14
MODES = range(MM_TEXT, MM_ANISOTROPIC + 1)
# The start of an entry in the directory of a clipboard file, which is the format, the size and the offset of its
# data, and the size of the whole entry with the name: of Windows 3, of Windows NT and of its ClipBook.
CLIPBOARD_FILES = {
    0xC350: (struct.Struct("<HII"), 89),
    0xC351: (struct.Struct("<III"), 172),
    0xC352: (struct.Struct("<III"), 172),
}
OLE1_LINK, OLE1_EMBEDDING, OLE1_STATIC, OLE1_PRESENTATION = 1, 2, 3, 5
# Say that the number of a standard clipboard format follows, rather than the name of another one.
OLE2_MARKERS = (0xFFFFFFFF, 0xFFFFFFFE)
OLE2_NAMES = range(1, 0x202)  # The lengths that such a name may have.


def is_wmf(prefix: bytes) -> bool:
    return prefix.startswith(WMF_SIGNATURES)


def is_emf(prefix: bytes) -> bool:
    """Whether bytes start with an EMR_HEADER record, with the EMF signature once the prefix reaches it."""
    if prefix[:4] != b"\x01\0\0\0":
        return False
    return len(prefix) < 44 or struct.unpack_from("<I", prefix, 40)[0] == EMF_SIGNATURE


def is_packed(prefix: bytes) -> bool:
    """Whether the first 16 bytes of a file are those of a packed one, whatever is in it."""
    return any(packer.accepts(prefix) for packer in (compressed, compress_exe, document_pictures))


def is_spool(prefix: bytes) -> bool:
    """Whether the first 16 bytes of a file may be those of a spool file. Icons have the same version."""
    if len(prefix) < SPOOL_HEADER.size:
        return False
    version, size, *names = SPOOL_HEADER.unpack_from(prefix)
    possible = version == SPOOL_VERSION and size >= SPOOL_HEADER.size and size % 4 == 0
    return possible and all(not name or SPOOL_HEADER.size <= name < size for name in names)


def is_spool_list(prefix: bytes) -> bool:
    """Whether the first 16 bytes of a file may be those of a list. Only its first record shows that."""
    if len(prefix) < SPOOL_LIST_HEADER_SIZE + SPOOL_LIST_RECORD.size:
        return False
    kind, _, size = SPOOL_LIST_RECORD.unpack_from(prefix, SPOOL_LIST_HEADER_SIZE)
    return kind in SPOOL_LIST_KINDS and size >= SPOOL_LIST_RECORD.size


def may_be_text(length: int, start: bytes) -> bool:
    """Whether an ANSI text of OLE, the length of which counts the zero at its end, may start with these bytes."""
    return start[:length].find(b"\0") == (length - 1 if length <= len(start) else -1)


def is_ole_data(prefix: bytes) -> bool:
    """Whether the first 16 bytes of a stream may be those of the data of an OLE 1 object: its size, then a metafile,
    with or without METAFILEPICT, or the package with a file in it, the name of which follows."""
    data = prefix[4:]
    # The start of a WMF, of any type, as far as it is there after METAFILEPICT.
    pict = data[:1] in map(bytes, zip(MODES)) and data[8:12] in {signature[:4] for signature in WMF_SIGNATURES}
    return is_wmf(data) or is_emf(data) or pict or (data[:2] == b"\2\0" and data[2:3] >= b" ")


def is_wrapper(prefix: bytes) -> bool:
    """Whether the first 16 bytes of a file may be those of a wrapper; only ``wrapped.read`` finds out what is inside."""
    if is_packed(prefix) or prefix.startswith(PLACEABLE_KEY):
        return True
    if is_spool(prefix) or is_spool_list(prefix):
        return True
    if len(prefix) < 16:
        return False
    first, second, third = struct.unpack_from("<III", prefix)
    return (
        first & 0xFFFF in CLIPBOARD_FILES
        or first in MODES
        or (first & 0xFFFF in MODES and is_wmf(prefix[8:]))
        or second in (OLE1_PRESENTATION, OLE1_STATIC)
        or (second in (OLE1_LINK, OLE1_EMBEDDING) and may_be_text(third, prefix[12:]))
        or (first in OLE2_MARKERS and second in (CF_METAFILEPICT, CF_ENHMETAFILE))
        or (first in OLE2_NAMES and may_be_text(first, prefix[4:]))
        or is_ole_data(prefix)
    )
