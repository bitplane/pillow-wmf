"""Metafiles as Office and Windows Help pack them, alone in a file: they are what they are unpacked."""

import zlib
from io import BytesIO
from struct import pack

import pytest
from PIL import Image, UnidentifiedImageError
from test_wrapped import EMF, FILES, WMF, Counted, opened

from pillow_wmf import Limits, Metafile, ResourceLimitError, render
from pillow_wmf.constants import MM_ANISOTROPIC
from pillow_wmf.plugin import WmfImageFile

BLIPS = {"WMF": 0x216, "EMF": 0x3D4}


def blip(data, kind="WMF", twice=False, deflated=True, width=2540, height=1270):
    """A picture of Office, MS-ODRAW 2.2.24 and 2.2.25, with the identifier of one or of two."""
    content = zlib.compress(data) if deflated else data
    header = pack(
        "<I4i2iIBB", len(data), 0, 0, 50, 40, width * 360, height * 360, len(content), 0 if deflated else 254, 254
    )
    body = bytes(range(16)) * (1 + twice) + header + content
    return pack("<HHI", BLIPS[kind] + twice << 4, 0xF01A if kind == "EMF" else 0xF01B, len(body)) + body


def in_runs(data):
    """Run lengths of help files: a byte to repeat, then the rest as it is."""
    parts = [bytes((1, data[0]))]
    parts += [bytes((0x80 | len(data[at : at + 100]),)) + data[at : at + 100] for at in range(1, len(data), 100)]
    return b"".join(parts)


def in_matches(data):
    """LZ77 of help files, with every match of three bytes or more that is nearest."""
    out, at = bytearray(), 0
    while at < len(data):
        flags, codes = 0, bytearray()
        for bit in range(8):
            for length in range(min(18, len(data) - at), 2, -1):
                place = data.rfind(data[at : at + length], max(0, at - 4096), at + length - 1)
                if place >= 0:
                    flags |= 1 << bit
                    codes += pack("<H", at - place - 1 | length - 3 << 12)
                    at += length
                    break
            else:
                codes += data[at : at + 1]
                at += 1
        out += bytes((flags,)) + codes
    return bytes(out)


PACKINGS = {0: bytes, 1: in_runs, 2: in_matches, 3: lambda data: in_matches(in_runs(data))}


def help_picture(data, packing=0, magic=b"lp", bitmaps=0, mode=MM_ANISOTROPIC, width=2540, height=1270):
    """A picture of Windows Help, for screens of several kinds, of which some may have a bitmap."""
    content = PACKINGS[packing](data)
    before = pack("<BB", 6, 0) + bytes(30)
    # Numbers with the lowest bit set take twice as many bytes as the others.
    fields = pack("<BBBHHI", 8, packing, mode << 1, width, height, len(data) << 1 | 1)
    fields += pack("<IHII", len(content) << 1 | 1, 0, len(fields) + 14, 0)
    start = 4 + 4 * (bitmaps + 1)
    places = [start + len(before) * index for index in range(bitmaps + 1)]
    return magic + pack(f"<H{len(places)}I", len(places), *places) + before * bitmaps + fields + content


IN_WMF = {
    "a blip": blip,
    "a blip with two identifiers": lambda data: blip(data, twice=True),
    "a blip that isn't deflated": lambda data: blip(data, deflated=False),
    "a help picture": help_picture,
    "a help picture in runs": lambda data: help_picture(data, 1),
    "a help picture in matches": lambda data: help_picture(data, 2, b"lP"),
    "a help picture in both": lambda data: help_picture(data, 3),
    "a help picture after bitmaps": lambda data: help_picture(data, 2, bitmaps=2),
}
IN_EMF = {
    "a blip": lambda data: blip(data, "EMF"),
    "a blip with two identifiers": lambda data: blip(data, "EMF", twice=True),
    "a blip that isn't deflated": lambda data: blip(data, "EMF", deflated=False),
}
CASES = [(file, wrap) for wrap in IN_WMF.values() for file in ("WMF", "type 0 WMF", "placeable WMF")]
CASES += [("EMF", wrap) for wrap in IN_EMF.values()]
IDS = [f"{file} in {name}" for name in IN_WMF for file in ("WMF", "type 0 WMF", "placeable WMF")]
IDS += [f"EMF in {name}" for name in IN_EMF]


@pytest.mark.parametrize(("file", "wrap"), CASES, ids=IDS)
def test_a_packed_picture_is_the_metafile_inside(file, wrap):
    plain, data = FILES[file], wrap(FILES[file])
    assert Metafile.from_bytes(data).to_bytes() == plain
    assert Metafile.from_bytes(data + b"more").to_bytes() == plain
    assert render(data, (80, 60)) == render(plain, (80, 60))
    with Image.open(BytesIO(data)) as image:
        assert image.format == file[-3:]
        if file in ("WMF", "type 0 WMF"):
            assert (image.size, image.info["dpi"]) == ((72, 36), (72, 72))


def test_a_help_picture_may_have_a_size_in_another_unit():
    with Image.open(BytesIO(help_picture(WMF, mode=5, width=1000, height=500))) as image:
        assert image.size == (96, 48)


@pytest.mark.parametrize(("file", "wrap"), CASES, ids=IDS)
def test_a_cut_or_changed_file_gives_the_usual_errors(file, wrap):
    data = wrap(FILES[file])
    for end in range(0, len(data), 3):
        opened(data[:end])
    for at in range(4, min(len(data), 120)):
        for value in (bytes(4), b"\xff" * 4, b"\xff\xff\xff\x7f"):
            opened(data[:at] + value + data[at + len(value) :])


@pytest.mark.parametrize("data", (help_picture(b"")[:8] + pack("<BB", 6, 0) + bytes(90), blip(b"BM" + bytes(90))))
def test_a_bitmap_is_not_taken(data):
    with pytest.raises(UnidentifiedImageError):
        Image.open(BytesIO(data))


def test_what_a_small_picture_unpacks_to_has_the_limit_of_the_file():
    data = blip(EMF + bytes(1 << 22), "EMF")
    with pytest.raises(ResourceLimitError):
        render(data, (9, 9), limits=Limits(max_bytes=1 << 20))


def test_text_that_starts_like_a_help_picture_is_turned_down_at_once():
    stream = Counted(b"lpstrFile and more".ljust(1 << 16))
    with pytest.raises(SyntaxError):
        WmfImageFile(stream)
    assert stream.total < 3000
