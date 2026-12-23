"""Legacy device-dependent bitmap storage, independent of DIB headers."""

from dataclasses import dataclass
from struct import pack, unpack_from

from .binary import ResourceLimitError
from .bitmap import DEFAULT_MAX_BITMAP_PIXELS, RejectedBitmap, RGBBitmap, bitfield_color, validate_masks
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

    def decode(self, *, colors=None, masks=None, replicate_channels=True):
        """The pixels, from ``colors`` for indexed depths and ``masks`` for 16 bits.

        Only the monochrome table and the 24- and 32-bit masks are implied.
        Playback decodes only 1-, 8- and 32-bit device bitmaps and gives 8
        bits its colours, so a missing table or masks is a caller's error.
        """
        if not self.complete:
            raise ValueError("Bitmap16 layout without its bits")
        if self.depth <= 8 and colors is None:
            if self.depth != 1:
                raise ValueError("Indexed Bitmap16 needs the caller's device colour table")
            colors = ((0, 0, 0), (255, 255, 255))
        if self.depth == 16:
            if masks is None:
                raise ValueError("16-bit Bitmap16 needs the caller's device channel masks")
            if len(masks) != 3:
                raise ValueError("Three device channel masks required")
            validate_masks(masks, self.depth)
        elif self.depth > 16:
            masks = (0xFF0000, 0xFF00, 0xFF)
        pixels = bytearray()
        for y in range(self.height):
            start = self.offset + y * self.stride
            for x in range(self.width):
                if self.depth <= 8:
                    value = (self.data[start + x * self.depth // 8] >> (8 - self.depth - x * self.depth % 8)) & (
                        (1 << self.depth) - 1
                    )
                    if value >= len(colors):
                        raise ValueError("Bitmap16 pixel outside the device colour table")
                    pixels.extend(colors[value])
                else:
                    size = self.depth // 8
                    value = int.from_bytes(self.data[start + x * size : start + (x + 1) * size], "little")
                    pixels.extend(bitfield_color(value, masks, replicate=replicate_channels))
        return RGBBitmap(self.width, self.height, bytes(pixels))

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
        rows = (self.data[self.offset + y * self.stride :][:used] for y in range(self.height))
        stride = _word_stride(self.width * self.device)
        data = b"".join(rows).ljust(stride * self.height, b"\0")[: stride * self.height]
        return Bitmap16Layout(self.width, self.height, self.device, stride, data, 0, device=self.device, complete=True)


def monochrome_layout(bitmap: RGBBitmap) -> Bitmap16Layout:
    """The monochrome device bitmap of an image in black and white."""
    stride, width = _word_stride(bitmap.width), bitmap.width
    data = bytearray(stride * bitmap.height)
    for at, value in enumerate(bitmap.pixels[::3]):
        if value:
            y, x = divmod(at, width)
            data[y * stride + (x >> 3)] |= 0x80 >> (x & 7)
    return Bitmap16Layout(width, bitmap.height, 1, stride, bytes(data), 0, device=1, complete=True)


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
        raise ResourceLimitError("Decoded bitmap pixel limit exceeded")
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
