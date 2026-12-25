"""Images whose colours a program changes while it draws them.

The files in ``recordings/recolor`` are from GDI+ itself, which was given the
bitmap or the metafile of the test with ``ImageAttributes``.
"""

from dataclasses import replace
from io import BytesIO
from pathlib import Path as FilePath

import pytest
from PIL import Image

from pillow_wmf import emf, render, wmf
from pillow_wmf.binary import Limits, ResourceLimitError
from pillow_wmf.emf.constants import CommentIdentifier, PublicComment
from pillow_wmf.emf.variable import Comment
from pillow_wmf.emfplus import Recoloring, Recorder
from pillow_wmf.emfplus.brushes import SolidBrush
from pillow_wmf.emfplus.constants import MetafileType, UnitType
from pillow_wmf.emfplus.drawing import DrawImagePoints
from pillow_wmf.emfplus.image_files import recorded_image
from pillow_wmf.emfplus.images import Bitmap, MetafileImage
from pillow_wmf.emfplus.interpreter import comment_data
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.png_files import write_png
from pillow_wmf.emfplus.stream import Payload, assemble
from pillow_wmf.emfplus.system import Object
from pillow_wmf.emfplus.validation import file_header
from pillow_wmf.gdi import UnsupportedOperation
from pillow_wmf.wmf.embedded import is_chunk
from pillow_wmf.wmf.file import PlaceableHeader

RECORDINGS = FilePath(__file__).resolve().parent / "recordings" / "recolor"
COMPATIBILITY = FilePath(__file__).resolve().parents[2] / "compatibility"
GRAY = (0.3, 0.3, 0.3, 0, 0, 0.6, 0.6, 0.6, 0, 0, 0.1, 0.1, 0.1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1)
# The channels change places, so nothing is rounded. Black and white stay.
TURN = (0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1)
# Black becomes 0x336699, and white stays.
LIGHTER = (0.8, 0, 0, 0, 0, 0, 0.6, 0, 0, 0, 0, 0, 0.4, 0, 0, 0, 0, 0, 1, 0, 0.2, 0.4, 0.6, 0, 1)
MIX = (0.5, 0.1, 0.2, 0, 0, 0.2, 0.6, 0.1, 0, 0, 0.1, 0.2, 0.4, 0, 0, 0, 0, 0, 0.8, 0, 0.1, 0.05, 0.15, 0, 1)
WIDE = (3, 0, 0, 0, 0, 0, -2, 0, 0, 0, 0, 0, 1.5, 0, 0, 0, 0, 0, 1, 0, -0.7, 1.4, -0.2, 0, 1)
KEY = 0xFF302010, 0xFF90A0B0
CHANGES = {
    "matrix": Recoloring(matrix=GRAY),
    "gamma": Recoloring(gamma=2.0),
    "color-key": Recoloring(color_key=(0xFF000000, 0xFF404040)),
    "remap": Recoloring(remap=((0xFF3C5040, 0xFFFF0000),)),
}
SEEDS = 0xFF20A0E0, 0xFFC05070, 0xFF606060, 0x80406080, 0xFF405060
# Windows had more pairs, but none for another colour of the chart.
PAIRS = (
    (0xFF20A0E0, 0xFF0000FF),
    (0xFFC05070, 0xFF28D8E7),
    (0xFF606060, 0xFF2B55D2),
    (0xFF242424, 0xFF750BCC),
    (0x80406080, 0xFF9DE3B4),
    (0xFF405060, 0xFF0F7196),
)
CHARTS = {
    "all": Recoloring(matrix=MIX, gamma=2.0, color_key=KEY, remap=PAIRS),
    "gray-matrix": Recoloring(matrix=MIX, gray_matrix=WIDE, gamma=2.0),
    "threshold": Recoloring(gamma=2.0, threshold=0.4),
}


def bitmap():
    """12 rows of 10 pixels with alpha, as in the recordings."""
    rows = [b"".join(bytes((64, 20 * y, 20 * x, 255)) for x in range(10)) for y in range(12)]
    return Bitmap.from_file(write_png(10, rows, alpha=True))


def shade(x, y):
    """A pixel of the chart in the recordings: the grays, many colours, some of them translucent, and the seeds."""
    if y < 8:
        return 0xFF000000 | (32 * y + x) * 0x010101
    if y == 31:
        return SEEDS[x % len(SEEDS)]
    alpha = 255 if y < 20 else 37 * x + 11 * y & 255
    red, green, blue = 83 * x + 29 * y & 255, 41 * x + 137 * y & 255, 199 * x + 53 * y & 255
    if y >= 28:
        green = blue = red
    return alpha << 24 | red << 16 | green << 8 | blue


def metafile_image(data):
    """GDI+ takes a WMF with a placeable header alone, so any other gets one."""
    if data.startswith(b"\1\0\x09\0"):
        file = replace(wmf.Metafile.from_bytes(data), placeable=PlaceableHeader(0, 0, 100, 100, 96))
        return MetafileImage.from_placeable(file.to_bytes(canonical=True))
    return MetafileImage(MetafileType.EMF, data)


def fixture(name):
    path = next(COMPATIBILITY.rglob(name))
    return metafile_image(path.read_bytes())


def records(file):
    payloads = (Payload.from_bytes(data) for record in file.records if (data := comment_data(record)) is not None)
    return list(assemble(record for payload in payloads for record in payload.records))


def images(file):
    return [record.interpret() for record in records(file) if isinstance(record, Object)]


def pixels(image):
    decoded = recorded_image(image)
    return [bytes(decoded.straight_row(y)) for y in range(decoded.height)]


def picture(data, size=(128, 128), **options):
    image = render(data, size, **options)
    page = Image.new("RGB", image.size, "white")
    return Image.composite(image.convert("RGB"), page, image.info.get("wmf_alpha", Image.new("L", image.size, 255)))


def file_of(image):
    return image.metafile().to_bytes(canonical=True)


def recolored(image, change):
    """What the picture should be: each of its pixels with its new colour."""
    data = image.tobytes()
    colors = (0xFF000000 | int.from_bytes(data[at : at + 3], "big") for at in range(0, len(data), 3))
    return Image.frombytes("RGB", image.size, b"".join(change.color(color).to_bytes(4, "big")[1:] for color in colors))


@pytest.mark.parametrize("name", CHANGES)
def test_a_bitmap_gets_the_pixels_of_windows(name):
    recorder = Recorder(frame=(0, 0, 3000, 3000))
    recorder.draw_image(bitmap(), (0, 0, 10, 12), recolor=CHANGES[name])
    windows = emf.Metafile.from_bytes((RECORDINGS / f"bitmap-{name}.emf").read_bytes())
    ours, theirs = (
        next(image for image in images(file) if isinstance(image, Bitmap)) for file in (recorder.metafile(), windows)
    )
    assert pixels(ours) == pixels(theirs) != pixels(bitmap())


@pytest.mark.parametrize("name", CHARTS)
def test_several_changes_have_the_order_of_windows(name):
    windows = emf.Metafile.from_bytes((RECORDINGS / f"chart-{name}.emf").read_bytes())
    theirs = pixels(next(image for image in images(windows) if isinstance(image, Bitmap)))
    colors = ([shade(x, y).to_bytes(4, "little") for x in range(32)] for y in range(32))
    assert [CHARTS[name].pixels(b"".join(row)) for row in colors] == theirs


def test_translucent_images_in_a_metafile_are_rounded_as_by_windows():
    change = Recoloring(matrix=MIX, color_key=KEY)
    ours = change.image(MetafileImage(MetafileType.EMF_PLUS_ONLY, (RECORDINGS / "mixed.emf").read_bytes()))
    windows = emf.Metafile.from_bytes((RECORDINGS / "mixed-matrix-and-key.emf").read_bytes())
    theirs = next(image for image in images(windows) if isinstance(image, MetafileImage))
    ours, theirs = (
        [pixels(image) for image in images(item.metafile()) if isinstance(image, Bitmap)] for item in (ours, theirs)
    )
    assert ours == theirs
    assert any(0 < alpha < 255 for row in ours[0] for alpha in row[3::4])


@pytest.mark.parametrize("name", ["emf-blend-sources", "emf-transparentblt", "emf-gradientfill"])
def test_blends_and_gradients_of_gdi_keep_their_colors_as_on_windows(name):
    windows = emf.Metafile.from_bytes((RECORDINGS / f"{name}-matrix.emf").read_bytes())
    drawing = next(record for record in records(windows) if isinstance(record, DrawImagePoints))
    recorder = Recorder(frame=windows.header.frame)
    image = fixture(f"{name}-unit.emf")
    recorder.draw_image(image, tuple(drawing.points.coordinates), drawing.source, recolor=Recoloring(matrix=MIX))
    ours, theirs = (picture(file.to_bytes()) for file in (recorder.metafile(), windows))
    assert ours.tobytes() == theirs.tobytes()


@pytest.mark.parametrize("name", ["emf-shapes", "emf-dib"])
def test_a_metafile_is_drawn_for_gdi_as_by_windows(name):
    windows = emf.Metafile.from_bytes((RECORDINGS / f"{name}-remap.emf").read_bytes())
    drawing = next(record for record in records(windows) if isinstance(record, DrawImagePoints))
    recorder = Recorder(frame=windows.header.frame, dual=True)
    recorder.draw_image(
        fixture(f"{name}-unit.emf"),
        tuple(drawing.points.coordinates),
        drawing.source,
        recolor=CHANGES["remap"],
    )
    recorder.fill_rectangles(0xFFFF0000, [(100.0, 100.0, 10.0, 10.0)])
    ours, theirs = (picture(file.to_bytes(), playback="gdi") for file in (recorder.metafile(), windows))
    assert ours.tobytes() == theirs.tobytes()


@pytest.mark.parametrize(
    "name",
    [
        "emf-shapes-unit.emf",
        "emf-extended-pens-unit.emf",
        "emf-usage-pattern-brushes.emf",
        "emf-invalid-modes-unit.emf",
        "emfplus-brushes-linear-wraps.emf",
        "emfplus-images-exif-types.emf",
        "emfplus-images-large-metafiles.emf",
        "emf-nested-state-unit.emf",
        "pie-wide-collapsed.wmf",
        "usage-colorrefs.wmf",
    ],
)
def test_the_picture_of_a_metafile_has_its_new_colors(name):
    change, image = Recoloring(matrix=TURN), fixture(name)
    expected = recolored(picture(file_of(image)), change)
    assert expected.tobytes() == picture(file_of(change.image(image))).tobytes()


def drawn_with(choose):
    """Whether a rectangle has other colours in the middle and at its edge after black became 0x336699."""
    recorder = emf.Recorder()
    choose(recorder)
    recorder.rectangle(5, 5, 45, 45)
    image = metafile_image(recorder.to_bytes())
    old, new = (picture(file_of(item), (50, 50)) for item in (image, Recoloring(matrix=LIGHTER).image(image)))
    return [old.getpixel(at) != new.getpixel(at) for at in ((25, 25), (1, 25))]


def test_what_gdi_draws_with_before_any_choice_stays():
    assert drawn_with(lambda recorder: None) == [False, False]


def test_a_stock_brush_changes_when_it_is_selected_but_no_black_pen():
    def choose(recorder):
        recorder.select_object(recorder.get_stock_object(4))
        recorder.select_object(recorder.get_stock_object(7))

    assert drawn_with(choose) == [True, False]


def test_a_white_stock_pen_is_refused_if_white_changes():
    with pytest.raises(UnsupportedOperation, match="white pen"):
        recorder = emf.Recorder()
        recorder.select_object(recorder.get_stock_object(6))
        Recoloring(matrix=MIX).image(metafile_image(recorder.to_bytes()))


@pytest.mark.parametrize("kind", ["bitmaps", "brushes", "pens"])
def test_each_kind_can_have_its_own_change(kind):
    recorder = Recorder(frame=(0, 0, 3000, 3000))
    recorder.fill_rectangles(0xFFFF0000, [(0.0, 0.0, 20.0, 20.0)])
    recorder.draw_lines(Pen(10.0, SolidBrush(0xFFFF0000)), [(30.0, 0.0), (30.0, 40.0)])
    recorder.draw_image(
        Bitmap.from_file(write_png(20, [bytes((0, 0, 255, 255)) * 20] * 20, alpha=True)), (50, 0, 20, 20)
    )
    image = metafile_image(recorder.to_bytes())
    new = picture(file_of(Recoloring(**{kind: Recoloring(matrix=TURN)}).image(image)), (100, 100))
    places = {"brushes": (10, 10), "pens": (30, 10), "bitmaps": (60, 10)}
    assert {name for name, at in places.items() if new.getpixel(at) == (0, 255, 0)} == {kind}


def test_a_kind_that_is_not_known_for_a_record_is_refused():
    recorder = Recorder(frame=(0, 0, 3000, 3000))
    recorder.clear(0xFFFF0000)
    image = metafile_image(recorder.to_bytes())
    with pytest.raises(UnsupportedOperation, match="changes clears as"):
        Recoloring(pens=Recoloring(matrix=TURN)).image(image)
    assert Recoloring(matrix=TURN).image(image) != image


def dual_metafile():
    recorder = Recorder(frame=(0, 0, 3000, 3000), dual=True)
    recorder.fill_rectangles(0xFFFF0000, [(10.0, 10.0, 60.0, 60.0)])
    return metafile_image(recorder.to_bytes())


def test_a_metafile_has_its_new_colors_in_both_halves():
    recorder = Recorder(frame=(0, 0, 3000, 3000), dual=True)
    image = dual_metafile()
    recorder.draw_image(image, (0, 0, 100, 100), recolor=Recoloring(matrix=TURN))
    data = recorder.to_bytes()
    for playback in "gdi", "gdi+":
        assert picture(data, (100, 100), playback=playback).getpixel((40, 40)) == (0, 255, 0)
    inner = next(image for image in images(recorder.metafile()) if isinstance(image, MetafileImage))
    # Its half for programs without GDI+ would have the old colours.
    assert file_header(image.metafile()).dual
    assert not file_header(inner.metafile()).dual


def test_an_image_in_a_metafile_changes_too():
    inner = Recorder(frame=(0, 0, 3000, 3000))
    inner.draw_image(dual_metafile(), (0, 0, 100, 100))
    changed = Recoloring(matrix=TURN).image(metafile_image(inner.to_bytes()))
    assert picture(file_of(changed), (100, 100)).getpixel((40, 40)) == (0, 255, 0)


@pytest.mark.parametrize("nested", [False, True])
def test_a_part_of_a_bitmap_in_inches_stays_the_same_part(nested):
    """The new file of the bitmap has another resolution than the old one."""
    source = (0.0, 0.0, 0.05, 0.05)
    rows = [b"".join(bytes((255 * (x > 9), 0, 255 * (y > 9))) for x in range(20)) for y in range(20)]
    file = Image.frombytes("RGB", (20, 20), b"".join(rows))
    stream = BytesIO()
    file.save(stream, "PNG", dpi=(300, 300))
    image, change = Bitmap.from_file(stream.getvalue()), Recoloring(matrix=TURN)

    def drawn(**options):
        recorder = Recorder(frame=(0, 0, 3000, 3000))
        recorder.draw_image(image, (0, 0, 90, 90), source, unit=UnitType.INCH, **options)
        return recorder

    if nested:
        recorder = Recorder(frame=(0, 0, 3000, 3000))
        inner = metafile_image(drawn().to_bytes())
        recorder.draw_image(inner, (0, 0, 100, 100), recolor=change)
        plain = Recorder(frame=(0, 0, 3000, 3000))
        plain.draw_image(inner, (0, 0, 100, 100))
    else:
        recorder, plain = drawn(recolor=change), drawn()
    old, new = (picture(made.to_bytes(), (100, 100)) for made in (plain, recorder))
    assert recolored(old, change).tobytes() == new.tobytes()
    assert len(set(old.get_flattened_data())) > 4


def test_copies_of_a_metafile_in_its_comments_go():
    """They have the old colours, and nothing draws them where the metafile is an image."""
    old = fixture("embedded-emf-native.wmf")
    new = Recoloring(matrix=TURN).image(old)
    assert any(map(is_chunk, old.metafile().records))
    assert not any(map(is_chunk, new.metafile().records))
    recorder = emf.Recorder()
    recorder.rectangle(0, 0, 10, 10)
    copy = CommentIdentifier.PUBLIC.to_bytes(4, "little") + PublicComment.WINDOWS_METAFILE.to_bytes(4, "little")
    recorder.gdi_comment(copy + bytes(16))
    old = metafile_image(recorder.to_bytes())
    new = Recoloring(matrix=TURN).image(old)
    assert any(isinstance(record, Comment) for record in old.metafile().records)
    assert not any(isinstance(record, Comment) for record in new.metafile().records)


def test_what_gdi_fills_with_black_itself_stays():
    recorder = emf.Recorder()
    recorder.pat_blt(0, 0, 10, 10, 0x42)
    image = metafile_image(recorder.to_bytes())
    assert file_of(Recoloring(matrix=LIGHTER).image(image)) == file_of(image)


def test_a_color_of_gdi_does_not_become_transparent():
    image = fixture("emf-shapes-unit.emf")
    change = Recoloring(color_key=(0xFF000000, 0xFFFFFFFF))
    assert picture(file_of(change.image(image))).tobytes() == picture(file_of(image)).tobytes()


def test_as_windows_refuses_new_colors():
    recorder = Recorder(frame=(0, 0, 3000, 3000), as_windows=True)
    with pytest.raises(UnsupportedOperation, match="recolor"):
        recorder.draw_image(bitmap(), (0, 0, 10, 12), recolor=CHANGES["gamma"])


def test_a_gray_matrix_that_changes_alpha_is_refused():
    with pytest.raises(UnsupportedOperation, match="gray_matrix"):
        Recoloring(matrix=TURN, gray_matrix=MIX)


@pytest.mark.parametrize(
    "options",
    [
        {"gray_matrix": GRAY},
        {"threshold": 1.5},
        {"matrix": GRAY[:-1]},
        {"matrix": (float("nan"), *GRAY[1:])},
        {"gamma": 0},
        {"color_key": (1,)},
        {"remap": ((1, 2, 3),)},
        {"remap": ((-1, 0),)},
    ],
)
def test_other_values_are_errors(options):
    with pytest.raises(ValueError):
        Recoloring(**options)


@pytest.mark.parametrize("data", [b"", b"not a metafile"])
def test_what_is_no_metafile_stays(data):
    image = MetafileImage(MetafileType.EMF, data)
    assert Recoloring(matrix=TURN).image(image) == image


def test_the_limits_of_the_recorder_hold_for_the_metafile():
    with pytest.raises(ResourceLimitError):
        Recoloring(matrix=TURN).image(fixture("emf-shapes-unit.emf"), Limits(max_bytes=100))
