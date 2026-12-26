"""Metafiles behind a clipboard or OLE header and in clipboard files: they are what they are without it."""

import gzip
import random
import subprocess
import sys
import tracemalloc
from contextlib import suppress
from io import BytesIO
from pathlib import Path
from struct import pack

import pytest
from PIL import Image, UnidentifiedImageError

from pillow_wmf import FormatError, Limits, Metafile, PlaceableHeader, Recorder, emf, render, wmf
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.constants import MM_ANISOTROPIC, MM_ISOTROPIC
from pillow_wmf.gdi import UnsupportedOperation
from pillow_wmf.mapping import REFERENCE_DEVICE
from pillow_wmf.plugin import EmfImageFile, WmfImageFile
from pillow_wmf.signatures import is_wrapper

EMBEDDED = Path(__file__).parents[1] / "compatibility" / "wmf" / "embedded-emf-native.wmf"
METAFILEPICT, ENHMETAFILE = 3, 14
W3, NT, CLIPBOOK = 0xC350, 0xC351, 0xC352


def drawing(kind="wmf", placeable=None, window=(50, 40), mode=None, page=None, viewport=None):
    recorder = Recorder(kind)
    if mode is not None:
        recorder.set_map_mode(mode)
    if page is not None:
        recorder.set_viewport_extent(*page)
        recorder.set_window_extent(*page)
    if window is not None:
        recorder.set_window_extent(*window)
    if viewport is not None:
        recorder.set_viewport_extent(*viewport)
    recorder.select_object(recorder.create_brush(0, 0x3060C0, 0))
    recorder.rectangle(5, 4, 40, 25)
    recorder.rectangle(60, -70, 900, -400)
    return recorder.to_bytes(placeable=placeable) if placeable else recorder.to_bytes()


def in_memory(data):
    """The same WMF with the header type 0 that Windows 3.1 has for one in memory."""
    return bytes(2) + data[2:]


FILES = {
    "WMF": drawing(),
    "type 0 WMF": in_memory(drawing()),
    "placeable WMF": drawing(placeable=PlaceableHeader(0, 0, 50, 40, 72)),
    "EMF": drawing("emf"),
}
WMF, TYPE_0, PLACEABLE, EMF = FILES.values()


def pict16(data, mode=MM_ANISOTROPIC, width=2540, height=1270):
    return pack("<3hH", mode, width, height, 0xABCD) + data


def pict32(data, mode=MM_ANISOTROPIC, width=2540, height=1270):
    return pack("<3iI", mode, width, height, 0xABCD1234) + data


def clp(kind, *entries, name=b"Picture"):
    """A clipboard file with the formats and data given."""
    layout, step = ("<HII", 89) if kind == W3 else ("<III", 172)
    directory, body = b"", b""
    for format, data in entries:
        start = 4 + step * len(entries) + len(body)
        directory += (pack(layout, format, len(data), start) + name).ljust(step, b"\0")
        body += data
    return pack("<HH", kind, len(entries)) + directory + body


def ole1(data, width=2540, height=-1270):
    head = pack("<3I13s", 0x501, 5, 13, b"METAFILEPICT\0")
    return head + pack("<2iI8s", width, height, len(data) + 8, b"anything") + data


def ole1_format(data, format, name=b"Other\0"):
    return pack("<3I", 0, 5, len(name)) + name + pack("<2I", format, len(data)) + data


def ansi(string):
    """MS-OLEDS 2.1.4: the length counts the zero, and an empty one has neither."""
    return pack("<I", len(string) + 1) + string + b"\0" if string else bytes(4)


def wide(string):
    """MS-OLEDS 2.1.5, which counts characters."""
    return pack("<I", len(string) + 1) + string.encode("utf-16-le") + bytes(2)


NAME = ansi(b"OleExternalPicture")


def ole1_named(data, name=NAME, sized=True):
    """MS-OLEDS 2.2.3.3, where the size of the name with its length is optional."""
    size = pack("<I", len(name)) if sized else b""
    return pack("<2I", 0x501, 5) + ansi(b"Other") + bytes(4) + size + name + pack("<I", len(data)) + data


def embedding(presentation, native=b"BM" + bytes(range(60)), names=(b"PBrush", b"", b"")):
    """MS-OLEDS 2.2.5: a document in OLE 1, with the names of its class, topic and item."""
    return pack("<2I", 0x501, 2) + b"".join(map(ansi, names)) + pack("<I", len(native)) + native + presentation


def linking(presentation, network=b"", names=(b"ExcelWorksheet", b"C:\\BOOKS\\A.XLS", b"R1C1:R9C9")):
    """MS-OLEDS 2.2.6: the same for a link to a file, which isn't in it."""
    return pack("<2I", 0x501, 1) + b"".join(map(ansi, (*names, network))) + pack("<2I", 0, 2) + presentation


def ole2(data, format=METAFILEPICT, device=b"", counted=True, width=2540, height=1270, marker=0xFFFFFFFF):
    """MS-OLEDS 2.3.4, with the number of the format or, in bytes, its name."""
    size = len(device) + (4 if counted or not device else 0)
    head = ansi(format) if isinstance(format, bytes) else pack("<2I", marker, format)
    head += pack("<I", size) + device + pack("<4I", 1, 0xFFFFFFFF, 0, 0)
    after = bytes(18) + pack("<2I", 0x494E414E, 0) if format == METAFILEPICT else b""
    return head + pack("<2iI", width, height, len(data)) + data + after


def static(data, width=2540, height=-1270):
    """A picture that isn't linked to anything any more, as Windows 3.1 keeps it."""
    return pack("<2I", 0x501, 3) + ole1(data, width, height)[8:]


def package(data):
    """The data of a package with a file: its label, where its icon is, its path, and the file."""
    names = b"A.WMF\0C:\\A.WMF\0" + pack("<HH", 0, 3) + ansi(b"C:\\A.WMF")
    return pack("<H", 2) + names + pack("<I", len(data)) + data


def native(data):
    """The stream \\1Ole10Native, which has the data of an OLE 1 object in OLE 2."""
    return pack("<I", len(data)) + data


DEVICE = pack("<I4H", 40, 12, 18, 0, 0) + b"WINSPOOL".ljust(28, b"\0")
IN_WMF = {
    "METAFILEPICT of 16 bits": pict16,
    "METAFILEPICT of 32 bits": pict32,
    "OLE 1": ole1,
    "OLE 1 by number": lambda data: ole1_format(data, METAFILEPICT),
    "OLE 1 without a class": lambda data: ole1_format(data, METAFILEPICT, b""),
    "OLE 2": ole2,
    "OLE 2 of the other marker": lambda data: ole2(data, marker=0xFFFFFFFE),
    "OLE 2 for a device": lambda data: ole2(data, device=DEVICE),
    "OLE 2 for a device alone in the size": lambda data: ole2(data, device=DEVICE, counted=False),
    "METAFILEPICT in OLE 1 by name": lambda data: ole1_named(pict16(data)),
    "METAFILEPICT in OLE 2 by name": lambda data: ole2(pict32(data), b"OleExternalPicture"),
    "static OLE 1": static,
    "OLE 1 for an EMF": lambda data: ole1_format(data, ENHMETAFILE),
    "OLE 2 for an EMF": lambda data: ole2(data, ENHMETAFILE),
    "OLE 1 data": lambda data: native(pict16(data)),
    "OLE 1 of no presentation": lambda data: embedding(b"", data),
    "OLE 1 with a bitmap to show": lambda data: embedding(ole1_format(bytes(60), 8), data),
}
IN_EMF = {
    "OLE 1 by class": lambda data: pack("<2I", 0x501, 5) + ansi(b"ENHMETAFILE") + pack("<2iI", 9, 9, len(data)) + data,
    "a placeable header": lambda data: PLACEABLE[:22] + data,
    "OLE 1 by number": lambda data: ole1_format(data, ENHMETAFILE),
    "OLE 2": lambda data: ole2(data, ENHMETAFILE),
    "OLE 2 for a device": lambda data: ole2(data, ENHMETAFILE, DEVICE),
}
BY_NAME = {
    "OLE 1 by name": ole1_named,
    "OLE 1 by name without its size": lambda data: ole1_named(data, sized=False),
    "OLE 1 by Unicode name": lambda data: ole1_named(data, wide("OleExternal\u20ac")),
    "OLE 1 by Unicode name without its size": lambda data: ole1_named(data, wide("OleExternal\u20ac"), sized=False),
    "OLE 2 by name": lambda data: ole2(data, b"OleExternalPicture"),
    "OLE 2 by short name": lambda data: ole2(data, b"EMF"),
    "OLE 2 by the longest name": lambda data: ole2(data, b"\x80" * 0x200),
    "OLE 2 by name for a device": lambda data: ole2(data, b"OleExternalPicture", DEVICE),
    "OLE 2 by name for a device alone in the size": lambda data: ole2(data, b"A name", DEVICE, counted=False),
}
BY_NAME |= {
    "OLE 1 data alone": native,
    "a package in OLE 1": lambda data: embedding(b"", package(data), (b"Package", b"", b"")),
    "a package in OLE 2": lambda data: native(package(data)),
}
IN_WMF |= BY_NAME
IN_EMF |= BY_NAME
OBJECTS = {
    "embedded": embedding,
    "embedded without data": lambda data: embedding(data, b""),
    "embedded with all names": lambda data: embedding(data, names=(b"MSGraph", b"C:\\A", b"!")),
    "embedded without a name": lambda data: embedding(data, names=(b"", b"", b"")),
    "linked": linking,
    "linked on a network": lambda data: linking(data, b"\\\\SERVER\\BOOKS\\A.XLS"),
    "linked with a short name": lambda data: linking(data, names=(b"A", b"C:\\A.TXT", b"")),
}
for _name, _object in OBJECTS.items():
    IN_WMF[f"OLE 1 {_name}"] = lambda data, object=_object: object(ole1(data))
for _object in ("embedded", "linked"):
    for _wraps in (IN_WMF, IN_EMF):
        for _name in ("OLE 1 by number", "OLE 1 by name"):
            _wraps[f"{_name}, {_object}"] = lambda data, object=OBJECTS[_object], wrap=_wraps[_name]: object(wrap(data))
for _kind, _name in ((W3, "Windows 3"), (NT, "Windows NT"), (CLIPBOOK, "ClipBook")):
    for _pict in (pict16, pict32, bytes):
        IN_WMF[f"clipboard file of {_name}, {_pict.__name__}"] = lambda data, kind=_kind, pict=_pict: clp(
            kind, (1, b"text\0"), (METAFILEPICT, pict(data)), (8, bytes(40))
        )
    IN_EMF[f"clipboard file of {_name}"] = lambda data, kind=_kind: clp(kind, (1, b"text\0"), (ENHMETAFILE, data))

CASES = [(name, file, wrap) for name, wrap in IN_WMF.items() for file in ("WMF", "type 0 WMF", "placeable WMF")]
CASES += [(name, "EMF", wrap) for name, wrap in IN_EMF.items()]
IDS = [f"{file} in {name}" for name, file, _ in CASES]


@pytest.mark.parametrize(("name", "file", "wrap"), CASES, ids=IDS)
def test_a_wrapped_metafile_is_the_one_inside(name, file, wrap):
    plain, data = FILES[file], wrap(FILES[file])
    with Image.open(BytesIO(data)) as image, Image.open(BytesIO(plain)) as expected:
        assert image.format == expected.format == file[-3:]
        assert image.get_format_mimetype() == expected.get_format_mimetype()
        if file not in ("WMF", "type 0 WMF"):
            assert (image.size, image.info) == (expected.size, expected.info)
        image.load(size=(80, 60))
        expected.load(size=(80, 60))
        assert image.tobytes() == expected.tobytes()
        assert len(image.getcolors()) > 1
    for playback in ("gdi", "gdi+"):
        assert render(data, (80, 60), playback=playback) == render(plain, (80, 60), playback=playback)
    assert Metafile.from_bytes(data) == Metafile.from_bytes(plain)
    assert Metafile.from_bytes(data).to_bytes() == plain


SIZES = [
    # The mode, the width and the height, then the size in pixels and the resolution.
    (1, 300, 200, (300, 200), None),
    (2, 254, 508, (96, 192), 96),
    (3, 2540, 5080, (96, 192), 96),
    (4, 100, 50, (96, 48), 96),
    (5, 1000, 500, (96, 48), 96),
    (6, 1440, 720, (96, 48), 96),
    (6, 1, 1440, (1, 96), 96),
    # The sign has no meaning where the size isn't a suggestion.
    (2, 254, -508, (96, 192), 96),
    (7, 2540, 5080, (72, 144), 72),
    (8, 2540, 5080, (72, 144), 72),
    (8, 1, 5080, (1, 144), (2540, 72)),
    # A shape alone.
    (7, -300, -100, (1024, 341), None),
    (8, -1, -2, (512, 1024), None),
    (8, 300, -100, (1024, 341), None),
    # Nothing, which leaves the window that the records set.
    (7, 0, 0, (1024, 819), None),
    (8, 0, 0, (1024, 819), None),
    (8, 2540, 0, (1024, 819), None),
    (8, 0, -5, (1024, 819), None),
    # In the units of the mode.
    (1, 0, 0, (50, 40), None),
    (6, 0, 0, (3, 3), 96),
]


@pytest.mark.parametrize("wrap", [pict16, pict32, lambda *args: clp(W3, (METAFILEPICT, pict16(*args)))])
@pytest.mark.parametrize(("mode", "width", "height", "size", "dpi"), SIZES)
def test_the_clipboard_gives_the_size(wrap, mode, width, height, size, dpi):
    dpi = pytest.approx(dpi if isinstance(dpi, tuple) else (dpi, dpi)) if dpi else None
    with Image.open(BytesIO(wrap(WMF, mode, width, height))) as image:
        assert (image.size, image.info.get("dpi")) == (size, dpi)
        assert "wmf_bbox" not in image.info
        image.load()
        assert (image.size, image.info.get("dpi")) == (size, dpi)


def test_a_presentation_by_name_may_have_its_own_size():
    for wrap in (BY_NAME["OLE 1 by name"], BY_NAME["OLE 2 by name"]):
        with Image.open(BytesIO(wrap(pict16(WMF, 1, 300, 200)))) as image:
            assert image.size == (300, 200)


def test_a_size_in_real_units_draws_at_any_resolution():
    objects = [lambda data, wrap=wrap: wrap(ole1(data)) for wrap in (embedding, linking)]
    for wrap in (pict16, pict32, ole1, ole2, BY_NAME["OLE 2 by name"], *objects):
        with Image.open(BytesIO(wrap(WMF))) as image:
            image.load(dpi=(300, 150))
            assert (image.size, image.info["dpi"]) == ((300, 75), (300, 150))
    shape = BytesIO(pict16(WMF, MM_ANISOTROPIC, -2540, -1270))
    with Image.open(shape) as image, pytest.raises(ValueError, match="DPI requires"):
        image.load(dpi=300)


@pytest.mark.parametrize("extent", [(0, 0), (2540, 0)])
def test_ole_without_a_size_leaves_that_of_the_records(extent):
    for wrap in (ole1, ole2):
        with Image.open(BytesIO(wrap(WMF, width=extent[0], height=extent[1]))) as image:
            assert image.size == (1024, 819)


@pytest.mark.parametrize(
    ("mode", "width", "height"), [(1, 1 << 20, 1 << 20), (3, 2**31 - 1, 2**31 - 1), (8, 2**31 - 1, 9)]
)
def test_a_size_with_too_many_pixels_leaves_the_shape(mode, width, height):
    with Image.open(BytesIO(pict32(WMF, mode, width, height))) as image:
        assert image.size[0] * image.size[1] <= Image.MAX_IMAGE_PIXELS
        assert (image.size[0] == image.size[1]) == (width == height)


def test_usable_placeable_bounds_count_more_than_the_clipboard():
    for mode in (3, MM_ANISOTROPIC):
        with Image.open(BytesIO(pict16(PLACEABLE, mode))) as image, Image.open(BytesIO(PLACEABLE)) as expected:
            assert (image.size, image.info) == (expected.size, expected.info) == ((50, 40), expected.info)
            assert image.convert("RGB").tobytes() == expected.convert("RGB").tobytes()
    unusable = drawing(placeable=PlaceableHeader(0, 0, 0, 0, 72))
    with Image.open(BytesIO(pict16(unusable))) as image:
        assert (image.size, "wmf_bbox" in image.info) == ((72, 36), False)


@pytest.mark.parametrize("playback", ["gdi", "gdi+"])
@pytest.mark.parametrize("mode", range(1, 7))
def test_the_records_start_in_the_mapping_mode_of_the_clipboard(mode, playback):
    data, expected = drawing(window=None), drawing(window=None, mode=mode)
    size = (400, 300)
    picture = render(expected, size, playback=playback)
    assert render(pict16(data, mode), size, playback=playback) == picture
    assert len(picture.getcolors()) > 1
    assert (render(data, size, playback=playback) == picture) == (mode == 1)
    with Image.open(BytesIO(pict32(data, mode))) as image:
        image.load(size=size, playback=playback)
        assert image.tobytes() == picture.tobytes()


def test_an_isotropic_picture_keeps_its_shape_in_the_canvas():
    size = (200, 200)
    expected = drawing(mode=MM_ISOTROPIC, viewport=size)
    assert render(pict16(WMF, MM_ISOTROPIC), size) == render(expected, size)
    assert render(pict16(WMF, MM_ANISOTROPIC), size) == render(WMF, size) != render(expected, size)
    # GDI+ plays a recording made on the display, which these records begin. Their order counts:
    # playback makes the units square, with rounding, after each.
    expected = drawing(mode=MM_ISOTROPIC, page=REFERENCE_DEVICE.pixels)
    assert render(pict16(WMF, MM_ISOTROPIC), size, playback="gdi+") == render(expected, size, playback="gdi+")


def test_an_embedded_emf_fills_the_size_that_the_clipboard_gives():
    data = EMBEDDED.read_bytes()
    with Image.open(BytesIO(pict16(data, 2, 508, 254))) as image:
        assert (image.size, image.info["dpi"]) == ((192, 96), (96, 96))
        image.load()
        assert image.tobytes() == render(data, (192, 96)).tobytes()


def test_records_change_the_mapping_mode_of_the_clipboard():
    data = drawing(mode=MM_ISOTROPIC, viewport=(100, 100))
    assert render(pict16(data, 1), (100, 100)) == render(data, (100, 100))


@pytest.mark.parametrize("kind", [W3, NT, CLIPBOOK])
def test_the_best_format_of_a_clipboard_file_counts(kind):
    other = drawing(window=(9, 9))
    lists = {
        "EMF": [
            [(METAFILEPICT, pict16(other)), (ENHMETAFILE, EMF)],
            [(0x83, pict16(other)), (0x8E, EMF), (METAFILEPICT, pict16(other))],
            [(ENHMETAFILE, EMF), (0x8E, drawing("emf", window=(9, 9)))],
            [(ENHMETAFILE, b""), (ENHMETAFILE, EMF[:87]), (ENHMETAFILE, EMF)],
        ],
        "WMF": [
            [(0x83, pict16(other)), (METAFILEPICT, pict16(WMF))],
            [(2, bytes(9)), (0x83, pict16(WMF))],
            [(ENHMETAFILE, b"damaged"), (METAFILEPICT, WMF[:17]), (METAFILEPICT, pict32(WMF))],
            # Each has to be what its format says.
            [(ENHMETAFILE, other), (METAFILEPICT, WMF)],
        ],
    }
    for format, entries in lists.items():
        for entry in entries:
            data = clp(kind, *entry)
            with Image.open(BytesIO(data)) as image:
                assert image.format == format
            assert Metafile.from_bytes(data) == Metafile.from_bytes({"EMF": EMF, "WMF": WMF}[format])


PRIVATE, REGISTERED = (0x200, 0x2FF), (0xC000, 0xC00B, 0xFFFF)


@pytest.mark.parametrize("kind", [W3, NT, CLIPBOOK])
@pytest.mark.parametrize("format", [*PRIVATE, *REGISTERED])
def test_a_clipboard_file_may_have_a_metafile_in_a_format_of_a_program(kind, format):
    other = drawing(window=(9, 9))
    for file, data in FILES.items():
        for wrap in (bytes,) if file == "EMF" else (bytes, pict16, pict32):
            clipboard = clp(kind, (1, b"text\0"), (format, b"abc"), (format, wrap(data)), name=b"A program's own")
            with Image.open(BytesIO(clipboard)) as image:
                assert image.format == file[-3:]
            assert Metafile.from_bytes(clipboard) == Metafile.from_bytes(data)
    # Any that Windows knows counts more, also if it is a worse one, and among the others an EMF does.
    for standard in (METAFILEPICT, 0x83):
        clipboard = clp(kind, (format, EMF), (standard, pict16(WMF)))
        assert Metafile.from_bytes(clipboard) == Metafile.from_bytes(WMF)
    clipboard = clp(kind, (format, pict16(other)), (format, EMF))
    assert Metafile.from_bytes(clipboard) == Metafile.from_bytes(EMF)


def test_a_clipboard_file_may_have_a_short_name():
    """The Encyclopedia of Graphics File Formats has names that end after their zero, in a file with one format."""
    content = pict16(WMF)
    data = pack("<HHHII", W3, 1, METAFILEPICT, len(content), 22) + b"Picture\0" + content
    with Image.open(BytesIO(data)) as image:
        assert (image.format, image.size) == ("WMF", (72, 36))


def pictures():
    """A picture in each format that Pillow writes, as far as it was built with what that needs."""
    Image.init()
    for id in sorted(Image.SAVE):
        if id in ("WMF", "EMF"):
            continue
        for mode in ("RGB", "1", "L", "F", "P"):
            file = BytesIO()
            try:
                Image.effect_noise((40, 30), 50).convert(mode).save(file, id)
            except Exception:  # noqa: BLE001, S112 - whatever the format says to a mode it hasn't.
                continue
            yield id, file.getvalue()
            break


def is_refused(data):
    for reader in (lambda: render(data, (9, 9)), lambda: Metafile.from_bytes(data)):
        with pytest.raises(FormatError):
            reader()
    for plugin in (WmfImageFile, EmfImageFile):
        # What Pillow takes as a sign to ask the next plugin.
        with pytest.raises(SyntaxError):
            plugin(BytesIO(data))
    return True


OTHERS = {
    "a clipboard file with a picture of another kind": clp(W3, (8, bytes(60)), (1, b"text\0")),
    "a clipboard file with nothing": clp(NT),
    "a clipboard file with formats that lie": clp(NT, (ENHMETAFILE, WMF), (METAFILEPICT, pict16(EMF))),
    "a clipboard file with a program's own data": clp(
        NT, (0xC00B, WMF[:17]), (0x200, EMF[:87]), (0xC00C, b"abc" + WMF)
    ),
    "a clipboard file with a metafile as another standard format": clp(NT, (1, EMF), (0x80, WMF), (0x300, EMF)),
    "a mode that doesn't exist": pict16(WMF, 9),
    "no mode": pict32(WMF, 0),
    "a metafile after METAFILEPICT twice": pict16(pict16(WMF)),
    "an EMF after METAFILEPICT": pict16(EMF),
    "a header cut short": pict16(WMF[:17]),
    "a header of type 0 with sizes that lie": pict16(TYPE_0[:6] + bytes(4) + TYPE_0[10:]),
    "OLE 1 with a bitmap": ole1_format(bytes(60), 8),
    "OLE 1 of a kind that doesn't exist": pack("<2I", 0x501, 3) + embedding(ole1(WMF))[8:],
    "OLE 1 embedding with a bitmap": embedding(
        pack("<2I", 0x501, 5) + ansi(b"DIB") + pack("<2iI", 9, 9, 60) + bytes(60)
    ),
    "OLE 1 linking with a bitmap by number": linking(ole1_format(bytes(60), 8)),
    "OLE 1 embedding without a presentation": embedding(pack("<2I", 0x501, 0)),
    "OLE 1 linking without a presentation": linking(pack("<2I", 0x501, 0)),
    "OLE 1 embedding with a metafile alone": embedding(WMF),
    "OLE 1 embedding with an object": embedding(embedding(ole1(WMF))),
    "OLE 1 by name with a bitmap": ole1_named(b"BM" + bytes(60)),
    "OLE 2 by name with a bitmap": ole2(b"BM" + bytes(60), b"OleExternalPicture"),
    "OLE 2 by a name that is too long": ole2(WMF, b"A" * 0x201),
    "OLE 2 by a name that ends before": ole2(WMF, b"A\0name"),
    "OLE 2 by a name without its end": pack("<I", 4) + b"Name" + ole2(WMF)[8:],
    "OLE 2 without a format": bytes(4) + ole2(WMF)[8:],
    "OLE 2 of format 0": ole2(WMF, 0),
    "OLE 2 with a bitmap": ole2(bytes(60), 8),
    "OLE 2 without a size for the device": pack("<3I", 0xFFFFFFFF, METAFILEPICT, 0) + ole2(WMF)[12:],
    "a compressed file that is wrapped": pict16(gzip.compress(WMF)),
}


@pytest.mark.parametrize("other", OTHERS)
def test_other_files_are_left_alone(other):
    assert is_refused(OTHERS[other])


@pytest.mark.filterwarnings("ignore:IM image format")
def test_pictures_of_other_formats_stay_with_their_plugins():
    seen = set()
    for id, data in pictures():
        assert is_refused(data), id
        seen.add(id)
        damaged = random.Random(id)
        for _ in range(20):
            at = damaged.randrange(min(len(data), 64))
            assert is_refused(data[:at] + damaged.randbytes(4) + data[at + 4 :]), id
    assert {"BMP", "GIF", "ICO", "PCX", "PNG", "PPM", "TGA", "TIFF"} <= seen


def test_what_looks_like_a_wrapper_needs_a_metafile():
    noise = random.Random(520)
    starts = [
        b"",
        TYPE_0[:4],
        TYPE_0[:6],
        TYPE_0[:4] + b"\0\1",
        *(wrap(b"")[:size] for wrap in (*IN_WMF.values(), *IN_EMF.values()) for size in (4, 8, 12, 16, 60)),
    ]
    for start in starts:
        for _ in range(20):
            assert is_refused(start + noise.randbytes(200))


def opened(data):
    """Whether a file is drawn, damaged or of an unknown format: nothing else may come of it."""
    try:
        with Image.open(BytesIO(data)) as image:
            image.load(size=(9, 9))
        return "drawn"
    except UnidentifiedImageError:
        return "unknown"
    except OSError as error:
        assert "Cannot render" in str(error)
        return "damaged"


@pytest.mark.parametrize(("name", "file", "wrap"), CASES, ids=IDS)
def test_a_cut_file_is_as_good_as_what_is_left_of_the_one_inside(name, file, wrap):
    plain = FILES[file]
    data = wrap(plain)
    start = data.index(plain)
    for end in range(start):
        assert opened(data[:end]) == "unknown"
    for end in range(0, len(plain) + 1, 5):
        cut = data[: start + end]
        assert opened(cut) == opened(plain[:end])
        with suppress(FormatError, UnsupportedOperation):
            render(cut, (9, 9))
    assert opened(data) == "drawn"


@pytest.mark.parametrize(("name", "file", "wrap"), CASES, ids=IDS)
def test_values_that_lie_give_the_usual_errors(name, file, wrap):
    data = wrap(FILES[file])
    for at in range(0, min(data.index(FILES[file]), 200)):
        for value in (b"\0\0", b"\xff\xff", bytes(4), b"\xff\xff\xff\x7f", b"\0\0\0\x80", b"\xff" * 4):
            lie = data[:at] + value + data[at + len(value) :]
            opened(lie)
            with suppress(FormatError):
                Metafile.from_bytes(lie)


def test_nothing_is_allocated_by_a_size_that_lies():
    lies = [
        pack("<3I13s2iI8s", 0, 5, 13, b"METAFILEPICT\0", 1, 1, 0xFFFFFFFF, b"") + WMF,
        pack("<3I", 0, 5, 0xFFFFFFFF) + WMF,
        pack("<3I", 0xFFFFFFFF, METAFILEPICT, 0xFFFFFFFF) + WMF,
        pack("<3I", 0x501, 2, 0xFFFFFFFF) + b"PBrush\0" + WMF,
        embedding(b"")[:-66] + pack("<I", 0xFFFFFFFF) + WMF,
        embedding(ole1(b"")[:-12] + pack("<I", 0xFFFFFFFF) + bytes(8) + WMF),
        linking(b"")[:-12] + pack("<I", 0xFFFFFFFF) + ole1(WMF),
        ole1_named(b"")[:22] + pack("<I", 0xFFFFFFFF) + WMF,
        ole1_named(b"")[:-4] + pack("<I", 0xFFFFFFFF) + WMF,
        ansi(b"Picture") + pack("<I", 0xFFFFFFFF) + WMF,
        ole2(b"", b"Picture")[:-4] + pack("<I", 0xFFFFFFFF) + WMF,
        pack("<2H", NT, 0xFFFF) + pack("<3I", ENHMETAFILE, 0xFFFFFFFF, 0xFFFFFFFF) + EMF,
        pict32(WMF, MM_ANISOTROPIC, 0x7FFFFFFF, 0x7FFFFFFF),
        pict32(WMF, 1, 0x7FFFFFFF, 0x7FFFFFFF),
    ]
    for lie in lies:
        # Pillow loads its plugins the first time.
        first = opened(lie)
        tracemalloc.start()
        assert opened(lie) == first
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        assert peak < 1 << 18


class Counted(BytesIO):
    total = 0

    def read(self, size=-1):
        data = super().read(size)
        self.total += len(data)
        return data


@pytest.mark.parametrize("name", [*IN_WMF, *IN_EMF])
def test_opening_reads_only_what_it_needs(name):
    for wraps, plain in ((IN_WMF, WMF), (IN_EMF, EMF)):
        if name in wraps:
            stream = Counted(wraps[name](plain + bytes(1 << 20)))
            Image.open(stream).close()
            # To find the page of a WMF that isn't placeable takes more, as without a wrapper.
            bare = Counted(plain + bytes(1 << 20))
            Image.open(bare).close()
            assert stream.total < bare.total + 2000


def test_the_data_of_the_document_is_not_read():
    stream = Counted(embedding(ole1(PLACEABLE), bytes(1 << 20)))
    Image.open(stream).close()
    assert stream.total < 2000


def test_other_files_are_turned_down_after_a_few_bytes():
    """``Image.open`` asks for every file, whatever its first bytes happen to be."""
    noise = random.Random(535)
    starts = [
        b"",
        *(wrap(b"")[:size] for wrap in (*IN_WMF.values(), *IN_EMF.values()) for size in (8, 16, 40, 1000)),
        *(pack("<3I", number, kind, length) for number in (0, 5, 0x501) for kind in (1, 2, 5) for length in (0, 3, 99)),
    ]
    for start in starts:
        stream = Counted(start + noise.randbytes(1 << 16))
        with pytest.raises(SyntaxError):
            WmfImageFile(stream)
        assert stream.total < 3000


def test_only_the_stated_bytes_belong_to_the_metafile():
    for wrap in (ole1, ole2, *BY_NAME.values(), lambda data: embedding(ole1(data)), lambda data: linking(ole1(data))):
        assert Metafile.from_bytes(wrap(WMF) + b"more").to_bytes() == WMF
    longer = clp(W3, (METAFILEPICT, pict16(WMF)), (1, bytes(500)))
    limits = Limits(max_bytes=len(WMF))
    assert Metafile.from_bytes(longer, limits=limits).to_bytes() == WMF
    with pytest.raises(ResourceLimitError, match="File byte limit"):
        Metafile.from_bytes(longer, limits=Limits(max_bytes=len(WMF) - 1))
    with Image.open(BytesIO(longer)) as image, pytest.raises(OSError, match="File byte limit"):
        image.load(limits=Limits(max_bytes=len(WMF) - 1))


def test_saving_writes_no_wrapper(tmp_path):
    for data, format, loader in ((pict16(WMF), "WMF", wmf.loader), (clp(NT, (ENHMETAFILE, EMF)), "EMF", emf.loader)):
        path = tmp_path / "a.clp"
        path.write_bytes(data)
        with Image.open(path) as image:
            assert image.format == format
            stream = BytesIO()
            image.save(stream, image.format)
            assert loader.accepts(stream.getvalue())
            with pytest.raises(OSError, match="can only be opened"):
                image.save(tmp_path / "b.CLP")
        assert not (tmp_path / "b.CLP").exists()


def test_no_plugin_of_pillow_has_the_extension():
    code = "from PIL import Image; Image.init(); print('.clp' in Image.EXTENSION)"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout == "False\n"
    assert Image.registered_extensions()[".clp"] == "WMF"


def test_a_prefix_alone_never_decides():
    for name, file, wrap in CASES:
        assert is_wrapper(wrap(FILES[file])[:16]), name
    assert not any(is_wrapper(prefix) for prefix in (b"", b"\x89PNG\r\n\x1a\n" + bytes(8), b"BM" + bytes(14)))
