"""EMF+ sheets of JPEG files with colour profiles, and of progressive ones cut short.

The files show ``photograph`` of emfplus_image_fixtures.py in 24x20 pixels. The
grey progressive one is fixed, since an encoder's version can change it; Pillow
made it with quality 80 from ``photograph(24, 20)`` in grey. The others are
changed from it, or from emfplus_lossy_images.py, byte by byte. Windows converts
CMYK and YCCK by a colour profile of its own, which this library only
approximates, so there are none here.
"""

import struct
from base64 import b85decode

from emfplus_image_fixtures import DECODER_FILES, Sheet
from emfplus_lossy_images import FILES as LOSSY_FILES

from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.images import Bitmap

FIXED = {
    "jpeg-grey-progressive": (
        "|JeWF01!$>Nk#wx0RR9200961|JwjV00smF1_cBL1_cHO2L=cV5DE$j2?`Vr4-60&6c`v66c!d59VH(c8zUSR79cDjBPJ&)Dk&Ks"
        "Eif%8FeNA{DF4C$3kU!d02l!Q5di<h02lxO0|5a50000000000000031O);H|Jncu0RaF200HD*e9Y9vA^!mX!~hx)00RL50RaF2"
        "0000000000009F61O*cR+5iXv0RRC70-OajjL6K4!7_a9(-}nYj-7mYKmWu4A`k!p0S5&E00000000000003300R*rF)~pE5E39k"
        "asS!?2mt{A20sGnMhFvD1mX7^z0{PYd=x-*t1pE;%>8fw!~h%+00RI50|5X40000000000009v}VIeV5asS!?2mt{A0Y4#*54LJG"
        "4J!(6>c1AQ87{1+i13^k3%6TYPi9IV|Jncu0RaF201$(J|HJ?s5C8)K0RRI500000000000003IF(E-=agqPp00;pA00BP`L=}sU"
        "G{9gJX?FRaf_JWPp!>A8d`ddddQi2~#+-bWDYW_n|Je"
    ),
}
FILES = {name: b85decode(text) for name, text in FIXED.items()}
SIZE = 24, 20
SOI, EOI = b"\xff\xd8", b"\xff\xd9"


def sheet_of(files, *, columns=5):
    """Files of ``SIZE`` in a grid, each in its own size."""
    sheet = Sheet()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    for index, data in enumerate(files):
        x, y = index % columns * 25 + 1, index // columns * 21 + 1
        sheet.image(sheet.define(Bitmap.from_file(data)), (0, 0, *SIZE), (x, y, *SIZE))
    return sheet.finished()


def segments(data):
    """Marker, start and end of each segment before the first scan."""
    at = 2
    while at + 4 <= len(data) and data[at] == 0xFF and data[at + 1] != 0xDA:
        (length,) = struct.unpack_from(">H", data, at + 2)
        yield data[at + 1], at, at + 2 + length
        at += 2 + length


def with_profile(data, profile, *, pieces=1):
    """The file with an ICC profile in APP2 segments after its first segment."""
    size = -(-len(profile) // pieces)
    parts = [profile[at : at + size] for at in range(0, len(profile), size)]
    added = b"".join(
        b"\xff\xe2" + struct.pack(">H", 2 + 12 + 2 + len(part)) + b"ICC_PROFILE\0" + bytes((number, len(parts))) + part
        for number, part in enumerate(parts, 1)
    )
    _, _, end = next(segments(data))
    return data[:end] + added + data[end:]


# ICC profiles of version 2, written field by field.
D50 = (0.9642, 1.0, 0.8249)
SRGB_PRIMARIES = ((0.4361, 0.2225, 0.0139), (0.3851, 0.7169, 0.0971), (0.1431, 0.0606, 0.7141))


def s15(*values):
    return b"".join(struct.pack(">i", round(value * 65536)) for value in values)


def padded(data):
    return data.ljust(-(-len(data) // 4) * 4, b"\0")


def profile(tags, space=b"RGB "):
    """A display profile of ``tags``, a dict of signature to data."""
    table, body, at = [], b"", 128 + 4 + 12 * len(tags)
    for signature, data in tags.items():
        table.append(struct.pack(">4sII", signature, at + len(body), len(data)))
        body += padded(data)
    size = at + len(body)
    header = struct.pack(
        ">I4sI4s4s4s6H4sI4sII8sI",
        size,
        b"",
        0x02100000,
        b"mntr",
        space,
        b"XYZ ",
        2000,
        1,
        1,
        0,
        0,
        0,
        b"acsp",
        0,
        b"",
        0,
        0,
        b"",
        0,
    )
    header += s15(*D50) + bytes(48)
    return header + struct.pack(">I", len(tags)) + b"".join(table) + body


def text(value):
    return b"text" + bytes(4) + value.encode() + b"\0"


def description(value):
    ascii = value.encode() + b"\0"
    return b"desc" + bytes(4) + struct.pack(">I", len(ascii)) + ascii + bytes(4 + 4 + 2 + 1 + 67)


def xyz(*values):
    return b"XYZ " + bytes(4) + s15(*values)


def curve(gamma):
    return b"curv" + bytes(4) + struct.pack(">IH", 1, round(gamma * 256))


def rgb_profile(name, gamma, primaries=SRGB_PRIMARIES):
    red, green, blue = primaries
    return profile(
        {
            b"desc": description(name),
            b"cprt": text("No copyright, use freely"),
            b"wtpt": xyz(*D50),
            b"rXYZ": xyz(*red),
            b"gXYZ": xyz(*green),
            b"bXYZ": xyz(*blue),
            b"rTRC": curve(gamma),
            b"gTRC": curve(gamma),
            b"bTRC": curve(gamma),
        }
    )


def grey_profile(gamma):
    tags = {
        b"desc": description("Grey"),
        b"cprt": text("No copyright, use freely"),
        b"wtpt": xyz(*D50),
        b"kTRC": curve(gamma),
    }
    return profile(tags, b"GRAY")


LINEAR = rgb_profile("Linear", 1.0)
SWAPPED = rgb_profile("Red and blue swapped", 2.2, SRGB_PRIMARIES[::-1])


def scans(data):
    """Where each scan begins."""
    places, at = [], 0
    while (at := data.find(b"\xff\xda", at + 1)) > 0:
        places.append(at)
    return places


def profile_files():
    """Colour profiles, which GDI+ may apply."""
    rgb, grey = LOSSY_FILES["jpeg-444"], LOSSY_FILES["jpeg-grey"]
    yield with_profile(rgb, LINEAR)
    yield with_profile(rgb, SWAPPED)
    yield with_profile(rgb, rgb_profile("Gamma 2.2", 2.2))
    yield with_profile(rgb, SWAPPED, pieces=2)
    yield with_profile(rgb, SWAPPED[:-40])  # A profile that is cut short.
    yield with_profile(grey, grey_profile(1.0))
    yield with_profile(grey, SWAPPED)  # A profile of other colours.
    yield with_profile(DECODER_FILES["jpeg-adobe-rgb"], SWAPPED)  # RGB samples, not YCbCr.


def progressive_files():
    """Progressive files that end early, and complete ones to compare."""
    for data in (LOSSY_FILES["jpeg-progressive"], FILES["jpeg-grey-progressive"]):
        places = scans(data)
        yield data
        yield data[: places[1]]  # The first scan only: the averages of the blocks.
        yield data[: (places[2] + places[3]) // 2]  # Into the third scan.
        yield data[: places[-1]]  # All but the last scan.
        yield data[: (places[-1] + len(data)) // 2]  # Into the last.
    rgb = LOSSY_FILES["jpeg-progressive"]
    yield rgb[:-2]  # Without the end of the image.
    yield rgb[: scans(rgb)[3]] + EOI  # Ended properly after a few scans.
    yield rgb[: scans(rgb)[3] + 40] + bytes(200)  # Zeros after the end of the data.


def cases():
    yield "emfplus-images-jpeg-profiles", sheet_of(profile_files())
    yield "emfplus-images-jpeg-progressive", sheet_of(progressive_files())
