"""Four-connected scanline discovery, independent of brush realization."""


def flood_spans(height, seed, eligible_row):
    """Return disjoint (y, left, right) spans; right is exclusive.

    Take whole runs when discovered, then search their vertical neighbours.
    No recursion and no dependence on whether painting changes a pixel.
    ``eligible_row`` must describe the unchanged source surface and clip: it
    gives a row as a new bytearray, 1 where the fill may go, with a 0 after
    the last pixel. The rows also keep where the fill has been.
    """
    rows = {}
    spans = []
    x, y = seed
    pending = [(y, x, x + 1)] if x >= 0 else []
    while pending:
        y, start, end = pending.pop()
        if not 0 <= y < height:
            continue
        if y not in rows:
            rows[y] = eligible_row(y)
        row = rows[y]
        while (found := row.find(1, start, end)) >= 0:
            left, right = row.rfind(0, 0, found) + 1, row.find(0, found)
            row[left:right] = bytes(right - left)
            spans.append((y, left, right))
            pending += (y - 1, left, right), (y + 1, left, right)
            start = right
    return spans
