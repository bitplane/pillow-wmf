import random

import pytest

from pillow_wmf.dib_rle import decode_rle, encode_rle


@pytest.mark.parametrize("depth", (4, 8))
@pytest.mark.parametrize("width", (1, 2, 3, 7, 30, 254, 255, 256, 600))
def test_encoded_rows_decode_to_the_same_pixels(depth, width):
    pick = random.Random(width)
    colors = 1 << depth
    for _ in range(40):
        rows = []
        for _ in range(pick.randint(1, 4)):
            row = []
            while len(row) < width:
                count, one, other = pick.choice((1, 2, 3, 5, 8, 20, 300)), *pick.choices(range(colors), k=2)
                row += pick.choice(([one] * count, [one, other] * count, pick.choices(range(colors), k=count)))
            rows.append(row[:width])
        pixels = decode_rle(encode_rle(rows, depth, 1 << 20), width, len(rows), depth)
        pixels = pixels[0] if isinstance(pixels, tuple) else pixels
        assert bytes(pixels) == b"".join(map(bytes, rows))


def test_rows_that_need_too_many_bytes_have_no_runs():
    assert encode_rle([[1] * 200], 8, 100)
    assert encode_rle([list(range(200))], 8, 100) is None
