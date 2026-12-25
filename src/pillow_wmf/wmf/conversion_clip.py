"""Clips with slanted or round edges in the units of a WMF, which are finer than the pixels that GDI keeps of them."""

from bisect import bisect_right
from collections import OrderedDict

from ..clip import ClipRegion, RegionMask, outline_region
from . import bitmaps, fixed, variable

ROWS = 4  # Of a clip for each pixel.
KEPT = 64  # Clips, for a restored DC has an earlier one again.
MOST = 4000  # Rectangles for a clip, unless its pixels take more.
BOXED = fixed.Rectangle, fixed.Ellipse, fixed.Arc, fixed.Chord, fixed.Pie, fixed.RoundRect
TRANSFERS = fixed.PatBlt, bitmaps.DibBitBlt, bitmaps.DibStretchBlt, bitmaps.StretchDib


class RaggedClip:
    """A clip of many rectangles, of which a WMF needs only those near to what it draws under it."""

    def __init__(self, records):
        self._records = records  # Gives those for a box in units, or for all of the clip if that is None.
        self._box = ()

    def draw(self, record, before, pen_width):
        """Note a drawing that comes after another record."""
        box = _reach(record, before, pen_width)
        if box is None or self._box is None:
            self._box = None
        elif self._box:
            self._box = *map(min, self._box[:2], box[:2]), *map(max, self._box[2:], box[2:])
        else:
            self._box = box

    def close(self):
        """Nothing else is drawn under it."""
        if callable(self._records):  # What this needs of the clip can be large.
            self._records = self._records(near=self._box) if self._box != () else []

    def records(self):
        self.close()
        return self._records


def _reach(record, before, pen_width):
    """The box in which a record draws, or None if that can be anywhere."""
    kind = type(record)
    if kind in (variable.Polygon, variable.Polyline):
        points = record.points
    elif kind is variable.PolyPolygon:
        points = [point for polygon in record.polygons for point in polygon]
    elif kind in BOXED:
        points = (record.left, record.top), (record.right, record.bottom)
    elif kind in TRANSFERS:
        points, pen_width = ((record.x, record.y), (record.x + record.width, record.y + record.height)), 0
    elif kind is fixed.SetPixel:
        points = ((record.x, record.y),)
    elif kind is fixed.LineTo and type(before) in (fixed.MoveTo, fixed.LineTo):
        points = (before.x, before.y), (record.x, record.y)
    else:
        return None
    if not points:
        return None
    (left, right), (top, bottom) = ((min(each), max(each)) for each in zip(*points, strict=True))
    return left - pen_width, top - pen_width, right + pen_width, bottom + pen_width


class FineClips:
    """Follows the clips that paths make in rows of a quarter of a pixel, whose edges are in units of the WMF."""

    def __init__(self, dc):
        self.dc = dc
        self.found = OrderedDict()

    def add(self, before, after, contours, mode, fill_mode=None):
        """Note what a clip becomes by a figure with corners in units of the WMF, filled as the DC does or otherwise."""
        fineness = self.dc.units.fineness
        # A row is as the figure is near its middle.
        places = [[(16 * x, 16 * y * ROWS // fineness - 4) for x, y in contour] for contour in contours]
        region = outline_region(places, fill_mode or self.dc.state.polygon_fill_mode)
        if region is not None:
            self._change(before, after, region, mode)

    def cut(self, before, after, corners, mode):
        """Note what a clip becomes by a box with these corners in units, if it wasn't made of whole pixels before."""
        if id(before) in self.found:
            (left, right), (top, bottom) = map(sorted, zip(*corners, strict=True))
            box = left, self._row(top), right, self._row(bottom)
            self._change(before, after, RegionMask.from_rectangles((box,)), mode)

    def _change(self, before, after, region, mode):
        _, fine = self.found.get(id(before)) or (before, self._scaled(before))
        across, upright = self.dc.units.fineness, ROWS
        left, top, right, bottom = self.dc._bounds
        surface = left * across, top * upright, right * across, bottom * upright
        self.found[id(after)] = after, fine.combine(region, mode, surface)
        if len(self.found) > KEPT:
            self.found.popitem(last=False)

    def _row(self, unit):
        return round(unit * ROWS / self.dc.units.fineness)

    def _scaled(self, clip):
        if clip.mask is None:
            return ClipRegion()
        boxes = (self.dc.clip_units(box) for box in clip.mask.rectangles())
        boxes = ((left, self._row(top), right, self._row(bottom)) for left, top, right, bottom in boxes)
        return ClipRegion(RegionMask.from_rectangles(tuple(boxes)))

    def of(self, clip):
        """What is known of a clip, which ``gaps`` needs."""
        return self.found.get(id(clip))

    def gaps(self, found, region, box, near=None):
        """The rectangles in units that a box is without the clip, which has these pixels, or None for the pixels'.

        They are all of them, or those that touch the box ``near``.
        """
        if found is None or found[0].meta is not None and found[0].meta.rectangle is None:
            return None
        fineness = self.dc.units.fineness
        left, top, right, bottom = box
        fine = found[1].within((left, top * ROWS // fineness - 1, right, bottom * ROWS // fineness + 2))
        if fine.rectangle and region.rectangle:
            return None
        low, first, high, last = near or box
        rows = list(self._rows(_Bands(fine), _Bands(region), (left, max(top, first), right, min(bottom, last))))
        first, last = first // fineness, last // fineness
        pixels = [edges for start, end, edges in region.bands if start <= last and first <= end]
        across = low // fineness, high // fineness + 1
        most = max(MOST, sum(bisect_right(edges, across[1]) - bisect_right(edges, across[0]) + 2 for edges in pixels))
        for close in (4, 2):
            gaps = [
                (start, first, end, last)
                for first, last, edges in _merged(rows, fineness // close, self.dc.units)
                for start, end in zip((left, *edges)[::2], (*edges, right)[::2], strict=True)
                if start < end and start < high and low < end
            ]
            if len(gaps) <= most:
                return gaps
        return None

    def _rows(self, fine, coarse, box):
        """Rows from the top: the first unit, the one after the last, the edges and whether they stand for a pixel's.

        The sixteenth above the middle of a pixel is what a picture of the same size shows of its row. There, the clip
        has to have the pixels that it has in the EMF.
        """
        fineness = self.dc.units.fineness
        sixteenth = max(1, fineness // 16)
        left, top, right, bottom = box
        height = fineness // ROWS
        for row in range(top // height, (bottom - 1) // height + 1):
            edges = _limited(fine.edges(row), left, right)
            pixel, part = divmod(row, ROWS)
            first, last = max(top, row * height), min(bottom, (row + 1) * height)
            if part == ROWS // 2 - 1 and first < last == (row + 1) * height:
                if first < last - sixteenth:
                    yield first, last - sixteenth, edges, None
                yield max(first, last - sixteenth), last, edges, coarse.edges(pixel)
            else:
                yield first, last, edges, None


class _Bands:
    def __init__(self, region):
        self.bands = region.bands
        self.tops = [band[0] for band in region.bands]

    def edges(self, row):
        at = bisect_right(self.tops, row) - 1
        return self.bands[at][2] if at >= 0 and row < self.bands[at][1] else ()


def _limited(edges, left, right):
    """The edges of a row within a box, without the spans that end up empty."""
    found = []
    for start, end in zip(edges[::2], edges[1::2], strict=True):
        start, end = max(start, left), min(end, right)
        if start < end:
            found += start, end
    return tuple(found)


def _merged(rows, tolerance, units):
    """Bands of rows whose edges are no farther than the tolerance from where they are in each."""
    band = None
    for first, last, edges, pixels in rows:
        if pixels is None:
            ranges = [(edge - tolerance, edge + tolerance) for edge in edges]
        else:
            ranges = [units.near_range(edge) for edge in pixels]
            if len(edges) != len(pixels):
                edges = tuple(edge * units.fineness for edge in pixels)
        if band is not None and len(band[2]) == len(ranges):
            shared = [(max(a, c), min(b, d)) for (a, b), (c, d) in zip(band[2], ranges, strict=True)]
            if all(low <= high for low, high in shared):
                band[1:3] = last, shared
                band[3].append((first, last, edges))
                continue
        if band is not None:
            yield _placed(*band)
        band = [first, last, ranges, [(first, last, edges)]]
    if band is not None:
        yield _placed(*band)


def _placed(first, last, ranges, rows):
    """A band with edges in the middle of where they are in its rows, within what they may be."""
    middles = [sum((bottom - top) * edges[at] for top, bottom, edges in rows) for at in range(len(ranges))]
    return (
        first,
        last,
        tuple(
            max(low, min(high, middle // (last - first))) for middle, (low, high) in zip(middles, ranges, strict=True)
        ),
    )
