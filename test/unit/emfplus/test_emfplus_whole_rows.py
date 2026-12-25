"""Filtering whole rows at once gives the pixels of filtering them one by one."""

import random
from types import SimpleNamespace

import pytest

from pillow_wmf.budget import GeometryBudget
from pillow_wmf.emfplus import sampling
from pillow_wmf.emfplus.constants import WrapMode
from pillow_wmf.emfplus.image_geometry import Extent
from pillow_wmf.emfplus.row_sums import PixelWeights, shifted, weighted, within_alpha
from pillow_wmf.emfplus.sampling import (
    SHARP_CUBIC,
    TENT,
    BicubicSampler,
    BilinearSampler,
    NearestSampler,
    StretchSampler,
    Tiles,
)
from pillow_wmf.emfplus.single import Matrix

PIXEL_BY_PIXEL = 1 << 30


def tiles(numbers, width, height, wrap, opaque=False):
    rows = []
    for _ in range(height):
        alphas = [255 if opaque else numbers.choice((0, 255, numbers.randrange(256))) for _ in range(width)]
        rows.append(b"".join(bytes([*(numbers.randint(0, alpha) for _ in range(3)), alpha]) for alpha in alphas))
    border = b"\0\0\0\0" if numbers.random() < 0.5 else b"\x10\x20\x30\x40"
    return Tiles(SimpleNamespace(width=width, height=height, row=rows.__getitem__), wrap, border)


def both_ways(monkeypatch, draw):
    results = []
    for long_row in (PIXEL_BY_PIXEL, 1):
        monkeypatch.setattr(sampling, "LONG_ROW", long_row)
        results.append(draw())
    return results


@pytest.mark.parametrize("wrap", WrapMode)
@pytest.mark.parametrize("kernel", (TENT, SHARP_CUBIC), ids=("tent", "cubic"))
def test_stretches(monkeypatch, wrap, kernel):
    numbers = random.Random(wrap)
    for _ in range(25):
        width, height = numbers.choice((1, 2, numbers.randint(3, 90))), numbers.randint(1, 9)
        image = tiles(numbers, width, height, wrap, opaque=numbers.random() < 0.3)
        source = Extent(numbers.uniform(-width, 2), numbers.uniform(-2, 2), 1.5 * width, float(height))
        across, down = numbers.choice((-1, 1)), numbers.choice((-1, 1))
        destination = Extent(0.25, 0.0, across * numbers.uniform(1, 200), down * numbers.uniform(1, 12))
        # A clip like a triangle, for the rows to have different ends.
        left, right = sorted((0, int(destination.width)))
        spans = [(y, max(left - 2, -9 - 9 * abs(y)), min(right + 2, 20 + 9 * abs(y))) for y in range(-13, 13)]

        def draw(image=image, source=source, destination=destination, spans=spans):
            sampler = StretchSampler(image, source, destination, kernel)
            return [sampler.span(*span) for span in spans if span[1] < span[2]]

        plain, whole = both_ways(monkeypatch, draw)
        assert whole == plain


@pytest.mark.parametrize("wrap", WrapMode)
@pytest.mark.parametrize("filtered", (BilinearSampler, BicubicSampler))
def test_level_runs(monkeypatch, wrap, filtered):
    numbers = random.Random(wrap)
    for _ in range(25):
        width, height = numbers.choice((1, 2, numbers.randint(3, 60))), numbers.randint(1, 5)
        image = tiles(numbers, width, height, wrap)
        scale = numbers.choice((0.25, 1 / 3, 1.0, numbers.uniform(-2, 2)))
        inverse = Matrix(scale, 0.0, 0.0, 0.3, numbers.uniform(-width, width), numbers.uniform(-2, 2))

        def draw(image=image, inverse=inverse):
            sampler = filtered(image, inverse)
            return [sampler.span(y, -5, 100) for y in range(12)] + [sampler.part(3, -5, 100, 7, 50) for _ in range(2)]

        plain, whole = both_ways(monkeypatch, draw)
        assert whole == plain


@pytest.mark.parametrize("wrap", WrapMode)
def test_copied_runs(monkeypatch, wrap):
    numbers = random.Random(wrap)
    for _ in range(60):
        width, height = numbers.choice((1, 2, numbers.randint(3, 60))), numbers.randint(1, 5)
        image = tiles(numbers, width, height, wrap)
        across = numbers.choice((0.25, 1 / 3, 1.0, 0.0, 20.0, 30000.0, numbers.uniform(-2, 2)))
        turned = numbers.choice((0.0, 0.0, 0.002, -0.01))
        inverse = Matrix(across, turned, 0.0, 0.3, numbers.uniform(-width, width), numbers.uniform(-2, 2))
        sampler = NearestSampler(image, inverse)
        results = []
        for at_least in (PIXEL_BY_PIXEL, 2):
            monkeypatch.setattr(sampling, "LONG_COPY", at_least)
            runs = [sampler.span(y, -5, right) for y in range(12) for right in (-4, -3, 12, 100)]
            results.append(runs + [sampler.part(3, -5, 100, 7, 50), sampler.span(100000, 0, 40)])
        assert results[0] == results[1]


@pytest.mark.parametrize("terms", (1, 2, 5, 64, 65, 200))
def test_sums(terms):
    numbers = random.Random(terms)
    rows = [numbers.randbytes(20) for _ in range(terms)]
    weights = [numbers.randint(-70000, 70000) // terms for _ in rows]
    sums = [sum(weight * row[at] for weight, row in zip(weights, rows, strict=True)) for at in range(20)]
    cut = bytes(min(max(total + 0x8000 >> 16, 0), 255) for total in sums)
    assert shifted(weighted(rows, weights), 16) == cut
    assert shifted(PixelWeights([[weight] * 5 for weight in weights]).total(b"".join(rows)), 16) == cut


def test_colors_within_their_alpha():
    pixels = bytes((9, 200, 40, 40, 255, 0, 7, 255, 3, 2, 1, 0))
    assert within_alpha(pixels) == bytes((9, 40, 40, 40, 255, 0, 7, 255, 0, 0, 0, 0))


@pytest.mark.parametrize("kernel", (TENT, SHARP_CUBIC), ids=("tent", "cubic"))
@pytest.mark.parametrize("width", (sampling.LONG_ROW, 300))
def test_whole_rows_charge_less(monkeypatch, width, kernel):
    long_row, image = sampling.LONG_ROW, tiles(random.Random(1), 40, 8, WrapMode.CLAMP)
    stretch = Extent(0.0, 0.0, 40.0, 8.0), Extent(0.0, 0.0, float(width), 40.0)
    level = [lambda kind=kind: kind(image, Matrix(0.4, dy=0.2)) for kind in (BilinearSampler, BicubicSampler)]
    samplers = (lambda: StretchSampler(image, *stretch, kernel), *level)
    for sampler in samplers:
        charged = []
        for at_least in (PIXEL_BY_PIXEL, long_row):
            monkeypatch.setattr(sampling, "LONG_ROW", at_least)
            budget = GeometryBudget(0, bitmap_work=1 << 40)
            with budget.activate():
                drawn = sampler()
                for y in range(40):
                    drawn.span(y, 0, width)
            charged.append((1 << 40) - budget.bitmap_work)
        assert 0 < charged[1] < charged[0]


def test_copied_runs_charge_less(monkeypatch):
    image, charged = tiles(random.Random(1), 40, 8, WrapMode.CLAMP), []
    for at_least in (PIXEL_BY_PIXEL, sampling.LONG_COPY):
        monkeypatch.setattr(sampling, "LONG_COPY", at_least)
        budget = GeometryBudget(0, bitmap_work=1 << 40)
        with budget.activate():
            NearestSampler(image, Matrix(0.4)).span(1, 0, 100)
        charged.append((1 << 40) - budget.bitmap_work)
    assert 0 < charged[1] < charged[0]
