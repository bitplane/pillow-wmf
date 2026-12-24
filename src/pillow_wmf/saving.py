"""Write a Pillow image as a WMF or an EMF that holds one bitmap."""

from math import ceil

from PIL import Image, ImageChops

from .constants import COLORONCOLOR, MM_ANISOTROPIC, SRCCOPY
from .dib_header import dib_header
from .emf import Recorder as EmfRecorder
from .emf.color_profile import is_rgb, with_profile
from .mapping import ReferenceDevice
from .objects import IMAGE_MODES, BitmapData, opaque_dib
from .wmf import PlaceableHeader
from .wmf import Recorder as WmfRecorder

# Every WMF with a placeable header opens at this resolution, so with it both formats open pixel for pixel.
DEFAULT_DPI = (72, 72)
FRAME_UNITS_PER_INCH = 2540  # The frame of an EMF is in 0.01 mm.
APPLICATION = "pillow-wmf"
# The image modes with an opacity, and those without it that have the same colours.
OPAQUE_MODES = {"RGBA": "RGB", "RGBa": "RGB", "LA": "L", "La": "L", "PA": "P"}
# BLENDFUNCTION: all of the source over the destination, by the opacity of each pixel.
AC_SRC_OVER_ALPHA = 0x01FF0000


def _colours(image) -> tuple[Image.Image, Image.Image | None]:
    """The colours of an image and, if any of it is transparent, the image in mode RGBa."""
    image.load()
    if not image.has_transparency_data or image.mode not in (*IMAGE_MODES, *OPAQUE_MODES):
        return image, None
    if image.mode == "RGBa":
        multiplied, alpha = image, image.getchannel("a")
    elif image.mode == "La":
        grey, alpha = image.split()
        multiplied = Image.merge("RGBa", (grey, grey, grey, alpha))
    else:
        # Pillow looks for a transparent colour in RGB, but not in RGBX.
        straight = (image.convert("RGB") if image.mode == "RGBX" else image).convert("RGBA")
        alpha = straight.getchannel("A")
        multiplied = None if alpha.getextrema() == (255, 255) else straight.convert("RGBa")
    if alpha.getextrema() != (255, 255):
        return image, multiplied
    if image.mode == "La":
        image = image.convert("LA")
    return image.convert(OPAQUE_MODES[image.mode]) if image.mode in OPAQUE_MODES else image, None


def _blend(recorder, multiplied) -> None:
    """Draw an image in mode RGBa, a unit for each pixel, over what is there."""
    width, height = multiplied.size
    if 4 * width * height >= 1 << 32:
        raise ValueError(f"An image of {width}x{height} pixels is too large for a DIB")
    *colours, alpha = multiplied.split()
    # AlphaBlend adds whole pixels, so a colour above the opacity would carry into the next one.
    limited = Image.merge("RGBa", (*(ImageChops.darker(colour, alpha) for colour in colours), alpha))
    header = dib_header(width, height, 32, image_size=4 * width * height)
    source = BitmapData("dib", header + limited.tobytes("raw", "BGRa", 4 * width, -1))
    recorder.alpha_blend(0, 0, width, height, 0, 0, width, height, blend=AC_SRC_OVER_ALPHA, source=source)


def _description(given) -> str | None:
    """A title, or an application and a title, as the header of an EMF has them."""
    names = (APPLICATION, given) if isinstance(given, str) else given
    if not given:
        return None
    if not isinstance(names, tuple | list) or [type(name) for name in names] != [str, str]:
        raise TypeError("The description must be a title, or a pair of an application and a title")
    if any("\0" in name for name in names):
        raise ValueError("The description cannot have a NUL character, which ends its parts")
    return "\0".join((*names, "\0")) if any(names) else None


def _draw(recorder, image, source, extent) -> None:
    """Draw the whole image over ``extent`` logical units."""
    # HALFTONE would look better where a program shrinks the picture, but it smooths dithered images at their own size.
    recorder.set_stretch_mode(COLORONCOLOR)
    recorder.stretch_dib(0, 0, *extent, 0, 0, *image.size, source=source, color_usage=0, rop=SRCCOPY)


def wmf_bytes(image, dpi=DEFAULT_DPI) -> bytes:
    """A WMF of the image, with a placeable header for its size at ``dpi``, to the nearest whole number."""
    colours, multiplied = _colours(image)
    if multiplied is not None:
        raise ValueError(
            "The image has transparency, which a WMF cannot keep: paste it on a background first, save it as an EMF, "
            'or drop the transparency with convert("RGBA").convert("RGB")'
        )
    source = opaque_dib(colours)
    dpi = tuple(round(value) for value in dpi)
    inch = max(dpi)
    if not 1 <= min(dpi) <= inch <= 0xFFFF:
        raise ValueError("The DPI of a WMF must be from 1 to 65535")
    # The header has one unit for both axes. Rounded up, the picture is never short of a pixel.
    extent = tuple(ceil(pixels * inch / value) for pixels, value in zip(image.size, dpi, strict=True))
    if max(extent) > 0x7FFF:
        raise ValueError(
            f"An image of {image.width}x{image.height} pixels at {dpi[0]}x{dpi[1]} DPI is too large for a WMF, "
            f"which has at most {0x7FFF} units each way: save it as an EMF"
        )
    recorder = WmfRecorder()
    recorder.set_map_mode(MM_ANISOTROPIC)
    recorder.set_window_origin(0, 0)
    recorder.set_window_extent(*extent)
    _draw(recorder, image, source, extent)
    return recorder.to_bytes(placeable=PlaceableHeader(0, 0, *extent, inch))


def emf_bytes(image, dpi=DEFAULT_DPI, *, description=None, icc_profile=None) -> bytes:
    """An EMF of the image, with a picture frame for its size at ``dpi``.

    ``description`` is a title, or a pair of the name of an application and a
    title. ``icc_profile`` is kept with the bitmap if it is one for RGB, as those
    for other colours don't describe the pixels of an EMF.
    """
    description = _description(description)
    colours, multiplied = _colours(image)
    source = opaque_dib(colours) if multiplied is None else None
    frame = tuple(
        max(1, round(pixels * FRAME_UNITS_PER_INCH / value)) for pixels, value in zip(image.size, dpi, strict=True)
    )
    # A device on which the frame, rounded as it is, has exactly the pixels of the image.
    device = ReferenceDevice(tuple(100 * pixels for pixels in image.size), frame, dpi=None)
    if max(*device.pixels, *(1000 * value for value in frame)) > 0x7FFFFFFF:
        raise ValueError(f"An image of {image.width}x{image.height} pixels at this DPI is too large for an EMF")
    recorder = EmfRecorder(device=device)
    if multiplied is None:
        _draw(recorder, image, source, image.size)
    else:
        _blend(recorder, multiplied)
    metafile = recorder.metafile(frame=(0, 0, *frame), description=description)
    if icc_profile and is_rgb(icc_profile):
        return with_profile(metafile, icc_profile).to_bytes(canonical=True)
    return metafile.to_bytes()
