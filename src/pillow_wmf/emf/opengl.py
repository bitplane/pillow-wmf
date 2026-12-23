"""What a program drew with OpenGL into an EMF, as its GLSRECORD and GLSBOUNDEDRECORD hold it.

MS-EMF doesn't describe the data. It is a row of commands of the OpenGL Stream
Codec, as a recording by Windows shows: a 16-bit code and a 16-bit length in
32-bit words, then the arguments. If both are 0, 32-bit ones follow. The length
counts its own words too.
"""

import struct

from .file import Metafile
from .system import GlsBoundedRecord, GlsRecord

# Codes below this are of the stream itself, such as its begin and its end. The
# others follow the dispatch table of OpenGL 1.1, which Mesa publishes as well.
FUNCTIONS = 64
DRAWING = frozenset(
    FUNCTIONS + place
    for place in (
        7,  # glBegin
        8,  # glBitmap
        *range(86, 94),  # glRect
        203,  # glClear
        213,  # glAccum
        236,  # glEvalMesh1
        238,  # glEvalMesh2
        255,  # glCopyPixels
        257,  # glDrawPixels
        310,  # glDrawArrays
        311,  # glDrawElements
    )
)


def commands(data: bytes):
    """The code and the arguments of each command, up to one that is damaged."""
    position = 0
    while position + 4 <= len(data):
        code, words = struct.unpack_from("<HH", data, position)
        start = position + 4
        if not code and not words:
            if position + 12 > len(data):
                return
            code, words = struct.unpack_from("<II", data, start)
            start = position + 12
        position += 4 * words
        if not start <= position <= len(data):
            return
        yield code, data[start:position]


def has_drawing(metafile: Metafile) -> bool:
    """Whether a function that draws is among the commands, whatever its arguments and the state let it draw.

    The header says whether there are any such records, so other files need no search.
    """
    return bool(metafile.header.opengl) and any(
        code in DRAWING
        for record in metafile.records
        if isinstance(record, GlsRecord | GlsBoundedRecord)
        for code, _ in commands(record.data)
    )
