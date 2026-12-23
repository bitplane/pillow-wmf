"""The roundings with halves away from zero, and where each differs from the others."""

import math
import random
from decimal import ROUND_HALF_UP, Context, Decimal
from fractions import Fraction

import pytest

from pillow_wmf.mapping import round_half_away
from pillow_wmf.numeric import float32, float32_down, half_away, round_away, trunc_div

BELOW_HALF = math.nextafter(0.5, 0)


def values():
    numbers = random.Random(428)
    for _ in range(5000):
        yield numbers.randrange(-(2**20), 2**20) / 2
        yield numbers.uniform(-1, 1) * 2.0 ** numbers.randrange(-10, 40)
        yield float32(numbers.uniform(-1, 1) * 2.0 ** numbers.randrange(-10, 40))
        yield numbers.randrange(-(2**31), 2**31)


def test_all_agree_on_what_a_double_holds_with_its_half():
    exact = Context(prec=100)
    for value in values():
        nearest = int(Decimal(value).quantize(Decimal(1), ROUND_HALF_UP, exact))
        assert half_away(Fraction(value)) == half_away(value) == round_away(value) == round_half_away(value) == nearest


@pytest.mark.parametrize("sign", [1, -1])
def test_only_half_away_keeps_a_fraction_exact(sign):
    for value in (Fraction(BELOW_HALF), Fraction(1, 2) - Fraction(1, 2**80), Fraction(2**60 + 1)):
        assert half_away(sign * value) == sign * int(value)
        assert half_away(sign * float(value)) == round_away(sign * value) == round_half_away(sign * value)
        assert round_away(sign * value) != sign * int(value)


def test_only_round_half_away_takes_what_is_not_finite():
    for value in (math.inf, -math.inf, math.nan):
        assert round_half_away(value) == 0
        with pytest.raises((OverflowError, ValueError)):
            round_away(value)


def test_integer_division_goes_towards_zero():
    assert [trunc_div(value, divisor) for value in (7, -7, 0) for divisor in (2, -2)] == [3, -3, -3, 3, 0, 0]


@pytest.mark.parametrize("value", [Fraction(1, 3), Fraction(-1, 3), Fraction(1, 10), Fraction(-1, 10), 1e-60, -1e-60])
def test_float32_down_is_the_next_value_below(value):
    below, step = float32_down(value), max(2.0**-149, 2.0 ** (math.frexp(value)[1] - 24))
    assert float32(below) == below <= value < below + step


@pytest.mark.parametrize("value", [0, 1, -2.5, 2**-149, -(2**100)])
def test_float32_down_keeps_what_fits(value):
    assert float32_down(value) == value
