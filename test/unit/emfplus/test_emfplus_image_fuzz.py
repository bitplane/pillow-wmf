"""Damaged image files of every kind that EMF+ holds end in a picture or in an error that playback expects."""

import math
import random
import struct
from io import BytesIO

import pytest
from PIL import Image

from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.pixels import UnreadableImage
from pillow_wmf.gdi import UnsupportedOperation

SIZE = 24, 18
FILES = 2000  # Of each kind.
NUMBERS = [0, 1, 2, 3, 4, 5, 6, 7, 8, 16, 32, 255, 32773, 65535, 65536, 0x7FFFFFFF, 0xFFFFFFFF]
TAGS = [*range(256, 260), 262, 266, 273, 277, 278, 279, 282, 283, 284, 292, 293, 296, 317, 320, *range(322, 326)]
TAGS += [338, 339, 347, 513, 514, 515, 519, 520, 521, 530]


def saved(image, kind, **options):
    file = BytesIO()
    image.save(file, kind, **options)
    return file.getvalue()


def whole_files():
    """Undamaged files by their kind."""
    ramp = Image.frombytes("L", SIZE, bytes((x * 29 + y * 7) % 256 for y in range(SIZE[1]) for x in range(SIZE[0])))
    colours = Image.merge("RGB", (ramp, ramp.rotate(90), ramp.rotate(180)))
    exif = Image.Exif()
    exif.update({282: 72.0, 283: 72.0, 296: 2})
    jpeg = saved(colours, "JPEG", exif=exif)
    jfif = jpeg.index(b"\xff\xe0")
    compressions = (None, "tiff_lzw", "tiff_deflate", "packbits", "jpeg")
    modes = [colours.convert(mode) for mode in ("1", "L", "P", "RGB", "RGBA")]
    return {
        "TIFF": [saved(image, "TIFF", compression=name) for image in (ramp, colours) for name in compressions]
        + [saved(ramp.convert("1"), "TIFF", compression=name) for name in ("tiff_ccitt", "group3", "group4")]
        + [saved(image, "TIFF", dpi=(72, 72)) for image in (*modes, colours.convert("CMYK"), ramp.convert("F"))],
        "PNG": [saved(image, "PNG", dpi=(72, 72)) for image in modes],
        "BMP": [saved(image, "BMP") for image in modes],
        "GIF": [saved(colours, "GIF"), saved(modes[2], "GIF", save_all=True, append_images=[modes[1]])],
        "JPEG": [saved(colours, "JPEG", dpi=(72, 72)), saved(colours, "JPEG", progressive=True)]
        # Without its JFIF segment, the resolution in Exif counts.
        + [jpeg[:jfif] + jpeg[jfif + 2 + int.from_bytes(jpeg[jfif + 2 : jfif + 4]) :]],
        "ICO": [saved(modes[4], "ICO", sizes=[(16, 16)], bitmap_format=name) for name in ("bmp", "png")],
    }


def change_tag(chance, data):
    """Change the tag, type, count or value of an entry of a little-endian TIFF directory."""
    (start,) = struct.unpack_from("<I", data, 4)
    (count,) = struct.unpack_from("<H", data, start)
    entry = start + 2 + 12 * chance.randrange(count)
    form, at, numbers = chance.choice((("H", 0, TAGS), ("H", 2, range(14)), ("I", 4, NUMBERS), ("I", 8, NUMBERS)))
    struct.pack_into("<" + form, data, entry + at, chance.choice(numbers))


def change_bytes(chance, data):
    at = chance.randrange(min(len(data), chance.choice((120, len(data)))))
    if chance.random() < 0.2:
        del data[max(at, 16) :]
    else:
        data[at : at + 4] = chance.choice(
            (bytes(4), b"\xff" * 4, bytes((chance.randrange(256),)) + data[at + 1 : at + 4])
        )


@pytest.mark.filterwarnings("ignore")
@pytest.mark.parametrize("kind", ["TIFF", "PNG", "BMP", "GIF", "JPEG", "ICO"])
def test_damaged_files_end_in_a_picture_or_an_expected_error(kind):
    chance, files, drawn = random.Random(463), whole_files()[kind], 0
    for _ in range(FILES):
        data = bytearray(chance.choice(files))
        change = change_tag if kind == "TIFF" and chance.random() < 0.7 else change_bytes
        for _ in range(chance.randint(1, 3)):
            change(chance, data)
        try:
            image = load_image(Bitmap.from_file(bytes(data)), 1 << 16)
        except (UnreadableImage, UnsupportedOperation, ResourceLimitError):
            continue
        assert all(math.isfinite(dots) and dots > 0 for dots in image.dpi), bytes(data)
        drawn += 1
    assert 0 < drawn < FILES
