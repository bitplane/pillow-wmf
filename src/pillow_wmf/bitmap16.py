"""Legacy device-dependent bitmap storage, independent of DIB headers."""

from dataclasses import dataclass
from struct import pack, unpack_from

from PIL import Image

from .binary import ResourceLimitError
from .bitmap import DEFAULT_MAX_BITMAP_PIXELS, ROW_BAND, DIBLayout, IndexedBitmap, RejectedBitmap, RGBBitmap
from .limits import largest_bitmap
from .objects import BitmapData


def _word_stride(bits):
    return ((bits + 15) >> 4) * 2


def device_depth(planes, bits_per_pixel):
    """The device format CreateBitmap gives a bitmap, or None if it fails.

    Planes and bits per pixel multiply; the product rounds up to the next
    of 1, 4, 8, 16, 24 and 32 bits. Either factor or the product above 32
    fails, and so does a zero product, which sizes the bits as empty.
    """
    product = planes * bits_per_pixel
    if planes > 32 or bits_per_pixel > 32 or not 0 < product <= 32:
        return None
    return next(depth for depth in (1, 4, 8, 16, 24, 32) if product <= depth)


def _bits_size(width, height, planes, bits_per_pixel):
    """GetBitmap16Size: the WORD-aligned bits of all planes, or None on overflow.

    Width and height are signed WORDs that the checks treat as unsigned
    DWORDs, so a negative dimension overflows or asks for gigabytes.
    """
    product = (width & 0xFFFFFFFF) * planes
    if product > 0xFFFFFFFF:
        return None
    product *= bits_per_pixel
    if product > 0xFFFFFFFF - 15:
        return None
    size = _word_stride(product) * (height & 0xFFFFFFFF)
    return size if size <= 0xFFFFFFFF else None


@dataclass(frozen=True)
class Bitmap16Layout:
    """A Bitmap16 header and the bits that follow it.

    ``depth`` is the stored bits per pixel and ``stride`` the row pitch
    read from ``data`` at ``offset``. ``device`` is the depth of the bitmap
    CreateBitmap makes from it, and is None if creation fails; ``complete``
    means the record holds the bits that playback requires.
    """

    width: int
    height: int
    depth: int
    stride: int
    data: bytes
    offset: int
    planes: int = 1
    device: int | None = None
    complete: bool = False

    @property
    def selects(self):
        """Whether the bitmap selects into a memory DC compatible with the 32-bit reference DC."""
        return self.device in (1, 32)

    def _rows(self, used):
        """The first ``used`` bytes of each row."""
        starts = range(self.offset, self.offset + self.stride * self.height, self.stride)
        return (self.data[start : start + used] for start in starts)

    def decode(self, *, colors=None):
        """The pixels, from ``colors`` for indexed depths.

        Only the monochrome table and the masks of 24 and 32 bits are implied. The RGB device
        shows no bitmap of 16 bits, whose masks would be the device's.
        """
        if colors is None and self.depth == 1:
            colors = ((0, 0, 0), (255, 255, 255))
        if not self.complete:
            raise ValueError("Bitmap16 layout without its bits")
        if self.depth not in (1, 4, 8, 24, 32) or self.depth <= 8 and colors is None:
            raise ValueError(f"Bitmap16 of {self.depth} bits needs the device's colours")
        used = _word_stride(self.width * self.depth)
        padding = bytes(-used % 4)  # The rows of a DIB are DWORD-aligned.
        data = b"".join(row + padding for row in self._rows(used))
        masks = (0xFF0000, 0xFF00, 0xFF)
        return DIBLayout(self.width, self.height, True, data, 0, self.depth, 0, 0, colors, masks, 40).decode()

    def device_bitmap(self):
        """The bitmap CreateBitmap makes, as a layout in its device format.

        Rows of the stored depth are packed at their WORD pitch and copied,
        as one block, into WORD-aligned rows of the device depth; bits past
        the block are zero. A zero dimension makes the stock 1x1 monochrome
        bitmap instead.
        """
        if self.device is None:
            raise ValueError("CreateBitmap fails for this bitmap")
        if not self.width or not self.height:
            return Bitmap16Layout(1, 1, 1, 2, bytes(2), 0, device=1, complete=True)
        used = _word_stride(self.width * self.planes * self.depth)
        stride = _word_stride(self.width * self.device)
        data = b"".join(self._rows(used)).ljust(stride * self.height, b"\0")[: stride * self.height]
        return Bitmap16Layout(self.width, self.height, self.device, stride, data, 0, device=self.device, complete=True)


def monochrome_layout(bitmap: RGBBitmap | IndexedBitmap) -> Bitmap16Layout:
    """The monochrome device bitmap of an image in black and white."""
    width, height, stride = bitmap.width, bitmap.height, _word_stride(bitmap.width)
    bits, count = bytearray(), max(1, ROW_BAND // width)
    for top in range(0, height, count):
        rows = min(count, height - top)
        levels = Image.frombytes("L", (width, rows), bitmap.rows(top, top + rows)[::3])
        bits += levels.point(lambda value: 255 * (value > 0), "1").tobytes("raw", "1", stride)
    return Bitmap16Layout(width, height, 1, stride, bytes(bits), 0, device=1, complete=True)


def read_bitmap16(bitmap, *, native_pattern=False, max_pixels=DEFAULT_MAX_BITMAP_PIXELS):
    """Read a Bitmap16 as WMF playback creates it.

    A ``bitmap16`` source is checked as PlayMetaFileRecord sizes a
    transfer's embedded bitmap: the bits of every plane, at the WORD pitch
    derived from width and depth. A ``pattern16`` source is checked as
    CreateBitmapIndirect reads it: one plane, an even, nonzero stored pitch
    that holds a row, and bits for the larger of that pitch and the derived
    one. A bitmap failing these checks raises RejectedBitmap.
    """
    if max_pixels < 0:
        raise ValueError("Bitmap pixel limit must be nonnegative")
    if bitmap.format not in ("bitmap16", "pattern16"):
        # Files give only these to the transfers and pattern brushes that call this.
        raise ValueError(f"Caller passed {bitmap.format} storage, not a Bitmap16 or legacy pattern")
    pattern = bitmap.format == "pattern16"
    if native_pattern and not pattern:
        raise ValueError("Native pattern layout requires pattern16 storage")
    offset = (36 if native_pattern else 32) if pattern else 10
    if len(bitmap.data) < offset:
        raise RejectedBitmap("Truncated Bitmap16 header")
    _, width, height, width_bytes, planes, depth = unpack_from("<hhhhBB", bitmap.data)
    size = _bits_size(width, height, planes, depth)
    if pattern:
        derived = _word_stride(width * depth)
        if (
            planes != 1
            or width_bytes <= 0
            or width_bytes % 2
            or width_bytes < derived
            or (depth and width > 0x7FFFFFF0 // depth)
        ):
            raise RejectedBitmap("Invalid Bitmap16 pattern scanline size or plane count")
        stride = width_bytes
        if size is not None:
            size = max(size, width_bytes * height)
    else:
        stride = _word_stride(width * planes * depth)
        if not size:
            raise RejectedBitmap("Empty Bitmap16 bits")  # Transfers require some bits.
    if size is None or len(bitmap.data) < offset + size:
        raise RejectedBitmap("Truncated Bitmap16 bits")
    if width < 0 or height < 0:
        raise RejectedBitmap("Negative Bitmap16 dimensions")
    if width * height > largest_bitmap(max_pixels, len(bitmap.data)):
        raise ResourceLimitError("Decoded bitmap pixel limit exceeded, which a larger max_bitmap_pixels raises")
    zero = not width or not height
    device = 1 if zero else device_depth(planes, depth)
    return Bitmap16Layout(width, height, depth, stride, bitmap.data, offset, planes, device, complete=True)


def encode_bitmap16(width, height, samples, *, depth=1, pattern=False, native_pattern=False):
    """Write WORD rows without a colour table.

    ``pattern=True`` writes the documented 32-byte Pattern Object header.
    Add ``native_pattern=True`` for Windows' 36-byte playback layout.
    """
    if native_pattern and not pattern:
        raise ValueError("Native pattern layout requires pattern16 storage")
    samples = tuple(samples)
    if not 0 < width <= 32767 or not 0 < height <= 32767 or len(samples) != width * height:
        raise ValueError("Invalid Bitmap16 dimensions or sample count")
    if depth not in (1, 4, 8, 16, 24, 32) or any(not 0 <= v < 1 << depth for v in samples):
        raise ValueError("Invalid Bitmap16 depth or sample")
    stride = ((width * depth + 15) // 16) * 2
    if stride > 32767:
        raise ValueError("Bitmap16 scanline size outside signed WORD range")
    reserved = bytes(26 if native_pattern else 22) if pattern else b""
    data = bytearray(pack("<hhhhBB", 0, width, height, stride, 1, depth) + reserved)
    for y in range(height):
        row = bytearray(stride)
        for x, value in enumerate(samples[y * width : (y + 1) * width]):
            if depth < 8:
                row[x * depth // 8] |= value << (8 - depth - x * depth % 8)
            else:
                size = depth // 8
                row[x * size : (x + 1) * size] = value.to_bytes(size, "little")
        data.extend(row)
    return BitmapData("pattern16" if pattern else "bitmap16", bytes(data))
