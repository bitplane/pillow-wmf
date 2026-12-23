"""A picture with its opacity, from drawings of it on opaque pages.

What a drawing on white has more than one on black is how much of the page shows
in a channel of a pixel. Where that is the same in all three, it gives the
opacity, and the drawing on black is the colour multiplied by it. It isn't always:

- ClearType covers each channel on its own, for the stripes of a screen, and a
  pixel has one opacity. That is the green one, from the middle of the pixel, and
  each channel keeps its colour: letters with gray edges, on any page. What
  GDI+ blends in a gamma is unequal too, and comes closest in the same way.
- Raster operations and the like read the page instead of letting it show. No
  opacity gives that on every page. Such pixels look as they do on white, and are
  as opaque as their most opaque channel.

A third drawing, on gray, tells these apart, and finds what reads the page though
it looks right on white and on black.
"""

from collections.abc import Callable

from PIL import Image, ImageChops, ImageMath

WHITE, BLACK = (255, 255, 255), (0, 0, 0)
# In the middle of the range, where few operations on the bits of the page come near a mix with it, and not a colour
# that a file would look for.
GRAY = (127, 128, 129)

ROUNDING = 2
ROUNDED = f"On another background, partly transparent pixels can be up to {ROUNDING} levels off by rounding"
UNEVEN = "ClearType text and what is blended in a gamma cover the background unevenly, which one opacity cannot hold"
READS_PAGE = "Part of the drawing depends on the background, as raster operations do, and looks as it does on white"

# What mixes with the page does so in a gamma from none to this one, which GDI+ blends in if asked to.
GAMMA = 2.2
TOLERANCE = 3
STRIP = 1 << 20  # Pixels at a time, whose channels are 32 bits wide meanwhile.


def see_through(
    drawn: Callable[[tuple[int, int, int]], tuple[Image.Image, bool]], approximate: Callable[[str], None]
) -> Image.Image:
    """The RGBA picture that ``drawn`` gives in RGB on a page of any colour.

    What is only close to that is told to ``approximate``. ``drawn`` also says
    whether drawing looked for a colour in the page. If so, or if any pixel
    neither covers the page nor leaves it alone, it is drawn a third time.
    Without either, white and black tell: operations on bits that give a page
    of all ones and one of none back unchanged do so with any other. The
    colours aren't multiplied by the opacity, and are white where that is 0, so
    an image that drops its opacity looks as if on white.
    """
    (white, searched), (black, _) = drawn(WHITE), drawn(BLACK)
    shown = ImageChops.subtract(white, black)
    red, green, blue = shown.split()
    same = not any(ImageChops.difference(green, other).getbbox() for other in (red, blue))
    whole = same and not any(green.histogram()[1:-1]) and not ImageChops.subtract(black, white).getbbox()
    if whole and not searched:
        white.putalpha(ImageChops.invert(green))
        return white

    gray, picture, found = drawn(GRAY)[0], Image.new("RGBA", white.size), set()
    rows = max(1, STRIP // white.width)
    for top in range(0, white.height, rows):
        box = (0, top, white.width, min(top + rows, white.height))
        strip, approximations = _strip(*(page.crop(box) for page in (white, black, gray)))
        picture.paste(strip, box)
        found |= approximations
    if UNEVEN in found:
        approximate(UNEVEN)
    if READS_PAGE in found:
        approximate(READS_PAGE)
    # Next to a larger difference, rounding isn't worth a mention.
    if not found and not whole:
        approximate(ROUNDED)
    return picture


def _strip(white, black, gray) -> tuple[Image.Image, set[str]]:
    shown = ImageChops.subtract(white, black)
    covers = ImageChops.invert(shown).split()
    most, least = _most(covers), ImageChops.darker(ImageChops.darker(*covers[:2]), covers[2])
    plain, bent = (
        Image.merge("RGB", [_mixed(*bands, gamma) for bands in zip(white.split(), black.split(), GRAY, strict=True)])
        for gamma in (1, GAMMA)
    )
    # Where drawing mixes with the page. ClearType never covers one channel whole and leaves another.
    mixes = _all(
        _within(ImageChops.subtract(gray, ImageChops.lighter(plain, bent)), TOLERANCE),
        _within(ImageChops.subtract(ImageChops.darker(plain, bent), gray), TOLERANCE),
        _within(ImageChops.subtract(black, white), 0),
        ImageChops.subtract(most, least).point([255] * 255 + [0]),
    )
    opacity = Image.composite(covers[1], most, mixes)

    channels = []
    for cover, on_white, on_black in zip(covers, white.split(), black.split(), strict=True):
        own = _divided(on_black, cover)
        as_on_white = _divided(ImageChops.subtract(on_white, ImageChops.invert(opacity)), opacity)
        channels.append(Image.composite(own, as_on_white, mixes))
    clear = opacity.point([255] + [0] * 255)
    picture = Image.merge("RGBA", (*(ImageChops.lighter(channel, clear) for channel in channels), opacity))

    off = Image.new("L", white.size)
    for page, wanted in ((WHITE, white), (BLACK, black), (GRAY, gray)):
        under = Image.new("RGBA", white.size, page)
        under.alpha_composite(picture)
        off = ImageChops.lighter(off, _most(ImageChops.difference(under.convert("RGB"), wanted).split()))
    off = off.point([255 * (v > ROUNDING) for v in range(256)])
    found = set()
    if _all(off, mixes).getbbox():
        found.add(UNEVEN)
    if _all(off, ImageChops.invert(mixes)).getbbox():
        found.add(READS_PAGE)
    return picture, found


def _most(channels) -> Image.Image:
    red, green, blue = channels
    return ImageChops.lighter(ImageChops.lighter(red, green), blue)


def _all(first, *masks) -> Image.Image:
    for mask in masks:
        first = ImageChops.darker(first, mask)
    return first


def _within(difference, levels: int) -> Image.Image:
    """A mask of the pixels with no channel above ``levels``."""
    return _most(difference.split()).point([255 * (v <= levels) for v in range(256)])


def _mixed(on_white, on_black, page: int, gamma: float) -> Image.Image:
    """What a channel that mixes in a gamma is on a page, from what it is on white and on black."""
    return ImageMath.lambda_eval(
        lambda of: of["convert"](
            (of["k"] ** gamma + (of["w"] ** gamma - of["k"] ** gamma) * (page / 255) ** gamma) ** (1 / gamma) + 0.5, "L"
        ),
        w=on_white.convert("F"),
        k=on_black.convert("F"),
    )


def _divided(channel, opacity) -> Image.Image:
    """A channel that is multiplied by an opacity without it, and 0 where the opacity is."""
    return ImageMath.lambda_eval(
        lambda of: of["convert"]((of["c"] * 510 + of["a"]) / (of["max"](of["a"], 1) * 2), "L"), c=channel, a=opacity
    )
