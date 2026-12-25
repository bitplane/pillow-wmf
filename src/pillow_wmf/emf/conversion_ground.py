"""What a WMF has drawn before a record that copies a part of it."""

from ..bitmap import RGBBitmap, encode_dib24
from ..wmf.conversion_ground import Ground
from ..wmf.player import Playback
from .recorder_fineness import SCALED

# How many times the largest bitmap all copies may take together. A few bytes ask for each.
COPIED_BITMAPS = 4


class WindowsGround(Ground):
    """The picture of a WMF in its own size, for the records of an EMF, which hold the pixels that they copy.

    ``prepare`` sets the page of a context as the records find it, and ``index``
    is the place of the one that plays.
    """

    def __init__(self, metafile, size, prepare, *, limits, fonts):
        super().__init__(metafile, size, limits=limits, fonts=fonts)
        self.prepare = prepare
        self.index = 0
        self.left = COPIED_BITMAPS * self.limits.max_bitmap_pixels

    def _started(self, context):
        self.prepare(context)
        return Playback(self.metafile, context, limits=self.limits)

    def copied(self, a, fineness=1):
        """The arguments of a copy of the picture itself with a bitmap of what it copies, or None if that isn't known.

        They have ``fineness`` units for each one of the page of the WMF.
        """
        surface = self.before(self.index)
        if surface is None:
            return None
        place, (left, top, across, down) = self._pixels(
            {key: value // fineness for key, value in a.items() if key in SCALED}
        )
        place = {key: value * fineness for key, value in place.items()}
        # What a stretched copy reads beside its source, and always a pixel, as what lies outside the picture is black.
        box = [
            min(max(0, edge), size - 1)
            for edge, size in zip((min(left, left + across) - 1, min(top, top + down) - 1), self.size, strict=True)
        ]
        ends = max(left, left + across) + 2, max(top, top + down) + 2
        box += [min(max(end, near + 1), size) for end, near, size in zip(ends, box, self.size, strict=True)]
        width, height = box[2] - box[0], box[3] - box[1]
        if width * height > self.left:
            return None
        self.left -= width * height
        source = encode_dib24(RGBBitmap(width, height, surface.crop(tuple(box)).tobytes()))
        inside = {"src_x": left - box[0], "src_y": top - box[1], "src_width": across, "src_height": down}
        return a | place | inside | {"source": source}

    def _pixels(self, a):
        """Where a copy draws, and the left, top, width and height of the pixels that it reads."""
        mapping = self.player.backend.mapping
        x, y, width, height = a["src_x"], a["src_y"], a["width"], a["height"]
        if "src_width" in a:
            left, top = mapping.device_point(x, y)
            right, bottom = mapping.device_point(x + a["src_width"], y + a["src_height"])
            return {}, (left, top, right - left, bottom - top)
        # BitBlt puts the edges of both in order, and reads as many pixels as it draws.
        near = mapping.edge_point(a["x"], a["y"])
        far = mapping.edge_point(a["x"] + width, a["y"] + height)
        place = {}
        if far[0] < near[0]:
            x, place["x"], place["width"] = x + width, a["x"] + width, -width
        if far[1] < near[1]:
            y, place["y"], place["height"] = y + height, a["y"] + height, -height
        return place, (*mapping.edge_point(x, y), abs(far[0] - near[0]), abs(far[1] - near[1]))
