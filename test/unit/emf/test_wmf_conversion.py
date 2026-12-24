"""``emf.from_wmf`` against SetWinMetaFileBits.

``wmf_conversions.json.gz`` holds what Windows made of the cases in ``scripts/wmf_to_emf_cases.py``: the EMF, the
start of its SHA-256 for a sheet, or nothing if it refused. The cases that still differ are not there: mostly the bounds
of text and what is recorded of right-to-left strings, and a few damaged files.
"""

import gzip
import hashlib
import json
import runpy
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import ImageOps

from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.emf import Metafile, from_wmf
from pillow_wmf.emf.recorder import RECORDING_DEVICE
from pillow_wmf.font import FontFace
from pillow_wmf.mapping import ReferenceDevice
from pillow_wmf.playing import play
from pillow_wmf.raster import RasterContext
from pillow_wmf.render import render
from pillow_wmf.text import FontCollection
from pillow_wmf.wmf import FormatError, Recorder, loader
from pillow_wmf.wmf import Metafile as WindowsMetafile
from pillow_wmf.wmf.file import PlaceableHeader
from pillow_wmf.wmf.variable import PolyPolygon

ROOT = Path(__file__).parents[3]
CASES = {
    name: rest for name, *rest in runpy.run_path(str(ROOT / "scripts/wmf_to_emf_cases.py"), run_name="cases")["cases"]()
}
NATIVE = json.loads(gzip.decompress(Path(__file__).with_name("wmf_conversions.json.gz").read_bytes()))
GROUPS = sorted({name.split("/")[0] for name in NATIVE})
FILES = ROOT / "test/fonts"
FONTS = FontCollection(
    [
        *(FontFace.from_path(path) for path in sorted([*FILES.glob("*.ttf"), *FILES.glob("*.otf")])),
        *(face for path in sorted(FILES.glob("*.fon")) for face in BitmapFontFace.from_path(path)),
        FontFace.from_path(ROOT / "src/pillow_wmf/fonts/liberation/LiberationSans-Regular.ttf"),
    ]
)
PRINTER = ReferenceDevice((5100, 6600), (216, 279), (600, 600), (215900, 279400))


def converted(source: bytes, pict, device: str) -> bytes | None:
    options = {} if pict is None else {"mode": pict[0] or 8, "extents": pict[1:]}
    try:
        metafile = WindowsMetafile.from_bytes(source)
        device = PRINTER if device == "printer" else RECORDING_DEVICE
        return from_wmf(metafile, device=device, fonts=FONTS, as_windows=True, **options).to_bytes()
    except (FormatError, ValueError):
        return None


@pytest.mark.parametrize("group", GROUPS)
def test_a_wmf_becomes_the_emf_that_windows_makes(group):
    wrong = []
    for name, native in NATIVE.items():
        if name.split("/")[0] != group:
            continue
        ours = converted(*CASES[name])
        if ours is not None:
            ours = hashlib.sha256(ours).hexdigest()[:16] if group.startswith("sheet") else ours.hex()
        if ours != native:
            wrong.append(name)
    assert wrong == []


def drawing(draw, box=None, inch=1440) -> WindowsMetafile:
    recorder = Recorder()
    draw(recorder)
    return recorder.metafile(placeable=box and PlaceableHeader(*box, inch))


def assert_same_box(result, source, size):
    """Whether both draw in the same place. An EMF can be a pixel off, as its frame is in 0.01 mm."""
    boxes = [ImageOps.invert(render(x.to_bytes(), size, playback="gdi")).getbbox() for x in (result, source)]
    assert boxes[0] == pytest.approx(boxes[1], abs=1)


def test_a_placeable_box_is_the_picture():
    def draw(r):
        r.rectangle(-50, 20, 150, 120)

    source = drawing(draw, (-100, 0, 300, 200), 100)
    result = from_wmf(source)
    assert result.header.frame == (0, 0, 10160, 5080)
    assert_same_box(result, source, (384, 192))
    # Windows is only given the size.
    native = from_wmf(source, as_windows=True)
    assert native.header.frame == (0, 0, 10160, 5080)
    assert native.header.bounds == (-50, 20, 149, 119)
    assert from_wmf(source, extents=(2540, 1270)).header.frame == (0, 0, 2540, 1270)


def test_the_page_that_the_records_set_keeps_its_margins():
    def draw(r):
        r.set_map_mode(8)
        r.set_window_extent(400, 200)
        r.rectangle(100, 50, 300, 150)

    source = drawing(draw)
    result = from_wmf(source)
    assert_same_box(result, source, (1024, 512))
    assert from_wmf(source, as_windows=True).header.frame != result.header.frame


def test_a_page_that_runs_leftward_starts_at_the_right_of_the_device():
    def draw(r):
        r.set_layout(1)
        r.set_map_mode(8)
        r.set_viewport_extent(200, 100)
        r.set_window_extent(200, 100)
        r.rectangle(10, 10, 60, 40)

    source = drawing(draw)
    result = from_wmf(source)
    assert result.header.frame[2] == 27100
    assert_same_box(result, source, (200, 100))


def test_without_a_size_the_frame_is_around_the_drawing():
    source = drawing(lambda r: r.rectangle(10, 10, 60, 40))
    assert from_wmf(source).header.frame == from_wmf(source, as_windows=True).header.frame
    result = from_wmf(source, extents=(-300, -200))  # Only a shape.
    left, top, right, bottom = result.header.frame
    assert (left, top) == (0, 0)
    assert (right - left) / (bottom - top) == pytest.approx(1.5, abs=0.01)


def test_a_picture_under_a_pixel_has_one():
    source = drawing(lambda r: r.rectangle(0, 0, 1, 1))
    assert from_wmf(source, extents=(3, 3)).header.frame == (0, 0, 3, 3)
    with pytest.raises(ValueError, match="less than a pixel"):
        from_wmf(source, extents=(3, 3), as_windows=True)


def test_windows_leaves_out_a_polypolygon_of_a_bare_zero_count_only():
    def polygons(trailing):
        record = PolyPolygon((), trailing=trailing)
        metafile = drawing(lambda r: r.rectangle(0, 0, 9, 9))
        metafile = replace(metafile, records=(record, *metafile.records))
        return [type(record).__name__ for record in from_wmf(metafile, as_windows=True).records].count("PolyPolygon16")

    assert (polygons(b""), polygons(bytes(4))) == (0, 1)


def test_an_unknown_mapping_mode_is_refused():
    with pytest.raises(ValueError, match="Unknown mapping mode: 9"):
        from_wmf(drawing(lambda r: None), mode=9)


def test_an_embedded_emf_is_the_picture_with_or_without_a_placeable_header():
    source = (ROOT / "test/compatibility/wmf").rglob("emfplus-wmf-embedded-placeable.wmf")
    data = next(source).read_bytes()
    _, embedded = loader.picture(data)
    metafile = WindowsMetafile.from_bytes(data)
    assert metafile.placeable is not None
    assert from_wmf(metafile).to_bytes() == from_wmf(metafile, as_windows=True).to_bytes() == embedded.to_bytes()


def test_the_wmf_stays_in_the_emf():
    source = drawing(lambda r: r.rectangle(0, 0, 9, 9), (0, 0, 9, 9))
    result = Metafile.from_bytes(from_wmf(source).to_bytes())
    canvas, expected = RasterContext(20, 20), RasterContext(20, 20)
    play(WindowsMetafile.from_bytes(result.records[0].data[24:]), canvas)
    play(source, expected)
    assert canvas.image.tobytes() == expected.image.tobytes()
    assert sum(memoryview(result.to_bytes()).cast("I")) & 0xFFFFFFFF == 0
