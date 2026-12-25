"""An EMF converted to a WMF, against what GetWinMetaFileBits writes.

``conversion.json`` holds what Windows wrote for the cases of ``scripts/wmf_conversion_cases.py``, as
``probe-windows-wmf-conversion.py`` kept it: the records of a few, and the start of the SHA-256 of the records of each,
without the comments that hold the EMF. The kinds are a screen with MM_ANISOTROPIC (8), one with MM_LOMETRIC (2), and
a printer. The cases that differ from Windows' are not in it. ``files`` has the same for some of the EMF files of the
compatibility tests, on the first kind.
"""

import json
import re
import struct
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image, ImageOps

from pillow_wmf import FontCollection, FontFace, RasterContext, UnsupportedOperation, emf, play, render, wmf
from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.mapping import ReferenceDevice
from pillow_wmf.wmf import fixed as wmf_fixed
from pillow_wmf.wmf import variable as wmf_variable
from pillow_wmf.wmf.embedded import enhanced_metafile

ROOT = Path(__file__).parents[3]
NATIVE = json.loads(Path(__file__).with_name("conversion.json").read_text())
KINDS = {
    "screen-8": {},
    "screen-2": {"mode": 2},
    "printer": {"device": ReferenceDevice((5100, 6600), (216, 279), (600, 600))},
}
RED = 0x0000FF
TURN = 0.8, 0.6, -0.6, 0.8, 40.0, 0.0


@pytest.fixture
def fonts():
    return FontCollection([FontFace.from_path(ROOT / "test/fonts/layout.ttf")])


@pytest.fixture
def script(load_script):
    return load_script("wmf_conversion_cases.py")


@pytest.fixture
def make(script):
    return lambda *records: Metafile.from_bytes(script["emf"](*records))


def drawn(metafile, size=(200, 150)):
    dc = RasterContext(*size)
    play(metafile, dc, rect=(0, 0, *size))
    return dc.image.convert("RGB")


def kinds(metafile):
    return [type(record) for record in metafile.records]


@pytest.mark.parametrize("kind", KINDS)
def test_the_records_are_those_of_windows(script, fonts, kind):
    cases = dict(script["cases"]())
    different = []
    for name, digest in NATIVE["digests"][kind].items():
        metafile = Metafile.from_bytes(cases[name])
        found = wmf.from_emf(metafile, embed=False, as_windows=True, fonts=fonts, **KINDS[kind])
        body = b"".join(record.to_bytes() for record in found.records)
        if sha256(body).hexdigest()[:12] != digest:
            different.append(name)
    assert not different


@pytest.mark.parametrize(("name", "digest"), NATIVE["files"].items())
def test_the_records_of_whole_files_are_those_of_windows(fonts, name, digest):
    metafile = Metafile.from_bytes((ROOT / f"test/compatibility/emf/{name}.emf").read_bytes())
    found = wmf.from_emf(metafile, embed=False, as_windows=True, fonts=fonts)
    assert sha256(b"".join(record.to_bytes() for record in found.records)).hexdigest()[:12] == digest


@pytest.mark.parametrize("as_windows", [False, True])
def test_a_bitmap_outside_its_record_ends_the_picture(make, script, as_windows):
    info, bits = struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 24, 0, 0, 0, 0, 0, 0), bytes(16)
    record = script["blit"]("StretchBlt", 5, 5, 9, 9, 0xCC0020, 0, 0, info=info, bits=bits, tail=(2, 2))
    outside = replace(record, bits_size=1 << 20)
    shape = fixed.Rectangle(10, 20, 110, 70)
    found = wmf.from_emf(make(shape, outside, shape), as_windows=as_windows, embed=False)
    assert kinds(found).count(wmf_fixed.Rectangle) == 1


@pytest.mark.parametrize(
    ("name", "kind"), [(name, kind) for name, found in NATIVE["records"].items() for kind in found]
)
def test_the_records_of_a_few_in_full(script, fonts, name, kind):
    metafile = Metafile.from_bytes(dict(script["cases"]())[name])
    found = wmf.from_emf(metafile, embed=False, as_windows=True, fonts=fonts, **KINDS[kind])
    assert [record.to_bytes().hex() for record in found.records] == NATIVE["records"][name][kind]


@pytest.mark.parametrize(("name", "digest"), [("plain", "6376b3e6a05d"), ("long-comment", "ccba69990912")])
def test_the_whole_file_with_the_emf_in_its_comments(script, name, digest):
    data = dict(script["cases"]())[name]
    found = wmf.from_emf(Metafile.from_bytes(data), as_windows=True).to_bytes()
    assert sha256(found).hexdigest()[:12] == digest
    assert enhanced_metafile(found, wmf.Metafile.from_bytes(found)) == data


def test_an_unknown_mapping_mode_is_refused(make, script):
    for mode in (0, 9, 0x10008):
        with pytest.raises(ValueError, match="mapping mode"):
            wmf.from_emf(make(*script["line"]()), mode=mode)


@pytest.mark.parametrize(
    "name",
    [
        "world-scale-ellipse", "path-dashed", "ext-pen-geometric-8", "ext-pen-dib-24", "brush-hatch-8", "reused-slot",
        "layout", "clip-reset", "bit-blt-1", "stretch-dib-top-8", "alpha-blend-24-ff0000", "transparent-blt-8",
        "gradient-0", "gradient-1", "gradient-2", "text-spaced", "text-pairs",
    ],
)  # fmt: skip
def test_the_picture_stays_where_a_wmf_can_hold_it(script, name):
    metafile = Metafile.from_bytes(dict(script["cases"]())[name])
    assert drawn(wmf.from_emf(metafile, embed=False)) == drawn(metafile)


@pytest.mark.parametrize(
    "name",
    [
        "clips-moved-in-unit", "color-engine-offset-top-down-unit", "color-engine-replicated-bottom-up-unit",
        "core-dib-pattern-brushes", "extreme-transform-realize-thresholds", "extreme-transform-turned-axes",
        "far-frames", "gradient-edges-unit", "many-clip-rectangles-unit", "map-mode-again-up-2-5",
        "maskblt-brush-modes-unit", "plgblt-up-2-5", "rare-headers", "record-culling-unit", "record-culling-up-2-5",
        "rle-cut-short-unit", "rotated-frames-unit", "turned-odd-sources", "turned-two-colours",
        "usage-pattern-brushes",
    ],
)  # fmt: skip
def test_the_picture_of_a_committed_emf_stays(name):
    metafile = Metafile.from_bytes((ROOT / f"test/compatibility/emf/emf-{name}.emf").read_bytes())
    found = wmf.from_emf(metafile, embed=False)
    size = pixels(found)
    assert drawn(found, size) == drawn(metafile, size)


def pixels(metafile):
    """The size of a picture on a screen of 1024 by 768 pixels and 271 by 203 mm, which its header tells."""
    header = metafile.placeable
    pixel = header.inch * 271 / 1024 / 25.4
    return tuple(
        round((far - near) / pixel) for near, far in ((header.left, header.right), (header.top, header.bottom))
    )


def test_a_drawing_keeps_the_fractions_of_its_pixels(make, script):
    size = 800, 600
    quarter = fixed.SetWorldTransform(0.25, 0.0, 0.0, 0.25, 0.0, 0.0)
    metafile = make(*script["pen"](width=10), quarter, *script["line"](), fixed.LineTo(41, 285))
    windows = drawn(wmf.from_emf(metafile, embed=False, as_windows=True), size)
    found = wmf.from_emf(metafile, embed=False)
    assert drawn(found, size) == drawn(metafile, size) != windows


def test_a_far_drawing_has_coarser_units(make):
    def unit(far):
        found = wmf.from_emf(make(variable.Polyline((0, 0, -1, -1), ((0, 0), (far, 5)))), embed=False)
        return found.placeable.inch

    assert unit(100) > unit(5000) > unit(30000) == 96
    with pytest.raises(UnsupportedOperation):
        unit(40000)


@pytest.mark.parametrize("embed", [False, True])
def test_a_header_tells_the_size(make, embed):
    metafile = make(fixed.Rectangle(10, 20, 110, 70))
    found = wmf.from_emf(metafile, embed=embed)
    assert pixels(found) == (200, 150)
    bare = wmf.from_emf(metafile, embed=embed).to_bytes()[22:]  # Its comments are those of a WMF without a header.
    held = enhanced_metafile(bare, wmf.Metafile.from_bytes(bare))
    assert held == (metafile.to_bytes() if embed else None)
    assert wmf.from_emf(metafile, embed=embed, as_windows=True).placeable is None
    assert wmf.from_emf(metafile, embed=embed, mode=2).placeable is None  # Its units are 0.1 mm.


def test_the_size_stays_when_a_picture_goes_back_and_forth(make):
    """A pixel of the reference device is a little higher than wide, which adds up."""
    first = metafile = make(fixed.Rectangle(10, 20, 110, 70))
    for _ in range(5):
        metafile = emf.from_wmf(wmf.from_emf(metafile, embed=False))
    assert metafile.header.frame == pytest.approx(first.header.frame, abs=2)


@pytest.mark.parametrize("mode", range(1, 9))
def test_every_mode_shows_the_picture(make, mode):
    """The pages of the modes 1 to 6 have a size of their own, and stay in the corner of a larger picture."""
    metafile = make(fixed.Rectangle(5, 5, 190, 140), fixed.Rectangle(20, 20, 90, 60))
    data = wmf.from_emf(metafile, mode=mode, embed=False).to_bytes()
    assert Image.open(BytesIO(data)).size == ((200, 150) if mode < 7 else (150, 112))
    at_scale = render(metafile.to_bytes(), (200, 150)).convert("RGB")
    assert render(data, (200, 150)).convert("RGB") == at_scale
    enlarged = render(data, (400, 300)).convert("RGB")
    if mode < 7:
        assert enlarged.crop((0, 0, 200, 150)) == at_scale
    box = (5, 5, 191, 141) if mode < 7 else (10, 10, 382, 282)
    assert ImageOps.invert(enlarged).getbbox() == pytest.approx(box, abs=1)


@pytest.mark.parametrize("mode", [7, 8])
def test_a_program_plays_the_picture_into_a_box_of_its_own(make, mode):
    """As one does with a METAFILEPICT: it sets the mode and the viewport, and the records set the window."""
    result = wmf.from_emf(make(fixed.Rectangle(5, 5, 190, 140)), mode=mode, embed=False)
    dc = RasterContext(500, 300)
    dc.set_map_mode(mode)
    dc.set_viewport_origin(50, 20)
    dc.set_window_extent(1, 1)
    dc.set_viewport_extent(400, 200)
    play(result, dc)
    left, top, right, bottom = ImageOps.invert(dc.image.convert("RGB")).getbbox()
    shape = (right - left) / (bottom - top)
    assert shape == pytest.approx(185 / 135 if mode == 7 else 2 * 185 / 135 * 150 / 200, rel=0.02)
    assert left > 50 and top > 20 and right < 450 and bottom < 220


def test_a_rectangle_keeps_its_corners_when_its_pen_is_stretched(make, script):
    stretched = fixed.SetWorldTransform(3.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    metafile = make(*script["pen"](width=8), stretched, fixed.Rectangle(10, 20, 50, 90))
    assert drawn(wmf.from_emf(metafile, embed=False)) == drawn(metafile)


def test_a_line_of_text_takes_one_record_however_it_is_turned(make, script):
    metafile = make(*script["font"](), fixed.SetWorldTransform(*TURN), script["words"]("Abc"))
    assert kinds(wmf.from_emf(metafile, embed=False)).count(wmf_variable.ExtTextOut) == 1


def test_letters_that_a_font_of_a_wmf_cannot_have_are_reported(make, script):
    mirrored = make(
        *script["font"](),
        fixed.SetWorldTransform(-1.0, 0.0, 0.0, 1.0, 150.0, 0.0),
        script["words"]("Abc"),
    )
    with pytest.raises(UnsupportedOperation, match="mirrored"):
        wmf.from_emf(mirrored)


@pytest.mark.parametrize("figure", [fixed.Rectangle, fixed.Ellipse])
def test_dashes_that_run_clockwise_are_reported(make, script, figure):
    records = *script["pen"](style=1), figure(10, 20, 110, 70)
    wmf.from_emf(make(*records))
    with pytest.raises(UnsupportedOperation, match="counterclockwise"):
        wmf.from_emf(make(fixed.SetArcDirection(2), *records))


def test_a_pen_takes_the_width_it_has_where_it_is_used(make, script):
    metafile = make(*script["pen"](width=4), fixed.SetWorldTransform(3.0, 0.0, 0.0, 3.0, 0.0, 0.0), *script["line"]())
    pens = {
        as_windows: [
            record.width
            for record in wmf.from_emf(metafile, as_windows=as_windows).records
            if isinstance(record, wmf_fixed.CreatePenIndirect)
        ]
        for as_windows in (False, True)
    }
    assert pens[True] == [4]
    assert pens[False][-1] == 12 * 32


def test_text_turns_with_the_transform(make, script):
    metafile = make(*script["font"](), fixed.SetWorldTransform(*TURN), script["words"]("Abc"))
    turned, upright = (
        [
            record.font.escapement
            for record in wmf.from_emf(metafile, as_windows=as_windows).records
            if isinstance(record, wmf_variable.CreateFontIndirect)
        ]
        for as_windows in (False, True)
    )
    assert turned[-1] == 3231
    assert upright == [0]


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("alpha-blend-24-800000", "alpha_blend"),
        ("emf-plus-only", r"EMF\+"),
        ("text-surrogates", "code page"),
    ],
)
def test_what_a_wmf_cannot_hold_is_reported(script, name, reason):
    metafile = Metafile.from_bytes(dict(script["cases"]())[name])
    with pytest.raises(UnsupportedOperation, match=reason):
        wmf.from_emf(metafile)
    omissions = []
    wmf.from_emf(metafile, omissions=omissions)
    assert any(re.search(reason, omission.reason) for omission in omissions)
    wmf.from_emf(metafile, as_windows=True)  # Windows says nothing.


def test_the_origin_of_a_pattern_is_reported(make, script):
    hatched = *script["brush"](style=2, hatch=4), fixed.SetBrushOrgEx(3, 2)
    with pytest.raises(UnsupportedOperation, match="origin"):
        wmf.from_emf(make(*hatched, fixed.Rectangle(10, 20, 110, 70)))
    wmf.from_emf(make(*script["brush"](), fixed.SetBrushOrgEx(3, 2), fixed.Rectangle(10, 20, 110, 70)))


def test_a_number_beyond_16_bits_is_reported(make):
    lines = variable.Polyline((0, 0, -1, -1), ((0, 0), (100000, 5)))
    omissions = []
    found = wmf.from_emf(make(lines, fixed.Rectangle(10, 20, 110, 70)), omissions=omissions)
    assert len(omissions) == 1
    assert wmf_fixed.Rectangle in kinds(found)


def test_every_case_is_converted_or_reported(script, fonts):
    for name, data in script["cases"]():
        if name != "huge-frame":
            wmf.Metafile.from_bytes(wmf.from_emf(Metafile.from_bytes(data), fonts=fonts, omissions=[]).to_bytes())


def test_a_frame_beyond_16_bits_is_refused(script):  # Windows gives ERROR_ARITHMETIC_OVERFLOW.
    huge = Metafile.from_bytes(dict(script["cases"]())["huge-frame"])
    for as_windows in (False, True):
        with pytest.raises(UnsupportedOperation, match="no window as large"):
            wmf.from_emf(huge, as_windows=as_windows)
