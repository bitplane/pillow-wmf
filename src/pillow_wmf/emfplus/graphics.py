"""What GDI+ draws a metafile on, a bitmap or a window, and the device context it lends to GDI."""

import logging
from collections.abc import Callable, Iterable
from dataclasses import replace
from functools import partial

from PIL import Image

from ..budget import GeometryBudget, WorkClock, charge_bitmap_work, charge_painting
from ..font_requests import FontsWhenNeeded, ready
from ..limits import DEFAULT_LIMITS, IMAGE_SHARE, MAX_EMBEDDED_BYTES, Limits
from ..playback import checked_gdiplus_version
from ..raster import RasterContext
from ..surface import Surface
from ..text import FontCollection
from .aliased import Drawn
from .antialias import WHOLE_PIXELS, Grid, grid_of
from .blending import SAMPLES, blend_run, covered, mixed_channel, paint, paint_channels, premultiplied
from .compositing import OPAQUE, SOURCE_COPY, SOURCE_OVER, Compositing, divide_255, over, unpremultiplied
from .inks import Ink, PatternInk, SolidInk
from .inks import paint as paint_pattern
from .red_eye import Memory
from .text_engine import TextEngine
from .text_layers import ClearTypeRun, Layer

logger = logging.getLogger("pillow_wmf")
# What GDI+ fills the bitmap of its device context with. It takes a pixel that
# still has this colour for one that GDI has not drawn.
UNTOUCHED = (0x0D, 0x0B, 0x0C)
# The work of playing a metafile within the picture before any of its records, of
# copying once what GDI has drawn, and of blending a run of pixels, and how many
# pixels of the bitmap, or of the rows to search, add a unit to the first two.
METAFILE_WORK, COPY_WORK, RUN_WORK, WHOLE_PIXELS_PER_UNIT = 90_000, 3000, 1000, 4
FILL_WORK = 400  # Of replacing a run by one colour.
# The work of a pixel that cannot be blended along with its neighbours.
MIXED_PIXEL_WORK = 130


class Graphics:
    """A 32-bit bitmap, opaque at first, drawn on as by a ``Graphics`` of GDI+.

    ``fonts`` is for the text of GDI records and of EMF+ ones. The limits are
    for all that is drawn on it, once for the EMF+ records and once for the GDI
    ones. ``geometry`` holds what is left of those for EMF+.

    ``alpha`` is None while the bitmap is opaque. A translucent ``Clear``,
    drawing with ``SourceCopy`` and images whose colours exceed their alpha can
    end that, and it then holds the opacity of every pixel. The colours in
    ``image`` are never multiplied by it.

    ``approximations`` lists what is drawn other than as GDI+ draws it, each
    once. Each is also logged once, as a warning of the ``pillow_wmf`` logger.

    ``gdiplus_version`` is what GDI+ is started as: version 1, as .NET
    Framework does, or 2, as .NET 5 and later do. As version 2 it differs in
    two ways. The smoothing mode also applies to the edges of images, see
    ``image_grid``, and a WMF without placeable bounds is as large as the
    window that it sets, see ``wmf_picture.converted``.

    ``refused`` is whether GDI+ fails to draw a WMF that has played, because
    nothing in it leaves a mark.

    ``red_eyes`` is what the picture's red-eye corrections leave in GDI+'s
    memory for the next one.
    """

    def __init__(
        self,
        width: int,
        height: int,
        *,
        background: str | tuple[int, ...] = (255, 255, 255),
        fonts: FontCollection | FontsWhenNeeded | None = None,
        gdiplus_version: int = 1,
        limits: Limits | None = None,
    ) -> None:
        self.gdiplus_version = checked_gdiplus_version(gdiplus_version)
        self.surface = Surface(width, height, background)
        self.alpha: Image.Image | None = None
        self.approximations: list[str] = []
        self.refused = False
        self.red_eyes = Memory()
        self.fonts = ready(fonts) if fonts is not None else FontCollection()
        self.text = TextEngine(self.fonts, self.approximate)
        self.limits = limits if limits is not None else DEFAULT_LIMITS
        self.geometry = GeometryBudget.within(self.limits, width, height)
        # One time for all that is drawn, EMF+ records and GDI ones alike.
        self.geometry.clock = WorkClock(self.geometry.bitmap_work)
        # What all contexts for GDI share.
        self._gdi_geometry = replace(self.geometry)
        # The memory for metafiles that wait while one within them plays.
        self.waiting_bytes = MAX_EMBEDDED_BYTES

    def extend_limits(self, size: int) -> None:
        """Allow what a file of this many bytes may cost, which is about to play."""
        self.waiting_bytes += IMAGE_SHARE * size
        for allowance in (self.geometry, self._gdi_geometry, self.geometry.clock):
            allowance.grow(size)

    def approximate(self, approximation: str) -> None:
        """Record that something is drawn other than as GDI+ draws it."""
        if approximation not in self.approximations:
            self.approximations.append(approximation)
            logger.warning("Approximation: %s", approximation)

    @property
    def width(self) -> int:
        return self.surface.width

    @property
    def height(self) -> int:
        return self.surface.height

    @property
    def image(self) -> Image.Image:
        """The live canvas."""
        return self.surface.image

    def image_grid(self, smoothing: int) -> Grid | None:
        """The samples of a pixel at the edge of an image in this smoothing mode, or None if that has no effect."""
        return grid_of(smoothing) if self.gdiplus_version == 2 else None

    def gdi_context(self, size: tuple[int, int] | None = None) -> RasterContext:
        """A device context for GDI records, on a bitmap of its own in the colour ``UNTOUCHED``.

        ``size`` is that of the picture, unless another is given.
        """
        width, height = size or self.image.size
        lent = self._lent() if size is None else None
        return RasterContext.lent(
            lent or Surface(width, height, UNTOUCHED, notes=True),
            limits=self.limits,
            geometry=self._gdi_geometry,
            fonts=self.fonts,
        )

    def _lent(self) -> Surface | None:
        """What GDI draws on, if that is the picture itself."""
        return None

    def _charge_whole(self, work: int, size: tuple[int, int]) -> None:
        self.charge(work + size[0] * size[1] // WHOLE_PIXELS_PER_UNIT)

    def charge_metafile(self) -> None:
        """Charge for a metafile within the picture, which has a ``gdi_context`` of its own."""
        self._charge_whole(METAFILE_WORK, self.image.size)

    def charge_bitmap(self, size: tuple[int, int]) -> None:
        """Charge for a ``gdi_context`` of another size."""
        self._charge_whole(COPY_WORK, size)

    def charge(self, work: int) -> None:
        with self.geometry.activate():
            charge_bitmap_work(work)

    @staticmethod
    def release(context: RasterContext) -> None:
        """Free the bitmap of a ``gdi_context`` that has played all its records, or those before another metafile.

        Its handles refer to it, so that it would stay until Python looks for cycles.
        """
        context.surface.forget()

    def snapshot(self) -> tuple[Image.Image, Image.Image | None]:
        """The pixels, for ``restore``."""
        return self.image.copy(), self.alpha.copy() if self.alpha is not None else None

    def restore(self, saved: tuple[Image.Image, Image.Image | None]) -> None:
        image, self.alpha = saved
        self.image.paste(image)

    def composite(self, context: RasterContext) -> None:
        """Copy what GDI has drawn since the last call, and clear it from the context's bitmap.

        GDI never sees the picture itself, so whatever combines with the
        destination, such as a raster operation, combines with ``UNTOUCHED``.
        """
        self._charge_whole(COPY_WORK, (context.surface.width, len(context.surface.painted_rows)))
        for box, pixels, mask in context.surface.take():
            self.image.paste(pixels, box, mask)
            if self.alpha is not None:
                self.alpha.paste(OPAQUE, box, mask)

    def taken(self, context: RasterContext) -> bytes:
        """What GDI has drawn, as BGRA pixels that are opaque or nothing, and cleared from the context's bitmap."""
        width, height = size = context.surface.width, context.surface.height
        self._charge_whole(COPY_WORK + width * height, size)
        pixels = Image.new("RGBA", size)
        for box, part, mask in context.surface.take():
            pixels.paste(part.convert("RGBA"), box, mask)
        return pixels.tobytes("raw", "BGRA")

    def paint(
        self,
        spans: Iterable[Drawn],
        ink: Ink,
        grid: Grid | None = None,
        compositing: Compositing = SOURCE_OVER,
    ) -> None:
        """Draw with a brush on the pixels of each span in turn.

        This is where EMF+ shapes reach the bitmap, and ``blend`` where images
        do. ``ink`` and ``grid`` are those of the stage which the spans come from.
        """
        with self.geometry.activate():
            if isinstance(ink, PatternInk):
                paint_pattern(
                    spans,
                    ink,
                    grid,
                    lambda x, y, pixels, copy: self.blend(x, y, pixels, SOURCE_COPY if copy else compositing),
                )
                return
            if grid is None:
                spans, grid = ((*span, 1) for span in spans), WHOLE_PIXELS
            whole = premultiplied(ink.color)
            if self.alpha is None and (not compositing.copy or (whole[0] == OPAQUE and grid == WHOLE_PIXELS)):
                paint(self.image, spans, ink.color, grid, SOURCE_OVER if compositing.copy else compositing)
                return
            for y, start, end, coverage in spans:
                alpha, red, green, blue = covered(whole, coverage, grid)
                pixel = bytes((blue, green, red, alpha))
                if compositing.copy or alpha == OPAQUE:
                    # Whatever is under it makes no difference.
                    charge_painting(end - start)
                    charge_bitmap_work(FILL_WORK)
                    self._fill((start, y, end, y + 1), pixel)
                else:
                    self.blend(start, y, pixel * (end - start), compositing)

    def _fill(self, box: tuple[int, int, int, int], pixel: bytes) -> None:
        """Replace what is in a box by a premultiplied BGRA pixel."""
        blue, green, red, alpha = unpremultiplied(pixel)
        self.image.paste((red, green, blue), box)
        if self.alpha is None and alpha != OPAQUE:
            self.alpha = Image.new("L", self.image.size, OPAQUE)
        if self.alpha is not None:
            self.alpha.paste(alpha, box)

    def blend(self, x: int, y: int, pixels: bytes, compositing: Compositing = SOURCE_OVER) -> None:
        """Draw a run of premultiplied BGRA pixels, which must lie within the bitmap."""
        count = len(pixels) // 4
        with self.geometry.activate():
            charge_painting(count)
            charge_bitmap_work(RUN_WORK)
        if self.alpha is None and blend_run(self.image, x, y, pixels, compositing):
            return
        box, alphas = (x, y, x + count, y + 1), pixels[3::4]
        # In every mode and quality, opaque pixels replace what is under them, and
        # transparent ones leave opaque pixels as they are unless they are copied.
        if self.alpha is None and not compositing.copy and not any(alphas):
            return
        if alphas.count(OPAQUE) != count:
            pixels = self._combined(box, pixels, compositing.combined)
            alphas = pixels[3::4]
        self.image.paste(Image.frombytes("RGB", (count, 1), pixels, "raw", "BGRX"), box)
        if self.alpha is None and alphas.count(OPAQUE) != count:
            self.alpha = Image.new("L", self.image.size, OPAQUE)
        if self.alpha is not None:
            self.alpha.paste(Image.frombytes("L", (count, 1), alphas), box)

    def _combined(
        self, box: tuple[int, int, int, int], pixels: bytes, combined: Callable[[bytes, bytes], bytes]
    ) -> bytes:
        """A run of pixels with what is under them in the box; opaque ones replace it."""
        with self.geometry.activate():
            charge_bitmap_work(len(pixels) // 4 * MIXED_PIXEL_WORK)
        under = self.image.crop(box).convert("RGBA")
        if self.alpha is not None:
            under.putalpha(self.alpha.crop(box))
        under = under.tobytes("raw", "BGRA")
        return b"".join(
            [
                pixels[index : index + 4]
                if pixels[index + 3] == OPAQUE
                else combined(pixels[index : index + 4], under[index : index + 4])
                for index in range(0, len(pixels), 4)
            ]
        )

    def paint_text(self, layers: Iterable[Layer], compositing: Compositing = SOURCE_OVER) -> None:
        """Draw the layers of a text over the picture in turn."""
        with self.geometry.activate():
            for layer in layers:
                ink = layer.ink
                if isinstance(ink, SolidInk) and self.alpha is None and not compositing.copy and not ink.color >> 24:
                    continue  # Nothing changes an opaque pixel that nothing is drawn on.
                if layer.contrast is None:
                    self.paint(layer.runs, ink, layer.grid, compositing)
                elif isinstance(ink, PatternInk):
                    self._paint_pattern_channels(layer.runs, ink, layer.contrast)
                elif self.alpha is None:
                    paint_channels(self.image, layer.runs, ink.color, layer.contrast)
                else:
                    self._paint_channels(list(layer.runs), ink, layer.contrast)

    def _paint_pattern_channels(self, runs: Iterable[ClearTypeRun], ink: PatternInk, contrast: int) -> None:
        """ClearType text in the pixels of a brush, whose colours keep their alpha multiplied in.

        What the brush leaves out moves the coverage, as in ``inks.paint``.
        """
        waiting: tuple[int, int, bytes, bytearray] | None = None
        for y, left, right, coverage in runs:
            charge_painting(right - left)
            charge_bitmap_work(RUN_WORK + (right - left) * MIXED_PIXEL_WORK)
            found = ink.source.run(y, left, right)
            if found is not None:
                if waiting is not None:
                    self._mix_run(*waiting, contrast)
                waiting = found[0], y, found[1], bytearray(coverage)
            elif waiting is not None:
                waiting[3][: len(coverage)] = coverage
        if waiting is not None:
            self._mix_run(*waiting, contrast)

    def _mix_run(self, x: int, y: int, pixels: bytes, coverage: bytes, contrast: int) -> None:
        image, alphas = self.image.load(), self.alpha.load() if self.alpha is not None else None
        for index in range(len(pixels) // 4):
            place = x + index, y
            blue, green, red, alpha = pixels[4 * index : 4 * index + 4]
            samples, under = coverage[3 * index : 3 * index + 3], image[place]
            below = OPAQUE if alphas is None else alphas[place]
            if not alpha or not any(samples):
                if below != OPAQUE:
                    # GDI+ still multiplies by the alpha there and divides by it.
                    *under, _ = SOURCE_OVER.combined(bytes(4), bytes((*under, below)))
                    image[place] = tuple(under)
                continue
            if below != OPAQUE:
                under = [divide_255(value * below) for value in under]
                alphas[place] = OPAQUE
            if alpha == OPAQUE and min(samples) == SAMPLES:
                image[place] = red, green, blue  # The way through the contrast and back is not exact.
            else:
                image[place] = tuple(map(partial(mixed_channel, contrast, alpha), (red, green, blue), samples, under))

    def _paint_channels(self, runs: list[ClearTypeRun], ink: SolidInk, contrast: int) -> None:
        """ClearType text makes every pixel that it touches opaque, as if the picture were on black."""
        if not ink.color >> 24:
            self.paint((run[:3] for run in runs), ink)
            return
        for y, start, end, _ in runs:
            charge_painting(end - start)
            box = start, y, end, y + 1
            black = Image.new("RGB", (end - start, 1))
            # This rounds like GDI+'s multiplication by the alpha, where ``ImageChops.multiply`` cuts.
            self.image.paste(Image.composite(self.image.crop(box), black, self.alpha.crop(box)), box)
            self.alpha.paste(OPAQUE, box)
        paint_channels(self.image, runs, ink.color, contrast)


class WindowGraphics(Graphics):
    """A picture in a window, or of any other device context with 32 bits to a pixel.

    GDI+ lends GDI the device context itself, so GDI draws on the picture and
    sees what is there. The picture has no opacity: where GDI+ copies a
    translucent colour, what it stores is that colour over black.
    """

    def _lent(self) -> Surface:
        return self.surface

    def composite(self, context: RasterContext) -> None:
        """What GDI has drawn is in the picture already."""

    def release(self, context: RasterContext) -> None:
        """Free the bitmap of a ``gdi_context``, unless it is the picture."""
        if context.surface is not self.surface:
            super().release(context)

    def _fill(self, box: tuple[int, int, int, int], pixel: bytes) -> None:
        blue, green, red, _ = pixel
        self.image.paste((red, green, blue), box)

    def blend(self, x: int, y: int, pixels: bytes, compositing: Compositing = SOURCE_OVER) -> None:
        if compositing.gamma and not compositing.copy:
            super().blend(x, y, pixels, compositing)
            return
        count = len(pixels) // 4
        with self.geometry.activate():
            charge_painting(count)
            charge_bitmap_work(RUN_WORK)
        box = x, y, x + count, y + 1
        if not compositing.copy:
            if blend_run(self.image, x, y, pixels, compositing):
                return
            pixels = self._combined(box, pixels, over)
        self.image.paste(Image.frombytes("RGB", (count, 1), pixels, "raw", "BGRX"), box)
