from io import BytesIO

import pytest
from PIL import Image

from pillow_wmf import GDI, RasterContext, render
from pillow_wmf.emf import Metafile, fixed, loader
from pillow_wmf.mapping import IDENTITY_TRANSFORM
from pillow_wmf.plugin import WmfImageFile

UNIT_FRAME = (0, 0, 3388, 3383)  # 128 reference pixels square.


def drawing(frame=UNIT_FRAME):
    return Metafile.build([fixed.Rectangle(10, 10, 40, 30)], frame=frame).to_bytes()


def test_loader_identifies_and_places_emf():
    data = drawing()
    assert loader.accepts(data[:16]) and loader.accepts(data[:44])
    assert not loader.accepts(data[:40] + b"WMF ")
    placement = loader.placement(data[: loader.HEADER_BYTES])
    assert placement.bounds == UNIT_FRAME
    assert placement.units_per_inch == 2540
    assert placement.size == (128, 128)


def test_render_fits_the_frame_to_the_canvas():
    one = render(drawing(), (128, 128))
    # GM_ADVANCED rectangles include their lower-right device edges.
    assert one.getpixel((40, 20)) == (0, 0, 0)
    assert one.getpixel((41, 20)) == (255, 255, 255)
    double = render(drawing(), (256, 256))
    assert double.getpixel((80, 40)) == (0, 0, 0)


def test_pillow_opens_and_sizes_emf():
    with Image.open(BytesIO(drawing())) as image:
        assert isinstance(image, WmfImageFile)
        assert image.size == (128, 128)
        assert image.info["wmf_bbox"] == UNIT_FRAME
        assert image.info["dpi"] == pytest.approx((95.96, 96.1), abs=0.01)
        image.load()
        assert image.getpixel((40, 20)) == (0, 0, 0)
    with Image.open(BytesIO(drawing())) as image:
        image.load(dpi=254)  # 3388 x 3383 hundredths of a millimetre.
        assert image.size == (338, 338)
        assert image.info["dpi"] == pytest.approx((253.4, 253.8), abs=0.1)


def test_emf_dpi_needs_a_frame():
    with Image.open(BytesIO(drawing(frame=(10, 10, 0, 0)))) as image:
        assert "dpi" not in image.info


def test_pillow_reports_unrenderable_emf_as_oserror():
    with Image.open(BytesIO(drawing(frame=(10, 10, 0, 0)))) as image, pytest.raises(OSError, match="reversed"):
        image.load()


def test_raster_world_transform_contract():
    context = RasterContext(16, 16)
    context.set_world_transform(2.0, 0.0, 0.0, 2.0, 0.0, 0.0)
    assert context.mapping.world == IDENTITY_TRANSFORM  # It takes GM_ADVANCED to set one.
    context.set_graphics_mode(2)
    context.set_world_transform(1.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    assert context.mapping.world == IDENTITY_TRANSFORM  # A singular one fails.
    context.set_world_transform(0.0, 1.0, -1.0, 0.0, 8.0, 0.0)
    assert context.mapping.rotated and context.mapping.device_point(2, 3) == (5, 2)
    # Rotated text draws through its full transform; without a System face, a bundled one stands in.
    context.text_out(0, 0, b"x")
    assert [s.selected for s in context.fonts.substitutions] == ["Liberation Sans"]
    context.set_world_transform(2.0, 0.0, 0.0, 3.0, 1.0, 0.5)
    assert context.mapping.world == (2.0, 0.0, 0.0, 3.0, 1.0, 0.5)
    assert context.mapping.device_point(2, 2) == (5, 7)
    # Scaled text draws in GM_ADVANCED.
    context.ext_text_out(0, 0, b"x")
    context.set_graphics_mode(3)
    assert context.mapping.graphics_mode == 2
    context.set_graphics_mode(1)
    context.set_world_transform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    assert context.mapping.world == (2.0, 0.0, 0.0, 3.0, 1.0, 0.5)  # It stays, and cannot be changed.


def test_gdi_vocabulary_names_the_new_calls():
    assert {"set_graphics_mode", "set_world_transform"} <= set(dir(GDI))
