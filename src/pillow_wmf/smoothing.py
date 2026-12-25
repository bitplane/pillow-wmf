"""GDI's smoothed TrueType ink: ClearType and grayscale glyph masks, and how they blend with the device.

ClearType
    The font driver scans the outline six times a pixel across, at each
    sample's centre. Each pixel's three subpixels, red, green and blue from the
    left, take two samples each. A subpixel's level, 0 to 6, adds the samples of
    it and of the subpixels either side of it (the box filter), and the glyph
    widens by a pixel either side to hold what spreads past it.

    Down, it scans once a pixel, so that a row is in or out as a monochrome
    one is, or, where it smooths ClearType vertically, five times. Then each
    row of samples is filtered across as above, and a pixel's level of each
    channel is the sum of its five rows' levels, weighted 4, 9, 10, 9 and 4 from
    the top, over 36, rounded half up. Of the levels that filtering across can
    give, the pixel takes those nearest these (by the sum of the squares of
    their differences), the least, red first, where two are as near.

    Each channel then blends on its own, in a gamma of 1.2: the destination and
    the text colour go through ``round(255 * (c / 255) ** 1.2)``, mix by
    ``level / 6`` in 20-bit fixed point, rounded, and come back through the
    inverse curve. A pixel whose three levels are 0 keeps the destination, and
    one whose three are 6 takes the text colour.

    Simulated bold along the device axes widens the ink pixel by pixel after
    sampling, from each pixel's three subpixel counts: a pixel more than the
    bold's strength along the glyph's x axis and the strength along its y,
    whichever ways those lie on the device (upright, right and up). Rightward
    ``across`` pixels: a pixel that is blank takes the nearest inked one up to
    that far to its left, and one with two inked among itself and those
    becomes full (two samples in every subpixel). Then upward ``down`` rows: a
    blank pixel takes the nearest inked one below it within that, and an
    inked one the greater of itself and that one (red first, then green, then
    blue). Where ``down`` is 2 or more, a pixel neither blank nor full whose
    four neighbours are inked becomes full. Leftward and downward the same
    holds mirrored. Taking five rows of samples a pixel, each row of samples
    is smeared so before the rows are weighed: ``down`` counts rows of samples.

    A string's glyphs are combined before they blend: where two glyphs both
    have ink in a pixel, each channel's levels add, up to 6, and the pixel
    takes the nearest levels the filter can give, as above.

Grayscale (ANTIALIASED_QUALITY)
    The driver scans the outline four times a pixel each way, again at the
    samples' centres. A pixel's count of samples, 0 to 16, is one more than its
    level of 0 to 15, except that none and one are both 0. Level 0 keeps the
    destination and 15 takes the text colour; in between, each channel moves
    from the destination toward the text colour by GDI's 16.16 weight for the
    level, one table where it brightens and another where it darkens, and the
    sum truncates. In a run that paints its own background the channels blend
    in a gamma instead (see ``opaque_gray_channel``). Simulated bold along the device axes adds the counts, up to
    16, of the pixels that it reaches from: across, then down. Where glyphs of a string overlap, their levels' bits are
    ORed before they blend. Of PostScript outlines a count is its own level, up to 15, and more than that where the
    font's stems are thinner than a pixel.
"""

from collections import defaultdict
from functools import cache, lru_cache
from itertools import product

CLEARTYPE_SAMPLES = 6
# Rows of samples a pixel where ClearType smooths vertically, and their weights from the top.
CLEARTYPE_ROWS = 5
_ROW_WEIGHTS = (4, 9, 10, 9, 4)
GRAY_SAMPLES = 4
CLEARTYPE_LEVELS = 6
GRAY_LEVELS = 15
CLEARTYPE_GAMMA = 1.2
OPAQUE_GRAY_GAMMA = 2.3534

# 16.16 weights of the text colour at each gray level: where it is the brighter, and where it is the darker.
_BRIGHTENING = (
    0,
    26846,
    31949,
    36148,
    39781,
    43019,
    45961,
    48672,
    51196,
    53564,
    55800,
    57923,
    59948,
    61885,
    63745,
    65536,
)
_DARKENING = (0, 3650, 5587, 7612, 9735, 11971, 14339, 16863, 19574, 22516, 25754, 29387, 33586, 38689, 45597, 65536)


def _filtered(left, here, right):
    """The box filter's levels of a pixel from its subpixels' samples and its neighbours'."""
    return left[2] + here[0] + here[1], sum(here), here[1] + here[2] + right[0]


@cache
def _filtered_levels():
    """The levels filtering across gives, least first."""
    return sorted(
        {_filtered(left, here, right) for left, here, right in product(product(range(3), repeat=3), repeat=3)}
    )


@cache
def nearest_levels(levels: bytes) -> bytes:
    """The nearest of those to a pixel's three levels."""
    red, green, blue = levels
    _, *kept = min([((r - red) ** 2 + (g - green) ** 2 + (b - blue) ** 2, r, g, b) for r, g, b in _filtered_levels()])
    return bytes(kept)


def _joint_box(glyphs):
    left = min(glyph[0] for glyph in glyphs)
    top = min(glyph[1] for glyph in glyphs)
    width = max(glyph[0] + glyph[2][0] for glyph in glyphs) - left
    height = max(glyph[1] + glyph[2][1] for glyph in glyphs) - top
    return left, top, width, height


def combined_gray(glyphs):
    """As ``combined_cleartype``, of grayscale glyphs."""
    glyphs = [glyph for glyph in glyphs if glyph[2][0] and glyph[2][1]]
    left, top, width, height = _joint_box(glyphs)
    out = bytearray(width * height)
    for x0, y0, (w, h), levels in glyphs:
        for row in range(h):
            at = (y0 - top + row) * width + x0 - left
            both = int.from_bytes(out[at : at + w]) | int.from_bytes(levels[row * w : (row + 1) * w])
            out[at : at + w] = both.to_bytes(w)
    return left, top, (width, height), bytes(out)


def combined_cleartype(glyphs):
    """One ClearType glyph of the string from (left, top, (width, height), levels) of its glyphs; see the module."""
    glyphs = [glyph for glyph in glyphs if glyph[2][0] and glyph[2][1]]
    left, top, width, height = _joint_box(glyphs)
    out = bytearray(3 * width * height)
    for x0, y0, (w, h), levels in glyphs:
        for row in range(h):
            at = 3 * ((y0 - top + row) * width + x0 - left)
            new = levels[3 * row * w : 3 * (row + 1) * w]
            old = out[at : at + 3 * w]
            # Where nothing is drawn yet the glyph's row is copied; only where both have ink do levels add.
            merged = bytearray(new)
            for here in range((len(old) - len(old.lstrip(b"\0"))) // 3 * 3, len(old.rstrip(b"\0")), 3):
                under, over = old[here : here + 3], new[here : here + 3]
                if not any(over):
                    merged[here : here + 3] = under
                elif any(under):
                    total = bytes(min(a + b, CLEARTYPE_LEVELS) for a, b in zip(under, over, strict=True))
                    merged[here : here + 3] = nearest_levels(total)
            out[at : at + 3 * w] = merged
    return left, top, (width, height), bytes(out)


# Each weighed sum of five rows' levels over the weights, rounded half up.
_ROUNDED = bytes((value + sum(_ROW_WEIGHTS) // 2) // sum(_ROW_WEIGHTS) for value in range(256))


def filterable(levels):
    """A row of levels, three a pixel, with each pixel's the nearest the filter can give."""
    return b"".join([nearest_levels(levels[at : at + 3]) for at in range(0, len(levels), 3)])


def _add_run(counts, start, stop, width):
    """Add a run of samples, ``start`` to before ``stop``, to ``counts`` of each ``width`` samples."""
    first, last = start // width, (stop - 1) // width
    if first == last:
        counts[first] += stop - start
        return
    counts[first] += (first + 1) * width - start
    counts[last] += stop - last * width
    counts[first + 1 : last] = [count + width for count in counts[first + 1 : last]]


def _box(rows, width, channels):
    """The rows of levels, ``channels`` a pixel, cut to the pixels that hold ink: their size, offset and bytes."""
    rows = {y: bytes(row) for y, row in rows.items()}
    inked = {}
    for y, row in rows.items():
        if stripped := row.lstrip(b"\0"):
            inked[y] = ((len(row) - len(stripped)) // channels, (len(row.rstrip(b"\0")) - 1) // channels + 1)
    if not inked:
        return (0, 0), (0, 0), b""
    left, right = min(xs[0] for xs in inked.values()), max(xs[1] for xs in inked.values())
    top, bottom = min(inked), max(inked) + 1
    empty = bytes(channels * (right - left))
    pixels = b"".join(rows[y][channels * left : channels * right] if y in inked else empty for y in range(top, bottom))
    return (right - left, bottom - top), (left, top), pixels


def cleartype_levels(runs, rows=1, bold=(0, 0), window=None) -> tuple[tuple[int, int], tuple[int, int], bytes]:
    """A ClearType glyph from the runs of samples an outline covers, as (row, start, stop) with six columns and
    ``rows`` rows a pixel: its size, the offset of its first pixel and its levels, three a pixel, from the top row
    down. ``bold`` is how many pixels simulated bold smears it right and down (left and up if negative). See the
    module.

    A ``window`` of (first column, column after the last, reach) keeps only the subpixel counts in those columns,
    before they are filtered, so that ink filtered from the last spreads a pixel past it; or none if counts lie
    more than ``reach`` columns beyond either."""
    runs = list(runs)
    if not runs:
        return (0, 0), (0, 0), b""
    first = min(start for _, start, _ in runs) // CLEARTYPE_SAMPLES - 1 - max(0, -bold[0])
    width = (max(stop for _, _, stop in runs) - 1) // CLEARTYPE_SAMPLES + 2 + max(0, bold[0]) - first
    base = first * CLEARTYPE_SAMPLES
    counts = defaultdict(lambda: bytearray(3 * width))
    for row, start, stop in runs:
        # A subpixel has two samples, and no two runs of a row share one.
        (at, odd), (end, more) = divmod(start - base, 2), divmod(stop - base, 2)
        line = counts[row]
        if odd:
            line[at] += 1
            at += 1
        if more:
            line[end] += 1
        if at < end:
            line[at:end] = b"\2" * (end - at)
    if any(bold):
        counts = _bolder(counts, width, *bold)
    if window is not None and not (counts := _windowed(counts, 3, first, *window)):
        return (0, 0), (0, 0), b""
    # Each subpixel's level is its samples and the subpixels' either side of it. A row is one number, a byte a
    # subpixel, so that the filter and the weighing of rows are sums of whole rows; no byte passes 216.
    whole = (1 << 24 * width) - 1
    filtered = {}
    for row, line in counts.items():
        line = int.from_bytes(line)
        filtered[row] = line + (line << 8 & whole) + (line >> 8)
    if rows > 1:
        sums = defaultdict(int)
        for row, line in filtered.items():
            sums[row // rows] += _ROW_WEIGHTS[row % rows] * line
        filtered = {row: filterable(total.to_bytes(3 * width).translate(_ROUNDED)) for row, total in sums.items()}
    else:
        filtered = {row: line.to_bytes(3 * width) for row, line in filtered.items()}
    (size, (left, top), pixels) = _box(filtered, width, 3)
    return size, (left + first, top), pixels


def _windowed(counts, parts, first, start, end, reach):
    """Rows of counts, ``parts`` a column, from the column ``first`` with only those from ``start`` to before
    ``end``; none if any lie more than ``reach`` columns beyond either."""
    counts = {row: bytes(line) for row, line in counts.items()}
    size = len(next(iter(counts.values())))
    lines = [line for line in counts.values() if any(line)]
    if not lines:
        return counts
    before = size - max(len(line.lstrip(b"\0")) for line in lines)
    last = max(len(line.rstrip(b"\0")) for line in lines) - 1
    if start - (first + before // parts) > reach or first + last // parts + 1 - end > reach:
        return {}
    low, high = (min(max(parts * (column - first), 0), size) for column in (start, end))
    return {row: bytes(low) + line[low:high] + bytes(size - max(low, high)) for row, line in counts.items()}


def _smeared_across(line, reach):
    """A row of pixels each of which takes the nearest inked one up to ``reach`` to its left if blank, or becomes full
    with another inked among them."""
    smeared = []
    for column, value in enumerate(line):
        for left in line[max(0, column - reach) : column][::-1]:
            if left:
                if value:
                    value = _FULL
                    break
                value = left
        smeared.append(value)
    return smeared


def _smeared_up(pixels, width, reach):
    """Rows of pixels, by row, each of which takes the nearest inked one up to ``reach`` below it if blank, or the
    greater of the two if inked; reaching 2 or more, a partly inked pixel inked on all four sides becomes full."""
    blank = [0] * width
    smeared = {}
    for row in range(min(pixels) - reach, max(pixels) + 1):
        line = list(pixels.get(row, blank))
        for column, value in enumerate(line):
            for below in range(row + 1, row + reach + 1):
                if under := pixels.get(below, blank)[column]:
                    if value:
                        value = max(value, under)
                        break
                    value = under
            line[column] = value
        smeared[row] = line
    if reach > 1:
        for row, line in smeared.items():
            above, below = smeared.get(row - 1), smeared.get(row + 1)
            if above is None or below is None:
                continue
            for column in range(1, width - 1):
                if (
                    0 < line[column] < _FULL
                    and line[column - 1]
                    and line[column + 1]
                    and above[column]
                    and below[column]
                ):
                    line[column] = _FULL
    return smeared


# A pixel's three subpixel counts as one number, red the most significant, and a full pixel's.
_FULL = 0x2A


def _bolder(counts, width, across, down):
    """Rows of subpixel counts smeared by simulated bold, ``across`` pixels right (left if negative) and ``down``
    rows (up if negative): see the module."""
    pixels = {
        row: [line[at] << 4 | line[at + 1] << 2 | line[at + 2] for at in range(0, 3 * width, 3)]
        for row, line in counts.items()
    }
    if across:
        flip = across < 0
        for row, line in pixels.items():
            pixels[row] = _smeared_across(line[::-1], -across)[::-1] if flip else _smeared_across(line, across)
    if down and pixels:
        if down > 0:
            pixels = {-row: line for row, line in pixels.items()}
        pixels = _smeared_up(pixels, width, abs(down))
        if down > 0:
            pixels = {-row: line for row, line in pixels.items()}
    return {
        row: [part for value in line for part in (value >> 4, value >> 2 & 3, value & 3)]
        for row, line in pixels.items()
        if any(line)
    }


def _added(lines, reach):
    """Rows of counts, each added to those of as many rows after as ``reach`` (before if negative), up to a full pixel."""
    blank = [0] * len(next(iter(lines.values())))
    shifts = range(min(reach, 0), max(reach, 0) + 1)
    return {
        row: [
            min(sum(counts), GRAY_SAMPLES**2)
            for counts in zip(*(lines.get(row - n, blank) for n in shifts), strict=True)
        ]
        for row in range(min(lines) + shifts[0], max(lines) + shifts[-1] + 1)
    }


def gray_levels(runs, bold=(0, 0), window=None, covering=None) -> tuple[tuple[int, int], tuple[int, int], bytes]:
    """A grayscale glyph from the runs of samples an outline covers, as (row, start, stop) with four columns and
    four rows a pixel: its size, the offset of its first pixel and its levels, a byte a pixel. ``bold`` is how many
    pixels simulated bold smears it right and down (left and up if negative). It is cut to a ``window`` of columns as
    ``cleartype_levels`` cuts them. ``covering`` is ``covering_samples`` for PostScript outlines. See the module."""
    runs = list(runs)
    if not runs:
        return (0, 0), (0, 0), b""
    across, down = bold
    first = min(start for _, start, _ in runs) // GRAY_SAMPLES + min(across, 0)
    width = (max(stop for _, _, stop in runs) - 1) // GRAY_SAMPLES + 1 + max(across, 0) - first
    base = first * GRAY_SAMPLES
    counts = defaultdict(lambda: [0] * width)
    for row, start, stop in runs:
        _add_run(counts[row // GRAY_SAMPLES], start - base, stop - base, GRAY_SAMPLES)
    if across:
        columns = _added(dict(enumerate(zip(*counts.values(), strict=True))), across)
        lines = map(list, zip(*(columns[column] for column in range(width)), strict=True))
        counts = dict(zip(counts, lines, strict=True))
    if down:
        counts = _added(counts, down)
    if window is not None and not (counts := _windowed(counts, 1, first, *window)):
        return (0, 0), (0, 0), b""
    # A pixel that one sample covers is in the glyph's bitmap, at level 0: hold each count until the box is cut.
    size, (left, top), held = _box(counts, width, 1)
    if covering is None:
        levels = (max(count - 1, 0) for count in held)
    else:
        levels = (min((32 * count + covering) // (2 * covering), GRAY_LEVELS) for count in held)
    return size, (left + first, top), bytes(levels)


def smeared_samples(runs, pixels, window=None):
    """``runs`` as ``gray_levels`` takes them, each reaching so many ``pixels`` further right once they are cut to the
    ``window`` of columns: simulated bold of PostScript outlines."""
    if window is not None and runs:
        start, end, reach = window
        first, last = min(start for _, start, _ in runs), max(stop for *_, stop in runs)
        if start - first // GRAY_SAMPLES > reach or (last - 1) // GRAY_SAMPLES + 1 - end > reach:
            return []
        runs = [(row, max(a, GRAY_SAMPLES * start), min(b, GRAY_SAMPLES * end)) for row, a, b in runs]
    smeared = []
    for row, start, stop in sorted(run for run in runs if run[1] < run[2]):
        stop += GRAY_SAMPLES * pixels
        if smeared and smeared[-1][0] == row and smeared[-1][2] >= start:
            start = smeared.pop()[1]
        smeared.append((row, start, stop))
    return smeared


@lru_cache(maxsize=2)
def _curves(gamma=CLEARTYPE_GAMMA):
    encode = tuple(int(255 * (value / 255) ** gamma + 0.5) for value in range(256))
    decode = tuple(int(255 * (value / 255) ** (1 / gamma) + 0.5) for value in range(256))
    return encode, decode


# The text colour's share of each ClearType level, in 20-bit fixed point.
_CLEARTYPE_WEIGHTS = tuple(round((level << 20) / CLEARTYPE_LEVELS) for level in range(CLEARTYPE_LEVELS + 1))


def cleartype_channel(foreground: int, background: int, level: int) -> int:
    """One channel of a ClearType pixel whose levels are neither all 0 nor all 6; see the module."""
    encode, decode = _curves()
    under = encode[background]
    return decode[under + (((encode[foreground] - under) * _CLEARTYPE_WEIGHTS[level] + (1 << 19)) >> 20)]


def cleartype_pixel(foreground, background, levels):
    """A ClearType pixel: (r, g, b) text colour over the destination's, by the pixel's three levels."""
    if not any(levels):
        return tuple(background)
    if all(level == CLEARTYPE_LEVELS for level in levels):
        return tuple(foreground)
    return tuple(map(cleartype_channel, foreground, background, levels))


def gray_channel(foreground: int, background: int, level: int) -> int:
    """One channel of a grayscale pixel; see the module."""
    weights = _BRIGHTENING if foreground >= background else _DARKENING
    return ((background << 16) + (foreground - background) * weights[level]) >> 16


@lru_cache(maxsize=1)
def _opaque_gray_tables() -> tuple[tuple[int, ...], tuple[int, ...]]:
    """The curve of ``opaque_gray_channel`` and its inverse.

    Where black or white meet the other, the inverse has what the weights of
    text over a destination give.
    """
    curve = tuple(round(255 * (value / 255) ** OPAQUE_GRAY_GAMMA) for value in range(256))
    inverse = [round(255 * (value / 255) ** (1 / OPAQUE_GRAY_GAMMA)) for value in range(256)]
    for level in range(1, GRAY_LEVELS):
        inverse[255 * (level + 1) >> 4] = gray_channel(255, 0, level)
    return curve, tuple(inverse)


def opaque_gray_channel(foreground: int, background: int, level: int) -> int:
    """One channel of a grayscale pixel in a run that paints its own background: a mix by samples of 16, in a gamma."""
    if level in (0, GRAY_LEVELS):
        return foreground if level else background
    curve, inverse = _opaque_gray_tables()
    samples = level + 1
    return inverse[curve[background] * (16 - samples) + curve[foreground] * samples >> 4]


def gray_pixel(foreground, background, level, channel=gray_channel):
    """A grayscale pixel: (r, g, b) text colour over the destination's, by the pixel's level."""
    if not level:
        return tuple(background)
    if level == GRAY_LEVELS:
        return tuple(foreground)
    return tuple(channel(f, b, level) for f, b in zip(foreground, background, strict=True))


_CHANNELS = {"cleartype": cleartype_channel, "gray": gray_channel, "opaque gray": opaque_gray_channel}


def smoothed_pixel(foreground, background, levels, smoothing: str):
    """A pixel of ``smoothing`` ink, "cleartype", "gray" or "opaque gray", with its levels (three or one)."""
    if smoothing == "cleartype":
        return cleartype_pixel(foreground, background, levels)
    return gray_pixel(foreground, background, levels[0], _CHANNELS[smoothing])


@lru_cache(maxsize=64)
def channel_tables(foreground: int, smoothing: str) -> tuple[tuple[int, ...], ...]:
    """For each level, one channel's blend over each destination value, with text of value ``foreground``."""
    blend, top = _CHANNELS[smoothing], CLEARTYPE_LEVELS if smoothing == "cleartype" else GRAY_LEVELS
    return tuple(tuple(blend(foreground, value, level) for value in range(256)) for level in range(top + 1))
