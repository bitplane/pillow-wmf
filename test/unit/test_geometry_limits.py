"""Generated geometry is bounded across curves, strokes and saved DCs."""

import pytest

from pillow_wmf import RasterContext, Recorder, render
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.geometry import GeometryBudget, StrokeSegment
from pillow_wmf.stroke import join_outline, realize_pen, widen_segment


def test_render_budget_accumulates_across_records():
    source = Recorder()
    source.ellipse(0, 0, 8, 8)
    render(source.to_bytes(), (8, 8), max_geometry_points=500)
    for _ in range(100):
        source.ellipse(0, 0, 8, 8)
    with pytest.raises(ResourceLimitError, match="Generated geometry point limit"):
        render(source.to_bytes(), (8, 8), max_geometry_points=500)


def test_saved_dc_cannot_restore_spent_geometry_budget():
    context = RasterContext(8, 8, max_geometry_points=500)
    with pytest.raises(ResourceLimitError, match="Generated geometry point limit"):
        for _ in range(100):
            context.save_dc()
            context.ellipse(0, 0, 8, 8)
            context.restore_dc(-1)
    # Failure must reset the dynamically scoped budget, including for other DCs.
    fresh = RasterContext(8, 8, max_geometry_points=500)
    fresh.ellipse(0, 0, 8, 8)
    assert fresh.image.getpixel((4, 0)) == (0, 0, 0)


@pytest.mark.parametrize("join", [False, True])
def test_wide_pen_caps_and_reversal_joins_spend_budget(join):
    pen = realize_pen(40)
    forward = StrokeSegment.line((0, 0), (160, 0))
    reverse = StrokeSegment.line((160, 0), (0, 0))

    def outline():
        return join_outline(forward, reverse, pen) if join else widen_segment(forward, pen)

    assert outline()
    budget = GeometryBudget(200)
    with budget.activate(), pytest.raises(ResourceLimitError, match="Generated geometry point limit"):
        for _ in range(100):
            outline()
    assert outline()  # Standalone helpers must not inherit an exhausted budget.


def test_straight_cosmetic_drawing_does_not_spend_expansion_budget():
    source = Recorder()
    source.rectangle(1, 1, 12, 12)
    source.polygon(((2, 2), (6, 2), (4, 6)))
    source.poly_polygon((((3, 3), (7, 3), (5, 7)), ((8, 8), (11, 8), (10, 11))))
    source.polyline(((0, 0), (15, 15), (0, 15)))
    data = source.to_bytes()
    assert render(data, (16, 16), max_geometry_points=0).tobytes() == render(data, (16, 16)).tobytes()


def test_pillow_reports_geometry_exhaustion_as_oserror(monkeypatch):
    from io import BytesIO

    from PIL import Image

    from pillow_wmf import plugin

    draw = plugin.draw
    monkeypatch.setattr(
        plugin, "draw", lambda *arguments, **options: draw(*arguments, **options, max_geometry_points=500)
    )
    source = Recorder()
    for _ in range(100):
        source.ellipse(0, 0, 16, 16)
    with (
        Image.open(BytesIO(source.to_bytes())) as image,
        pytest.raises(OSError, match="geometry point limit") as caught,
    ):
        image.load(size=(16, 16))
    assert isinstance(caught.value.__cause__, ResourceLimitError)


@pytest.mark.parametrize("width", [2, 3, 4, 5, 6])
def test_fixed_table_pen_drawing_does_not_spend_expansion_budget(width):
    source = Recorder()
    source.select_object(source.create_pen(0, width, 0))
    source.rectangle(1, 1, 12, 12)
    source.polygon(((2, 2), (6, 2), (4, 6)))
    source.polyline(((0, 0), (15, 15), (0, 0)))
    data = source.to_bytes()
    assert render(data, (16, 16), max_geometry_points=0).tobytes() == render(data, (16, 16)).tobytes()


def test_dynamic_pen_body_without_caps_has_bounded_size():
    pen = realize_pen(40)
    segment = StrokeSegment.line((0, 0), (160, 0))
    with GeometryBudget(0).activate():
        assert len(widen_segment(segment, pen, cap_start=False, cap_end=False)) == 4


def test_wide_rectangle_reuses_geometry_within_operation_only():
    def draw(budget):
        context = RasterContext(64, 64, max_geometry_points=budget)
        context.select_object(context.create_pen(0, 12, 0))
        context.rectangle(10, 10, 50, 50)
        return context

    # One realization fits; repeating it within the same drawing call did not.
    limited = draw(25)
    assert limited.image.tobytes() == draw(1000).image.tobytes()
    limited.select_object(limited.create_pen(0, 1, 255))
    limited.set_viewport_origin(1, 1)
    limited.move_to(0, 0)
    limited.line_to(4, 0)
    assert limited.image.getpixel((2, 1)) == (255, 0, 0)
    with pytest.raises(ResourceLimitError):
        draw(0)


def _unculled(monkeypatch):
    """Draw as if the whole of every figure could show: flattened, widened and dashed throughout."""
    from pillow_wmf import geometry, raster_paint, widener

    monkeypatch.setattr(raster_paint.RasterPainter, "_near_surface", lambda self, path, miter=False: path)
    monkeypatch.setattr(widener._Widener, "_beyond", lambda self, vertices: [0] * len(vertices))
    monkeypatch.setattr(widener, "_skipped_periods", lambda *arguments: 0)
    monkeypatch.setattr(geometry, "MAX_CURVE_POINTS", 1 << 30)


def _stretched() -> bytes:
    """A WMF's wide figures on a page that stretches x 32767 times, of which only a little shows."""
    from pathlib import Path

    data = bytearray(
        (Path(__file__).parents[1] / "compatibility/wmf/ellipse-anisotropic-unfilled-wide.wmf").read_bytes()
    )
    offset, end = 18 + 22 * (data[:4] == bytes.fromhex("d7cdc69a")), len(data)
    while offset + 6 <= end:
        size, function = (
            int.from_bytes(data[offset : offset + 4], "little"),
            int.from_bytes(data[offset + 4 : offset + 6], "little"),
        )
        if function == 0x020C:  # SetWindowExt: y, x.
            data[offset + 6 : offset + 10] = (-1).to_bytes(2, "little", signed=True) + (1).to_bytes(2, "little")
        elif function == 0x020E:  # SetViewportExt.
            data[offset + 6 : offset + 10] = (1).to_bytes(2, "little") + (32767).to_bytes(2, "little")
        if not function or size < 3:
            break
        offset += 2 * size
    return bytes(data)


def test_figures_far_beyond_the_picture_cost_what_shows(monkeypatch):
    data = _stretched()
    drawn = render(data, (128, 128), max_geometry_points=50_000)
    with monkeypatch.context() as patched:
        _unculled(patched)
        with pytest.raises(ResourceLimitError):
            render(data, (128, 128), max_geometry_points=50_000)
        assert render(data, (128, 128), max_geometry_points=10**8).tobytes() == drawn.tobytes()


def test_dashes_far_beyond_the_picture_are_skipped(monkeypatch):
    def draw(budget):
        context = RasterContext(16, 16, max_geometry_points=budget)
        context.select_object(context.ext_create_pen(0x10001, 2, 0xFF00FF))
        context.move_to(-200_000, 5)
        context.line_to(30, 9)
        context.line_to(5, -200_000)
        return context.image.tobytes()

    drawn = draw(5_000)
    with monkeypatch.context() as patched:
        _unculled(patched)
        with pytest.raises(ResourceLimitError):
            draw(5_000)
        assert draw(10**8) == drawn


def test_large_curve_is_walked_only_near_the_visible_box():
    from pillow_wmf.geometry import flatten_cubic

    curve = ((0, 0), (40_000_000, 0), (40_000_000, 40_000_000), (0, 40_000_000))
    whole = flatten_cubic(curve)
    near = flatten_cubic(curve, visible=(-100, -100, 2000, 2000))
    assert len(near) < len(whole) // 8
    # Near the box the points are those of the whole walk, in order.
    assert [point for point in whole if max(map(abs, point)) < 4_000_000] == [
        point for point in near if max(map(abs, point)) < 4_000_000
    ]
