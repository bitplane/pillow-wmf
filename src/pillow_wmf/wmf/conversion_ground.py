"""What an EMF has drawn before a record, for pictures of what mixes its colours with those below."""

from itertools import batched
from struct import unpack

from PIL import Image, ImageChops

from ..binary import ResourceLimitError
from ..emf.player import EmbeddedPlayback
from ..playback import PlaybackError
from ..raster import RasterContext


class Ground:
    """The picture on white paper, played in step with the records that ask for it, and not at all if none does."""

    def __init__(self, metafile, size, *, limits, fonts):
        self.metafile = metafile
        self.size = size
        self.limits = limits
        self.fonts = fonts
        self.player = None
        self.records = self._records()
        self.next = -1  # The record that it stands before, and its number in its own metafile.
        self.number = None
        self.lost = size[0] * size[1] > limits.max_bitmap_pixels

    def before(self, index, number=None):
        """The picture's surface as the record finds it, or None if it isn't known.

        The ``number`` is the record's own within its metafile, if ``index`` counts those of several.
        """
        if self.lost or index < self.next:
            return None
        try:
            if self.player is None:
                self.player = self._started(RasterContext(*self.size, limits=self.limits, fonts=self.fonts))
            while self.next < index:
                self.number = next(self.records)
                self.next += 1
        except (ResourceLimitError, PlaybackError, StopIteration):
            self.lost = True
            return None
        if number not in (None, self.number):
            self.lost = True
            return None
        return self.player.backend.surface

    def _records(self):
        """Play them all, and stop with the number of each before that."""
        for index, record in enumerate(self.metafile.records):
            yield index
            self.player.play_record(index, record)

    def _started(self, context):
        """What plays the records into the context, once it is ready for the first."""
        raise NotImplementedError


class SteppedPlayback(EmbeddedPlayback):
    """The player of an EMF, or of one within it, that stops before each record."""

    def __init__(self, metafile, backend, *, kept_bytes=0, **options):
        super().__init__(metafile, backend, kept_bytes=kept_bytes, **options)
        self.pauses = True

    def nested(self, metafile, backend, **options):
        return SteppedPlayback(metafile, backend, **options)


class EnhancedGround(Ground):
    """That of an EMF, as far as it is in a box of the page. It also stops before each record of metafiles within it."""

    def __init__(self, metafile, transform, box, target):
        super().__init__(metafile, (box[2] - box[0], box[3] - box[1]), limits=target.limits, fonts=target.fonts)
        *scales, x, y = transform
        self.transform = (*scales, x - box[0], y - box[1])

    def _started(self, context):
        player = SteppedPlayback(self.metafile, context)
        player.transform.fit = player.transform.device = self.transform
        player.begin()
        return player

    def _records(self):
        for index, record in enumerate(self.metafile.records):
            yield index
            self.player.play_record(index, record)
            playing = [self.player.waiting] if self.player.waiting is not None else []
            self.player.waiting = None
            while playing:
                step = next(playing[-1], None)
                if step is None:
                    playing.pop()
                elif isinstance(step, int):
                    yield step
                else:
                    playing.append(step)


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
    from ..emfplus.dual_bitmaps import mapped  # It imports this package.

    dark, light = (Image.frombytes("RGB", size, bytes(pixels)) for pixels in (dark, light))
    red, green, blue = ImageChops.subtract(light, dark).split()
    alphas = ImageChops.invert(ImageChops.lighter(ImageChops.lighter(red, green), blue))
    if final is None:
        return mapped(_unmixed, _argb(dark, alphas))
    alphas = alphas.point(lambda alpha: 255 * (alpha > 0))
    final = Image.composite(Image.frombytes("RGB", size, bytes(final)), Image.new("RGB", size), alphas)
    return _argb(final, alphas)


def _argb(colors, alphas):
    """Rows of 0xAARRGGBB pixels."""
    data = Image.merge("RGBA", (*colors.split(), alphas)).tobytes("raw", "BGRA")
    return list(batched(unpack(f"<{len(data) // 4}I", data), colors.width, strict=True))


def _unmixed(pixel):
    """An 0xAARRGGBB pixel with its colour, which is that on black, as it was before it was mixed with that."""
    alpha, *colors = pixel.to_bytes(4)
    if not alpha:
        return 0
    return int.from_bytes((alpha, *(min((color * 255 + alpha // 2) // alpha, 255) for color in colors)))
