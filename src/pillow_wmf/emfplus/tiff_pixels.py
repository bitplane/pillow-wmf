"""The pixels of TIFF files as Windows decodes them. ``tiff_files`` reads what Pillow cannot, or reads otherwise."""

from array import array
from dataclasses import replace
from functools import partial
from itertools import accumulate, batched, chain, islice

from PIL import Image

from ..budget import charge_bitmap_work
from ..gdi import UnsupportedOperation
from ..limits import FILTERED_PIXEL_WORK
from . import tiff_files, tiff_samples
from .constants import PixelFormat
from .decoding import (
    PROFILED_WORK,
    SAMPLE_WORK,
    DamagedImage,
    EncodedImage,
    Rows,
    check_convertible,
    decoded,
    open_image,
    profiled,
    rgba,
)
from .jpeg_blocks import MOST_TOGETHER, blended_down, read_on, reduced_samples, with_samples, with_scans_apart
from .jpeg_files import (
    charge_scans,
    first_rows,
    first_sample,
    frame_marker,
    frame_size,
    parts_of,
    samples_of,
    samplings,
    scanned,
    up_to_end,
    with_component,
)
from .light import COLOR_STEPS, GREY_STEPS
from .pixels import UnreadableImage
from .tiff_files import Directory, Layout
from .tiff_old_jpeg import FROM_YCBCR, read_old_jpeg
from .tiff_samples import PREMULTIPLIED, PROFILED, STRAIGHT, Samples

# How Pillow reads so many samples of 8 bits without changing them.
UNCHANGED = {
    1: (tiff_files.GREY, None),
    2: (tiff_files.GREY, [STRAIGHT]),
    3: (tiff_files.RGB, None),
    4: (tiff_files.SEPARATED, None),
}
JPEG_BYTE_WORK = 2  # Of finding the scans of a sample.
JPEG_FILE_WORK = 5000  # Of a strip or tile as a file of its own, whatever its size.
HALF_HEIGHT = (1, 2)  # The blocks of the first sample for each one of the others, across and down.
TIFF_JPEG_FRAMES = (0xC0, 0xC1, 0xC2, None)  # Baseline, extended and progressive; the decoder fails without any.


def read_tiff(data: bytes, limit: int) -> EncodedImage:
    found = tiff_files.directory(data)
    if found is None:
        raise UnreadableImage("Windows does not open a TIFF image whose directory goes beyond the file")
    if found.ignored.get(tiff_files.COMPRESSION) == tiff_files.IFD:
        raise UnreadableImage("Windows does not open a TIFF image whose compression is the place of a directory")
    if found.ignored.get(tiff_files.BITS) == tiff_files.DOUBLE:
        raise UnreadableImage("Windows does not open a TIFF image whose bits per sample are in 64-bit floating point")
    size, dots = tiff_files.picture_size(data, found), tiff_files.dots(data, found)
    if min(size) < 1:
        raise UnreadableImage("A TIFF image without pixels")
    if not found.values(data, tiff_files.BITS, [1]):  # Without values that can be read, there is one bit.
        raise UnreadableImage("Windows does not open a TIFF image whose bits per sample have no value")
    photometric = found.value(data, tiff_files.PHOTOMETRIC)
    if photometric == tiff_files.PALETTE and not found.values(data, tiff_files.COLORMAP):
        raise UnreadableImage("Windows does not open a TIFF image of indexes without colours for them")
    compression = found.value(data, tiff_files.COMPRESSION, tiff_files.RAW)
    if compression == tiff_files.OLD_JPEG:
        return read_old_jpeg(data, found, limit)
    kind = tiff_samples.described(data, found)
    work = PROFILED_WORK if kind.space in PROFILED else FILTERED_PIXEL_WORK
    if compression not in tiff_files.KNOWN:
        return EncodedImage(size, partial(_zeros, data, found, kind, size), dots, work=work)
    predictor = tiff_files.predictor(data, found)
    # Only LZW and deflate have a predictor; Windows refuses one that it does not know or cannot undo.
    if predictor not in (1, 2, tiff_files.FLOATING):
        raise UnreadableImage(f"Windows does not open a TIFF image of predictor {predictor}")
    if predictor == tiff_files.FLOATING and tiff_samples.sample_format(data, found) != tiff_files.FLOAT:
        raise UnreadableImage("Windows does not open a TIFF image whose predictor is for floating point numbers")
    if predictor == 2 and kind.bits not in (8, 16):
        raise UnreadableImage(f"Windows does not open a TIFF image of {kind.bits}-bit samples with the predictor")
    pieces = tiff_files.layout(data, found)
    tiff_files.check_decoded(size, (pieces.width, pieces.rows) if pieces.tiled else None, kind.bits * kind.count, limit)
    # Strips may overlap, and then have more bytes than the file.
    charge_bitmap_work(max(sum(pieces.counts) - len(data), 0))
    if compression == tiff_files.JPEG and any(frame_marker(part) not in TIFF_JPEG_FRAMES for part in pieces.stored):
        raise UnreadableImage("Windows opens no TIFF images in lossless JPEG or that of arithmetic codes")
    apart = predictor == 2 and not _kept(predictor, kind.bits, pieces.stride)
    if apart or kind.bits > 8 or kind.bits in tiff_samples.PACKED:
        work += SAMPLE_WORK * pieces.stride * (kind.drawn if kind.planar else 1)
    return EncodedImage(size, partial(_decoded, found, kind, pieces, size), dots, work=work)


def _decoded(found: Directory, kind: Samples, pieces: Layout, size: tuple[int, int]) -> Rows:
    if kind.space in PROFILED:
        check_convertible(PROFILED[kind.space], "TIFF")
    try:
        if found.value(pieces.data, tiff_files.COMPRESSION) == tiff_files.JPEG:
            pieces = _read_on(found, kind, pieces)
        planes = _planes(found, kind, pieces, size[0], _strips(found, kind, pieces))
    except DamagedImage:
        if found.value(pieces.data, tiff_files.COMPRESSION) == tiff_files.JPEG:
            # Pillow fails where the decoder refuses the header of a strip, and Windows draws nothing.
            raise UnreadableImage("Windows does not draw a TIFF image in JPEG whose decoder fails") from None
        # Windows draws what the decoder wrote before it stopped, and zeros after it.
        planes = _planes(found, kind, pieces, size[0], tiff_files.strips(found, pieces, damaged=True))
    return _colours(pieces.data, found, kind, planes, size)


def _zeros(data: bytes, found: Directory, kind: Samples, size: tuple[int, int]) -> Rows:
    """The picture of samples of zero, which Windows draws for a compression that it does not know."""
    if kind.space in PROFILED:
        check_convertible(PROFILED[kind.space], "TIFF")
    zero = bytes(1) if kind.bits <= 8 else array("f" if kind.bits == 32 else "H", [0])
    pixel = _colours(data, found, kind, [zero] * kind.drawn, (1, 1))
    return pixel._replace(stride=size[0] * pixel.stride, data=pixel.data * (size[0] * size[1]))


def _kept(predictor: int, bits: int, stride: int) -> bool:
    """Whether Pillow reads such samples as they are, and undoes their predictor."""
    return bits == 8 and stride in UNCHANGED or stride == 1 and bits == (32 if predictor == tiff_files.FLOATING else 16)


def _planes(
    found: Directory, kind: Samples, pieces: Layout, width: int, strips: list[bytes] | None
) -> list[bytes | array]:
    """The numbers of each sample that is drawn, from ``strips`` or else as Pillow decodes them."""
    across, each = width * pieces.stride, pieces.width * pieces.stride
    predictor = tiff_files.predictor(pieces.data, found)
    kept = strips is None and _kept(predictor, kind.bits, pieces.stride)
    if strips is None and not kept and found.value(pieces.data, tiff_files.COMPRESSION) == tiff_files.JPEG:
        return _jpeg_apart(found, kind, pieces, width)
    read = []
    for plane in range(kind.drawn if kind.planar else 1):
        if strips is not None:
            rows = pieces.joined(strips, plane)
        else:
            rows = _by_pillow(found, kind, pieces, plane, kept=kept)
        values = tiff_samples.numbers(rows, pieces.row, across, each, kind, found.order)
        if strips is None and predictor == 2 and not kept:
            values = tiff_files.undifferenced(values, across, pieces.stride, kind.bits, each)
        read.append(values)
    return read if kind.planar else [read[0][sample :: kind.count] for sample in range(kind.drawn)]


def _by_pillow(found: Directory, kind: Samples, pieces: Layout, plane: int, *, kept: bool) -> bytes:
    """The rows of a plane, from a file of its samples if they are ``kept``, and otherwise of its bytes."""
    samples, bits = (pieces.stride, kind.bits) if kept else (1, 8)
    photometric, extra = UNCHANGED[samples]
    changes = {
        tiff_files.SAMPLES: [samples],
        tiff_files.BITS: [bits] * samples,
        # The decoder of JPEG makes these RGB.
        tiff_files.PHOTOMETRIC: [tiff_files.YCBCR if kind.space == tiff_files.YCBCR else photometric],
        tiff_files.EXTRA_SAMPLES: extra,
        tiff_files.SAMPLE_FORMAT: [tiff_files.FLOAT] if bits == 32 else None,
        **dict.fromkeys((tiff_files.PLANAR, tiff_files.FILL_ORDER)),
        **({} if kept else {tiff_files.PREDICTOR: None}),
        **pieces.tags(plane, pieces.row * 8 // (bits * samples)),
    }
    if found.value(pieces.data, tiff_files.COMPRESSION) == tiff_files.JPEG:
        for part in islice(pieces.stored, plane * pieces.in_plane, (plane + 1) * pieces.in_plane):
            charge_scans(part)
    try:
        image = open_image(tiff_files.rewritten(pieces.data, found, changes), "TIFF")
    except UnreadableImage as error:
        # What Windows does not open was refused before, by its tags.
        raise UnsupportedOperation(f"TIFF images that Pillow does not open: {error}") from None
    return decoded(image).tobytes()


def _strips(found: Directory, kind: Samples, pieces: Layout) -> list[bytes] | None:
    """Each strip or tile decoded, or None where Pillow is to read them in the file."""
    if found.value(pieces.data, tiff_files.COMPRESSION) != tiff_files.JPEG:
        return tiff_files.strips(found, pieces)
    if not _sampled_otherwise(found, kind, pieces):
        return None
    tables = _jpeg_tables(found, pieces)
    charge_bitmap_work((len(pieces.counts) * JPEG_FILE_WORK + sum(pieces.counts) * JPEG_BYTE_WORK) * kind.count)
    sizes = ((pieces.width, -(-size // pieces.row)) for size in pieces.sizes)
    strips = (_jpeg_strip(part, tables, kind, size) for part, size in zip(pieces.stored, sizes, strict=True))
    return [strip[:size] for strip, size in zip(strips, pieces.sizes, strict=True)]


def _jpeg_strip(part: bytes, tables: bytes, kind: Samples, size: tuple[int, int]) -> bytes:
    """The samples of the JPEG file of a strip or tile, with those of a pixel beside each other."""
    width, height = frame_size(part)
    if width != size[0] or height < size[1]:  # Before a picture of any size is decoded.
        raise DamagedImage("a TIFF image in JPEG of another size")
    # The decoder needs no more rows than the strip has, but blends the last ones with those after them.
    part = first_rows(part, min(size[1] + 2, height))
    image, *others = _jpeg_pictures(_with_tables(part, tables), kind)
    if kind.count in (1, 3, 4):
        return image.tobytes()
    planes = [*image.split(), *(plane for other in others for plane in other.split()[1:])]
    strip = bytearray(len(planes[0].tobytes()) * kind.count)
    for sample in range(kind.count):
        strip[sample :: kind.count] = planes[sample].tobytes()
    return bytes(strip)


def _jpeg_pictures(file: bytes, kind: Samples) -> list[Image.Image]:
    """The samples of a file, or if Pillow has no pictures of so many, the first ones of them and then others that each
    come after the first sample again."""
    if kind.count in (1, 3, 4):
        return [_jpeg_picture(with_scans_apart(file), ycbcr=kind.space == tiff_files.YCBCR)]
    chosen = [(0, *others) for others in batched(range(1, kind.count), 3)]
    return [_jpeg_picture(with_samples(file, samples), ycbcr=False) for samples in chosen]


def _jpeg_picture(file: bytes, *, ycbcr: bool) -> Image.Image:
    sampled = samplings(file)
    # Without a scan of the others, as in a file that ends early, they are grey, and there is nothing to blend.
    if len(sampled) < 2 or sampled[0] != HALF_HEIGHT or len(scanned(file)) < 2:
        return samples_of(file, converted=ycbcr)
    first = first_sample(file)
    charge_bitmap_work(first.width * first.height * (len(sampled) - 1) * FILTERED_PIXEL_WORK)
    planes = [first, *(blended_down(plane, first.size) for plane in reduced_samples(file))]
    image = Image.merge("RGB" if len(planes) == 3 else "CMYK", planes)
    return image.convert("RGB", FROM_YCBCR) if ycbcr else image


def _sampled_otherwise(found: Directory, kind: Samples, pieces: Layout) -> bool:
    """Whether JPEG has more blocks of the first sample than Pillow's decoder of TIFF takes: only in YCbCr, only as many
    as a tag says or 1, 2 or 4 without it, and no more than libjpeg reads together."""
    ycbcr = kind.space == tiff_files.YCBCR
    declared = tuple(found.values(pieces.data, tiff_files.SUBSAMPLING, ()))
    sampled = {samplings(part) for part in pieces.stored}
    if kind.planar or ycbcr and kind.count != 3:
        return False
    if any(len(each) != kind.count or {*each[1:]} - {(1, 1)} for each in sampled):
        return False  # Which Windows does not draw either.
    firsts = {each[0] for each in sampled}
    if not ycbcr:
        taken = firsts == {(1, 1)}
    elif declared:
        taken = firsts == {declared}
    else:
        taken = len(firsts) == 1 and 3 not in chain(*firsts)
    if not taken or any(across * down + kind.count - 1 > MOST_TOGETHER for across, down in firsts):
        return True
    # Pillow's decoder takes these, but rounds them otherwise. It also knows what to do with files of other sizes.
    return HALF_HEIGHT in firsts and _in_size(pieces)


def _in_size(pieces: Layout) -> bool:
    """Whether the JPEG file of each strip or tile is as large, or has more rows in the last strip."""
    *before, (width, rows) = [frame_size(part) for part in pieces.stored]
    *needed, last = [(pieces.width, -(-size // pieces.row)) for size in pieces.sizes]
    return before == needed and width == last[0] and (rows == last[1] or rows > last[1] and not pieces.tiled)


def _read_on(found: Directory, kind: Samples, pieces: Layout) -> Layout:
    """With the JPEG files that end early as Windows reads them. All are read into one buffer, where the bytes of those
    before go on after a shorter one. If no end of the image is there either, it draws only the last strip or tile."""
    stored, tables = list(pieces.stored), _jpeg_tables(found, pieces)
    changed, buffer = list(stored), bytearray()
    for index, (part, size) in enumerate(zip(stored, pieces.sizes, strict=True)):
        buffer[: len(part)] = part
        if up_to_end(part)[1]:
            continue
        charge_bitmap_work(len(buffer))
        data, ended = up_to_end(bytes(buffer))
        size = pieces.width, -(-size // pieces.row)
        if (frame_size(data) or (0,))[0] != size[0]:
            continue
        if not ended and index < len(stored) - 1:
            raise DamagedImage("a TIFF image in JPEG with a strip that ends early before others")
        # In the middle of other data may be what is no code, and libjpeg passes fewer bits then than Windows.
        changed[index] = with_scans_apart(_with_tables(data, tables), 1) if ended else read_on(data, tables, size)
    return pieces if changed == stored else _with_stored(pieces, changed)


def _with_tables(part: bytes, tables: bytes) -> bytes:
    return part[:2] + b"".join(tables[start:end] for _, start, end in parts_of(tables)) + part[2:]


def _with_stored(pieces: Layout, parts: list[bytes]) -> Layout:
    """With other data of each strip or tile, after that of the file."""
    counts = list(map(len, parts))
    *offsets, _ = accumulate(counts, initial=len(pieces.data))
    return replace(pieces, data=pieces.data + b"".join(parts), offsets=offsets, counts=counts)


def _jpeg_tables(found: Directory, pieces: Layout) -> bytes:
    return bytes(found.values(pieces.data, tiff_files.JPEG_TABLES, b""))


def _jpeg_apart(found: Directory, kind: Samples, pieces: Layout, width: int) -> list[bytes | array]:
    """As ``_planes``, of more samples than Pillow's decoder takes: each from a file with only its own, which is that of
    the last scan that has it, and grey where none has."""
    charge_bitmap_work(sum(pieces.counts) * kind.drawn * JPEG_BYTE_WORK)
    stored, tables = list(pieces.stored), _jpeg_tables(found, pieces)
    planes = []
    for sample in range(kind.drawn):
        parts = with_component(stored, tables, sample, kind.count)
        apart = replace(_with_stored(pieces, parts), stride=4, row=4 * pieces.width)
        four = replace(kind, space=tiff_files.SEPARATED, count=4, alpha=None)
        planes.append(_planes(found, four, apart, width, None)[-1])
    return planes


def _colours(data: bytes, found: Directory, kind: Samples, planes: list[bytes | array], size: tuple[int, int]) -> Rows:
    """The picture of the samples that are drawn, in their colour space."""
    space, bits, alpha = kind.space, kind.bits, kind.alpha
    if space in PROFILED:
        # By their higher bytes.
        planes = [bytes(value >> 8 for value in plane) if bits == 16 else plane for plane in planes]
        if space == tiff_files.CIELAB:
            # Pillow keeps a* and b* from 128, where TIFF has them signed.
            planes[1:] = [bytes(level ^ 0x80 for level in plane) for plane in planes[1:]]
        return profiled(_merged(PROFILED[space], planes, size))
    if space == tiff_files.PALETTE:
        tables = tiff_samples.colour_tables(data, found, bits)
        return rgba(_merged("RGB", [planes[0].translate(table) for table in tables], size))
    if space == tiff_files.WHITE_IS_ZERO:
        planes[0] = tiff_samples.inverted(planes[0], bits)
    floating = bits == 32
    if kind.halves:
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
        grey = kind.alone or bits == 3 and space in tiff_samples.GREYS
        levels = [tiff_samples.levels(plane, bits, grey=grey) for plane in planes]
    image = _merged({1: "L", 2: "LA", 3: "RGB", 4: "RGBA"}[len(levels)], levels, size)
    premultiplied = alpha == PREMULTIPLIED and bits <= 8
    return rgba(image, PixelFormat.PARGB_32BPP if premultiplied else PixelFormat.ARGB_32BPP)


def _merged(mode: str, planes: list, size: tuple[int, int]) -> Image.Image:
    return Image.merge(mode, [Image.frombytes("L", size, bytes(plane)) for plane in planes])
