"""Pictures for probe-windows-emfplus-reference.py, as (name, EMF bytes).

``targets`` has one picture for each part of GDI+ whose output might depend on
the bitmap that it draws on. ``paths`` stores the same two paths in several
encodings. ``duals`` has red EMF+ and blue GDI drawing in different places.
``placements`` has one rectangle in frames of several sizes.
"""

from math import cos, pi, sin

import emfplus_fixtures
from emfplus_fixtures import COLORREF_BLUE, DEVICE, RED, dual_differing, picture, solid_rect

from pillow_wmf.emf import fixed as gdi
from pillow_wmf.emfplus import PathTypes, Points, Writer
from pillow_wmf.emfplus import fixed as state
from pillow_wmf.emfplus.brushes import HatchBrush, LinearGradientBrush, SolidBrush
from pillow_wmf.emfplus.constants import (
    CompositingMode,
    CompositingQuality,
    HatchStyle,
    PathPointFlag,
    PathPointType,
    PixelFormat,
    SmoothingMode,
    TextRenderingHint,
    UnitType,
)
from pillow_wmf.emfplus.drawing import DrawImage, DrawLines, DrawString, FillEllipse, FillRects
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.objects import Font
from pillow_wmf.emfplus.paths import Path
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.mapping import REFERENCE_DEVICE

NO_OBJECT = 0xFFFFFFFF
FONT_FAMILY = "Pillow WMF Test"  # test/fonts/layout.ttf has glyphs for A, B and the space.
UNKNOWN_FAMILY = "Pillow WMF No Such Family"
TEXT = "AB BA"
BLUE, GREEN_HALF, BLUE_HALF = 0xFF0000FF, 0x80008000, 0x800000FF


def ellipse(color, x, y, width, height):
    return FillEllipse(color, (x, y, width, height), color_brush=True)


def rects(color, *values):
    return FillRects(color, values, color_brush=True)


def smooth():
    return state.SetAntiAliasMode(anti_alias=True, mode=SmoothingMode.ANTI_ALIAS_8X4)


def fills(writer):
    writer.add(rects(RED, (8, 8, 50.5, 30.25)), ellipse(BLUE, 40.5, 30, 70, 80))


def alpha(writer):
    writer.add(rects(RED, (8, 8, 60, 60)), ellipse(GREEN_HALF, 30, 30, 80, 60), ellipse(BLUE_HALF, 10.5, 50.25, 70, 70))


def antialias(writer):
    pen = writer.define(0, Pen(5.5, SolidBrush(BLUE_HALF)))
    writer.add(smooth())
    alpha(writer)
    writer.add(DrawLines(Points.floats(((5, 120), (60.5, 10), (120, 100.25))), pen=pen))


def page_inches(writer):
    """Covers 24 to 96 pixels across and 24 to 72 down at 96 DPI."""
    writer.add(state.SetPageTransform(1.0, unit=UnitType.INCH), rects(RED, (0.25, 0.25, 0.75, 0.5)))


def gradient(writer):
    brush = writer.define(0, LinearGradientBrush.create((10, 10, 100, 100), RED, 0x400000FF))
    writer.add(FillRects(brush, ((10, 10, 100, 100),)))


def hatch(writer):
    brush = writer.define(0, HatchBrush(HatchStyle.DIAGONAL_CROSS, RED, 0x40000000))
    writer.add(FillRects(brush, ((10, 10, 100, 100),)))


def draw_image(writer):
    colors = (RED, BLUE, 0xFF008000, 0x80000000, 0xFFFFFF00, 0x00FFFFFF, 0xFF00FFFF, 0xFFFF00FF, 0xFF404040)
    data = b"".join(color.to_bytes(4, "little") for color in colors)
    image = writer.define(0, Bitmap.create(3, 3, PixelFormat.ARGB_32BPP, data))
    writer.add(DrawImage(NO_OBJECT, UnitType.PIXEL, (0, 0, 3, 3), (30.5, 20.25, 70, 50), image=image))


def image_rotated(writer):
    """Only GDI+ started as version 2 smooths the edges of an image."""
    writer.add(smooth(), state.RotateWorldTransform(17.0))
    draw_image(writer)


def source_copy(writer):
    writer.add(
        rects(RED, (8, 8, 60, 60)),
        state.SetCompositingMode(mode=CompositingMode.SOURCE_COPY),
        ellipse(GREEN_HALF, 30, 30, 80, 60),
    )


def gamma(writer):
    writer.add(state.SetCompositingQuality(quality=CompositingQuality.GAMMA_CORRECTED))
    antialias(writer)


def blue_ellipse():
    return gdi.CreateBrushIndirect(1, 0, COLORREF_BLUE, 0), gdi.SelectObject(1), gdi.Ellipse(40, 72, 112, 112)


def get_dc(writer):
    fills(writer)
    writer.get_dc(*blue_ellipse())


def text(writer, family=FONT_FAMILY, hint=TextRenderingHint.SYSTEM_DEFAULT):
    font = writer.define(0, Font(30.0, UnitType.WORLD, 0, family))
    writer.add(
        state.SetTextRenderingHint(hint=hint),
        DrawString(0xFF000000, NO_OBJECT, (4, 20, 124, 60), TEXT, font=font, color_brush=True),
    )


def drawn(draw, *args):
    writer = Writer()
    draw(writer, *args)
    return picture(writer).to_bytes()


def targets():
    for draw in (
        fills,
        alpha,
        antialias,
        page_inches,
        gradient,
        hatch,
        draw_image,
        image_rotated,
        source_copy,
        gamma,
        get_dc,
        text,
    ):
        yield draw.__name__.replace("_", "-"), drawn(draw)
    for hint in (TextRenderingHint.ANTIALIAS, TextRenderingHint.CLEAR_TYPE_GRID_FIT):
        yield f"text-{hint.name.lower().replace('_', '-')}", drawn(text, FONT_FAMILY, hint)
    dense = Writer(dpi=(192, 192))
    page_inches(dense)
    yield "page-inches-header-192", picture(dense).to_bytes()


def text_in_unknown_family():
    return drawn(text, UNKNOWN_FAMILY)


START, LINE, BEZIER, CLOSE = PathPointType.START, PathPointType.LINE, PathPointType.BEZIER, PathPointFlag.CLOSE

# Steps of more than 63 units take two bytes, so that the relative points do not end on a DWORD.
SHAPE = (
    ((10, 12), (90, 14), (118, 40), (110, 80), (70, 60), (60, 110), (40, 120), (20, 100), (30, 50), (12, 70)),
    (START, LINE, LINE, BEZIER, BEZIER, BEZIER, BEZIER, BEZIER, BEZIER, LINE | CLOSE),
)
# 128 lines need three runs.
RING = (
    tuple((round(64 + 50 * cos(i * pi / 65)), round(64 + 50 * sin(i * pi / 65))) for i in range(130)),
    (START, *(LINE,) * 128, LINE | CLOSE),
)


def published_runs(types):
    """Run-length types as the specification describes them: a byte with the run, then one with the type."""
    data = bytearray()
    for value in types:
        run = 0x40 | (0x80 if value & 7 == BEZIER else 0)
        if data and data[-1] == value and data[-2] & 0x3F < 0x3F:
            data[-2] += 1
        else:
            data += bytes((run | 1, value))
    return PathTypes(len(types), bytes(data), run_length=True)


def paths():
    """Each name is SHAPE-ENCODING; the ``control`` is stored as floats with one byte for each type."""
    for name, (points, types) in (("shape", SHAPE), ("ring", RING)):
        relative, plain, runs = Points.relative(points), PathTypes.plain(types), PathTypes.runs(types)
        # Otherwise the two readings of relative points would agree.
        assert len(relative.data) % 4
        for encoding, path in {
            "control": Path.create(points, types),
            "integer": Path(Points.integers(points), plain),
            "relative": Path(relative, plain),
            "runs": Path(Points.floats(points), runs),
            "relative-runs": Path(relative, runs),
            # What the specification says instead.
            "relative-unpadded": Path(relative, plain, points_padding=b""),
            "published-runs": Path(Points.floats(points), published_runs(types)),
        }.items():
            writer = Writer()
            writer.define(0, path)
            writer.add(state.FillPath(RED, path=0, color_brush=True))
            yield f"{name}-{encoding}", picture(writer).to_bytes()


def duals():
    yield "emf-plus-only", picture(solid_rect()).to_bytes()
    yield "dual", picture(dual_differing()).to_bytes()
    # The same records without the dual flag.
    unmarked = solid_rect()
    unmarked.gdi(*blue_ellipse())
    yield "only-with-gdi", picture(unmarked).to_bytes()
    for name, dual in (("only-get-dc", False), ("dual-get-dc", True)):
        writer = solid_rect(dual=dual)
        writer.get_dc(*blue_ellipse())
        yield name, picture(writer).to_bytes()


def placements():
    """(name, EMF bytes, frame origin in pixels, frame size in pixels, rectangle)."""
    unit = emfplus_fixtures.FRAME_UNITS_PER_PIXEL
    frames = {f"extent-{extent}": (DEVICE, (0, 0, *(2 * ((extent - 1) * unit,)))) for extent in (128, 96, 51, 171)}
    frames["offset"] = DEVICE, (8 * unit, -4 * unit, 103 * unit, 91 * unit)
    # The frame that the GDI fixtures use for 128 pixels.
    frames["gdi-128"] = REFERENCE_DEVICE, (0, 0, 3388, 3383)
    for name, (device, frame) in frames.items():
        scales = [pixels / (100 * size) for pixels, size in zip(device.pixels, device.millimetres, strict=True)]
        origin = [frame[axis] * scales[axis] for axis in (0, 1)]
        size = [(frame[axis + 2] - frame[axis]) * scales[axis] for axis in (0, 1)]
        rect = (
            round(origin[0] + size[0] / 8),
            round(origin[1] + size[1] / 4),
            round(size[0] / 2),
            round(size[1] / 3),
        )
        writer = Writer()
        writer.add(rects(RED, rect))
        metafile = writer.metafile(bounds=(0, 0, 0, 0), frame=frame, device=device)
        yield name, metafile.to_bytes(), tuple(origin), tuple(size), rect
