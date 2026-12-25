"""The fonts that a file carries, as it has them, and those of them that can be drawn with."""

import struct
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING

from .font_requests import FontSubstitution, FontsWhenNeeded, ready

if TYPE_CHECKING:
    from .font import FontFace
    from .text import FontCollection

COLLECTION = b"ttcf"
# Compressed fonts are none of them: they could unpack to any size.
SIGNATURES = (b"\0\1\0\0", b"true", b"OTTO", COLLECTION)


@dataclass(frozen=True, eq=False)
class CarriedFont:
    """A font as a file has it: a whole file of its own, or a part of a font."""

    data: bytes
    # Which font it is a part of, None for a whole one.
    part_of: bytes | None = None
    # Whether it only adds to the parts before it.
    adds: bool = False
    # Why it cannot be used, if that shows before it is read.
    problem: str = ""
    # The file that a Type 1 font has its metrics in.
    metrics: bytes = b""

    @property
    def size(self) -> int:
        return len(self.data) + len(self.metrics)

    @cached_property
    def checksums(self) -> frozenset[int]:
        """What the file may know the font by. Which of the files of a Type 1 font counts, no one says."""
        return frozenset(map(_checksum, filter(None, (self.data, self.metrics))))


@dataclass(frozen=True, eq=False)
class CarriedDesign:
    """Which design of a multiple master font a file asks for."""

    # What it knows the font by: a checksum, and a number that means nothing outside of the program that printed.
    font: bytes
    values: tuple[int, ...]


def _checksum(data: bytes) -> int:
    """The checksum of a font file, by MS-EMFSPOOL."""
    total = 0
    for (word,) in struct.iter_unpack("<I", data[: len(data) // 4 * 4]):
        total = 257 * total + word & 0xFFFFFFFF
    return max(total, 2)


@dataclass(frozen=True)
class CarriedFonts:
    """The faces that a page of a file is drawn with first, and the fonts that had to be left out."""

    faces: tuple["FontFace", ...] = ()
    left_out: tuple[FontSubstitution, ...] = ()

    def over(self, fonts: "FontCollection | FontsWhenNeeded") -> "FontCollection | FontsWhenNeeded":
        """A collection that has these faces before those of ``fonts``."""
        return ready(fonts).carrying(self.faces) if self.faces else fonts

    def report(self, fonts: "FontCollection | FontsWhenNeeded") -> None:
        """Say what was left out, like the substitutions of a collection."""
        for font in self.left_out:
            ready(fonts).record(font)

    @contextmanager
    def lent_to(self, target):
        """Have a context or a ``Graphics`` draw with these faces too, in the block."""
        if not (self.faces or self.left_out):
            yield
            return
        from .text import FontCollection

        # Those that draw and record in one have two contexts, and a Graphics draws text by its engine.
        holders = [target, *(getattr(target, name, None) for name in ("drawing", "recorder", "text"))]
        own = [
            (holder, holder.fonts)
            for holder in holders
            if isinstance(getattr(holder, "fonts", False), FontCollection | None)
        ]
        try:
            for holder, fonts in own:
                # A recorder needs none, and measures with an empty collection.
                collection = FontCollection() if fonts is None else fonts
                self.report(collection)
                holder.fonts = self.over(collection)
            yield
        finally:
            for holder, fonts in own:
                holder.fonts = fonts


NO_FONTS = CarriedFonts()
