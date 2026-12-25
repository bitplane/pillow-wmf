"""Row-run polygon coverage is exactly the per-pixel ``contains`` predicate."""

import random
import tracemalloc

import pytest

from pillow_wmf import RasterContext
from pillow_wmf.geometry import contains, coverage_bands, coverage_box, coverage_spans


def _pixels(polygons, bounds, fill_mode):
    pixels = []
    for y, start, end in coverage_spans(polygons, *bounds, fill_mode=fill_mode):
        pixels.extend((x, y) for x in range(start, end))
    return pixels


def _reference(polygons, bounds, fill_mode):
    left, top, right, bottom = bounds
    return [
        (x, y) for y in range(top, bottom) for x in range(left, right) if contains(polygons, x, y, fill_mode=fill_mode)
    ]


@pytest.mark.parametrize("seed", range(40))
def test_spans_match_per_pixel_predicate(seed):
    generator = random.Random(seed)
    size = generator.choice((16, 24))
    polygons = tuple(
        [(generator.randint(-64, size * 16 + 64), generator.randint(-64, size * 16 + 64)) for _ in range(count)]
        for count in (generator.randint(1, 9) for _ in range(generator.randint(1, 3)))
    )
    bounds = (generator.randint(-2, 6), generator.randint(-2, 6), size, size)
    for fill_mode in (1, 2):
        assert _pixels(polygons, bounds, fill_mode) == _reference(polygons, bounds, fill_mode)


@pytest.mark.parametrize("seed", range(20))
def test_spans_of_upright_edges_match_per_pixel_predicate(seed):
    # Rows between the ends of such edges are alike. A slanted edge beside them changes that.
    generator = random.Random(seed)

    def place():
        return generator.randint(-64, 24 * 16)

    polygons = []
    for _ in range(generator.randint(1, 4)):
        (left, right), (top, bottom) = sorted((place(), place())), sorted((place(), place()))
        polygons.append([(left, top), (right, top), (right, bottom), (left, bottom)][:: generator.choice((1, -1))])
    if seed % 2:
        polygons.append([(place(), place()) for _ in range(3)])
    bounds = (generator.randint(0, 6), generator.randint(0, 6), 20, 20)
    for fill_mode in (1, 2):
        assert _pixels(tuple(polygons), bounds, fill_mode) == _reference(polygons, bounds, fill_mode)


@pytest.mark.parametrize(
    "polygon",
    [
        # Vertices and edges exactly on sample rows and columns.
        [(0, 0), (64, 0), (64, 64), (0, 64)],
        [(16, 0), (48, 32), (16, 64), (-16, 32)],
        # Collinear, repeated and horizontal edges.
        [(0, 0), (32, 0), (32, 0), (64, 0), (64, 48), (32, 48), (0, 48)],
        # Self-intersecting figure whose fill modes differ.
        [(0, 0), (96, 0), (96, 96), (32, 96), (32, 32), (64, 32), (64, 64), (0, 64)],
        # Degenerate figures.
        [(8, 8)],
        [(0, 0), (80, 80)],
        [],
    ],
)
def test_spans_match_boundary_cases(polygon):
    bounds = (0, 0, 8, 8)
    for fill_mode in (1, 2):
        assert _pixels((polygon,), bounds, fill_mode) == _reference((polygon,), bounds, fill_mode)


def test_spans_are_ordered_merged_and_bounded():
    # Two overlapping same-direction squares: nonzero winding merges them.
    polygons = ([(0, 0), (64, 0), (64, 64), (0, 64)], [(48, 0), (160, 0), (160, 64), (48, 64)])
    assert list(coverage_spans(polygons, 2, 0, 8, 12, fill_mode=2)) == [(y, 2, 8) for y in range(4)]
    # Alternate mode leaves the overlap as a hole between two runs.
    assert list(coverage_spans(polygons, 0, 0, 12, 1)) == [(0, 0, 3), (0, 4, 10)]
    assert list(coverage_spans(polygons, 8, 0, 8, 12)) == []


def test_large_fill_does_not_materialize_pixel_sets():
    # Fill coverage is held as row runs, not one Python tuple per pixel.
    context = RasterContext(512, 512, trace_calls=False)
    tracemalloc.start()
    try:
        context.rectangle(0, 0, 512, 512)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert context.image.getpixel((256, 256)) == (255, 255, 255)
    assert context.image.getpixel((0, 0)) == (0, 0, 0)
    assert peak < 4 * 1024 * 1024


@pytest.mark.parametrize("fill_mode", [1, 2])
def test_the_box_of_a_polygon_is_that_of_its_spans(fill_mode):
    generator = random.Random(fill_mode)
    for _ in range(600):
        size = generator.choice((3, 20, 200, 1000))
        polygons = tuple(
            tuple(
                tuple(generator.randint(-16 * size, 16 * size) for _ in range(2))
                for _ in range(generator.randint(1, 7))
            )
            for _ in range(generator.randint(0, 3))
        )
        spans = list(coverage_spans(polygons, -size, -size, size + 1, size + 1, fill_mode=fill_mode))
        rows, starts, ends = zip(*spans, strict=True) if spans else ((0, -1), (0,), (0,))
        box = min(starts), min(rows), max(ends), max(rows) + 1
        if not spans:
            box = 0, 0, 0, 0
        area = sum(end - start for _, start, end in spans)
        assert coverage_box(polygons, fill_mode=fill_mode) == (box, area)


def test_the_box_of_a_polygon_with_very_many_rows_is_measured_at_once():
    edge = 1 << 26
    triangle = ((0, -16 * edge), (32 * edge, 16 * edge), (-32 * edge, 16 * edge))
    box, area = coverage_box((triangle,))
    assert box == (1 - 2 * edge, 1 - edge, 2 * edge - 1, edge)
    assert area == 4 * edge**2 - 2 * edge


@pytest.mark.parametrize("fill_mode", [1, 2])
@pytest.mark.parametrize("counts", [(0, 0), (1, -1), (2, -2), (1, 0), (0, 1), (3, -3), (2, 1)])
def test_figures_that_count_more_than_once_or_not_at_all(counts, fill_mode):
    figures = (((0, 0), (160, 0), (160, 160), (0, 160)), ((80, 80), (240, 80), (240, 240), (80, 240)))
    bounds = 0, 0, 16, 16
    found = {
        (x, y)
        for y, start, end in coverage_spans(figures, *bounds, fill_mode=fill_mode, counts=counts)
        for x in range(start, end)
    }
    expected = set()
    for y in range(16):
        for x in range(16):
            winding = sum(
                count for figure, count in zip(figures, counts, strict=True) if contains((figure,), x, y, fill_mode=2)
            )
            if winding if fill_mode == 2 else winding % 2:
                expected.add((x, y))
    assert found == expected


@pytest.mark.parametrize("seed", range(20))
def test_bands_have_the_rows_of_the_spans(seed):
    generator = random.Random(seed)
    slopes = generator.choice((3, 40, 400))
    polygons = []
    for _ in range(generator.randint(1, 3)):
        x, y = generator.randint(-90, 400), generator.randint(-900, 900)
        polygons.append([(x + generator.randint(0, slopes), y + generator.randint(0, 900)) for _ in range(4)])
    bounds = -9, -60, 24, 120
    for fill_mode in (1, 2):
        bands = coverage_bands(polygons, *bounds, fill_mode=fill_mode)
        rows = [(y, *run) for top, bottom, runs in bands for y in range(top, bottom) for run in runs]
        assert rows == coverage_spans(polygons, *bounds, fill_mode=fill_mode)


def test_rows_without_a_change_are_one_band():
    far = 16 * 5_000_000
    corner = [(-far, -far), (32, -far), (32, 48), (far, 48), (far, far), (-far, far)]
    last = [(0, 2 * far), (1600, 2 * far), (1600, 2 * far + 16)]
    limits = -(1 << 30), -(1 << 30), 1 << 30, 1 << 30
    bands = [band for band in coverage_bands([corner, last], *limits) if band[2]]
    assert bands == [
        (-5_000_000, 3, [(-5_000_000, 2)]),
        (3, 5_000_000, [(-5_000_000, 5_000_000)]),
        (10_000_000, 10_000_001, [(0, 100)]),
    ]
