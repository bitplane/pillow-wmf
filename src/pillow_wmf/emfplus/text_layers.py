"""The masks of glyphs as layers of colour, which GDI+ blends in one way for each kind of smoothing."""

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from math import floor

from PIL import Image, ImageChops

from ..budget import charge_bitmap_work, charge_painting
from ..glyph import Glyph
from ..smoothing import filterable
from .antialias import Grid
from .areas import Area, Box
from .blending import SAMPLES, divide_255
from .glyphs import Smoothing
from .inks import Ink, PatternInk, SolidInk

DEFAULT_CONTRAST, HIGHEST_CONTRAST = 4, 12
SCAN_WORK = 10  # Of a byte of the mask of a text.
GRAY_LEVELS = [min((value * 16 + 127) // 255, 15) for value in range(256)]  # Of a mask.
CHANNEL_SAMPLES = bytes((value * SAMPLES + 127) // 255 for value in range(256))
_CHANNEL_SHARES = bytes(min((value * 255 + SAMPLES // 2) // SAMPLES, 255) for value in range(256))
TEXT_COVERAGE = Grid(255, 1)  # What gray text in a brush is covered by, with its contrast.
LEVELS = 15  # The whole coverage of a pixel with gray smoothing, though it has 16 samples.
type Run = tuple[int, int, int, int]  # Row, first pixel, end, and coverage up to 255.
type ClearTypeRun = tuple[int, int, int, bytes]  # The same, with a coverage up to 6 for each of red, green and blue.
_RUNS = re.compile(rb"([^\0])\1*", re.DOTALL)
_PIXELS = re.compile(rb"(?:\0\0\0)*+(...)\1*", re.DOTALL)  # The next with coverage, after the blanks.
_BLANKS = re.compile(rb"\0+")


@dataclass(frozen=True)
class Layer:
    """Pixels of one brush, to draw before those of the next layer.

    The runs are those of a shape, with ``grid`` as in ``Graphics.paint``. With a
    ``contrast`` they are of ClearType, which has a coverage for each channel.

    GDI+ blends the whole box around the glyphs of a text. A layer in a colour
    without opacity has the pixels of it that no glyph covers. They can change
    over a translucent picture. The runs of a ``PatternInk`` are the ones that
    GDI+ asks it for.
    """

    runs: Iterable
    ink: Ink
    grid: Grid | None = None
    contrast: int | None = None


def contrast_alpha(coverage: int, full: int, contrast: int) -> int:
    """What the coverage of gray text becomes by the text contrast, up to 255."""
    return floor(255 * (1 - (1 - coverage / full) ** (1 / (1 + contrast / 10))) + 0.5)


def misread(mask: Glyph) -> Glyph:
    """An unsmoothed glyph as ``SourceCopy`` draws it: in pieces, on some of its rows.

    GDI+ keeps a bit for each pixel, and pads the rows to whole bytes after it
    adds 31 bits. The code that blends takes the rows from there. The one that
    copies expects them without the spare bytes, so it soon reads those as rows.
    """
    width, height = mask.size
    if not mask.pixels:
        return mask
    charge_painting(width * height)
    padded = Image.frombytes("L", mask.size, mask.pixels).crop((0, 0, (width + 31) // 8 * 8, height))
    bits = padded.point([0] + [255] * 255, "1").tobytes()[: (width + 7) // 8 * height]
    return replace(mask, pixels=Image.frombytes("1", mask.size, bits).convert("L").tobytes())


def glyph_box(glyphs) -> Box:
    return (
        min(x for x, _, _ in glyphs),
        min(y for _, y, _ in glyphs),
        max(x + mask.size[0] for x, _, mask in glyphs),
        max(y + mask.size[1] for _, y, mask in glyphs),
    )


def _added(under: Image.Image, over: Image.Image, box: Box) -> Image.Image:
    """ClearType masks as one, as GDI combines them: see ``smoothing``. ``under`` is blank outside the box."""
    total = ImageChops.add(under, over)
    shared = total.crop(box)
    charge_bitmap_work(3 * shared.width * shared.height * SCAN_WORK)
    levels = shared.tobytes().translate(CHANNEL_SAMPLES)
    if (kept := filterable(levels)) != levels:
        total.paste(Image.frombytes("RGB", shared.size, kept.translate(_CHANNEL_SHARES)), box)
    return total


def merged_glyphs(glyphs, clip, smoothing: Smoothing) -> tuple[int, int, Image.Image] | None:
    """The glyphs within the clip as one mask, with its left and top. Where they overlap, they blend once.

    Gray ones then cover as much of a pixel as the one that covers the most.
    """
    if not glyphs:
        return None
    left, top, right, bottom = glyph_box(glyphs)
    left, top, right, bottom = max(left, clip[0]), max(top, clip[1]), min(right, clip[2]), min(bottom, clip[3])
    if left >= right or top >= bottom:
        return None
    charge_painting((right - left) * (bottom - top))
    mode = "RGB" if smoothing is Smoothing.CLEAR_TYPE else "L"
    merged, reach = Image.new(mode, (right - left, bottom - top)), 0
    for x, y, mask in glyphs:
        box = max(x, left), max(y, top), min(x + mask.size[0], right), min(y + mask.size[1], bottom)
        if box[0] >= box[2] or box[1] >= box[3]:
            continue
        charge_painting((box[2] - box[0]) * (box[3] - box[1]))
        tile = Image.frombytes(mode, mask.size, mask.pixels)
        if box != (x, y, x + mask.size[0], y + mask.size[1]):
            tile = tile.crop((box[0] - x, box[1] - y, box[2] - x, box[3] - y))
        box = box[0] - left, box[1] - top, box[2] - left, box[3] - top
        # Most letters begin right of all those before, or have no ink in the pixels of those.
        if box[0] < reach and (inked := (under := merged.crop(box)).getbbox()) is not None:
            tile = _added(under, tile, inked) if mode == "RGB" else ImageChops.lighter(under, tile)
        merged.paste(tile, box)
        reach = max(reach, box[2])
    return left, top, merged


def _blanks(image: Image.Image, left: int, top: int) -> Iterator[tuple[int, int, int]]:
    """The pixels of a mask without coverage."""
    if len(image.getbands()) > 1:
        red, green, blue = image.split()
        image = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    data = image.tobytes()
    for y in range(image.height):
        for match in _BLANKS.finditer(data, y * image.width, (y + 1) * image.width):
            yield y + top, match.start() - y * image.width + left, match.end() - y * image.width + left


def limited_contrast(contrast: int, smoothing: Smoothing) -> int:
    """What text takes for a contrast that is too high. Only ``SetTSGraphics`` can set one."""
    if contrast <= HIGHEST_CONTRAST:
        return contrast
    return HIGHEST_CONTRAST if smoothing is Smoothing.CLEAR_TYPE else DEFAULT_CONTRAST


def pattern_layer(glyphs, area: Area, smoothing: Smoothing, contrast: int, ink: PatternInk) -> Layer:
    """Glyphs in the pixels of a brush that is not a solid one, which GDI+ draws in another way.

    Without smoothing it asks for each piece of a row of a glyph, and with gray
    smoothing for each with the same coverage, one glyph after the other.
    Where glyphs overlap they blend twice, and there is no box around them.
    ClearType is the same as for a colour, and asks for whole rows of the box.
    """
    if smoothing is Smoothing.CLEAR_TYPE:
        return Layer(_rows_of_box(merged_glyphs(glyphs, area.box, smoothing), area, ink), ink, contrast=contrast)
    spans = []
    for x, top, mask in glyphs:
        width, pixels = mask.size[0], mask.pixels
        if smoothing is Smoothing.GRAY:
            pixels = pixels.translate(bytes(GRAY_LEVELS))
        charge_painting(len(pixels))
        for row in range(max(area.box[1] - top, 0), min(area.box[3] - top, mask.size[1])):
            for match in _RUNS.finditer(pixels, row * width, (row + 1) * width):
                at = x - row * width
                for start, end in area.runs(top + row, match.start() + at, match.end() + at):
                    spans.append((top + row, start, end, match[1][0]))
    if smoothing is Smoothing.NONE:
        # The rows of all glyphs take turns.
        spans = sorted((span[:3] for span in spans), key=lambda span: span[0])
        return Layer(_begun(spans, ink), ink)
    shares = [contrast_alpha(level, LEVELS, contrast) for level in range(LEVELS + 1)]
    spans = [(y, start, end, shares[level], number) for number, (y, start, end, level) in enumerate(spans)]
    return Layer(_begun(spans, ink), ink, TEXT_COVERAGE)


def _begun(spans: Iterable, ink: PatternInk) -> Iterator:
    """Spans for which GDI+ prepares the brush anew. It stays so until the last one."""
    ink.begin(None)
    yield from spans


def _rows_of_box(merged: tuple[int, int, Image.Image] | None, area: Area, ink: PatternInk) -> Iterator[ClearTypeRun]:
    ink.begin(None)
    if merged is None:
        return
    left, top, image = merged
    samples, width = image.tobytes().translate(CHANNEL_SAMPLES), 3 * image.width
    for row in range(image.height):
        for start, end in area.runs(top + row, left, left + image.width):
            at = row * width - 3 * left
            yield top + row, start, end, samples[at + 3 * start : at + 3 * end]


def mask_layers(
    merged: tuple[int, int, Image.Image], smoothing: Smoothing, ink: SolidInk, contrast: int, *, boxed: bool
) -> list[Layer]:
    """``boxed`` adds the pixels that no glyph covers."""
    left, top, image = merged
    contrast = limited_contrast(contrast, smoothing)
    if smoothing is not Smoothing.CLEAR_TYPE:
        image = image.point(GRAY_LEVELS)
    # Those of ClearType blend by its own rules, too.
    of_text = contrast if smoothing is Smoothing.CLEAR_TYPE else None
    blank = [Layer(_blanks(image, left, top), SolidInk(0), contrast=of_text)] if boxed else []
    width, data = image.width * len(image.getbands()), image.tobytes()
    charge_bitmap_work(len(data) * SCAN_WORK)
    rows = [data[start : start + width] for start in range(0, len(data), width)]
    if smoothing is Smoothing.CLEAR_TYPE:
        runs = []
        for y, row in enumerate(rows, top):
            # A search could begin within a pixel, so each match begins where the last one ends.
            at = 0
            while (match := _PIXELS.match(row, at)) is not None:
                at = match.end()
                runs.append((y, left + match.start(1) // 3, left + at // 3, match[1].translate(CHANNEL_SAMPLES)))
        return [*blank, Layer(runs, ink, contrast=contrast)]
    levels: dict[int, list[tuple[int, int, int]]] = {}
    for y, row in enumerate(rows, top):
        for match in _RUNS.finditer(row):
            levels.setdefault(match[1][0], []).append((y, left + match.start(), left + match.end()))
    if smoothing is Smoothing.NONE:
        return [*blank, *(Layer(runs, ink) for runs in levels.values())]
    alpha = ink.color >> 24
    for level, runs in sorted(levels.items()):
        share = divide_255(contrast_alpha(level, LEVELS, contrast) * alpha)
        blank.append(Layer(runs, SolidInk(share << 24 | ink.color & 0xFFFFFF)))
    return blank
