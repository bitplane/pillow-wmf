"""The pixels of TIFF files as Windows decodes them. ``tiff_files`` reads what Pillow cannot, or reads otherwise."""

from PIL import Image

from ..budget import charge_bitmap_work
from ..limits import FILTERED_PIXEL_WORK
from . import tiff_files
from .constants import PixelFormat
from .decoding import (
    GREY_WORK,
    PROFILED_NAMES,
    DamagedImage,
    check_convertible,
    decoded,
    grey_image,
    open_image,
    profiled,
    rgba,
)
from .jpeg_files import load_jpeg
from .pixels import StoredPixels, UnreadableImage, check_size

TIFF_MOST_SAMPLES = 10  # Windows opens fewer.
TIFF_DEEPEST_SAMPLE = 32
UNSPECIFIED, PREMULTIPLIED, STRAIGHT = 0, 1, 2
LOSSLESS_TIFF = {"raw", "packbits", "tiff_lzw", "tiff_adobe_deflate", "tiff_deflate"}
TIFF_PROFILED = {tiff_files.SEPARATED: "CMYK", tiff_files.CIELAB: "LAB"}
INVERTED = bytes(range(255, -1, -1))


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
    if found.value(data, tiff_files.SAMPLES, 1) >= TIFF_MOST_SAMPLES:
        raise UnreadableImage(f"Windows does not open a TIFF image of {TIFF_MOST_SAMPLES} samples or more")
    photometric = found.value(data, tiff_files.PHOTOMETRIC)
    if photometric == tiff_files.PALETTE and not found.values(data, tiff_files.COLORMAP):
        raise UnreadableImage("Windows does not open a TIFF image of indexes without colours for them")
    size = tiff_files.unknown_compression(data, found)
    if size is not None:
        return _tiff_zeros(data, found, size, limit)
    compression = found.value(data, tiff_files.COMPRESSION, tiff_files.RAW)
    if compression == tiff_files.OLD_JPEG:
        jpeg, rebuilt = tiff_files.old_jpeg(data, found)
        picture = load_jpeg(jpeg, limit)
        picture.without_alpha = False  # The decoder of TIFF gives alpha for a table to change.
        picture.dpi = tiff_files.dots_per_inch(data, found)  # Not that of the JPEG file.
        if rebuilt:
            picture.approximation = tiff_files.REBUILT_JPEG
        return picture
    bits = found.values(data, tiff_files.BITS, [1])
    predictor = tiff_files.predictor(data, found)
    sample_format = found.value(data, tiff_files.SAMPLE_FORMAT, 1)
    # Only LZW and deflate have a predictor; Windows refuses one that it does not know or cannot undo.
    if predictor not in (1, 2, tiff_files.FLOATING):
        raise UnreadableImage(f"Windows does not open a TIFF image of predictor {predictor}")
    if predictor == tiff_files.FLOATING and sample_format != tiff_files.FLOAT:
        raise UnreadableImage("Windows does not open a TIFF image whose predictor is for floating point numbers")
    if predictor == 2 and bits[0] not in (8, 16):
        raise UnreadableImage(f"Windows does not open a TIFF image of {bits[0]}-bit samples with the predictor")
    if found.value(data, tiff_files.SAMPLES, 1) < 1:
        raise UnreadableImage("A TIFF image without samples")
    # Before any are decoded: a few bytes can declare samples of 65535 bits.
    if not 0 < bits[0] <= TIFF_DEEPEST_SAMPLE:
        raise UnreadableImage(f"A TIFF image of {bits[0]}-bit samples")
    # Pillow reads files, so each step gives a file, with its directory, that Pillow reads as Windows does.
    data, found = _changed(data, found, tiff_files.normalised(data, found))
    if bits[0] > 16 and found.value(data, tiff_files.SAMPLES, 1) > 1:
        raise UnreadableImage(f"A TIFF image of several samples of {bits[0]} bits")
    tiff_files.check_decoded(data, found, limit)
    data, found = _changed(data, found, tiff_files.decoded(data, found))
    data, found = _changed(data, found, _first_plane(data, found))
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


def _first_plane(data: bytes, found: tiff_files.Directory) -> bytes | None:
    """The file with only its first plane, if Windows ignores the others; or None.

    Those are further samples beside indexes, and one of no meaning beside grey
    where zero is white. Grey where zero is black reads its samples as greys.
    """
    samples, photometric = found.value(data, tiff_files.SAMPLES, 1), found.value(data, tiff_files.PHOTOMETRIC)
    if samples == 1 or found.value(data, tiff_files.PLANAR, 1) != 2:
        return None
    if photometric != tiff_files.PALETTE:
        unspecified = found.values(data, tiff_files.EXTRA_SAMPLES, [])[:1] == [UNSPECIFIED]
        if samples != 2 or not unspecified or photometric not in (tiff_files.WHITE_IS_ZERO, None):
            return None
    pieces = tiff_files.layout(data, found)
    first = len(pieces.offsets) // samples
    alone = {
        tiff_files.SAMPLES: [1],
        tiff_files.BITS: found.values(data, tiff_files.BITS, [1])[:1],
        tiff_files.EXTRA_SAMPLES: None,
        tiff_files.PLANAR: None,
        pieces.places: pieces.offsets[:first],
        pieces.sizes_tag: pieces.counts[:first],
    }
    return tiff_files.rewritten(data, found, alone)


def _tiff_pixels(data: bytes, found: tiff_files.Directory, limit: int) -> StoredPixels:
    """The pixels of a file whose tags and strips are as Windows reads them."""
    samples, bits = found.value(data, tiff_files.SAMPLES, 1), found.values(data, tiff_files.BITS, [1])
    compression = found.value(data, tiff_files.COMPRESSION, tiff_files.RAW)
    photometric, extra = found.value(data, tiff_files.PHOTOMETRIC), found.values(data, tiff_files.EXTRA_SAMPLES, [])
    planar = found.value(data, tiff_files.PLANAR, 1) == 2
    width = found.value(data, tiff_files.WIDTH, 0)
    dpi = tiff_files.dots_per_inch(data, found)
    changes: dict = {}
    if photometric is None and samples == 3:
        changes[tiff_files.PHOTOMETRIC] = [tiff_files.RGB]
        photometric = tiff_files.RGB
    sample_format = found.value(data, tiff_files.SAMPLE_FORMAT, 1)
    if sample_format == tiff_files.SIGNED and bits[0] == 16:
        changes[tiff_files.SAMPLE_FORMAT] = None  # Read as unsigned.
    if compression == tiff_files.JPEG and bits[0] != 8:
        raise UnreadableImage(f"Windows does not open TIFF images in JPEG of {bits[0]} bits per sample")
    if bits[0] == 32 and photometric in (tiff_files.GREY, tiff_files.WHITE_IS_ZERO, None):
        changes[tiff_files.SAMPLE_FORMAT] = [tiff_files.FLOAT]  # Windows reads integers as such numbers too.
    if photometric == tiff_files.RGB and samples == 4 and not extra:
        extra = [UNSPECIFIED]  # The fourth sample is alpha all the same.
    if photometric == tiff_files.RGB and samples < 3:
        raise UnreadableImage(f"A TIFF image in RGB of {samples} samples")
    if photometric == tiff_files.SEPARATED and samples > 4:
        raise UnreadableImage("Windows does not open TIFF images in CMYK with extra samples")
    if photometric in TIFF_PROFILED and samples < len(TIFF_PROFILED[photometric]):
        raise UnreadableImage(
            f"Windows does not open TIFF images in {PROFILED_NAMES[TIFF_PROFILED[photometric]]} of {samples} samples"
        )
    if photometric == tiff_files.CIELAB and bits[0] != 8:
        raise UnreadableImage(f"Windows does not open TIFF images in CIELab of {bits[0]} bits")
    by_profile = photometric in TIFF_PROFILED and compression != tiff_files.JPEG and bits[0] in (8, 16)
    # Planes of grey where zero is white, which is also grey of no colour space, and alpha.
    white_alpha = photometric in (tiff_files.WHITE_IS_ZERO, None) and samples == 2 and bits[0] == 8 and planar
    wide = (
        photometric == tiff_files.RGB
        and (samples > 4 or bits[0] in (4, 16) or bits[0] == 1 and samples == 3)
        or (
            photometric == tiff_files.GREY
            and samples == 2
            and bits[0] in (8, 16)
            and (extra[:1] == [UNSPECIFIED] or planar)
        )
        or white_alpha
        or by_profile
    )
    if extra and (not wide and samples == 4 or samples == 2 and photometric in (tiff_files.GREY, tiff_files.PALETTE)):
        # The fourth sample of RGB is alpha, whatever it is declared as, and premultiplied colours stay as they
        # are; so is a second one of grey that is declared alpha. Beside indexes it is ignored.
        changes[tiff_files.EXTRA_SAMPLES] = [STRAIGHT]
    pixel_format = PixelFormat.PARGB_32BPP if extra[:1] == [PREMULTIPLIED] else PixelFormat.ARGB_32BPP
    if wide and bits[0] not in (4, 8, 16) and not (bits[0] == 1 and samples == 3):
        raise UnreadableImage(f"Windows does not open TIFF images of several samples of {bits[0]} bits")
    if wide:
        image, values = _tiff_samples(data, found, changes, samples, bits[0], limit)
        size = width, image.height
        if by_profile:
            return _profiled_samples(TIFF_PROFILED[photometric], values, bits[0], size, dpi)
        planes = [tiff_files.levels(plane, bits[0]) for plane in values]
        if white_alpha:
            planes[0] = planes[0].translate(INVERTED)
        if photometric == tiff_files.GREY or white_alpha:
            if extra[:1] == [UNSPECIFIED]:
                return rgba(Image.frombytes("L", size, planes[0]), dpi)
            grey, alpha = (Image.frombytes("L", size, plane) for plane in planes[:2])
            return rgba(Image.merge("RGBA", (grey, grey, grey, alpha)), dpi, pixel_format)
        alpha = planes[3] if samples >= 4 and bits[0] != 16 else b"\xff" * len(planes[0])
        picture = Image.merge("RGBA", [Image.frombytes("L", size, plane) for plane in (*planes[:3], alpha)])
        return rgba(picture, dpi, pixel_format)
    image = open_image(tiff_files.rewritten(data, found, changes), "TIFF", limit)
    tags = image.tag_v2
    compression, lossless = image.info.get("compression"), image.info.get("compression") in LOSSLESS_TIFF
    if photometric == tiff_files.YCBCR and lossless:
        raise UnreadableImage("Windows does not open TIFF images with YCbCr colours unless they are in JPEG")
    if image.mode in ("CMYK", "LAB"):
        check_convertible(image.mode, "TIFF")
        if max(tags.get(tiff_files.BITS, (1,))) > 8:
            # Bits per sample are those of the first sample, and 16 bits without JPEG are read as greys before.
            raise UnreadableImage(f"TIFF images in {PROFILED_NAMES[image.mode]} of more than 8 bits with {compression}")
        return profiled(image, dpi)
    if image.mode == "PA":
        image = decoded(image).convert("RGB")  # Alpha beside indexes is ignored.
    elif image.mode == "F":
        charge_bitmap_work(image.width * image.height * GREY_WORK)
        levels = tiff_files.float_levels(decoded(image), photometric == tiff_files.WHITE_IS_ZERO)
        return rgba(Image.frombytes("L", image.size, levels), dpi)
    elif image.mode in ("I;16", "I;16B"):
        image = tiff_files.little_endian(decoded(image)) if image.mode == "I;16B" else image
        return rgba(grey_image(image, None), dpi)
    # Pillow leaves out extra samples of no meaning in planes, as Windows ignores them beside grey.
    modes = ("RGBA", "LA") if extra and image.mode not in ("RGB", "L") else ("1", "L", "P", "RGB")
    if image.mode not in modes or max(tags.get(tiff_files.BITS, (1,))) > 8:
        raise UnreadableImage(f"TIFF images in mode {image.mode}, which no sample layout that reaches here gives")
    if not lossless and compression != "jpeg":
        raise UnreadableImage(f"TIFF images with compression {compression}, which Windows does not know")
    return rgba(image, dpi, pixel_format)


def _tiff_zeros(data: bytes, found: tiff_files.Directory, size: tuple[int, int], limit: int) -> StoredPixels:
    """The picture of samples of zero, which Windows draws for a compression that it does not know."""
    photometric = found.value(data, tiff_files.PHOTOMETRIC, tiff_files.RGB)
    dpi = tiff_files.dots_per_inch(data, found)
    check_size(*size, limit)
    charge_bitmap_work(size[0] * size[1])
    if photometric == tiff_files.YCBCR:
        raise UnreadableImage("Windows does not open TIFF images in YCbCr of a compression that it does not know")
    if photometric in TIFF_PROFILED:
        mode = TIFF_PROFILED[photometric]
        check_convertible(mode, "TIFF")
        return profiled(Image.new(mode, size, (0, 128, 128) if mode == "LAB" else 0), dpi)
    if photometric == tiff_files.PALETTE:
        colormap = found.values(data, tiff_files.COLORMAP, [])
        third = len(colormap) // 3
        color = tuple(colormap[at] >> 8 for at in (0, third, 2 * third)) if third else (0, 0, 0)
    elif photometric in (tiff_files.GREY, tiff_files.RGB, tiff_files.WHITE_IS_ZERO):
        color = (255, 255, 255) if photometric == tiff_files.WHITE_IS_ZERO else (0, 0, 0)
    else:
        raise UnreadableImage(
            f"Windows does not open TIFF images in colour space {photometric} of an unknown compression"
        )
    return rgba(Image.new("RGB", size, color), dpi)


def _tiff_samples(
    data: bytes, found: tiff_files.Directory, changes: dict, samples: int, bits: int, limit: int
) -> tuple[Image.Image, list]:
    """Each sample of a TIFF image read as greys, from planes or not, without the horizontal predictor.

    Gives the picture of the first plane, for its tags, and the values of each sample.
    """
    width = found.value(data, tiff_files.WIDTH, 0)
    predictor = found.value(data, tiff_files.PREDICTOR, 1) == 2
    grey = changes | {
        tiff_files.SAMPLES: [1],
        tiff_files.BITS: [bits],
        tiff_files.PHOTOMETRIC: [tiff_files.GREY],
        tiff_files.EXTRA_SAMPLES: None,
        tiff_files.PLANAR: None,
        tiff_files.PREDICTOR: None,
    }
    tile_width = found.value(data, tiff_files.TILE_WIDTH)
    if found.value(data, tiff_files.PLANAR, 1) != 2:
        grey[tiff_files.WIDTH] = [width * samples]
        if tile_width:
            grey[tiff_files.TILE_WIDTH] = [tile_width * samples]
        image = open_image(tiff_files.rewritten(data, found, grey), "TIFF", limit)
        values = _tiff_values(image, bits, predictor and samples)
        return image, [values[channel::samples] for channel in range(samples)]
    pieces = tiff_files.layout(data, found)
    each, planes, first = len(pieces.offsets) // samples, [], None
    for channel in range(samples):
        part = slice(channel * each, (channel + 1) * each)
        plane = grey | {pieces.places: pieces.offsets[part], pieces.sizes_tag: pieces.counts[part]}
        image = open_image(tiff_files.rewritten(data, found, plane), "TIFF", limit)
        first = first or image
        planes.append(_tiff_values(image, bits, predictor and 1))
    return first, planes


def _tiff_values(image: Image.Image, bits: int, stride: int) -> bytearray:
    """The samples of a picture read as greys, the horizontal predictor of ``stride`` samples undone if not 0."""
    charge_bitmap_work(image.width * image.height * (GREY_WORK if bits == 16 or stride else FILTERED_PIXEL_WORK))
    values = tiff_files.sample_values(decoded(image), bits)
    return tiff_files.undifferenced(values, image.width, stride, bits) if stride else values


def _profiled_samples(mode: str, values: list, bits: int, size: tuple[int, int], dpi) -> StoredPixels:
    """CMYK or CIELab from samples read as greys, by their higher bytes. Further samples are ignored."""
    check_convertible(mode, "TIFF")
    planes = [tiff_files.levels(plane, bits, linear=False) for plane in values]
    if mode == "LAB":
        # Pillow keeps a* and b* from 128, where TIFF has them signed.
        planes[1:3] = [bytes(level ^ 0x80 for level in plane) for plane in planes[1:3]]
    count = len(mode)
    colours = Image.merge(mode, [Image.frombytes("L", size, plane) for plane in planes[:count]])
    return profiled(colours, dpi)
