"""Where the stems of a Chinese, Japanese or Korean letter go together. What whole letters look like is from Windows, in
the sheets that have strokes.otf."""

from itertools import pairwise

import pytest

from pillow_wmf.stem_groups import Counters, Hold, Line, placed
from pillow_wmf.stem_locks import Axis, UsualWidths

UNIT = 0x10000
WIDE = (-1000 * UNIT, 1000 * UNIT)


def fixed(stems):
    return tuple((low * UNIT, (high - low) * UNIT) for low, high in stems)


def rungs(*stems, pixels, named=(), lines=(), limits=WIDE, emf_plus=False):
    """The lines between pixels that the edges of level ``stems`` go to, in an em of so many ``pixels``; None where they
    go the usual way. Masks ``named`` some of them. ``lines`` are those that a letter has, in units."""
    axes = [Axis(round(pixels * UNIT / 1000), emf_plus=emf_plus) for _ in range(2)]
    ways = [(axis, UsualWidths([], 0, axis), None) for axis in axes]
    hold = Hold(fixed(stems), ())
    path = [Counters(fixed(some), ()) for some in named] + [hold]
    path += [Line(*((x * UNIT, y * UNIT) for x, y in line)) for line in lines]
    places = placed(path, ways, 0xF5C, (WIDE, limits))
    if places is None:
        return None
    line = places[hold][1].lines(axes[1].scale)
    return [tuple(round(line(edge * UNIT) / UNIT) for edge in stem) for stem in stems]


EVEN = [(0, 60), (200, 260), (400, 460), (600, 660)]


@pytest.mark.parametrize(("pixels", "named", "alone"), [(13, 2, [1, 2, 2]), (17, 2, [2, 3, 2]), (18, 3, [3, 2, 3])])
def test_gaps_that_a_mask_names_stay_equal(pixels, named, alone):
    def gaps(masks):
        return [after[0] - before[1] for before, after in pairwise(rungs(*EVEN, pixels=pixels, named=masks))]

    assert gaps([EVEN]) == [named] * 3
    assert gaps([]) == alone


def test_a_stem_that_no_mask_names_goes_between_the_others():
    first, last = (0, 60), (200, 260)
    low, middle, high = rungs(first, (90, 150), last, pixels=12)
    assert low[1] <= middle[0] < middle[1] <= high[0]


def test_stems_that_no_mask_names_stay_in_the_box_of_the_font():
    assert rungs((600, 660), pixels=12) == [(7, 8)]
    assert rungs((600, 660), pixels=12, limits=(0, 5 * UNIT)) == [(4, 5)]


def test_masks_that_name_stems_which_overlap_count_only_in_gdi_plus():
    stems = [(0, 60), (200, 280), (260, 320)]
    assert rungs(*stems, pixels=12, named=[stems]) is None
    assert rungs(*stems, pixels=12, named=[stems], emf_plus=True)


@pytest.mark.parametrize("emf_plus", [False, True])
def test_masks_that_name_stems_in_a_circle_end(emf_plus):
    # Hints with stems out of order make a gap lead back to where it came from.
    rungs(*EVEN, pixels=12, named=[EVEN[:2], EVEN[1::-1], EVEN[:2]], emf_plus=emf_plus)


def test_gdi_plus_leaves_letters_without_masks_that_have_no_gaps_or_many_stems():
    def along(stems, far=500):
        return [((0, edge), (far, edge)) for stem in stems for edge in stem]

    assert rungs(*EVEN, pixels=12, lines=along(EVEN), emf_plus=True)
    assert rungs(*EVEN, pixels=12, emf_plus=True) is None
    many = [(50 * number, 50 * number + 20) for number in range(13)]
    assert rungs(*many, pixels=12, lines=along(many), emf_plus=True) is None
    assert rungs(*many, pixels=12, lines=along(many))
