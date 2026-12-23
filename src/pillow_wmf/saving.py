"""Write a Pillow image as a WMF or an EMF that holds one bitmap."""

from math import ceil

from .constants import COLORONCOLOR, MM_ANISOTROPIC, SRCCOPY
from .emf import Recorder as EmfRecorder
from .mapping import ReferenceDevice
from .objects import BitmapData
from .wmf import PlaceableHeader
from .wmf import Recorder as WmfRecorder

# Every WMF with a placeable header opens at this resolution, so with it both formats open pixel for pixel.
DEFAULT_DPI = (72, 72)
FRAME_UNITS_PER_INCH = 2540  # The frame of an EMF is in 0.01 mm.


def _draw(recorder, image, source, extent) -> None:
    """Draw the whole image over ``extent`` logical units."""
    # HALFTONE would look better where a program shrinks the picture, but it smooths dithered images at their own size.
    recorder.set_stretch_mode(COLORONCOLOR)
    recorder.stretch_dib(0, 0, *extent, 0, 0, *image.size, source=source, color_usage=0, rop=SRCCOPY)


def wmf_bytes(image, dpi=DEFAULT_DPI) -> bytes:
    """A WMF of the image, with a placeable header for its size at ``dpi``, to the nearest whole number."""
    source = BitmapData.from_image(image)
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


def emf_bytes(image, dpi=DEFAULT_DPI) -> bytes:
    """An EMF of the image, with a picture frame for its size at ``dpi``."""
    source = BitmapData.from_image(image)
    frame = tuple(
        max(1, round(pixels * FRAME_UNITS_PER_INCH / value)) for pixels, value in zip(image.size, dpi, strict=True)
    )
    # A device on which the frame, rounded as it is, has exactly the pixels of the image.
    device = ReferenceDevice(tuple(100 * pixels for pixels in image.size), frame, dpi=None)
    if max(*device.pixels, *(1000 * value for value in frame)) > 0x7FFFFFFF:
        raise ValueError(f"An image of {image.width}x{image.height} pixels at this DPI is too large for an EMF")
    recorder = EmfRecorder(device=device, micrometres=None)
    _draw(recorder, image, source, image.size)
    return recorder.to_bytes(frame=(0, 0, *frame))
