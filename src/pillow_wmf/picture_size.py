"""How many pixels a picture is drawn with: what its file says, and what the options ``size`` and ``dpi`` ask for."""

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Self

from PIL import Image

from .limits import DEFAULT_MAX_PAINTED_PIXELS
from .placement import Placement
from .playback import PlaybackMode
from .wmf import loader as wmf_loader
from .wmf.page import MetafilePict

# Of a file that says nothing about its size.
DEFAULT_SIZE = (128, 128)


@dataclass(frozen=True)
class NaturalSize:
    """What a file says about its size.

    ``frame`` gives the picture its real size, and comes from the headers, the
    clipboard or an embedded EMF. ``page_dpi`` is the resolution GDI draws at
    whatever the size, for a page in real units.
    """

    pixels: tuple[int, int] = DEFAULT_SIZE
    frame: Placement | None = None
    page_dpi: tuple[float, float] | None = None

    @classmethod
    def placed(cls, placement: Placement) -> Self:
        """By what the headers give."""
        left, top, right, bottom = placement.bounds
        inch = placement.units_per_inch
        return cls(
            placement.size or (max(1, (right - left) * 72 // inch), max(1, (bottom - top) * 72 // inch)), placement
        )

    @classmethod
    def paged(cls, start: bytes, pict: MetafilePict | None) -> Self:
        """By the first ``wmf_loader.PAGE_BYTES`` of a WMF whose headers give nothing."""
        page = wmf_loader.page(start, Image.MAX_IMAGE_PIXELS or DEFAULT_MAX_PAINTED_PIXELS, pict)
        if page is None:
            return cls()
        if isinstance(page, Placement):
            return cls(page.size, page)
        return cls(page.size, page_dpi=page.dpi)

    def at(self, dpi) -> tuple[int, int]:
        """The size of the picture at this resolution, one number or a pair."""
        if self.frame is None:
            raise ValueError("DPI requires valid placeable bounds; use size instead")
        left, top, right, bottom = self.frame.bounds
        return tuple(
            max(1, int(extent * value / self.frame.units_per_inch))
            for extent, value in zip((right - left, bottom - top), resolution(dpi), strict=True)
        )

    def dpi(self, size: tuple[int, int], playback: PlaybackMode | str) -> tuple[float, float] | None:
        """The resolution of the picture at this size; without a real size there is none."""
        if self.frame is not None:
            left, top, right, bottom = self.frame.bounds
            if right > left and bottom > top:
                inch = self.frame.units_per_inch
                return size[0] * inch / (right - left), size[1] * inch / (bottom - top)
        # GDI+ fits what is drawn to the canvas, so the units of a page mean nothing then.
        return self.page_dpi if playback == PlaybackMode.GDI else None


def resolution(dpi) -> tuple[float, float]:
    """The horizontal and vertical resolution that a ``dpi`` option gives as one number or a pair."""
    pair = tuple(dpi) if isinstance(dpi, (tuple, list)) else (dpi, dpi)
    if len(pair) != 2 or any(not math.isfinite(v) or v <= 0 for v in pair):
        raise ValueError("DPI must contain two positive finite values")
    return pair


def chosen_size(size, dpi, natural: Callable[[], NaturalSize]) -> tuple[int, int]:
    """The size to draw at by the options. Without either it is that of the file, which is only looked for if needed."""
    if size is not None and dpi is not None:
        raise ValueError("Specify size or dpi, not both")
    if size is None:
        size = natural().pixels if dpi is None else natural().at(dpi)
    if len(size) != 2 or any(not isinstance(v, int) or isinstance(v, bool) or v <= 0 for v in size):
        raise ValueError("Size must contain two positive integers")
    return tuple(size)
