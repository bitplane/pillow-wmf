"""What an EMF has drawn before a record, for pictures of what mixes its colours with those below."""

from PIL import Image

from ..binary import ResourceLimitError
from ..emf.player import Playback
from ..playback import PlaybackError
from ..raster import RasterContext


class Ground:
    """The picture on white paper, played in step with the records that ask for it, and not at all if none does."""

    def __init__(self, metafile, transform, box, target):
        self.metafile = metafile
        self.box = box
        self.transform = transform
        self.target = target
        self.player = None
        self.records = enumerate(metafile.records)
        self.next = 0
        self.lost = (box[2] - box[0]) * (box[3] - box[1]) > target.max_bitmap_pixels

    def before(self, index):
        """The picture's surface as the record finds it, or None if it isn't known."""
        if self.lost or index < self.next:
            return None
        try:
            if self.player is None:
                self._start()
            while self.next < index:
                self.player.play_record(*next(self.records))
                self.next += 1
        except (ResourceLimitError, PlaybackError):
            self.lost = True
            return None
        return self.player.backend.surface

    def _start(self):
        left, top, right, bottom = self.box
        context = RasterContext(right - left, bottom - top, limits=self.target.limits, fonts=self.target.fonts)
        self.player = Playback(self.metafile, context)
        *scales, x, y = self.transform
        self.player.transform.fit = self.player.transform.device = (*scales, x - left, y - top)
        self.player.begin()


def is_even(ground, box, page):
    """Whether what a box of the page shows of a surface has a single colour."""
    near, far = map(max, box[:2], page[:2]), map(min, box[2:], page[2:])
    part = ground.crop(tuple(edge - page[n % 2] for n, edge in enumerate((*near, *far))))
    return part.getcolors(1) is not None


def sampled(ground, box, page, width, height):
    """A picture that lies in a box of the page, with the colour of a surface in the middle of each pixel."""
    left, top, right, bottom = box
    x, y = left - page[0], top - page[1]
    across, down = (right - left) / width, (bottom - top) / height
    # What is outside the page doesn't matter, as it isn't shown.
    return ground.image.transform((width, height), Image.Transform.AFFINE, (across, 0, x, 0, down, y))


def mixed(dark, light, final, size):
    """The 0xAARRGGBB pixels of what is drawn on black and on white paper, opaque or clear if they are known to be.

    The ``final`` pixels are those on the ground. Without them, the colours are those before they are mixed.
    """
    width, height = size
    pixels = []
    for at in range(0, 3 * width * height, 3):
        colors = dark[at : at + 3]
        alpha = 255 - max(white - black for white, black in zip(light[at : at + 3], colors, strict=True))
        if not alpha:
            pixels.append(0)
            continue
        if final is None:
            red, green, blue = (min((color * 255 + alpha // 2) // alpha, 255) for color in colors)
        else:
            alpha, (red, green, blue) = 255, final[at : at + 3]
        pixels.append(alpha << 24 | red << 16 | green << 8 | blue)
    return [tuple(pixels[at : at + width]) for at in range(0, len(pixels), width)]
