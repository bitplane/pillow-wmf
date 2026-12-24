"""Print spool files, .spl, as MS-EMFSPOOL describes them: a header, and an EMF for each page.

A page also has records of its own around the EMF, none of which it takes to
draw it. They say where the EMF and the fonts are, which shows without them, and
which paper and settings the printer was asked for. The EMF is already as large
as the printer can print on that paper, and as it is turned.
"""

import logging
import os
import struct
from collections.abc import Iterator

from ..binary import FormatError, Limits, check_size
from ..embedded_fonts import NO_FONTS, SIGNATURES, CarriedDesign, CarriedFont, CarriedFonts, FontReader
from ..placement import Placement
from ..type1_font import Type1Metrics
from ..type1_program import is_program
from . import loader
from .constants import CommentIdentifier, RecordType

logger = logging.getLogger("pillow_wmf")

VERSION = 0x00010000
# The version, the size with the names after it, and the offsets of those of the document and of the port.
HEADER = struct.Struct("<4I")
# The kind and the size of what follows, up to a multiple of 4.
RECORD = struct.Struct("<II")
# Those of Windows NT 4, then that of Windows 2000 and later. All hold an EMF. The kinds that say where it is differ
# only in how the page was to be printed.
METAFILE, FORM_METAFILE, BW_METAFILE, BW_FORM_METAFILE, METAFILE_DATA = 1, 9, 0xA, 0xB, 0xC
PAGES = frozenset((METAFILE, FORM_METAFILE, BW_METAFILE, BW_FORM_METAFILE, METAFILE_DATA))
ENGINE_FONT, TYPE1_FONT, DESIGN_VECTOR, SUBSET_FONT, DELTA_FONT = 2, 4, 6, 7, 8
FONTS = frozenset((ENGINE_FONT, TYPE1_FONT, DESIGN_VECTOR, SUBSET_FONT, DELTA_FONT))
# What starts a design: a signature and how many axes it has, 16 at most.
DESIGN, DESIGN_SIGNATURE, AXES = struct.Struct("<II"), 0x08007664, 16
# What starts a comment that has such records: its size, then two identifiers.
FONT_COMMENT = struct.pack("<I", CommentIdentifier.EMFSPOOL) + b"FNOT"
FONT_ID = 8  # The bytes that say which font a part belongs to.
# How many records may come before the first page, so that other files are soon turned down.
LEADING = 4096


def accepts(prefix: bytes) -> bool:
    """Whether the first 16 bytes of a file may be those of a spool file. Icons have the same version."""
    if len(prefix) < HEADER.size:
        return False
    version, size, *names = HEADER.unpack_from(prefix)
    possible = version == VERSION and size >= HEADER.size and size % 4 == 0
    return possible and all(not name or HEADER.size <= name < size for name in names)


class SpoolFile:
    """The pages of a spool file, from 0, found as they are asked for. The stream has to stay open."""

    def __init__(self, stream):
        self._stream = stream
        self._length = stream.seek(0, os.SEEK_END)
        _, self._next, *_ = HEADER.unpack(self._at(0, HEADER.size))
        self._pages: list[tuple[int, int]] = []
        self._cut = None  # The number of the page that the file ends in.
        self.ended = False  # Whether all of the pages are known.
        # The font records that are in the file itself, each with the page from which on it counts.
        self._loose: list[tuple[int, int, int, int]] = []
        self._fonts: list[tuple[CarriedFont | CarriedDesign, ...]] = []
        self._reader = FontReader()

    @classmethod
    def opened(cls, stream) -> "SpoolFile | None":
        """The pages of a stream, or None if it is no spool file. That takes a whole header of an EMF in the first."""
        stream.seek(0)
        if not accepts(stream.read(HEADER.size)):
            return None
        file = cls(stream)
        try:
            file.placement(0)
        except (EOFError, FormatError):
            return None
        return file

    def _at(self, offset: int, size: int) -> bytes:
        self._stream.seek(offset)
        return self._stream.read(max(min(size, self._length - offset), 0))

    def _step(self) -> bool:
        """Go past a record. False at the end, which nothing marks."""
        record = self._at(self._next, RECORD.size) if self._next < self._length else b""
        if len(record) < RECORD.size:
            return False
        kind, size = RECORD.unpack(record)
        start = self._next + RECORD.size
        self._next = start + -(-size // 4) * 4
        if kind in PAGES:
            if start + size > self._length:
                self._cut = len(self._pages)
                if self._pages:
                    logger.warning("%s", self._cut_off())
                    return False
            self._pages.append((start, size))
        elif kind in FONTS:
            self._loose.append((max(len(self._pages) - 1, 0), kind, start, size))
        return kind != 0

    def has(self, page: int) -> bool:
        """Whether there is such a page. One that the file ends in only counts if it is the first."""
        steps = 0
        while page >= len(self._pages) and not self.ended:
            steps += 1
            self.ended = not self._step() or not self._pages and steps > LEADING
        return 0 <= page < len(self._pages)

    def __len__(self) -> int:
        while not self.ended:
            self.has(len(self._pages))
        return len(self._pages)

    def _cut_off(self) -> str:
        return f"The file ends within page {self._cut + 1}, which is left out"

    def warning(self, page: int) -> str | None:
        """What is to be said about a page: that the one after it is missing."""
        return self._cut_off() if not self.has(page + 1) and self._cut == page + 1 else None

    def read(self, page: int, size: int) -> bytes:
        """Up to ``size`` bytes of the EMF of a page. Raises ``EOFError`` without such a page, as ``seek`` does."""
        if not self.has(page):
            raise EOFError("attempt to seek outside sequence")
        start, stated = self._pages[page]
        return self._at(start, min(size, stated))

    def placement(self, page: int) -> Placement:
        """The frame of a page. Raises ``FormatError`` if its header is damaged, and ``EOFError`` without such a page."""
        header = self.read(page, loader.HEADER_BYTES)
        if not loader.accepts(header):
            raise FormatError("No EMF header")
        return loader.placement(header)

    def fonts(self, page: int, limits: Limits) -> CarriedFonts:
        """The fonts that the file has for a page: those in it and, as each is there once, in the pages before."""
        while len(self._fonts) <= page:
            self._fonts.append(tuple(self._fonts_of(len(self._fonts), limits)))
        fonts = [font for found in self._fonts[: page + 1] for font in found]
        return self._reader.read(fonts, limits) if fonts else NO_FONTS

    def _fonts_of(self, page: int, limits: Limits) -> Iterator[CarriedFont | CarriedDesign]:
        for counts_from, kind, start, size in self._loose:
            if counts_from == page:
                data = self._at(start, min(size, limits.max_bytes + 1))
                check_size(data, limits)
                yield from _carried(kind, data)
        data = self.read(page, limits.max_bytes + 1)
        check_size(data, limits)
        if FONT_COMMENT in data:
            yield from _fonts_in(data)


def _fonts_in(data: bytes) -> Iterator[CarriedFont | CarriedDesign]:
    """The fonts in the comments of an EMF."""
    at = 0
    while at + RECORD.size <= len(data):
        kind, size = RECORD.unpack_from(data, at)
        if size < RECORD.size or size % 4 or at + size > len(data):
            return
        if kind == RecordType.COMMENT and data.startswith(FONT_COMMENT, at + 12):
            (stated,) = struct.unpack_from("<I", data, at + 8)
            place, end = at + 12 + len(FONT_COMMENT), at + min(size, 12 + stated)
            while place + RECORD.size <= end:
                font, length = RECORD.unpack_from(data, place)
                start = place + RECORD.size
                yield from _carried(font, data[start : min(start + length, end)])
                place = start + -(-length // 4) * 4
        at += size


def _carried(kind: int, data: bytes) -> Iterator[CarriedFont | CarriedDesign]:
    """The fonts in a font record."""
    if kind == ENGINE_FONT:
        yield from _files(data)
    elif kind == TYPE1_FONT:
        yield from _type1_files(data)
    elif kind == DESIGN_VECTOR:
        yield from _designs(data)
    elif kind in (SUBSET_FONT, DELTA_FONT):
        yield CarriedFont(data[FONT_ID:], part_of=data[:FONT_ID], adds=kind == DELTA_FONT)


def _files(data: bytes) -> Iterator[CarriedFont]:
    try:
        _, count = struct.unpack_from("<II", data)
        sizes = struct.unpack_from(f"<{count}I", data, 8)
    except struct.error:
        yield CarriedFont(b"", problem="The record of the font is damaged")
        return
    at = 8 + 4 * count
    # The first is at a multiple of 8 from the start of the file, which need not have been kept.
    if data[at : at + 4] not in SIGNATURES and data[at + 4 : at + 8] in SIGNATURES:
        at += 4
    for size in sizes:
        font = data[at : at + size]
        yield CarriedFont(font, problem="It is cut off" if len(font) < size else "")
        at += -(-size // 4) * 4


def _type1_files(data: bytes) -> Iterator[CarriedFont]:
    """The fonts in a record of Type 1 files. Which of them has the outlines and which the metrics, they tell."""
    try:
        _, count = struct.unpack_from("<II", data)
        ends = struct.unpack_from(f"<{count}I", data, 8)
    except struct.error:
        ends = ()
    if not ends or any(end <= start for start, end in zip((0, *ends), ends, strict=False)):
        yield CarriedFont(b"", problem="The record of the font is damaged")
        return
    at = 8 + 4 * len(ends)
    # As in ``_files``, they may start after a padding.
    if not _is_type1(data[at:]) and _is_type1(data[at + 4 :]):
        at += 4
    cut = "It is cut off" if len(data) < at + ends[-1] else ""
    metrics, outlines = [], []
    for start, end in zip((0, *ends), ends, strict=False):
        file = data[at + start : at + end]
        if Type1Metrics.accepts(file):
            metrics.append(file)
        elif is_program(file) or file[:4] in SIGNATURES:
            outlines.append(file)
    if not outlines:
        yield CarriedFont(b"", problem=cut or "It has no outlines")
    for place, file in enumerate(outlines):
        yield CarriedFont(file, metrics=metrics[place] if place < len(metrics) else b"", problem=cut)


def _is_type1(data: bytes) -> bool:
    return is_program(data) or Type1Metrics.accepts(data)


def _designs(data: bytes) -> Iterator[CarriedFont | CarriedDesign]:
    try:
        signature, count = DESIGN.unpack_from(data, FONT_ID)
        if signature != DESIGN_SIGNATURE or count > AXES:
            raise FormatError
        values = struct.unpack_from(f"<{count}i", data, FONT_ID + DESIGN.size)
    except (struct.error, FormatError):
        yield CarriedFont(b"", problem="The record of its design is damaged")
        return
    if values:
        yield CarriedDesign(data[:FONT_ID], values)
