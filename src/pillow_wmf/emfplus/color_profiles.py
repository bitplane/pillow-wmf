"""CMYK and CIELab images converted to sRGB by free profiles, close to the colours that Windows draws.

Windows converts CMYK through a profile of its own, which cannot be shipped.
CMYK goes through the bundled FOGRA39L Coated profile instead (see
``profiles/README.md``), and CIELab through LittleCMS' own Lab profile. Both use
relative colorimetric intent, which maps white paper to white as Windows does
and comes closest of the intents to the colours that it draws. Without
Pillow's ``ImageCms`` there is no conversion.
"""

from functools import cache
from importlib.resources import files
from io import BytesIO

from PIL import Image

PROFILE = "FOGRA39L_coated.icc"
APPROXIMATIONS = {
    "CMYK": "CMYK image colours converted by the FOGRA39L profile, not by Windows' own",
    "LAB": "CIELab image colours converted by LittleCMS, not by Windows' colour management",
}


@cache
def _transform(mode: str):
    """The transform from ``mode`` to sRGB, or None without ``ImageCms``."""
    try:
        from PIL import ImageCms
    except ImportError:
        return None
    if mode == "CMYK":
        source = ImageCms.ImageCmsProfile(BytesIO(files("pillow_wmf").joinpath("profiles", PROFILE).read_bytes()))
    else:
        source = ImageCms.createProfile("LAB")
    srgb = ImageCms.createProfile("sRGB")
    # Without the cache of the last pixel, one transform can serve several threads.
    intent, flags = ImageCms.Intent.RELATIVE_COLORIMETRIC, ImageCms.Flags.NOCACHE
    return ImageCms.buildTransform(source, srgb, mode, "RGB", intent, flags=flags)


def convertible(mode: str) -> bool:
    """Whether images in ``mode`` can be converted here."""
    return mode in APPROXIMATIONS and _transform(mode) is not None


def to_srgb(image: Image.Image) -> Image.Image:
    """A decoded image in CMYK or LAB, converted to RGB."""
    from PIL import ImageCms

    return ImageCms.applyTransform(image, _transform(image.mode))
