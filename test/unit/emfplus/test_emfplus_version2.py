"""What GDI+ draws otherwise when it is started as version 2."""

import struct
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from pillow_wmf import PlaceableHeader, Recorder, UnsupportedOperation, render
from pillow_wmf.binary import Limits
from pillow_wmf.emfplus import Graphics, WindowGraphics, Writer, play, play_wmf
from pillow_wmf.emfplus.constants import InterpolationMode, MetafileType, PixelFormat, SmoothingMode, UnitType
from pillow_wmf.emfplus.drawing import DrawImage, DrawImagePoints, Points
from pillow_wmf.emfplus.fixed import SetAntiAliasMode, SetInterpolationMode
from pillow_wmf.emfplus.images import Bitmap, MetafileImage
from pillow_wmf.emfplus.wmf_picture import converted, stated_window
from pillow_wmf.plugin import WmfImageFile
from pillow_wmf.wmf import Metafile, UnknownRecord

FIXTURES = Path(__file__).resolve().parents[2] / "compatibility/emf"
NO_OBJECT = 0xFFFFFFFF
RED, WHITE = (255, 0, 0), (255, 255, 255)
A, B = ((10, 15), (150, 128)), ((3, 4), (80, 60))


def image_file(place=(2.5, 2, 3, 4), *, image=None, source=(0, 0, 1, 1), smoothing=SmoothingMode.ANTI_ALIAS_8X4):
    """One red pixel, or another image, drawn at ``place``."""
    writer = Writer()
    image = writer.define(0, image or Bitmap.create(1, 1, PixelFormat.ARGB_32BPP, b"\0\0\xff\xff"))
    writer.add(SetAntiAliasMode(anti_alias=smoothing != SmoothingMode.NONE, mode=smoothing))
    writer.add(SetInterpolationMode(mode=InterpolationMode.NEAREST_NEIGHBOR))
    if isinstance(place[0], tuple):
        writer.add(DrawImagePoints(NO_OBJECT, UnitType.PIXEL, source, Points.floats(place), image=image))
    else:
        writer.add(DrawImage(NO_OBJECT, UnitType.PIXEL, source, place, image=image))
    return writer.metafile(bounds=(0, 0, 9, 9), frame=(0, 0, 238, 238)).to_bytes()


def wmf_file(*steps, placeable=None):
    """Calls of windows, one coordinate pair each for the origin and the extent, and ``draw`` for a shape."""
    dc = Recorder()
    for step in steps:
        match step:
            case "draw":
                dc.select_object(dc.create_brush(0, 0x0000FF, 0))
                dc.pat_blt(30, 30, 15, 20, 0xF00021)
            case (origin, extent):
                if origin is not None:
                    dc.set_window_origin(*origin)
                if extent is not None:
                    dc.set_window_extent(*extent)
            case _:
                step(dc)
    return dc.to_bytes(**({"placeable": placeable} if placeable else {}))


def window(*steps):
    return stated_window(Metafile.from_bytes(wmf_file(*steps)))


def raw(function, *words):
    return lambda dc: dc.records.append(UnknownRecord(function, struct.pack(f"<{len(words)}h", *words)))


def test_the_edges_of_images_are_smooth():
    data = image_file()
    first, second = (render(data, (10, 10), gdiplus_version=version) for version in (1, 2))
    assert set(first.get_flattened_data()) == {RED, WHITE}
    assert render(data, (10, 10)).tobytes() == first.tobytes()
    partly = set(second.get_flattened_data()) - {RED, WHITE}
    assert partly and all(red == 255 and green == blue for red, green, blue in partly)


def test_edges_stay_hard_without_smoothing():
    data = image_file(smoothing=SmoothingMode.NONE)
    assert render(data, (10, 10), gdiplus_version=2).tobytes() == render(data, (10, 10)).tobytes()


@pytest.mark.parametrize("surface", (Graphics, WindowGraphics))
def test_every_surface_takes_the_version(surface):
    pictures = []
    for version in (1, 2):
        graphics = surface(10, 10, gdiplus_version=version)
        assert not play(image_file(), graphics)
        pictures.append(graphics.image.tobytes())
    assert pictures[0] != pictures[1]


def test_the_version_reaches_metafiles_in_the_picture():
    inner = MetafileImage(MetafileType.EMF_PLUS_DUAL, image_file())
    data = image_file((0, 0, 10, 10), image=inner, source=(0, 0, 10, 10), smoothing=SmoothingMode.NONE)
    assert render(data, (10, 10), gdiplus_version=2).tobytes() != render(data, (10, 10)).tobytes()


@pytest.mark.parametrize("version", (0, 3, "2", None))
@pytest.mark.parametrize("playback", ("gdi", "gdi+"))
def test_other_versions_are_refused(version, playback):
    with pytest.raises(ValueError, match="version of GDI"):
        render(image_file(), (10, 10), playback=playback, gdiplus_version=version)
    with pytest.raises(ValueError, match="version of GDI"):
        Graphics(10, 10, gdiplus_version=version)


def test_the_version_changes_nothing_that_gdi_draws():
    plain = wmf_file(A, "draw")
    dual = (FIXTURES / "emfplus-dual-differing.emf").read_bytes()
    for data, playback in ((plain, None), (plain, "gdi"), (dual, "gdi")):
        first, second = (render(data, (32, 32), playback=playback, gdiplus_version=version) for version in (1, 2))
        assert first.info["wmf_playback"] == "gdi" and first.tobytes() == second.tobytes()


def test_the_plugin_takes_the_version():
    data = image_file()
    with WmfImageFile(BytesIO(data)) as image:
        with pytest.raises(ValueError):
            image.load(gdiplus_version=3)
        image.load(size=(10, 10), gdiplus_version=2)
        assert image.tobytes() == render(data, (10, 10), gdiplus_version=2).tobytes()
        image.load()
        with pytest.raises(ValueError, match="already loaded"):
            image.load(gdiplus_version=2)


@pytest.mark.parametrize(
    ("steps", "expected"),
    (
        ((A, "draw"), A),
        (((None, A[1]), "draw"), ((0, 0), A[1])),
        ((((5, 6), (-150, -128)), "draw"), ((5, 6), A[1])),
        ((A, B, "draw"), B),
        ((A, "draw", B, "draw"), A),
        (("draw", A, B, "draw"), A),
        (((A[0], None), "draw", (None, A[1]), "draw"), A),
        (((None, A[1]), "draw", (A[0], None), "draw"), A),
        # Neither a scaled nor a saved window is another one.
        ((A, lambda dc: dc.scale_window_extent(1, 2, 1, 2), "draw"), A),
        ((A, lambda dc: dc.save_dc(), B, "draw"), A),
        ((A, lambda dc: dc.move_to(1, 1), B, "draw"), A),
        ((A, lambda dc: dc.create_pen(0, 0, 0), B, "draw"), B),
        # Nothing states a size.
        (("draw",), None),
        (((A[0], None), "draw"), None),
        ((A, (None, (0, 0)), "draw"), None),
        (((None, (0, 90)), "draw", A, "draw"), None),
        (((None, (0, 0)), A, "draw"), A),
        # The function word counts exactly.
        ((B, raw(0x050C, 128, 150), "draw"), B),
        ((B, raw(0x020C, 128, 150, 7, 9), "draw"), (B[0], A[1])),
        ((B, raw(0x000C, 128, 150), "draw"), B),
        ((A, raw(0x0940, 1), B, "draw"), A),
    ),
)
def test_the_window_that_a_file_states(steps, expected):
    assert window(*steps) == expected


@pytest.mark.parametrize("damaged", (raw(0x020B, 9), raw(0x020C, 128)))
def test_a_window_record_cut_short_leaves_no_window(damaged):
    assert window(damaged, A, "draw") is None
    assert window(A, damaged, "draw") is None
    assert window("draw", damaged, A, "draw") is None
    with pytest.raises(UnsupportedOperation, match="damaged window record"):
        window(A, "draw", damaged)


def test_a_stated_window_is_the_frame():
    metafile = Metafile.from_bytes(wmf_file(A, "draw"))
    first, second = (
        converted(metafile, Graphics(8, 8, gdiplus_version=version), Limits(), strict=True)[0].header
        for version in (1, 2)
    )
    assert second.bounds == (30, 30, 44, 49)  # Pixels, unlike in version 1.
    assert second.frame == (265, 396, 4208, 3753)
    assert first.bounds != second.bounds


def test_a_stated_window_places_the_drawing():
    def box(data, version):
        graphics = Graphics(150, 128, gdiplus_version=version)
        play_wmf(data, graphics)
        red = Image.new("L", graphics.image.size)
        red.putdata([255 * (pixel == RED) for pixel in graphics.image.get_flattened_data()])
        return red.getbbox()

    data = wmf_file(A, "draw")
    assert box(data, 1) == (0, 0, 150, 128)
    assert box(data, 2) == (20, 15, 35, 35)
    placeable = wmf_file(A, "draw", placeable=PlaceableHeader(0, 0, 150, 128))
    assert box(placeable, 2) == box(placeable, 1)
