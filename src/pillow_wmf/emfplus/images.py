"""Bitmaps and metafiles. MS-EMFPLUS 2.2.1.4, 2.2.2.2 and 2.2.2.27."""

from dataclasses import KW_ONLY, dataclass
from typing import ClassVar

from .._values import freeze_fields
from ..binary import Limits, Reader, pack
from .constants import BitmapType, ImageType, MetafileType, ObjectType, PixelFormat
from .encodings import check_count, pack_padding, read_padding
from .objects import GraphicsObject, register

INDEXED = 0x10000
PLACEABLE_HEADER_SIZE = 22
PLACEABLE_STRUCTURE_SIZE = 24  # The header as GDI+ stores it, in a structure with two bytes of padding.


@dataclass(frozen=True)
class Palette:
    """EmfPlusPalette, 2.2.2.28: ``PaletteStyle`` flags and ARGB colours."""

    colors: tuple[int, ...]
    flags: int = 0

    def __post_init__(self):
        freeze_fields(self)

    def to_bytes(self) -> bytes:
        return pack(f"II{len(self.colors)}I", self.flags, len(self.colors), *self.colors)

    @classmethod
    def read(cls, reader: Reader, limits: Limits) -> "Palette":
        flags, count = reader.unpack("II")
        check_count(count, reader, 4, limits, "palette entry")
        return cls(reader.unpack(f"{count}I"), flags)


class Image(GraphicsObject):
    """What the image records draw: a ``Bitmap`` or a ``MetafileImage``."""

    object_type: ClassVar[ObjectType] = ObjectType.IMAGE


@register
@dataclass(frozen=True)
class Bitmap(Image):
    """EmfPlusBitmap: pixels, or a compressed image file in ``data``.

    The fixed fields mean nothing for a compressed image. ``data`` runs to the
    end of the object, with any padding.
    """

    variant: ClassVar[int] = ImageType.BITMAP
    width: int
    height: int
    stride: int
    pixel_format: int
    data: bytes
    palette: Palette | None = None
    _: KW_ONLY
    bitmap_type: int = BitmapType.PIXEL

    @classmethod
    def create(cls, width: int, height: int, pixel_format: PixelFormat, data: bytes, palette: Palette | None = None):
        """An uncompressed bitmap from rows of ``row_size`` bytes, top row first."""
        return cls(width, height, row_size(width, pixel_format), pixel_format, data, palette)

    @classmethod
    def from_file(cls, data: bytes) -> "Bitmap":
        """A compressed bitmap from an image file, such as a PNG, padded to a DWORD."""
        return cls(0, 0, 0, 0, data + bytes(-len(data) % 4), bitmap_type=BitmapType.COMPRESSED)

    @property
    def compressed(self) -> bool:
        """GDI+ looks at the low bit of the type alone."""
        return bool(self.bitmap_type & BitmapType.COMPRESSED)

    @property
    def row_size(self) -> int:
        """Bytes per row as GDI+ reads them: it ignores ``stride`` and packs rows to DWORDs."""
        return row_size(self.width, self.pixel_format)

    def payload(self) -> bytes:
        if (self.palette is not None) != (not self.compressed and bool(self.pixel_format & INDEXED)):
            raise ValueError("Exactly the uncompressed indexed formats have a palette")
        fields = pack("iiiII", self.width, self.height, self.stride, self.pixel_format, self.bitmap_type)
        return fields + (self.palette.to_bytes() if self.palette else b"") + self.data

    @classmethod
    def read_payload(cls, reader: Reader, limits: Limits) -> dict:
        width, height, stride, pixel_format, bitmap_type = reader.unpack("iiiII")
        palette = None
        if not bitmap_type & BitmapType.COMPRESSED and pixel_format & INDEXED:
            palette = Palette.read(reader, limits)
        return {
            "width": width,
            "height": height,
            "stride": stride,
            "pixel_format": pixel_format,
            "data": reader.rest(),
            "palette": palette,
            "bitmap_type": bitmap_type,
        }


def row_size(width: int, pixel_format: int) -> int:
    return (width * (pixel_format >> 8 & 0xFF) + 31) // 32 * 4


@register
@dataclass(frozen=True)
class MetafileImage(Image):
    """EmfPlusMetafile: a WMF with a placeable header, or an EMF, which may contain EMF+ again.

    ``data`` is the metafile and ``placeable`` the 24-byte structure that
    precedes it in type ``WMF_PLACEABLE`` only. The stored size does not count
    that structure. GDI+ reads every other type as an EMF, so it refuses a
    WMF of type ``WMF``.
    """

    variant: ClassVar[int] = ImageType.METAFILE
    metafile_type: int
    data: bytes
    placeable: bytes = b""
    padding: bytes | None = None

    @classmethod
    def from_placeable(cls, data: bytes) -> "MetafileImage":
        """From a WMF file that starts with a placeable header."""
        header = data[:PLACEABLE_HEADER_SIZE]
        placeable = header + bytes(PLACEABLE_STRUCTURE_SIZE - PLACEABLE_HEADER_SIZE)
        return cls(MetafileType.WMF_PLACEABLE, data[PLACEABLE_HEADER_SIZE:], placeable)

    def metafile(self, limits: Limits | None = None):
        """The decoded ``wmf.Metafile`` or ``emf.Metafile``; FormatError if it is neither.

        Only this level is decoded. A caller that follows the images of
        embedded metafiles must bound their nesting.
        """
        # The EMF package may import this one to play it.
        from .. import emf, wmf

        if self.metafile_type == MetafileType.WMF_PLACEABLE:
            return wmf.Metafile.from_bytes(self.placeable[:PLACEABLE_HEADER_SIZE] + self.data, limits=limits)
        return emf.Metafile.from_bytes(self.data, limits=limits)

    def payload(self) -> bytes:
        expected = PLACEABLE_STRUCTURE_SIZE if self.metafile_type == MetafileType.WMF_PLACEABLE else 0
        if len(self.placeable) != expected:
            raise ValueError(f"Metafile type {self.metafile_type} needs {expected} bytes of placeable header")
        prefix = pack("II", self.metafile_type, len(self.data)) + self.placeable
        return prefix + self.data + pack_padding(len(self.data), self.padding)

    @classmethod
    def read_payload(cls, reader: Reader, limits: Limits) -> dict:
        metafile_type, size = reader.unpack("II")
        placeable = reader.take(PLACEABLE_STRUCTURE_SIZE) if metafile_type == MetafileType.WMF_PLACEABLE else b""
        data = reader.take(size)
        return {
            "metafile_type": metafile_type,
            "data": data,
            "placeable": placeable,
            "padding": read_padding(reader, size),
        }
