"""An EMF converted to a WMF, against what GetWinMetaFileBits writes.

``conversion.json`` holds what Windows wrote for the cases of ``scripts/wmf_conversion_cases.py``, as
``probe-windows-wmf-conversion.py`` kept it: the records of a few, and the start of the SHA-256 of the records of each,
without the comments that hold the EMF. The kinds are a screen with MM_ANISOTROPIC (8), one with MM_LOMETRIC (2), and
a printer. The cases that differ from Windows' are not in it. ``files`` has the same for some of the EMF files of the
compatibility tests, on the first kind, and ``limits`` for some of ``scripts/wmf_conversion_limits.py``.
"""

import json
import struct
from dataclasses import replace
from hashlib import sha256
from importlib import import_module
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageFilter, ImageOps

from pillow_wmf import (
    FontCollection,
    FontFace,
    RasterContext,
    SystemFontCollection,
    UnsupportedOperation,
    emf,
    emfplus,
    play,
    render,
    wmf,
)
from pillow_wmf.emf import Metafile, RecordType, fixed, variable
from pillow_wmf.emf import bitmaps as emf_bitmaps
from pillow_wmf.emfplus.drawing import FillEllipse
from pillow_wmf.emfplus.dual import Fallback
from pillow_wmf.mapping import ReferenceDevice
from pillow_wmf.playback import Omission
from pillow_wmf.wmf import bitmaps as wmf_bitmaps
from pillow_wmf.wmf import fixed as wmf_fixed
from pillow_wmf.wmf import variable as wmf_variable
from pillow_wmf.wmf.conversion_playback import Converter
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


def near(found, metafile, fonts, size=(400, 300)):
    """Whether two metafiles draw nearly the same picture, which has something in it if the first has."""
    pictures = []
    for each in found, metafile:
        dc = RasterContext(*size, fonts=fonts)
        play(each, dc, rect=(0, 0, *size))
        pictures.append(dc.image.convert("L").tobytes())
    off = sum(abs(one - other) > 64 for one, other in zip(*pictures, strict=True))
    ink = sum(value < 250 for value in pictures[1])
    return off <= 0.01 * size[0] * size[1] and off <= 0.35 * ink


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


def test_far_places_and_clips_that_were_taken_away_are_those_of_windows(load_script):
    cases = dict(load_script("wmf_conversion_limits.py")["limits"]())
    different = []
    for name, digest in NATIVE["limits"].items():
        found = wmf.from_emf(Metafile.from_bytes(cases[name]), embed=False, as_windows=True)
        if sha256(b"".join(record.to_bytes() for record in found.records)).hexdigest()[:12] != digest:
            different.append(name)
    assert not different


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


@pytest.mark.parametrize("name", ["arabic-deleted-unit", "extreme-transform-raster-pages"])
def test_the_letters_of_a_committed_emf_are_kept(name):
    """Also in a font too large for a WMF, and with a ground that lies elsewhere."""
    fonts = SystemFontCollection(paths=sorted((ROOT / "test/fonts").glob("*.*f*")))
    metafile = Metafile.from_bytes((ROOT / f"test/compatibility/emf/emf-{name}.emf").read_bytes())
    assert near(wmf.from_emf(metafile, embed=False, fonts=fonts), metafile, fonts)


@pytest.mark.parametrize("name", ["StretchDIBits", "SetDIBitsToDevice", "BitBlt", "StretchBlt", "MaskBlt", "masked"])
def test_black_and_white_bitmaps_keep_their_colours(make, script, name):
    info, bits = script["dib"](1)
    info = info[:40] + bytes(4) + b"\xff\xff\xff\0"
    held = {"info": info, "bits": bits}
    if name == "StretchDIBits":
        record = script["stretch_dib"](10, 20, 80, 60, (0, 0, 8, 6), info, bits)
    elif name == "SetDIBitsToDevice":
        record = script["dib_to_device"](10, 20, (0, 0, 8, 6), info, bits, 0, 6)
    elif name == "masked":
        start = 8 + struct.calcsize("<" + emf_bitmaps.MaskBlt.wire_layout) + len(info) + len(bits)
        held["bits"] += info + bytes([0xF0, 0, 0, 0]) * 6
        tail = 0, 0, 0, start, len(info), start + len(info), 24
        record = script["blit"]("MaskBlt", 10, 20, 8, 6, 0xAACC0020, 0, 0, tail=tail, **held)
        record = replace(record, bits_size=len(bits))
    else:
        tail = {"BitBlt": (), "StretchBlt": (4, 3), "MaskBlt": (0,) * 7}[name]
        record = script["blit"](name, 10, 20, 8, 6, 0xCC0020, 0, 0, tail=tail, **held)
    metafile = make(fixed.SetTextColor(0xFF), fixed.SetBkColor(0xFF00), record, fixed.Rectangle(100, 20, 120, 30))
    found = drawn(wmf.from_emf(metafile, embed=False))
    assert found == drawn(metafile)
    in_colour = name not in ("StretchDIBits", "SetDIBitsToDevice")
    assert ((255, 0, 0) in {color for _, color in found.getcolors()}) == in_colour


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


def test_text_from_afar_has_coarser_units_or_is_drawn_as_outlines(make, script, fonts):
    def converted(x, *, step=12):
        metafile = make(*script["font"](), script["words"]("ABC", x=x, advances=(step,) * 3))
        found = wmf.from_emf(metafile, embed=False, fonts=fonts)
        assert near(found, metafile, fonts)
        return found.placeable.inch, wmf_variable.ExtTextOut in kinds(found)

    fine, _ = converted(100)
    assert converted(5000) == converted(40000) == (fine, False)  # None of it is in the picture.
    inch, text = converted(-3000, step=3050)
    assert text and 96 * 8 <= inch < fine
    inch, text = converted(-45000, step=45050)
    assert not text and inch >= 96 * 8


def tiny(script, left=0, top=0, *, before=()):
    """A picture of 24 by 24 pixels, with a round shape of 20 made of curves."""
    ends = [(20, 10), (20, 16), (16, 20), (10, 20), (4, 20), (0, 16), (0, 10), (0, 4), (4, 0), (10, 0), (16, 0)]
    points = tuple((left + 2 + x, top + 2 + y) for x, y in (*ends, (20, 4), (20, 10)))
    none = 0, 0, -1, -1
    shape = fixed.BeginPath(), variable.PolyBezier(none, points), fixed.EndPath(), fixed.FillPath(*none)
    box = left, top, left + 24, top + 24
    return Metafile.from_bytes(script["emf"](*before, *script["brush"](), *shape, box=box))


def test_a_curve_stays_round_when_it_is_enlarged(script):
    metafile, size = tiny(script), (720, 720)
    drawing, original = (drawn(each, size).tobytes()[::3] for each in (wmf.from_emf(metafile, embed=False), metafile))
    assert sum(map(int.__ne__, drawing, original)) < 1500  # Of about 290,000, and 7,495 for a circle of whole pixels.


@pytest.mark.parametrize("kind", [fixed.Pie, fixed.Chord, fixed.Arc])
def test_the_ends_of_an_arc_can_be_far_away(script, kind):
    arc = kind(40, 20, 160, 130, 300100, -899925, 100, 900075)
    metafile = Metafile.from_bytes(script["emf"](*script["brush"](), arc))
    converted = wmf.from_emf(metafile, embed=False)
    assert converted.placeable.inch == wmf.from_emf(tiny(script), embed=False).placeable.inch
    drawing, original = (drawn(each).tobytes()[::3] for each in (converted, metafile))
    assert sum(map(int.__ne__, drawing, original)) <= 4  # A chord differs in some pixels.


def enlarged(script, *records, box=(0, 0, 24, 24), **options):
    """How many of 230,400 pixels differ from a picture of 24 pixels with these records, 20 times as large."""
    metafile = Metafile.from_bytes(script["emf"](*records, box=box, **options))
    assert drawn(metafile, (24, 24)) == drawn(wmf.from_emf(metafile, embed=False), (24, 24))
    drawing, original = (
        drawn(each, (480, 480)).tobytes()[::3] for each in (wmf.from_emf(metafile, embed=False), metafile)
    )
    return sum(map(int.__ne__, drawing, original))


HALVES = fixed.SetMapMode(8), fixed.SetWindowExtEx(48, 48), fixed.SetViewportExtEx(24, 24)


def test_a_box_keeps_its_place_between_pixels_when_it_is_enlarged(script):
    no_pen = fixed.SelectObject(0x80000008)
    assert (
        enlarged(script, *HALVES, *script["brush"](), no_pen, fixed.Rectangle(9, 11, 33, 31)) < 9000
    )  # And 16,679 for whole pixels.


@pytest.mark.parametrize("kind", ["rectangle", "path", "region"])
def test_a_clip_keeps_its_place_between_pixels_when_it_is_enlarged(script, kind):
    box, options = (9, 11, 33, 31), {}
    if kind == "rectangle":
        clip = (fixed.IntersectClipRect(*box),)
    elif kind == "path":
        clip = fixed.BeginPath(), fixed.Rectangle(*box), fixed.EndPath(), fixed.SelectClipPath(5)
    else:  # It has the pixels of the EMF's device, which are smaller here.
        clip = (variable.ExtSelectClipRgn(5, script["region"]((27, 33, 105, 96))),)
        options = {"device": script["PRINTER"], "box": (0, 0, 150, 150)}
    after = *script["brush"](), fixed.Rectangle(-10, -10, 60, 60)
    assert enlarged(script, *HALVES, *clip, *after, **options) < 700  # And up to 8,600 for clips of whole pixels.


def test_a_clip_by_a_path_is_as_near_to_its_outline_as_its_pixels_let_it(script):
    """An edge a quarter into a pixel leaves that pixel out, for its middle is at its start."""
    quarters = fixed.SetMapMode(8), fixed.SetWindowExtEx(96, 96), fixed.SetViewportExtEx(24, 24)
    clip = fixed.BeginPath(), fixed.Rectangle(17, 21, 65, 61), fixed.EndPath(), fixed.SelectClipPath(5)
    after = *script["brush"](), fixed.Rectangle(-10, -10, 120, 120)
    assert enlarged(script, *quarters, *clip, *after) < 4000  # And 12,128 when it was taken for the nearest pixel.


ROUND = fixed.BeginPath(), fixed.Ellipse(3, 2, 42, 37), fixed.EndPath()
SLANTED = fixed.BeginPath(), variable.Polygon((0, 0, -1, -1), ((5, 40), (24, 3), (43, 30))), fixed.EndPath()
CLIPS = {
    "round": (*ROUND, fixed.SelectClipPath(5)),
    "slanted": (*SLANTED, fixed.SelectClipPath(5)),
    "both": (*ROUND, fixed.SelectClipPath(5), *SLANTED, fixed.SelectClipPath(1)),
    "either": (*ROUND, fixed.SelectClipPath(5), *SLANTED, fixed.SelectClipPath(3)),
    "in a box": (*ROUND, fixed.SelectClipPath(5), fixed.IntersectClipRect(4, 0, 50, 50)),
    "without a box": (*ROUND, fixed.SelectClipPath(5), fixed.ExcludeClipRect(10, 6, 30, 30)),
    "restored": (
        *ROUND,
        fixed.SelectClipPath(5),
        fixed.SaveDC(),
        fixed.IntersectClipRect(0, 0, 9, 9),
        fixed.RestoreDC(-1),
    ),
}


@pytest.mark.parametrize("name", CLIPS)
def test_a_clip_with_curves_has_finer_rows_than_pixels(make, script, name):
    metafile = make(*CLIPS[name], *script["brush"](), fixed.Rectangle(0, 0, 50, 50))
    found = wmf.from_emf(metafile, embed=False)
    size = pixels(found)
    assert drawn(found, size) == drawn(metafile, size)
    large = tuple(8 * side for side in size)
    differ = sum(map(int.__ne__, drawn(found, large).tobytes()[::3], drawn(metafile, large).tobytes()[::3]))
    assert differ < 2000  # And 2,400 to 6,400 for clips of whole pixels.


HOLES = tuple((x, y, x + 2, y + 2) for y in range(0, 60, 4) for x in range(0, 60, 4))
UNDER = {
    "a box": (fixed.Rectangle(9, 11, 17, 19),),
    "a level": (fixed.SaveDC(), fixed.Rectangle(9, 11, 17, 19), fixed.RestoreDC(-1), fixed.Rectangle(3, 11, 9, 19)),
    "a wide line": (variable.Polyline((0, 0, -1, -1), ((22, 22), (30, 26))),),
    "nothing": (),
}


@pytest.mark.parametrize("name", UNDER)
def test_a_clip_of_many_holes_is_written_where_something_is_drawn(make, script, name):
    pen = fixed.CreatePen(2, 0, 6, 0, 0x0000FF), fixed.SelectObject(2)
    ragged = variable.ExtSelectClipRgn(5, script["region"](*HOLES))
    whole = fixed.Rectangle(-10, -10, 80, 80)

    def holes(*after):
        metafile = make(*script["brush"](), *(pen if name == "a wide line" else ()), ragged, *after)
        found = wmf.from_emf(metafile, embed=False)
        assert drawn(found, pixels(found)) == drawn(metafile, pixels(found))
        return sum(isinstance(record, wmf_fixed.ExcludeClipRect) for record in found.records)

    assert holes(*UNDER[name]) < holes(*UNDER[name], whole) / 2


@pytest.mark.parametrize("left, top", [(12000, 11000), (-20000, 300), (31000, -32000)])
def test_a_picture_far_from_the_origin_is_as_fine_as_one_near_it(script, left, top):
    near, far = (wmf.from_emf(tiny(script, *corner), embed=False) for corner in ((0, 0), (left, top)))
    assert far.placeable.inch == near.placeable.inch
    assert drawn(far, (720, 720)) == drawn(near, (720, 720))


def test_a_move_too_far_away_makes_nothing_coarser(script):
    metafile = tiny(script, 12000, 11000, before=[fixed.MoveToEx(0, 0)])
    assert wmf.from_emf(metafile, embed=False).placeable == wmf.from_emf(tiny(script, 12000, 11000)).placeable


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


OTHER_TURNS = {
    "mirrored": (-1.0, 0.0, 0.0, 1.0, 150.0, 0.0),
    "upside down": (1.0, 0.0, 0.0, -1.0, 0.0, 120.0),
    "slanted": (1.0, 0.0, -0.5, 1.0, 50.0, 0.0),
    "squashed": (0.8, 0.6, -0.2, 0.5, 40.0, 0.0),
}


@pytest.mark.parametrize("turn", OTHER_TURNS)
def test_letters_that_no_font_of_a_wmf_has_are_drawn_as_outlines(make, script, fonts, turn):
    turned = fixed.SetWorldTransform(*OTHER_TURNS[turn])
    box = {"options": 6, "rectangle": (25, 25, 80, 45)}
    texts = (
        [script["words"]("ABC", advances=(25,) * 3)],
        [fixed.SetBkMode(2), fixed.SetBkColor(0x80FF80), script["words"]("ABC")],
        [fixed.SetBkColor(0x80FF80), script["words"]("ABC", **box)],
        [fixed.SetTextAlign(1), fixed.MoveToEx(20, 30), script["words"]("AB"), script["words"]("C")],
    )
    for text in texts:
        metafile = make(*script["font"](underline=1), turned, *text)
        found = wmf.from_emf(metafile, embed=False, fonts=fonts)
        assert near(found, metafile, fonts)


def far(first, second):
    """The share of pixels that differ much from all those round the same place in the other picture, in percent."""
    first, second = first.convert("L"), second.convert("L")
    over = ImageChops.subtract(second, first.filter(ImageFilter.MaxFilter(3)))
    under = ImageChops.subtract(first.filter(ImageFilter.MinFilter(3)), second)
    histogram = ImageChops.lighter(over, under).histogram()
    return 100 * sum(histogram[65:]) / sum(histogram)


@pytest.mark.parametrize(
    "name",
    [
        "emf-text-transform-styles-unit",  # A font of no height under transforms that only turn or mirror.
        "emf-text-record-scales-unit",
        "emf-vertical-outlines",  # Letters of two bytes, or numbers of glyphs, with advances that the EMF hasn't.
        "emf-vertical-boxes",
        "emf-extreme-reflected",  # GDI cuts mirrored letters off, or leaves them out.
        "emf-extreme-fonts",
        "emf-malformed-text",  # Playback ends at a font of the wrong size.
        "emf-transfer-refused-blends",  # Operations that need a brush without one, or that don't read their picture.
        "emf-transfer-refused-sources",
        "emf-rare-objects",  # Pens that can't be made, and texts in a given order.
        "emf-syllable-orders-unit",  # Boxes for letters, which they are only without advances.
        "emf-extreme-transform-range",  # Letters that are nearly lines, in a font that can't be made larger.
    ],
)
def test_a_sheet_is_the_same_as_a_wmf(fonts, name):
    (path,) = (ROOT / "test").rglob(f"{name}.emf")
    metafile = Metafile.from_bytes(path.read_bytes())
    found = wmf.from_emf(metafile, embed=False, omissions=[], fonts=fonts)
    assert far(*(render(each.to_bytes(), (128, 128), fonts=fonts) for each in (metafile, found))) < 0.05


def test_a_stock_font_stays_upright_where_a_quarter_turn_leaves_it_so(make, script, fonts):
    turned = fixed.SelectObject(0x8000000D), fixed.SetWorldTransform(0.0, 1.0, -1.0, 0.0, 90.0, 0.0)
    found = wmf.from_emf(make(*turned, script["words"]("AB", mode=1)), embed=False, fonts=fonts)
    texts = [record for record in found.records if isinstance(record, wmf_variable.CreateFontIndirect)]
    assert texts[-1].font.escapement == 0


def test_text_of_an_oem_font_is_written_for_one_of_ansi(make, script, fonts):
    found = wmf.from_emf(
        make(*script["font"](charset=255, face="Liberation Sans"), script["words"]("A\xc4\u20ac")), fonts=fonts
    )
    made = [record.font.charset for record in found.records if isinstance(record, wmf_variable.CreateFontIndirect)]
    (text,) = (record.text for record in found.records if isinstance(record, wmf_variable.ExtTextOut))
    assert (made[-1], text) == (0, b"A\xc4\x80")


def test_a_character_that_only_looks_alike_is_not_written_for_another(make, script, fonts):
    metafile = make(*script["font"](), script["words"]("A\ufb03B"))
    assert near(wmf.from_emf(metafile, embed=False, fonts=fonts), metafile, fonts)


def test_letters_turned_against_their_line_are_drawn_as_outlines(make, script, fonts):
    metafile = make(*script["font"](escapement=300, orientation=0), script["words"]("ABC", y=80))
    assert near(wmf.from_emf(metafile, embed=False, fonts=fonts), metafile, fonts)


def test_letters_too_large_for_a_font_of_a_wmf_are_drawn_as_outlines(make, script, fonts):
    metafile = make(*script["font"](height=-3000), script["words"]("ABC", x=-900, y=-2000))
    found = wmf.from_emf(metafile, embed=False, fonts=fonts)
    assert found.placeable.inch >= 96 * 8 and near(found, metafile, fonts)


def test_dashes_run_clockwise_around_a_figure_as_lines(make, script):
    metafile = make(fixed.SetArcDirection(2), *script["pen"](style=1), fixed.Rectangle(10, 20, 110, 70))
    assert drawn(wmf.from_emf(metafile)).tobytes() == drawn(metafile).tobytes()


@pytest.mark.parametrize(("style", "entries"), [(8, ()), (7, (1, 2, 4, 1))])
def test_dashes_that_no_pen_of_a_wmf_has_are_lines(make, style, entries):
    pen = emf_bitmaps.ExtCreatePen(1, 0, 0, 0, 0, style, 1, 0, 0x4020C0, 0, entries), fixed.SelectObject(1)
    lines = fixed.MoveToEx(10, 10), fixed.LineTo(60, 31), fixed.LineTo(20, 90), fixed.Rectangle(70, 20, 110, 70)
    metafile = make(*pen, *lines, variable.Polyline(ALL, ((5, 100), (-90000, 110), (150, 120), (150, 90000))))
    assert far(drawn(wmf.from_emf(metafile)), drawn(metafile)) == 0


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


@pytest.mark.parametrize("name", ["alpha-blend-32-1ff0000", "alpha-blend-24-800000", "alpha-blend-on-drawing"])
def test_what_mixes_with_the_ground_is_written_in_its_final_colours(script, name):
    metafile = Metafile.from_bytes(dict(script["cases"]())[name])
    assert drawn(wmf.from_emf(metafile, embed=False)) == drawn(metafile)


def test_the_colours_of_a_mixture_are_those_with_all_of_the_clip():
    path = ROOT / "test/compatibility/emf/emf-alphablend-flag1-complex-clip.emf"
    metafile = Metafile.from_bytes(path.read_bytes())
    assert drawn(wmf.from_emf(metafile, embed=False), (128, 128)) == drawn(metafile, (128, 128))


def icon(script, size, *alphas):
    """An AlphaBlend at (20, 30) of a blue picture of 16 by 16 pixels with a column for each alpha in turn."""
    pixels = [((alphas[x % len(alphas)] * 0x01000001).to_bytes(4, "little")) for x in range(16)] * 16
    info, bits = script["dib"](32, 16, 16, bits=b"".join(pixels))
    return script["blit"]("AlphaBlend", 20, 30, *size, 0x1FF0000, 0, 0, info=info, bits=bits, tail=(16, 16))


def test_an_icon_stays_sharp_in_a_larger_picture(make, script):
    metafile = make(icon(script, (16, 16), 0, 128, 255))
    found = wmf.from_emf(metafile, embed=False)
    assert drawn(found, (800, 600)) == drawn(metafile, (800, 600))
    assert found.placeable.inch > 3000


def test_what_mixes_with_an_unknown_ground_is_dithered(make, script, monkeypatch):
    metafile = make(icon(script, (16, 16), 128))
    monkeypatch.setattr("pillow_wmf.wmf.conversion_ground.Ground.before", lambda *_: None)
    found = wmf.from_emf(metafile, embed=False, omissions=[])
    colors = dict((color, count) for count, color in drawn(found).getcolors())
    assert colors == {(255, 255, 255): 200 * 150 - 128, (0, 0, 255): 128}


def test_what_mixes_with_an_unknown_ground_is_reported(make, script, monkeypatch):
    metafile = make(icon(script, (16, 16), 0, 128, 255))
    monkeypatch.setattr("pillow_wmf.wmf.conversion_ground.Ground.before", lambda *_: None)
    with pytest.raises(UnsupportedOperation, match="below this picture"):
        wmf.from_emf(metafile)
    wmf.from_emf(make(icon(script, (16, 16), 0, 255)))  # A mask is enough.


def test_an_emf_with_emf_plus_records_alone_is_converted_from_them():
    recorder = emfplus.Recorder(frame=(0, 0, 2000, 1500))
    recorder.fill_rectangle(0xFF0000FF, (10, 10, 40, 25))
    metafile = recorder.metafile()
    omissions = []
    made = wmf.from_emf(metafile, omissions=omissions).to_bytes()
    assert not omissions
    size = 76, 57  # Of the reference device.
    # What is embedded is drawn instead of the records, so it needs those of GDI as well.
    dual = emfplus.dual(metafile).to_bytes()
    for playback in (None, "gdi", "gdi+"):
        assert render(made, size, playback=playback) == render(dual, size, playback=playback or "gdi")
    windows = wmf.from_emf(metafile, as_windows=True).to_bytes()
    for file, embedded in ((made, dual), (windows, metafile.to_bytes())):
        bare = file[22:] if file.startswith(b"\xd7\xcd\xc6\x9a") else file
        assert enhanced_metafile(bare, wmf.Metafile.from_bytes(bare)) == embedded
    colors = drawn(wmf.from_emf(metafile, embed=False), size).getcolors()
    assert colors == drawn(emfplus.dual(metafile), size).getcolors() == [(3332, (255, 255, 255)), (1000, (0, 0, 255))]
    assert not any(kind is wmf_variable.PolyPolygon for kind in kinds(wmf.from_emf(metafile, as_windows=True)))


def test_a_dual_emf_without_gdi_records_is_converted_from_its_emf_plus_ones():
    recorder = emfplus.Recorder(frame=(0, 0, 2000, 1500))
    recorder.fill_rectangle(0xFF0000FF, (10, 10, 40, 25))
    alone = recorder.metafile()
    data = bytearray(alone.to_bytes())
    data[data.index(b"EMF+") + 6] |= 1  # Dual, says the header of EMF+.
    metafile = Metafile.from_bytes(bytes(data))
    first, *others = metafile.records
    assert emfplus.dual(metafile).to_bytes() == emfplus.dual(alone).to_bytes()
    saves = replace(metafile, records=(first, fixed.SaveDC(), *others))
    for given in (metafile, saves):
        assert drawn(wmf.from_emf(given, embed=False)) == drawn(wmf.from_emf(alone, embed=False))
    # What GDI draws may be all that is meant for it.
    given = replace(metafile, records=(first, fixed.SetPixelV(1, 1, RED), *others))
    with pytest.raises(ValueError, match="EMF. records alone"):
        emfplus.dual(given)
    assert sorted(drawn(wmf.from_emf(given, embed=False), (76, 57)).getcolors())[0] == (1, (255, 0, 0))


def test_emf_plus_records_without_gdi_ones_are_reported(monkeypatch):
    def refuses(metafile, **options):
        raise UnsupportedOperation("No GDI records for this")

    monkeypatch.setattr(import_module("pillow_wmf.emfplus.dual"), "with_origins", refuses)
    recorder = emfplus.Recorder(frame=(0, 0, 2000, 1500))
    recorder.fill_rectangle(0xFF0000FF, (10, 10, 40, 25))
    metafile, omissions = recorder.metafile(), []
    with pytest.raises(UnsupportedOperation, match="No GDI records"):
        wmf.from_emf(metafile)
    wmf.from_emf(metafile, omissions=omissions)
    assert [omission.record_index for omission in omissions] == [0]
    assert "EMF+ records are left out" in omissions[0].reason
    wmf.from_emf(metafile, as_windows=True)


def test_an_emf_plus_record_without_gdi_ones_costs_only_itself(monkeypatch):
    def refuses(*args):
        raise UnsupportedOperation("nothing for ellipses")

    def drawing(*others):
        recorder = emfplus.Recorder(frame=(0, 0, 2000, 1500))
        recorder.fill_rectangle(0xFF0000FF, (10, 10, 40, 25))
        for box in others:
            recorder.fill_ellipse(0xFFFF0000, box)
            with recorder.get_dc():
                pass  # What follows is in another comment.
        return recorder.metafile()

    monkeypatch.setitem(Fallback._DRAW, FillEllipse, refuses)
    metafile, omissions = drawing((5, 5, 30, 30), (20, 5, 30, 30)), []
    with pytest.raises(UnsupportedOperation, match="nothing for ellipses"):
        wmf.from_emf(metafile)
    made = wmf.from_emf(metafile, embed=False, omissions=omissions)
    assert drawn(made) == drawn(wmf.from_emf(drawing(), embed=False))
    comments = [index for index, record in enumerate(metafile.records) if isinstance(record, variable.Comment)]
    places = (index for index in comments if metafile.records[index].data.count(b"\x0e\x40"))
    reason = "EMF+ FILLELLIPSE: nothing for ellipses"
    assert omissions == [Omission(index, RecordType.COMMENT, reason) for index in places]


def test_what_a_wmf_cannot_hold_of_a_dual_file_names_the_record_given():
    recorder = emfplus.Recorder(frame=(0, 0, 2000, 1500))
    recorder.fill_rectangle(0xFF0000FF, (10, 10, 40, 25))
    recorder.fill_rectangle(0xFF00FF00, (10, 10, 20, 25))
    with recorder.get_dc() as dc:
        dc.ellipse(1, 1, 9, 9)
        dc.set_brush_origin(3, 2)
    metafile = recorder.metafile()
    dual = emfplus.dual(metafile)
    lost = [index for index, record in enumerate(metafile.records) if isinstance(record, fixed.Ellipse)]
    made = [index for index, record in enumerate(dual.records) if isinstance(record, fixed.Ellipse)]
    assert lost[0] < made[0]

    class Refusing(Converter):
        def play_record(self, index, record):
            if isinstance(record, fixed.Ellipse | fixed.SetBrushOrgEx):
                self.playing = index, record.kind
                self.backend.lose("no place for this")
                self.backend.lose("no place for this")
            return super().play_record(index, record)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("pillow_wmf.wmf.conversion.Converter", Refusing)
        with pytest.raises(UnsupportedOperation, match=f"^Record {lost[0]}: no place for this"):
            wmf.from_emf(metafile)
        omissions = []
        wmf.from_emf(metafile, omissions=omissions)
    assert omissions == [
        Omission(lost[0], RecordType.ELLIPSE, "no place for this"),
        Omission(lost[0] + 1, RecordType.SETBRUSHORGEX, "no place for this"),
    ]


def test_an_emf_plus_file_that_is_cut_off_says_so():
    recorder = emfplus.Recorder(frame=(0, 0, 2000, 1500))
    recorder.fill_rectangle(0xFF0000FF, (10, 10, 40, 25))
    data = recorder.metafile().to_bytes()
    cut = Metafile.from_bytes(data[:-4], stop_at_invalid_size=True)
    for convert in (wmf.from_emf, emfplus.dual):
        with pytest.raises(UnsupportedOperation, match=f"^Record {len(cut.records)}: .*the file is truncated"):
            convert(cut)
        omissions = []
        convert(cut, omissions=omissions)
        (omission,) = omissions
        assert (omission.record_index, omission.function) == (len(cut.records), 0)


def test_a_pattern_starts_at_the_origin_of_its_brush(make, script):
    hatched, moved = script["brush"](style=2, hatch=4), fixed.SetBrushOrgEx(3, 2)
    figures = fixed.Rectangle(10, 20, 60, 70), moved, fixed.Rectangle(70, 20, 110, 70), fixed.SetBrushOrgEx(8, 16)
    metafile = make(*hatched, *figures, fixed.Ellipse(20, 80, 100, 120))
    assert drawn(wmf.from_emf(metafile)).tobytes() == drawn(metafile).tobytes()


@pytest.mark.parametrize("figure", [variable.Polyline, variable.Polygon])
def test_figures_with_too_many_points_are_split(make, script, figure):
    zigzag = [(10 + index // 400, 20 + index % 2 * 90) for index in range(0, 70000)]
    metafile = make(*script["brush"](), figure(ALL, (*zigzag, (185, 140), (10, 140))))
    found = wmf.from_emf(metafile)
    assert drawn(found).tobytes() == drawn(metafile).tobytes()


FAR = (-90000, -20000), (60, 70), (120000, 40), (90000, 90000)
ALL = 0, 0, -1, -1
FIGURES = {
    "polygon": (variable.Polygon(ALL, FAR),),
    "polygons": (variable.PolyPolygon(ALL, (FAR, ((40, 50), (90000, 60), (90000, 100), (30, 100)))),),
    "polyline": (variable.Polyline(ALL, ((-90000, -30000), (100, 75), (50, 90000), (150, 20), (90000, 20))),),
    "line": (fixed.MoveToEx(-50000, -20000), fixed.LineTo(100, 70), fixed.LineTo(90000, 75), fixed.LineTo(20, 120)),
    "lines": (fixed.MoveToEx(10, 10), variable.PolylineTo(ALL, ((60000, 3000), (50, 100), (60, -90000)))),
    "rectangle": (fixed.Rectangle(50, 40, 90000, 90000),),
    "ellipse": (fixed.Ellipse(20, -60000, 120000, 60000),),
    "arc": (fixed.Arc(20, -60000, 60000, 60000, 0, -50000, 0, 50000),),
    "curve": (variable.PolyBezier(ALL, ((10, 140), (200000, -90000), (-200000, -90000), (190, 140))),),
}


@pytest.mark.parametrize("name", FIGURES)
@pytest.mark.parametrize("pen", [{}, {"width": 9}, {"style": 5}])
def test_a_figure_beyond_16_bits_is_cut_outside_the_picture(make, script, name, pen):
    records = *script["brush"](), *script["pen"](**pen)
    metafile = make(*records, *FIGURES[name])
    found = wmf.from_emf(metafile, embed=False)
    assert found.placeable == wmf.from_emf(make(*records), embed=False).placeable  # Nothing gets coarser for it.
    pairs = zip(*(drawn(each).get_flattened_data() for each in (found, metafile)), strict=True)
    assert sum(one != other for one, other in pairs) < 200  # Of 30,000, for the slope of a line that is cut.


@pytest.mark.parametrize("box", [(-90000, 30, 90050, 90000), (50, -90000, 90000, 90040), (90000, 0, 90000, 50)])
def test_a_fill_beyond_16_bits_is_cut_outside_the_picture(make, script, box):
    metafile = make(*script["brush"](), script["blit"]("BitBlt", *box, 0xF00021, 0, 0))
    assert drawn(wmf.from_emf(metafile, embed=False)) == drawn(metafile)


def test_dashes_go_on_where_a_line_is_cut(make, script):
    metafile = make(*script["pen"](style=1), variable.Polyline(ALL, ((-50003, 30), (90000, 30))))
    assert drawn(wmf.from_emf(metafile, embed=False)) == drawn(metafile)


def test_every_case_is_converted_or_reported(script, fonts):
    for name, data in script["cases"]():
        if name != "huge-frame":
            wmf.Metafile.from_bytes(wmf.from_emf(Metafile.from_bytes(data), fonts=fonts, omissions=[]).to_bytes())


def test_a_frame_beyond_16_bits_is_refused_before_it_is_played(script, monkeypatch):
    """Windows gives ERROR_ARITHMETIC_OVERFLOW."""
    monkeypatch.setattr("pillow_wmf.wmf.conversion.Target", None)
    huge = Metafile.from_bytes(dict(script["cases"]())["huge-frame"])
    for as_windows in (False, True):
        with pytest.raises(UnsupportedOperation, match="no window as large"):
            wmf.from_emf(huge, as_windows=as_windows)


def pictures(metafile):
    """The width, the height and the depth of each bitmap."""
    bitmaps = [record.source.data for record in metafile.records if isinstance(record, wmf_bitmaps.DibStretchBlt)]
    return [struct.unpack_from("<iiHH", data, 4)[::3] + struct.unpack_from("<i", data, 8) for data in bitmaps]


def test_a_gradient_takes_one_row_of_its_pixels(script):
    metafile = Metafile.from_bytes(dict(script["cases"]())["gradient-0"])
    found = wmf.from_emf(metafile, embed=False)
    assert drawn(found) == drawn(metafile)
    ((width, _, height),) = pictures(found)
    assert (width > 60) and height == 1


def test_a_turned_picture_has_a_table_of_its_colours(script):
    metafile = Metafile.from_bytes(dict(script["cases"]())["world-turn-stretch-dib"])
    found = wmf.from_emf(metafile, embed=False)
    assert drawn(found) == drawn(metafile)
    assert [depth for _, depth, _ in pictures(found)] == [1, 8]  # Which pixels stay, and the colours of the others.


def test_a_bitmap_of_16_bits_stays_as_it_is(make, script):
    info, bits = script["dib"](16)
    metafile = make(script["stretch_dib"](10, 20, 80, 60, (0, 0, 8, 6), info, bits))
    found = wmf.from_emf(metafile, embed=False)
    assert drawn(found) == drawn(metafile)
    assert pictures(found) == [(8, 16, 6)] and found.records[-2].source.data == info + bits


def test_the_outline_of_dashes_has_each_figure_once(make, script):
    tiny_unit = fixed.SetWorldTransform(0.01, 0, 0, 1, 40, 20)
    line = fixed.MoveToEx(0, 0), fixed.LineTo(3000, 0)
    metafile = make(tiny_unit, *script["ext_pen"](style=0x10201, width=9), *line)
    found = wmf.from_emf(metafile, embed=False)
    ((figures,),) = ([record.polygons] for record in found.records if isinstance(record, wmf_variable.PolyPolygon))
    assert len(set(figures)) == len(figures)


BOX = 40, 30, 90, 70


def pen(style, width, entries=()):
    made = emf_bitmaps.ExtCreatePen(1, 0, 0, 0, 0, 0x10000 | style, width, 0, RED, 0, entries)
    return made, fixed.SelectObject(1)


@pytest.mark.parametrize(
    "records",
    [
        [*pen(0, 12), fixed.Rectangle(*BOX)],
        [fixed.SetWorldTransform(*TURN), fixed.CreatePen(1, 0, 12, 0, RED), fixed.SelectObject(1)]
        + [fixed.Rectangle(*BOX)],
        [fixed.SetWorldTransform(*TURN), fixed.CreatePen(1, 6, 12, 0, RED), fixed.SelectObject(1)]
        + [fixed.Rectangle(*BOX)],
        [fixed.MoveToEx(20, 20), fixed.AngleArc(80, 60, 30, 20.0, 800.0)],
        [fixed.MoveToEx(20, 20), fixed.AngleArc(80, 60, 30, 20.0, 360.0)],
    ],
)
def test_what_a_pen_draws_keeps_its_shape(make, records):
    metafile, size = make(*records), (800, 600)
    assert far(drawn(metafile, size), drawn(wmf.from_emf(metafile, embed=False), size)) < 0.01


def test_a_curve_keeps_dashes_of_its_own(make):
    metafile = make(*pen(7, 6, (12, 9)), fixed.Ellipse(*BOX))
    assert far(drawn(metafile), drawn(wmf.from_emf(metafile, embed=False))) < 0.05


def test_a_figure_that_its_pen_takes_too_far_is_not_drawn(make):
    """GDI fills nothing of it either."""
    metafile = make(*pen(0x2000, 1 << 27), fixed.SelectObject(0x80000004), fixed.Ellipse(*BOX))
    assert drawn(metafile).getcolors() == drawn(wmf.from_emf(metafile, embed=False)).getcolors()


@pytest.mark.parametrize("record", [variable.Polygon16, variable.Polyline16, variable.PolylineTo16])
def test_a_point_too_far_for_gdi_takes_numbers_of_the_one_before(make, record):
    metafile = make(
        fixed.SetWorldTransform(16384, 0, 0, 1, -16345, 0),
        fixed.SelectObject(0x80000004),
        record((0, 0, 199, 149), ((1, 100), (-32768, 60), (1, 20), (-32768, 90), (1, 10))),
    )
    assert len(drawn(metafile).getcolors()) > 1
    assert far(drawn(metafile), drawn(wmf.from_emf(metafile, embed=False))) < 0.05


def test_a_pen_that_cannot_be_made_leaves_the_one_before(make):
    failed = emf_bitmaps.ExtCreatePen(2, 0, 0, 0, 0, 0, 1, 1, RED, 0, ()), fixed.SelectObject(2)
    metafile = make(*pen(0x200, 12), *failed, fixed.MoveToEx(40, 30), fixed.LineTo(90, 30))
    picture = drawn(metafile)
    assert picture.getpixel((60, 30)) == (255, 0, 0)
    assert drawn(wmf.from_emf(metafile, embed=False)) == picture


@pytest.mark.parametrize("as_windows", (False, True))
def test_what_draws_nothing_is_left_out(make, as_windows):
    """Files have such records for readers that don't know a later one."""
    shapes = fixed.Rectangle(*BOX), variable.Polygon16((0, 0, 199, 149), ((1, 1), (90, 20), (30, 90)))
    found = wmf.from_emf(make(fixed.SetROP2(11), *shapes, fixed.SetROP2(13)), embed=False, as_windows=as_windows)
    names = {kind.__name__ for kind in kinds(found)}
    assert bool(names & {"Rectangle", "Polygon"}) == as_windows
    assert len(drawn(found).getcolors()) == 1


def test_a_bitmap_that_changes_nothing_is_left_out(make, script):
    box = 0, 0, 100, 100
    metafile = make(script["blit"]("BitBlt", *box, 0xAA0029, 0, 0), script["blit"]("BitBlt", *box, 0x550009, 0, 0))
    found = wmf.from_emf(metafile, embed=False)
    assert sum("Blt" in kind.__name__ and "Mode" not in kind.__name__ for kind in kinds(found)) == 1
    assert drawn(found).tobytes() == drawn(metafile).tobytes()


def test_a_metafile_within_a_turned_picture_starts_at_the_origin_of_that(make, script):
    inner = script["emf"](fixed.Rectangle(*BOX))
    comment = struct.pack("<II4iI", 0x43494447, 0x40000004, 30, 20, 200, 150, 1)
    comment += struct.pack("<IIII", 0x464D4520, 0x10000, len(inner), len(comment) + 16) + inner
    metafile = make(fixed.SetWorldTransform(*TURN), variable.Comment(comment))
    found = wmf.from_emf(metafile, embed=False, as_windows=True)
    moves = [(record.x, record.y) for record in found.records if type(record) is wmf_fixed.MoveTo]
    assert moves == [(40, 0)]


@pytest.mark.parametrize("hatched", [False, True])
def test_a_pen_with_a_pattern_takes_the_colour_of_the_text(make, hatched):
    made = emf_bitmaps.ExtCreatePen(1, 0, 0, 0, 0, 0x10000, 12, 2 if hatched else 3, RED, 0, ())
    metafile = make(fixed.SetTextColor(0x123456), made, fixed.SelectObject(1), fixed.LineTo(90, 30))
    found = wmf.from_emf(metafile, embed=False, as_windows=True)
    (color,) = [record.color for record in found.records if type(record) is wmf_fixed.CreatePenIndirect]
    assert color == (RED if hatched else 0x123456)


@pytest.mark.parametrize(
    ("pixels", "millimetres"),
    (((2400, 2400), (25, 25)), ((4800, 4800), (25, 25)), ((12000, 6000), (254, 254)), ((6000, 12000), (254, 254))),
)
def test_a_picture_has_its_size_whatever_the_pixels_of_the_device(pixels, millimetres):
    device = ReferenceDevice(pixels, millimetres)
    dc = emf.Recorder(device=device)
    dc.rectangle(0, 0, 900, 900)
    header = wmf.from_emf(dc.metafile(frame=dc.frame((0, 0, 900, 900))), embed=False, device=device).placeable
    sides = header.right - header.left, header.bottom - header.top
    expected = [900 * length / across for length, across in zip(millimetres, pixels, strict=True)]
    assert [side * 25.4 / header.inch for side in sides] == pytest.approx(expected, rel=1e-3)
