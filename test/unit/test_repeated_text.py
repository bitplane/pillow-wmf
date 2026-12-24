"""Text drawn again and again is worked out once, and comes out as if it were each time."""

from itertools import product
from random import Random

import pytest
from PIL import Image

import pillow_wmf.font
import pillow_wmf.text_realization
from pillow_wmf import FontCollection, FontFace
from pillow_wmf.budget import recall
from pillow_wmf.constants import GM_ADVANCED, GM_COMPATIBLE, MM_ANISOTROPIC, MM_HIMETRIC, MM_ISOTROPIC, MM_TEXT
from pillow_wmf.raster import RasterContext
from pillow_wmf.raster_paint import PLAIN_PIXELS, _smoothed
from pillow_wmf.smoothing import CLEARTYPE_LEVELS, GRAY_LEVELS, smoothed_pixel
from pillow_wmf.wmf.objects import Font

SCALES = (1.0, 0.5, -1.0, 0.01, 3.0, 0.0, 40.0, -0.2)


def change(dc, random):
    """Change something that text may follow from."""
    chosen = random.randrange(8)
    if chosen == 0:
        dc.set_graphics_mode(random.choice((GM_ADVANCED, GM_ADVANCED, GM_COMPATIBLE)))
    elif chosen == 1:
        dc.set_graphics_mode(GM_ADVANCED)
        turn = random.choice(((0, 0), (0, 0), (0.6, -0.6), (0.001, 0)))
        dc.set_world_transform(random.choice(SCALES), *turn, random.choice(SCALES), random.randrange(9), 0)
    elif chosen == 2:
        dc.set_map_mode(random.choice((MM_TEXT, MM_ANISOTROPIC, MM_ISOTROPIC, MM_HIMETRIC)))
    elif chosen == 3:
        dc.set_window_extent(random.choice((100, 300, -100)), random.choice((100, 250, -100, 1)))
    elif chosen == 4:
        dc.set_viewport_extent(random.choice((100, 60, -100)), random.choice((100, 60, -100, 1)))
    elif chosen == 5:
        dc.set_font_xform(*random.choice(((None, None), (1.0, 1.0), (2.0, -1.0), (0.01, 26.0))))
    elif chosen == 6:
        dc.set_layout(random.randrange(2))
    else:
        dc.set_window_origin(random.randrange(9), random.randrange(9))


@pytest.mark.parametrize("seed", range(4))
def test_what_is_known_of_a_font_is_what_the_mapping_gives(monkeypatch, seed):
    known = set()

    def checked(key, make, size):
        found = recall(key, make, size)
        assert found == make()
        known.add(key)
        return found

    for module in (pillow_wmf.font, pillow_wmf.text_realization):
        monkeypatch.setattr(module, "recall", checked)
    random = Random(seed)
    dc = RasterContext(60, 60, fonts=FontCollection([FontFace.bundled_sans()]))
    fonts = [
        dc.create_font(Font(height=height, width=width, escapement=angle, orientation=angle, quality=5))
        for height, width, angle in product((0, -12, 200), (0, 5), (0, 300))
    ]
    for _ in range(150):
        change(dc, random)
        dc.select_object(random.choice(fonts))
        dc.text_out(5, 30, "ab")
    assert {key[0] for key in known} == {"realizes", "size"}


@pytest.mark.parametrize("smoothing", ("cleartype", "gray", "opaque gray"))
@pytest.mark.parametrize("size", ((8, 9), (PLAIN_PIXELS // 32, 33)))
@pytest.mark.parametrize("plain", (True, False))
def test_ink_drawn_at_once_is_that_of_each_pixel(smoothing, size, plain):
    random = Random(1)
    channels, most = (3, CLEARTYPE_LEVELS) if smoothing == "cleartype" else (1, GRAY_LEVELS)
    count = size[0] * size[1]
    # Without ink and full of it more often than by chance.
    levels = b"".join(
        bytes(
            [random.choice((0, most))] * channels
            if random.random() < 0.5
            else random.choices(range(most + 1), k=channels)
        )
        for _ in range(count)
    )
    under = bytes((200, 90, 7)) * count if plain else random.randbytes(3 * count)
    drawn = _smoothed(
        Image.frombytes("RGB" if channels == 3 else "L", size, levels),
        Image.frombytes("RGB", size, under),
        (10, 60, 250),
        smoothing,
    )
    expected = b"".join(
        bytes(smoothed_pixel((10, 60, 250), under[3 * at : 3 * at + 3], levels[channels * at :][:channels], smoothing))
        for at in range(count)
    )
    assert drawn.tobytes() == expected
