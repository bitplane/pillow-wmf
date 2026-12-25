"""Immutable GDI inputs, independent of metafile record layouts."""

from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING, Protocol

from PIL import Image

from ._values import freeze_fields
from .binary import pack
from .dib_header import dib_header, row_bytes

if TYPE_CHECKING:
    from .clip import PolygonRegion

# The bits of a pixel and Pillow's name for its layout in a DIB, for each image mode that fits one unchanged.
IMAGE_MODES = {"1": (1, "1"), "L": (8, "L"), "P": (8, "P"), "RGB": (24, "BGR"), "RGBX": (24, "BGR")}
# What to do with the modes whose samples go beyond eight bits.
WIDE_MODES = ("I", "F")


@dataclass(frozen=True)
class EncodedText:
    """Text bytes decoded with the selected font and code-page environment.

    Explicit advances retain source-byte indexing until decoding determines
    character spans and the environment's spacing convention.
    """

    data: bytes

    def __post_init__(self) -> None:
        freeze_fields(self)
        if not isinstance(self.data, bytes):
            raise TypeError("Encoded text must contain bytes")

    def __len__(self) -> int:
        return len(self.data)


@dataclass(frozen=True)
class GlyphIndices:
    """Font-local glyph IDs; advances index glyphs, not encoded bytes."""

    indices: tuple[int, ...]
    # Whether they came in a string of bytes, as ExtTextOutA receives them.
    encoded: bool = field(default=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        freeze_fields(self)
        if any(not 0 <= index <= 65535 for index in self.indices):
            raise ValueError("Glyph indices must fit unsigned words")

    def __len__(self) -> int:
        return len(self.indices)


@dataclass(frozen=True)
class UnicodeText:
    """UTF-16 text, as ExtTextOutW receives it.

    ``text`` holds one character per UTF-16 code unit, so a supplementary
    character is a surrogate pair; explicit advances index code units.
    """

    text: str

    def __post_init__(self) -> None:
        if not isinstance(self.text, str):
            raise TypeError("Unicode text must be a str")
        units = self.text.encode("utf-16-le", "surrogatepass")
        object.__setattr__(
            self, "text", "".join(chr(int.from_bytes(units[i : i + 2], "little")) for i in range(0, len(units), 2))
        )

    @classmethod
    def from_utf16(cls, data: bytes) -> "UnicodeText":
        return cls("".join(chr(int.from_bytes(data[i : i + 2], "little")) for i in range(0, len(data) - 1, 2)))

    def utf16(self) -> bytes:
        return b"".join(ord(unit).to_bytes(2, "little") for unit in self.text)

    def __len__(self) -> int:
        return len(self.text)


@dataclass(frozen=True)
class PolyText:
    """One of the texts that PolyTextOut draws, with the arguments of ``ext_text_out``."""

    x: int
    y: int
    text: EncodedText | UnicodeText | GlyphIndices | str | bytes
    options: int = 0
    rectangle: tuple[int, int, int, int] | None = None
    advances: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        freeze_fields(self)


@dataclass(frozen=True)
class EncodedFaceName:
    """A legacy face name decoded using the caller's ANSI environment."""

    data: bytes

    def __post_init__(self) -> None:
        freeze_fields(self)
        if not isinstance(self.data, bytes):
            raise TypeError("Encoded face names must contain bytes")


@dataclass(frozen=True)
class FontRequest:
    height: int = 0
    width: int = 0
    escapement: int = 0
    orientation: int = 0
    weight: int = 0
    italic: int = 0
    underline: int = 0
    strikeout: int = 0
    charset: int = 0
    out_precision: int = 0
    clip_precision: int = 0
    quality: int = 0
    pitch_and_family: int = 0
    face_name: str | EncodedFaceName = ""

    def __post_init__(self) -> None:
        # Accept legacy API callers without making bytes the logical contract.
        if isinstance(self.face_name, (bytes, bytearray, memoryview)):
            object.__setattr__(self, "face_name", EncodedFaceName(bytes(self.face_name)))
        elif not isinstance(self.face_name, (str, EncodedFaceName)):
            raise TypeError("Font face name must be text or an encoded face name")


class FormatFont(Protocol):
    """A font as a file format has it, such as the WMF ``Font``, which says what it is to GDI."""

    def to_gdi(self, operation: str) -> FontRequest: ...


@dataclass(frozen=True)
class PaletteEntries:
    entries: tuple[tuple[int, int, int, int], ...] = ()

    def __post_init__(self) -> None:
        freeze_fields(self)
        if any(len(entry) != 4 or any(not 0 <= value <= 255 for value in entry) for entry in self.entries):
            raise ValueError("Palette entries must contain four bytes")


@dataclass(frozen=True)
class PaletteUpdate:
    start: int
    entries: tuple[tuple[int, int, int, int], ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "entries", PaletteEntries(self.entries).entries)
        if self.start < 0:
            raise ValueError("Palette entry offset must be nonnegative")


@dataclass(frozen=True)
class RegionGeometry:
    """Logical rectangles; empty geometry is a valid empty region."""

    rectangles: tuple[tuple[int, int, int, int], ...] = ()

    def __post_init__(self) -> None:
        freeze_fields(self)
        if any(len(rectangle) != 4 for rectangle in self.rectangles):
            raise ValueError("Region rectangles require four coordinates")

    @cached_property
    def data(self) -> bytes:
        """As a RegionData object (MS-EMF 2.2.24), which all records that draw the region share."""
        rectangles = self.rectangles
        lefts, tops, rights, bottoms = zip(*rectangles, strict=True) if rectangles else ((0,),) * 4
        bound = min(lefts), min(tops), max(rights), max(bottoms)
        header = pack("4I4i", 32, 1, len(rectangles), 16 * len(rectangles), *bound)
        return header + b"".join(pack("4i", *rectangle) for rectangle in rectangles)


@dataclass(frozen=True)
class RegionOutline:
    """A ``RegionGeometry`` given by polygons, which can be huge: its rectangles are found once they are asked for."""

    polygons: "PolygonRegion"

    @cached_property
    def rectangles(self) -> tuple[tuple[int, int, int, int], ...]:
        return tuple(self.polygons.whole().rectangles())

    @cached_property
    def data(self) -> bytes:
        return RegionGeometry(self.rectangles).data


@dataclass(frozen=True)
class BitmapData:
    """Encoded bitmap bytes, not decoded or certified as renderable."""

    format: str
    data: bytes

    def __post_init__(self) -> None:
        freeze_fields(self)
        if self.format not in ("dib", "bitmap16", "pattern16"):
            raise ValueError("Unknown bitmap representation")
        if not isinstance(self.data, bytes):
            raise TypeError("Bitmap data must be immutable bytes")

    @classmethod
    def from_image(cls, image: Image.Image) -> "BitmapData":
        """A packed DIB with exactly the pixels of a Pillow image, for calls such as ``stretch_dib``.

        Images in modes 1, L, P, RGB and RGBX fit without a change. Others raise
        ValueError, because converting them loses something: transparency, the
        range of the samples or the exact colours.
        """
        image.load()
        if image.has_transparency_data:
            raise ValueError(
                "The image has transparency, which a DIB cannot keep: paste it on a background first, "
                'or drop the transparency with convert("RGBA").convert("RGB")'
            )
        return opaque_dib(image)


def opaque_dib(image: Image.Image) -> BitmapData:
    """``BitmapData.from_image``, without a look at what the image says of transparency."""
    if image.mode not in IMAGE_MODES:
        if image.mode.startswith(WIDE_MODES):
            advice = 'scale its values to 0 to 255 and use convert("L")'
        else:
            advice = 'use convert("RGB")'
        raise ValueError(f"A DIB cannot keep the pixels of mode {image.mode}: {advice} first")
    depth, layout = IMAGE_MODES[image.mode]
    width, height = image.size
    if not width or not height:
        raise ValueError("The image has no pixels")
    stride = row_bytes(width, depth)
    if stride * height >= 1 << 32:
        raise ValueError(f"An image of {width}x{height} pixels is too large for a DIB")
    if image.mode == "P":
        # A full table, since pixels may go beyond the palette of the image, where Pillow has black.
        table = image.im.getpalette("RGB", "BGRX").ljust(1024, b"\0")
    else:
        greys = {1: (0, 255), 8: range(256)}.get(depth, ())
        table = b"".join(bytes((grey, grey, grey, 0)) for grey in greys)
    header = dib_header(width, height, depth, image_size=stride * height)
    return BitmapData("dib", header + table + image.tobytes("raw", layout, stride, -1))


@dataclass(frozen=True, eq=False)
class PlayedSource(BitmapData):
    """The source of a transfer that is played, with the record that it is from.

    Windows plays some records with other calls than ours, which shows when those are recorded.
    ``bitmap`` is what the record holds, even if the call draws something else.
    """

    bitmap: BitmapData
    record: object

    @property
    def from_wmf(self) -> bool:
        """An EMF record has the header of its bitmap apart from the bits."""
        return not hasattr(self.record, "bitmap_info")

    @classmethod
    def of(cls, record, bitmap: BitmapData, drawn: BitmapData | None = None) -> "PlayedSource":
        """``drawn`` is what the call transfers, if it isn't the bitmap."""
        drawn = drawn or bitmap
        return cls(drawn.format, drawn.data, bitmap, record)

    def __eq__(self, other):
        """It stands for the bitmap that is transferred."""
        return isinstance(other, BitmapData) and (self.format, self.data) == (other.format, other.data)

    __hash__ = BitmapData.__hash__
