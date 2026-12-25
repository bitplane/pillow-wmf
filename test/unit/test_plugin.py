"""Pillow loading contracts, independent of installed fonts and native runners."""

import copy
import pickle
import subprocess
import sys
from dataclasses import replace
from io import BytesIO
from pathlib import Path

import freetype
import pytest
from PIL import Image, ImageFile, ImageOps, UnidentifiedImageError

import pillow_wmf.plugin
from pillow_wmf import (
    FontCollection,
    FontFace,
    FormatError,
    Limits,
    Metafile,
    PlaceableHeader,
    Recorder,
    UnsupportedOperation,
    compressed,
    render,
)
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.emfplus import Writer
from pillow_wmf.emfplus.drawing import FillRects
from pillow_wmf.objects import FontRequest
from pillow_wmf.plugin import EmfImageFile, WmfImageFile
from pillow_wmf.wmf.objects import Font


def test_plain_wmf_and_explicit_canvas():
    recorder = Recorder()
    recorder.set_pixel(2, 3, 255)
    data = recorder.to_bytes()
    stream = BytesIO(data)
    with Image.open(stream, formats=["WMF"]) as image:
        assert isinstance(image, WmfImageFile)
        assert image.size == (128, 128)
        image.load(size=(17, 23))
        assert image.tobytes() == render(data, (17, 23)).tobytes()
        assert image.load() is not None
        assert image.copy().size == (17, 23)
        with pytest.raises(ValueError, match="already loaded"):
            image.load(size=(20, 20))
    assert not stream.closed


def test_placeable_mapping_and_dpi():
    recorder = Recorder()
    recorder.set_pixel(100, 200, 255)
    metafile = Metafile.from_bytes(recorder.to_bytes())
    data = Metafile.build(metafile.records, placeable=PlaceableHeader(100, 200, 1540, 3080)).to_bytes()
    with Image.open(BytesIO(data)) as image:
        assert image.size == (72, 144) and image.info["dpi"] == (72, 72)
        image.load(dpi=144)
        assert image.size == (144, 288) and image.info["dpi"] == (144, 144)
        assert image.getpixel((0, 0)) == (255, 0, 0)


def test_dpi_follows_the_pixels_drawn():
    data = PlaceableHeader(0, 0, 1440, 2880).to_bytes() + Recorder().to_bytes()
    with Image.open(BytesIO(data)) as image:
        image.load(size=(300, 300))
        assert image.info["dpi"] == (300, 150)
        saved = BytesIO()
        image.save(saved, "JPEG", dpi=image.info["dpi"])
    with Image.open(saved) as image:
        assert image.info["dpi"] == (300, 150)


def test_path_is_closed_after_loading(tmp_path):
    path = tmp_path / "drawing.wmf"
    path.write_bytes(Recorder().to_bytes())
    image = Image.open(path)
    stream = image.fp
    image.load()
    assert stream.closed
    assert image.fp is None
    image.close()


def test_font_default_and_explicit_override(monkeypatch):
    from pillow_wmf import system_fonts

    font_path = Path(__file__).parents[1] / "fonts/layout.ttf"
    request = Font(height=-20, face_name=b"Pillow WMF Test", quality=3)
    fonts = FontCollection([FontFace.from_path(font_path)], default_font=request)

    class InstalledFonts(system_fonts.SystemFontCollection):
        def __init__(self):
            super().__init__(paths=[font_path], default_font=request)

    monkeypatch.setattr(system_fonts, "SystemFontCollection", InstalledFonts)
    recorder = Recorder()
    recorder.text_out(1, 2, b"AB")
    with Image.open(BytesIO(recorder.to_bytes())) as image:
        image.load(fonts=fonts)
        assert image.tobytes() == render(recorder.to_bytes(), (128, 128), fonts=fonts).tobytes()
    with Image.open(BytesIO(recorder.to_bytes())) as image:
        image.load()
        assert image.tobytes() == render(recorder.to_bytes(), (128, 128), fonts=InstalledFonts()).tobytes()
        assert "wmf_font_substitutions" in image.info


@pytest.mark.parametrize("options", [{"size": (0, 10)}, {"size": (1.5, 2)}, {"dpi": 72}, {"size": (10, 10), "dpi": 72}])
def test_invalid_options(options):
    with Image.open(BytesIO(Recorder().to_bytes())) as image, pytest.raises(ValueError):
        image.load(**options)


def test_the_page_takes_the_background():
    recorder = Recorder()
    recorder.set_pixel(2, 3, 255)
    data = recorder.to_bytes()
    with Image.open(BytesIO(data)) as image:
        image.load(size=(9, 8), background=(10, 20, 30))
        assert image.mode == "RGB"
        assert image.tobytes() == render(data, (9, 8), background=(10, 20, 30)).tobytes()
        assert image.getpixel((0, 0)) == (10, 20, 30) and image.getpixel((2, 3)) == (255, 0, 0)
        # What is drawn stays so, and is not drawn again on another page without a word.
        image.load()
        assert image.getpixel((0, 0)) == (10, 20, 30)
        with pytest.raises(ValueError, match="already loaded"):
            image.load(background=(255, 255, 255))


def test_a_load_that_fails_leaves_no_option_behind():
    recorder = Recorder()
    recorder.set_pixel(2, 3, 255)
    with Image.open(BytesIO(recorder.to_bytes())) as image:
        with pytest.raises(ValueError, match="unknown color"):
            image.load(size=(9, 8), background="no such colour")
        image.load()
        assert image.size == (128, 128) and image.getpixel((0, 0)) == (255, 255, 255)


def test_unsupported_drawing_is_not_silently_omitted():
    recorder = Recorder()
    unrenderable_text(recorder)
    fonts = FontCollection([], missing_glyph="error")
    with Image.open(BytesIO(recorder.to_bytes())) as image, pytest.raises(OSError) as caught:
        image.load(fonts=fonts)
    assert isinstance(caught.value.__cause__, UnsupportedOperation)
    with pytest.raises(UnsupportedOperation):
        render(recorder.to_bytes(), (128, 128), fonts=fonts)


def unrenderable_text(recorder):
    """A kanji, which the face standing in for a missing one lacks: refused where missing glyphs are."""
    recorder.select_object(recorder.create_font(FontRequest(height=-12, charset=128, face_name="Unavailable Face")))
    recorder.text_out(0, 0, "\u4e9c".encode("cp932"))


def test_corrupt_signature_becomes_unidentified_image():
    data = b"\x01\x00\x09\x00" + bytes(14)
    with pytest.raises(UnidentifiedImageError):
        Image.open(BytesIO(data), formats=["WMF"])


def test_plugin_preserves_programming_errors(monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("unexpected defect")

    monkeypatch.setattr("pillow_wmf.wmf.loader.play", broken)
    with Image.open(BytesIO(Recorder().to_bytes())) as image, pytest.raises(RuntimeError, match="unexpected defect"):
        image.load()


CLASSES = {"WMF": WmfImageFile, "EMF": EmfImageFile}


def metafile(format):
    recorder = Recorder(format.lower())
    recorder.rectangle(2, 3, 40, 30)
    return recorder.to_bytes()


@pytest.mark.parametrize("format", CLASSES)
def test_an_opened_file_says_its_own_format(format):
    with Image.open(BytesIO(metafile(format))) as image:
        assert type(image) is CLASSES[format] and image.format == format
        assert image.get_format_mimetype() == {"WMF": "image/wmf", "EMF": "image/emf"}[format]
        assert image.format_description == {"WMF": "Windows Metafile", "EMF": "Enhanced Metafile"}[format]
        image.load()
        assert image.format == format


@pytest.mark.parametrize("format", CLASSES)
def test_formats_admits_only_the_kinds_it_names(format):
    other = {"WMF": "EMF", "EMF": "WMF"}[format]
    data = metafile(format)
    for formats in ([format], [format.lower()], ["WMF", "EMF"], ["EMF", "WMF"], None):
        with Image.open(BytesIO(data), formats=formats) as image:
            assert image.format == format
    with pytest.raises(UnidentifiedImageError):
        Image.open(BytesIO(data), formats=[other])
    with pytest.raises(SyntaxError, match=f"No {other} header"):
        CLASSES[other](BytesIO(data))


def test_the_kind_is_that_of_the_file_and_not_of_its_name(tmp_path):
    for format, name in (("WMF", "a.emf"), ("EMF", "a.wmf"), ("EMF", "a.png"), ("WMF", "a")):
        (tmp_path / name).write_bytes(metafile(format))
        with Image.open(tmp_path / name) as image:
            assert image.format == format


@pytest.mark.parametrize("format", CLASSES)
def test_copies_and_pickles(format):
    with Image.open(BytesIO(metafile(format))) as image:
        for twin in (pickle.loads(pickle.dumps(image)), copy.deepcopy(image)):
            assert type(twin) is CLASSES[format] and twin.format == format and twin == image
            with pytest.raises(ValueError, match=f"{format} is already loaded"):
                twin.load(size=(5, 5))
        # As for any file that Pillow opens.
        assert image.copy().format is None


def python(code, *arguments):
    """Run code in a new process, where nothing is registered yet."""
    subprocess.run([sys.executable, "-c", code, *map(str, arguments)], check=True)


@pytest.mark.parametrize(
    "imports",
    [
        "import pillow_wmf",
        "import pillow_wmf; from PIL import WmfImagePlugin",
        "from PIL import WmfImagePlugin; import pillow_wmf",
        "import pillow_wmf; Image.preinit(); Image.init()",
        "import pillow_wmf; Image.init(); Image.preinit()",
        "Image.preinit(); import pillow_wmf; Image.init()",
        "Image.init(); import pillow_wmf; Image.preinit()",
        # Pillow by itself has one stub for both.
        "stub = Image.open(sys.argv[2]); assert type(stub).__module__ == 'PIL.WmfImagePlugin' and stub.format == 'WMF'; "
        "import pillow_wmf",
    ],
)
def test_registration_holds_in_any_order_of_imports(tmp_path, imports):
    paths = [tmp_path / "a.wmf", tmp_path / "a.emf"]
    for path, format in zip(paths, CLASSES, strict=True):
        path.write_bytes(metafile(format))
    python(
        f"""
import sys
from PIL import Image
{imports}
from pillow_wmf.plugin import EmfImageFile, WmfImageFile
for path, kind in zip(sys.argv[1:], (WmfImageFile, EmfImageFile)):
    extension = path[-4:]
    format = extension[1:].upper()
    with Image.open(path) as image:
        assert type(image) is kind and image.format == format
    with Image.open(path, formats=[format]) as image:
        assert type(image) is kind
    assert Image.registered_extensions()[extension] == format
    assert Image.MIME[format] == "image/" + extension[1:]
    assert Image.ID.count(format) == 1
""",
        *paths,
    )


def test_a_pickle_registers_the_formats_where_it_is_read(tmp_path):
    with Image.open(BytesIO(metafile("EMF"))) as image:
        (tmp_path / "pickle").write_bytes(pickle.dumps(image))
    python(
        """
import pickle, sys
with open(sys.argv[1], "rb") as stream:
    image = pickle.load(stream)
assert image.format == "EMF"
image.save(sys.argv[2], image.format)
""",
        tmp_path / "pickle",
        tmp_path / "saved",
    )
    with Image.open(tmp_path / "saved") as saved:
        assert saved.format == "EMF" and saved.tobytes() == image.tobytes()


def test_errors_name_the_format_and_the_mode_that_helps():
    writer = Writer()
    writer.add(FillRects(0xFFFF0000, ((0, 0, 9, 9),), color_brush=True))
    data = writer.metafile(bounds=(0, 0, 9, 9), frame=(0, 0, 250, 250)).to_bytes()
    with Image.open(BytesIO(data)) as image, pytest.raises(OSError, match='Cannot render EMF: .*playback="gdi.+"'):
        image.load(playback="gdi")
    with Image.open(BytesIO(data)) as image:
        image.load()
        assert image.info["wmf_playback"] == "gdi+" and image.getpixel((4, 4)) == (255, 0, 0)
        with pytest.raises(ValueError, match="EMF is already loaded"):
            image.load(playback="gdi")
    damaged = BytesIO(Recorder().to_bytes()[:-6] + b"\1\0\0\0\1\2")
    with Image.open(damaged) as image, pytest.raises(OSError, match="Cannot render WMF"):
        image.load()


@pytest.mark.parametrize("key", [b"\xd7\xcd\xc6\x9a", b"\x01\0\0\0", b"\x01\0\x09\0", b"\x02\0\x09\0"])
def test_a_metafile_with_a_damaged_header_is_not_left_to_the_stub_of_pillow(key):
    for size in (0, 12, 40, 200):
        with pytest.raises(UnidentifiedImageError):
            Image.open(BytesIO(key + bytes(size)))


def test_output_size_obeys_pillow_bomb_limit(monkeypatch):
    with Image.open(BytesIO(Recorder().to_bytes())) as image:
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
        with pytest.raises(Image.DecompressionBombError):
            image.load(size=(100, 100))


def _text_wmf(font):
    recorder = Recorder()
    recorder.select_object(recorder.create_font(font))
    recorder.text_out(0, 0, b"AB")
    return recorder.to_bytes()


def test_glyph_limits_are_resource_errors():
    face = FontFace.from_path(Path(__file__).resolve().parents[1] / "fonts/layout.ttf")
    data = _text_wmf(Font(height=-300, face_name=b"Pillow WMF Test"))
    with pytest.raises(ResourceLimitError, match="Glyph pixel limit"):
        render(data, (16, 16), fonts=FontCollection([face]), limits=Limits(max_bitmap_pixels=1000))


def test_freetype_glyph_failures_draw_no_text(monkeypatch):
    """A glyph FreeType reads no outline for: Windows draws no text with it."""

    def refuse(*_):
        raise freetype.FT_Exception(0x14)

    monkeypatch.setattr("pillow_wmf.freetype_face.Face.load_glyph", refuse)
    face = FontFace.from_path(Path(__file__).resolve().parents[1] / "fonts/layout.ttf")
    data = _text_wmf(Font(height=-16, face_name=b"Pillow WMF Test"))
    assert render(data, (16, 16), fonts=FontCollection([face])).getcolors() == [(256, (255, 255, 255))]
    with Image.open(BytesIO(data)) as image:
        image.load(size=(16, 16), fonts=FontCollection([face]))


def test_open_reads_headers_and_load_parses_records(monkeypatch):
    recorder = Recorder()
    recorder.set_pixel(2, 3, 255)
    data = PlaceableHeader(0, 0, 32, 16, 1440).to_bytes() + recorder.to_bytes()
    parses = []
    original = pillow_wmf.wmf.loader.read

    def parse(data, *args):
        parses.append(len(data))
        return original(data, *args)

    monkeypatch.setattr(pillow_wmf.wmf.loader, "read", parse)
    with Image.open(BytesIO(data)) as image:
        assert image.size == (1, 1) and image.info["wmf_bbox"] == (0, 0, 32, 16)
        assert parses == []
        image.load(size=(8, 8))
        assert parses == [len(data)]


def test_corrupt_records_are_reported_by_load():
    data = bytearray(Recorder().to_bytes())
    data[18:24] = (1).to_bytes(4, "little") + b"\1\2"  # A record smaller than its header.
    with Image.open(BytesIO(bytes(data))) as image, pytest.raises(OSError, match="Invalid record size") as caught:
        assert image.size == (128, 128)
        image.load()
    assert isinstance(caught.value.__cause__, FormatError)
    for header in (bytes(data[:10]), b"\x01\x00\x09\x00\x00\x02" + bytes(12)):
        with pytest.raises(UnidentifiedImageError):
            Image.open(BytesIO(header), formats=["WMF"])


def two_boxes(kind):
    recorder = Recorder("emf" if kind == "emf" else "wmf")
    recorder.rectangle(2, 2, 40, 40)
    recorder.rectangle(50, 50, 90, 90)
    if kind == "emf":
        return Metafile.build(recorder.metafile().records, bounds=(0, 0, 99, 99), frame=(0, 0, 2600, 2600))
    return recorder.metafile(placeable=PlaceableHeader(0, 0, 100, 100, 72) if kind == "placeable" else None)


@pytest.mark.parametrize("pack", (bytes, compressed.packed))
@pytest.mark.parametrize("kind", ("wmf", "placeable", "emf"))
def test_a_file_that_is_cut_is_an_error_unless_pillow_takes_those(monkeypatch, kind, pack):
    metafile = two_boxes(kind)
    data = metafile.to_bytes()
    lengths = [len(record.to_bytes()) for record in metafile.records]
    ends = [len(data) - sum(lengths[at:]) for at in range(len(lengths) + 1)]
    ahead = {
        end: render(replace(metafile, records=(*metafile.records[:count], metafile.records[-1])).to_bytes(), (100, 100))
        for count, end in enumerate(ends[:-1])
    }
    assert len({picture.tobytes() for picture in ahead.values()}) == 3
    for size in range(ends[0], len(data)):
        cut = pack(data[:size])
        with Image.open(BytesIO(cut)) as image, pytest.raises(OSError, match="Cannot render .*: the file is truncated"):
            image.load(size=(100, 100))
        with monkeypatch.context() as patch, Image.open(BytesIO(cut)) as image:
            patch.setattr(ImageFile, "LOAD_TRUNCATED_IMAGES", True)
            image.load(size=(100, 100))
        assert image.tobytes() == ahead[max(end for end in ahead if end <= size)].tobytes()


@pytest.mark.parametrize("size", (0, 3, 4, 10))
def test_a_record_of_an_impossible_size_ends_a_whole_emf(size):
    metafile = two_boxes("emf")
    first, second, end = metafile.records
    data = bytearray(metafile.to_bytes())
    at = data.index(second.to_bytes())
    data[at + 4 : at + 8] = size.to_bytes(4, "little")
    data = bytes(data)
    expected = render(replace(metafile, records=(first, end)).to_bytes(), (100, 100)).tobytes()
    assert render(data, (100, 100)).tobytes() == expected
    with Image.open(BytesIO(data)) as image:
        image.load(size=(100, 100))
        assert image.tobytes() == expected
    for cut in (data[:-1], data[: at + 8]):
        with pytest.raises(UnsupportedOperation, match=f"Invalid record size at byte {at}: the file is truncated"):
            render(cut, (100, 100))


@pytest.mark.parametrize(
    ("kind", "size", "cut"), (("wmf", 1, False), ("wmf", 999, True), ("emf", 3, True), ("emf", 9996, True))
)
def test_a_record_of_a_wrong_size_ends_a_file_that_may_be_truncated(monkeypatch, kind, size, cut):
    metafile = two_boxes(kind)
    data = bytearray(metafile.to_bytes())
    at = data.index([record.to_bytes() for record in metafile.records if type(record).__name__ == "Rectangle"][1])
    start = at + 4 * (kind == "emf")
    data[start : start + 4] = size.to_bytes(4, "little")
    # Nothing in the rest is an end for the small sizes to come to.
    data = bytes(data[: at + 12])
    with (
        Image.open(BytesIO(data)) as image,
        pytest.raises(OSError, match=f"Invalid record size at byte {at}") as caught,
    ):
        image.load()
    assert ("the file is truncated" in str(caught.value)) == cut
    monkeypatch.setattr(ImageFile, "LOAD_TRUNCATED_IMAGES", True)
    with Image.open(BytesIO(data)) as image:
        image.load(size=(100, 100))
        left, top, right, bottom = ImageOps.invert(image).getbbox()
    assert max(left, top) < 5 and min(right, bottom) > 35 and max(right, bottom) < 45


def test_the_limits_hold_for_files_that_may_be_truncated(monkeypatch):
    monkeypatch.setattr(ImageFile, "LOAD_TRUNCATED_IMAGES", True)
    whole = two_boxes("emf").to_bytes()
    with Image.open(BytesIO(whole)) as image, pytest.raises(OSError, match="File byte limit"):
        image.load(limits=Limits(max_bytes=len(whole) - 1))
