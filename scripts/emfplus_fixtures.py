"""EMF+ fixtures, whose references GDI+ draws.

Names start with ``emfplus-``, which selects GDI+ in reference_cases.py. The
pictures are laid out on the 128-unit design grid of generate-emf-fixtures.py.
Their device has 4 pixels per millimetre, so that frames are exact in pixels,
and their frame is one pixel smaller than the picture on both axes, because
GDI+ adds that pixel. GDI+ therefore draws an extent of 128 at 1:1 on the
128-pixel canvas.
"""

from reference_cases import window_name

from pillow_wmf.emf import fixed
from pillow_wmf.emfplus import Writer
from pillow_wmf.emfplus.drawing import FillRects
from pillow_wmf.mapping import ReferenceDevice

DEVICE = ReferenceDevice((1280, 1024), (320, 256))
FRAME_UNITS_PER_PIXEL = 25

RED = 0xFFFF0000  # ARGB, as everywhere in EMF+.
COLORREF_BLUE = 0xFF0000  # GDI's 0xBBGGRR.


# Fixtures whose picture is another one in a window: GDI records that depend on
# what is there, and drawing that leaves a bitmap translucent.
OTHER_IN_WINDOW = frozenset(
    f"emfplus-{name}"
    for names in (
        ("brushes-hatch-states", "brushes-linear-blends", "brushes-linear-corners", "brushes-linear-states"),
        ("compositing-copies", "compositing-coverage", "compositing-modes", "compositing-text"),
        ("compositing-translucent", "get-dc-blits", "get-dc-destination", "get-dc-edges", "get-dc-scales"),
        ("get-dc-alphablend-bitfields", "get-dc-corpus-drawing", "images-compositing"),
        ("plain-emf", "shapes-degenerate", "string-brushes", "text-brushes", "turned-clips", "turned-emf"),
        ("turned-emf-details",),
        ("turned-emf-parts", "turned-get-dc", "turned-get-dc-parts", "turned-modes", "version2-images-copied"),
        ("wmf-state",),
    )
    for name in names
)


def with_windows(cases):
    """The cases, and those of ``OTHER_IN_WINDOW`` once more for the reference that is drawn in a window."""
    for name, metafile in cases:
        yield name, metafile
        if name in OTHER_IN_WINDOW:
            yield window_name(name), metafile


def picture(writer, extent=128, origin=(0, 0), *, device=DEVICE, units=FRAME_UNITS_PER_PIXEL):
    """The finished file, with a frame that GDI+ measures as ``extent`` pixels of ``device`` from ``origin``.

    ``units`` is the number of hundredths of a millimetre in a pixel of the device.
    """
    left, top = origin
    bounds = left, top, left + extent - 1, top + extent - 1
    frame = tuple(round(edge * units) for edge in bounds)
    return writer.metafile(bounds=bounds, frame=frame, device=device)


def solid_rect(*, dual=False):
    writer = Writer(dual=dual)
    writer.add(FillRects(RED, ((16, 24, 64, 40),), compressed=True, color_brush=True))
    return writer


def dual_differing():
    """A dual file with a red rectangle in EMF+ and a blue one elsewhere in GDI."""
    writer = solid_rect(dual=True)
    writer.gdi(
        fixed.CreateBrushIndirect(1, 0, COLORREF_BLUE, 0),
        fixed.SelectObject(1),
        fixed.Rectangle(40, 72, 112, 112),
    )
    return writer


def cases():
    yield "emfplus-solid-rect", picture(solid_rect())
    yield "emfplus-dual-differing", picture(dual_differing())
