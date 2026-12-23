"""The pixels of TIFF files as Windows decodes them. ``tiff_files`` reads what Pillow cannot, or reads otherwise."""

from array import array

from PIL import Image

from ..budget import charge_bitmap_work
from ..gdi import UnsupportedOperation
from ..limits import FILTERED_PIXEL_WORK
from . import tiff_files, tiff_samples
from .constants import PixelFormat
from .decoding import GREY_WORK, DamagedImage, check_convertible, decoded, open_image, profiled, rgba
from .jpeg_files import frame_marker, load_jpeg, scanned_components, with_components
from .light import COLOR_STEPS, GREY_STEPS
from .pixels import StoredPixels, UnreadableImage, check_size
from .tiff_samples import PREMULTIPLIED, PROFILED, STRAIGHT, UNSPECIFIED

# How Pillow reads JPEG of so many samples without changing them.
TIFF_JPEG_SAMPLES = {
    2: (tiff_files.GREY, [STRAIGHT]),
    3: (tiff_files.RGB, None),
    4: (tiff_files.SEPARATED, None),
}
JPEG_BYTE_WORK = 2  # Of finding the scans of a sample.
TIFF_JPEG_FRAMES = (0xC0, 0xC1, 0xC2, None)  # Baseline, extended and progressive; the decoder fails without any.


def load_tiff(data: bytes, limit: int) -> StoredPixels:
    found = _directory(data)
    if found.ignored.get(tiff_files.COMPRESSION) == tiff_files.IFD:
        raise UnreadableImage("Windows does not open a TIFF image whose compression is the place of a directory")
    if found.ignored.get(tiff_files.BITS) == tiff_files.DOUBLE:
        raise UnreadableImage("Windows does not open a TIFF image whose bits per sample are in 64-bit floating point")
    if min(found.value(data, tiff_files.WIDTH, 0), found.value(data, tiff_files.HEIGHT, 0)) < 1:
        raise UnreadableImage("A TIFF image without pixels")
    if not found.values(data, tiff_files.BITS, [1]):  # Without values that can be read, there is one bit.
        raise UnreadableImage("Windows does not open a TIFF image whose bits per sample have no value")
    photometric = found.value(data, tiff_files.PHOTOMETRIC)
    if photometric == tiff_files.PALETTE and not found.values(data, tiff_files.COLORMAP):
        raise UnreadableImage("Windows does not open a TIFF image of indexes without colours for them")
    compression = found.value(data, tiff_files.COMPRESSION, tiff_files.RAW)
    if compression == tiff_files.OLD_JPEG:
        jpeg, rebuilt = tiff_files.old_jpeg(data, found)
        picture = load_jpeg(jpeg, limit)
        picture.without_alpha = False  # The decoder of TIFF gives alpha for a table to change.
        picture.dpi = tiff_files.dots_per_inch(data, found)  # Not that of the JPEG file.
        if rebuilt:
            picture.approximation = tiff_files.REBUILT_JPEG
        return picture
    tiff_samples.check_samples(data, found)
    size = tiff_files.unknown_compression(data, found)
    if size is not None:
        return _tiff_zeros(data, found, size, limit)
    bits = found.values(data, tiff_files.BITS, [1])[0]
    predictor = tiff_files.predictor(data, found)
    sample_format = found.value(data, tiff_files.SAMPLE_FORMAT, 1)
    # Only LZW and deflate have a predictor; Windows refuses one that it does not know or cannot undo.
    if predictor not in (1, 2, tiff_files.FLOATING):
        raise UnreadableImage(f"Windows does not open a TIFF image of predictor {predictor}")
    if predictor == tiff_files.FLOATING and sample_format != tiff_files.FLOAT:
        raise UnreadableImage("Windows does not open a TIFF image whose predictor is for floating point numbers")
    if predictor == 2 and bits not in (8, 16):
        raise UnreadableImage(f"Windows does not open a TIFF image of {bits}-bit samples with the predictor")
    # Pillow reads files, so each step gives a file, with its directory, that Pillow reads as Windows does.
    data, found = _changed(data, found, tiff_files.normalised(data, found))
    tiff_files.check_decoded(data, found, limit)
    if compression == tiff_files.JPEG:
        _check_frames(data, found)
    data, found = _changed(data, found, tiff_files.decoded(data, found))
    try:
        return _tiff_pixels(data, found, limit)
    except DamagedImage:
        if compression == tiff_files.JPEG:
            # Pillow fails where the decoder refuses the header of a strip, and Windows draws nothing.
            raise UnreadableImage("Windows does not draw a TIFF image in JPEG whose decoder fails") from None
        # Windows draws what the decoder wrote before it stopped, and zeros after it.
        zeroed = tiff_files.decoded(data, found, damaged=True)
        if zeroed is None:
            raise
        return _tiff_pixels(*_changed(data, found, zeroed), limit)


def _directory(data: bytes) -> tiff_files.Directory:
    found = tiff_files.directory(data)
    if found is None:
        raise UnreadableImage("Windows does not open a TIFF image whose directory goes beyond the file")
    return found


def _changed(data: bytes, found: tiff_files.Directory, result: bytes | None) -> tuple[bytes, tiff_files.Directory]:
    """The file that a step gave with its directory, or the one before if it had nothing to change."""
    if result is None or result is data:
        return data, found
    return result, _directory(result)


def _check_frames(data: bytes, found: tiff_files.Directory) -> None:
    pieces = tiff_files.layout(data, found)
    for offset, count in zip(pieces.offsets, pieces.counts, strict=True):
        if frame_marker(data[offset : offset + count]) not in TIFF_JPEG_FRAMES:
            raise UnreadableImage("Windows opens no TIFF images in lossless JPEG or that of arithmetic codes")


def _opened(data: bytes, limit: int) -> Image.Image:
    try:
        return open_image(data, "TIFF", limit)
    except UnreadableImage as error:
        # What Windows does not open was refused before, by its tags.
        raise UnsupportedOperation(f"TIFF images that Pillow does not open: {error}") from None


def _tiff_pixels(data: bytes, found: tiff_files.Directory, limit: int) -> StoredPixels:
    """The pixels of a file whose tags and strips are as Windows reads them."""
    space = tiff_samples.colour_space(data, found)
    samples, bits = found.value(data, tiff_files.SAMPLES, 1), found.values(data, tiff_files.BITS, [1])[0]
    in_jpeg = found.value(data, tiff_files.COMPRESSION) == tiff_files.JPEG
    alpha = tiff_samples.alpha(data, found)
    if (
        in_jpeg
        and space in (tiff_files.YCBCR, tiff_files.SEPARATED)
        or (space == tiff_files.RGB and bits == 8 and samples <= 4)
    ):
        # Alpha is declared as straight, or Pillow would take premultiplied colours apart.
        extra = [STRAIGHT] if alpha is not None else None
        changes = {tiff_files.PHOTOMETRIC: [space], tiff_files.SAMPLE_FORMAT: None, tiff_files.EXTRA_SAMPLES: extra}
        image = _opened(tiff_files.rewritten(data, found, changes), limit)
        if space in PROFILED:
            check_convertible(PROFILED[space], "TIFF")
        return _stored(data, found, image)
    if space in PROFILED:
        check_convertible(PROFILED[space], "TIFF")
    size = found.value(data, tiff_files.WIDTH, 0), found.value(data, tiff_files.HEIGHT, 0)
    return _stored(data, found, _colours(data, found, _tiff_samples(data, found, _needed(space, alpha), limit), size))


def _needed(space: int | None, alpha: int | None) -> int:
    """How many samples of a pixel are drawn."""
    return len(PROFILED[space]) if space in PROFILED else (3 if space == tiff_files.RGB else 1) + (alpha is not None)


def _halves(data: bytes, found: tiff_files.Directory) -> bool:
    """Whether samples are 16-bit floating point numbers, or their higher 12 bits; Windows reads them only in RGB."""
    bits, sample_format = found.values(data, tiff_files.BITS, [1])[0], found.value(data, tiff_files.SAMPLE_FORMAT)
    space = tiff_samples.colour_space(data, found)
    return space == tiff_files.RGB and bits in (12, 16) and sample_format == tiff_files.FLOAT


def _stored(data: bytes, found: tiff_files.Directory, image: Image.Image) -> StoredPixels:
    dpi = tiff_files.dots_per_inch(data, found)
    if image.mode in PROFILED.values():
        return profiled(image, dpi)
    premultiplied = tiff_samples.alpha(data, found) == PREMULTIPLIED and image.mode in ("LA", "RGBA")
    return rgba(image, dpi, PixelFormat.PARGB_32BPP if premultiplied else PixelFormat.ARGB_32BPP)


def _colours(
    data: bytes, found: tiff_files.Directory, planes: list[bytes | array], size: tuple[int, int]
) -> Image.Image:
    """The picture of the samples that ``_needed`` counts, in their colour space."""
    space, alpha = tiff_samples.colour_space(data, found), tiff_samples.alpha(data, found)
    samples, bits = tiff_files.sample_count(data, found), found.values(data, tiff_files.BITS, [1])[0]
    if space in PROFILED:
        return _profiled_samples(PROFILED[space], planes, bits, size)
    if space == tiff_files.PALETTE:
        tables = tiff_samples.colour_tables(data, found, bits)
        return _merged([planes[0].translate(table) for table in tables], size)
    if space in (tiff_files.WHITE_IS_ZERO, None):
        planes[0] = tiff_samples.inverted(planes[0], bits)
    floating = bits == 32
    if _halves(data, found):
        planes = [tiff_samples.half_floats(plane) for plane in planes]
        floating = alpha != PREMULTIPLIED
        if not floating:
            planes = [tiff_samples.values_of_light(plane) for plane in planes]
    if alpha == PREMULTIPLIED and bits > 8:
        *planes, opacity = planes
        planes = [tiff_samples.undivided(plane, opacity) for plane in planes]
    if floating:
        steps = GREY_STEPS if bits == 32 else COLOR_STEPS
        levels = [tiff_samples.float_levels(plane, steps) for plane in planes]
    else:
        # A grey beside samples that are declared to mean nothing is taken as one alone, unless they are many.
        meaningless = found.values(data, tiff_files.EXTRA_SAMPLES, [])[:1] == [UNSPECIFIED] and samples < 4
        grey = space != tiff_files.RGB and (samples == 1 or meaningless or bits == 3)
        levels = [tiff_samples.levels(plane, bits, grey=grey) for plane in planes]
    return _merged(levels, size)


def _merged(planes: list[bytes], size: tuple[int, int]) -> Image.Image:
    mode = {1: "L", 2: "LA", 3: "RGB", 4: "RGBA"}[len(planes)]
    return Image.merge(mode, [Image.frombytes("L", size, bytes(plane)) for plane in planes])


def _tiff_zeros(data: bytes, found: tiff_files.Directory, size: tuple[int, int], limit: int) -> StoredPixels:
    """The picture of samples of zero, which Windows draws for a compression that it does not know."""
    check_size(*size, limit)
    charge_bitmap_work(size[0] * size[1])
    space, bits = tiff_samples.colour_space(data, found), found.values(data, tiff_files.BITS, [1])[0]
    if space in PROFILED:
        check_convertible(PROFILED[space], "TIFF")
    zero = bytes(1) if bits <= 8 else array("f" if bits == 32 else "H", [0])
    pixel = _colours(data, found, [zero] * _needed(space, tiff_samples.alpha(data, found)), (1, 1))
    return _stored(data, found, Image.new(pixel.mode, size, pixel.getpixel((0, 0))))


def _tiff_samples(data: bytes, found: tiff_files.Directory, count: int, limit: int) -> list[bytes | array]:
    """The numbers of the first ``count`` samples of each pixel, read as greys, from planes or not."""
    samples, bits = found.value(data, tiff_files.SAMPLES, 1), found.values(data, tiff_files.BITS, [1])[0]
    width, tile_width = found.value(data, tiff_files.WIDTH, 0), found.value(data, tiff_files.TILE_WIDTH)
    planar = found.value(data, tiff_files.PLANAR, 1) == 2 and samples > 1
    in_jpeg = found.value(data, tiff_files.COMPRESSION) == tiff_files.JPEG and samples > 1
    if in_jpeg and samples > max(TIFF_JPEG_SAMPLES):
        return _jpeg_apart(data, found, count, limit)
    if in_jpeg:
        space, extra = TIFF_JPEG_SAMPLES[samples]
        changes = {tiff_files.PHOTOMETRIC: [space], tiff_files.EXTRA_SAMPLES: extra, tiff_files.SAMPLE_FORMAT: None}
        image = decoded(_opened(tiff_files.rewritten(data, found, changes), limit))
        return [band.tobytes() for band in image.split()[:count]]
    pieces = tiff_files.layout(data, found)
    across, each = width * pieces.stride, (tile_width or width) * pieces.stride
    packed = bits in tiff_samples.PACKED  # Pillow then gives the bytes of whole rows.
    grey = {
        tiff_files.SAMPLES: [1],
        tiff_files.BITS: [8 if packed else bits],
        tiff_files.PHOTOMETRIC: [tiff_files.GREY],
        tiff_files.EXTRA_SAMPLES: None,
        tiff_files.PLANAR: None,
        tiff_files.SAMPLE_FORMAT: [tiff_files.FLOAT] if bits == 32 else None,
        tiff_files.WIDTH: [-(-across // each) * pieces.row if packed else across],
    }
    if tile_width:
        grey[tiff_files.TILE_WIDTH] = [pieces.row if packed else each]
    # Pillow undoes the predictor of a single sample.
    predicted = pieces.stride > 1 and tiff_files.predictor(data, found) == 2
    if predicted:
        grey[tiff_files.PREDICTOR] = None
    read = []
    for plane in range(count if planar else 1):
        if planar:
            strips = len(pieces.offsets) // samples
            part = slice(plane * strips, (plane + 1) * strips)
            grey |= {pieces.places: pieces.offsets[part], pieces.sizes_tag: pieces.counts[part]}
        # The samples of all pixels are more than the pixels that are limited.
        image = decoded(_opened(tiff_files.rewritten(data, found, grey), limit * samples))
        work = GREY_WORK if packed or predicted or bits > 8 else FILTERED_PIXEL_WORK
        charge_bitmap_work(across * image.height * work)
        if packed:
            planes = samples if planar else 1
            values = tiff_samples.unpacked(
                image.tobytes(), pieces.row, across, each, bits, planes, grey_alpha=count == 2
            )
        else:
            values = tiff_samples.numbers(image, bits)
        if predicted:
            values = tiff_files.undifferenced(values, across, pieces.stride, bits, each)
        read.append(values)
    return read if planar else [read[0][sample::samples] for sample in range(count)]


def _jpeg_apart(data: bytes, found: tiff_files.Directory, count: int, limit: int) -> list[bytes | array]:
    """As ``_tiff_samples``, of more samples than Pillow's decoder takes: each from a file with only those that are
    coded together with it. One in no scan is grey."""
    pieces, samples = tiff_files.layout(data, found), found.value(data, tiff_files.SAMPLES, 1)
    charge_bitmap_work(sum(pieces.counts) * samples * JPEG_BYTE_WORK)
    strips = [data[at : at + size] for at, size in zip(pieces.offsets, pieces.counts, strict=True)]
    scans = [scanned_components(strip, samples) for strip in strips]
    read: dict[frozenset, dict] = {}
    planes = []
    for sample in range(count):
        found_together = {frozenset().union(*(scan for scan in strip if sample in scan)) for strip in scans}
        together = found_together.pop()
        if found_together or len(together) > max(TIFF_JPEG_SAMPLES):
            raise UnsupportedOperation(
                "TIFF images in JPEG of over four samples whose scans overlap or differ by strip"
            )
        if not together:
            size = found.value(data, tiff_files.WIDTH, 0) * found.value(data, tiff_files.HEIGHT, 0)
            planes.append(bytes([128]) * size)
            continue
        if together not in read:
            parts = [with_components(strip, together) for strip in strips]
            changes = {tiff_files.SAMPLES: [len(together)], tiff_files.BITS: [8] * len(together)}
            fewer = _changed(data, found, tiff_files.with_strips(data, found, pieces, parts, changes))
            numbers = _tiff_samples(*fewer, len(together), limit)
            read[together] = dict(zip(sorted(together), numbers, strict=True))
        planes.append(read[together][sample])
    return planes


def _profiled_samples(mode: str, values: list, bits: int, size: tuple[int, int]) -> Image.Image:
    """CMYK or CIELab from samples, by their higher bytes."""
    planes = [bytes(value >> 8 for value in plane) if bits == 16 else bytes(plane) for plane in values]
    if mode == "LAB":
        # Pillow keeps a* and b* from 128, where TIFF has them signed.
        planes[1:] = [bytes(level ^ 0x80 for level in plane) for plane in planes[1:]]
    return Image.merge(mode, [Image.frombytes("L", size, plane) for plane in planes])
