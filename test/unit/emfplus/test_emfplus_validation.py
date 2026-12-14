"""What GDI+ accepts, beyond fields that fit."""

import struct
from dataclasses import replace

import pytest

from pillow_wmf import emf
from pillow_wmf.emf.variable import Comment
from pillow_wmf.emfplus import (
    ClipRects,
    Limits,
    ObjectType,
    PathTypes,
    Payload,
    Points,
    drawing,
    effects,
    fixed,
    interpret_object,
    interpret_record,
    system,
)
from pillow_wmf.emfplus.brushes import PathGradientBrush, SolidBrush, TextureBrush
from pillow_wmf.emfplus.constants import MetafileType, PenAlignment, PixelFormat
from pillow_wmf.emfplus.images import Bitmap, MetafileImage, Palette
from pillow_wmf.emfplus.objects import Font, ImageAttributes, StringFormat
from pillow_wmf.emfplus.paths import AdjustableArrowCap, CustomLineCap, Path
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.regions import Region
from pillow_wmf.emfplus.validation import (
    accepted,
    cap_length,
    compound_used,
    dash_pattern_used,
    effect_accepted,
    file_header,
    object_accepted,
    path_types_accepted,
)

LINE = Path.create([(0, 0), (1, 1)], b"\0\1")
BAD_PATH = Path.create([(0, 0)] * 3, b"\0\1\0")
EMPTY_PATH = Path.create([], b"")
SOLID = SolidBrush(0xFF000000)
PIXEL = Bitmap.create(1, 1, PixelFormat.ARGB_32BPP, bytes(4))


@pytest.mark.parametrize(
    ("types", "expected"),
    [
        ("", False),
        ("00", True),
        ("03", True),
        ("0001", True),
        ("0101", True),
        ("0000", False),
        ("000100", False),
        ("00010001", True),
        ("00030303", True),
        ("000303", False),
        ("0003030301", True),
        ("00030303030303", True),
        ("0003038303", False),
        ("03030303", True),
        ("0301", False),
        ("000181", True),
        ("00810101", True),
        ("008101", False),
        ("008100", False),
        ("0002", False),
        ("3021", True),
        ("0009", True),
    ],
)
def test_path_types(types, expected):
    assert path_types_accepted(bytes.fromhex(types)) is expected


def test_empty_and_malformed_paths_are_refused_wherever_they_are():
    assert object_accepted(LINE)
    for path in BAD_PATH, EMPTY_PATH:
        assert not object_accepted(path)
        assert not object_accepted(Region.combined(1, Region.empty(), Region.path(path)))
        assert not object_accepted(PathGradientBrush(0, 0, (0, 0), (), path))
        assert not object_accepted(CustomLineCap(0, 0, None, path))
    assert object_accepted(PathGradientBrush(0, 0, (0, 0), (), Points.floats([])))


def test_versions():
    for version in 0xDBC01000, 0xDBC01001, 0xDBC01FFF:
        assert object_accepted(replace(SOLID, version=version))
    for version in 0, 0xDBC02001, 0xDBC00001:
        bad = replace(SOLID, version=version)
        assert not object_accepted(bad)
        assert not object_accepted(Pen(1.0, bad))
    assert not object_accepted(Region.path(replace(LINE, version=1)))
    assert not object_accepted(None)


def test_bitmaps():
    assert object_accepted(PIXEL)
    assert object_accepted(Bitmap.from_file(b"anything"))
    refused = [
        {"width": 0},
        {"width": -1},
        {"height": 0x2000000},
        {"data": bytes(3)},
        {"pixel_format": PixelFormat.UNDEFINED},
        {"pixel_format": 0x001A400E},
        {"width": 0x1FFFFFF, "height": 0x1FFFFFF},
    ]
    for change in refused:
        assert not object_accepted(replace(PIXEL, **change)), change
    # The stored stride does not matter.
    assert object_accepted(replace(PIXEL, stride=-5))
    indexed = Bitmap.create(1, 1, PixelFormat.INDEXED_8BPP, bytes(4), Palette((0,)))
    assert object_accepted(indexed)
    assert not object_accepted(replace(indexed, palette=Palette(())))


def test_textures_need_a_bitmap():
    assert object_accepted(TextureBrush(0, PIXEL))
    assert not object_accepted(TextureBrush(0, replace(PIXEL, width=0)))
    assert not object_accepted(TextureBrush(0, MetafileImage(MetafileType.EMF, b"")))


def test_metafile_types():
    assert not object_accepted(MetafileImage(MetafileType.WMF, b""))
    for kind in 0, MetafileType.EMF, MetafileType.EMF_PLUS_DUAL, 6:
        assert object_accepted(MetafileImage(kind, b""))


def test_string_formats():
    assert object_accepted(StringFormat())
    assert object_accepted(StringFormat(tracking=0.0))
    for tracking in -1.0, float("inf"), float("nan"):
        assert not object_accepted(StringFormat(tracking=tracking))


def test_objects_without_further_checks():
    for value in Font(-1.0, 99, 0, ""), ImageAttributes(99), Region.empty():
        assert object_accepted(value)


def test_pens():
    assert object_accepted(Pen(-1.0, SOLID, 99, join=3, start_cap=99))
    assert not object_accepted(Pen(1.0, SOLID, join=4))
    assert not object_accepted(Pen(1.0, TextureBrush(0, None)))
    assert not object_accepted(Pen(1.0, SOLID, custom_end_cap=AdjustableArrowCap(1, 1, join=4)))


def test_bad_dashes_and_compounds_do_not_refuse_the_pen():
    for pattern, used in ((1.0, 2.0), True), ((1.0, 0.0), False), ((), False), ((float("nan"),), False):
        pen = Pen(1.0, SOLID, dash_pattern=pattern)
        assert dash_pattern_used(pen) is used
        assert object_accepted(pen)
    assert not dash_pattern_used(Pen(1.0, SOLID))
    for compound, used in (
        ((0.0, 1.0), True),
        ((0.0, 0.5, 0.5, 1.0), True),
        ((0.0,), False),
        ((0.5, 0.0), False),
        ((-0.5, 0.0), False),
        ((0.5, 1.5), False),
        ((), False),
    ):
        pen = Pen(1.0, SOLID, compound=compound)
        assert compound_used(pen) is used
        assert object_accepted(pen)
    assert not compound_used(Pen(1.0, SOLID, compound=(0.0, 1.0), alignment=PenAlignment.INSET))


def test_filled_line_caps_must_reach_into_the_line():
    below = Path.create([(-1, -3), (1, -3), (0, 0)], b"\0\1\x81")
    above = Path.create([(-1, 3), (1, 3), (0, 0)], b"\0\1\x81")
    assert cap_length(below) == 3
    assert cap_length(above) == 0
    assert object_accepted(CustomLineCap(0, 0, below))
    assert not object_accepted(CustomLineCap(0, 0, above))
    assert object_accepted(CustomLineCap(0, 0, above, LINE))
    assert object_accepted(CustomLineCap(0, 0, None, above))
    assert object_accepted(CustomLineCap(0, 0))
    assert not object_accepted(CustomLineCap(0, 0, below, join=4))
    # The closing edge counts only in a closed path.
    points = [(-1, -3), (0, -1), (1, -3)]
    assert cap_length(Path.create(points, b"\0\1\x81")) == 3
    assert cap_length(Path.create(points, b"\0\1\1")) == 1
    assert cap_length(Path.create([(3e38, 3e38), (-3e38, -3e38)], b"\0\1")) >= 0
    assert cap_length(Path.create([(0, -5)], b"\0")) == 0


def test_records():
    two = Points.integers([(0, 0), (1, 1)])
    three = Points.integers([(0, 0), (1, 1), (2, 0)])
    none = Points.integers([])
    rect = (0, 0, 1, 1)
    assert accepted(drawing.DrawLines(two, pen=0))
    assert not accepted(drawing.DrawLines(none, pen=0))
    assert accepted(drawing.DrawImagePoints(0, 2, rect, three, image=0))
    assert not accepted(drawing.DrawImagePoints(0, 2, rect, two, image=0))
    assert accepted(drawing.FillRects(0, (rect,)))
    assert not accepted(drawing.DrawRects((), pen=0))
    assert accepted(drawing.DrawString(0, 0, rect, "a", font=0))
    assert not accepted(drawing.DrawString(0, 0, rect, "", font=0))
    assert not accepted(drawing.DrawDriverString(0, 0, (), Points.floats([]), font=0))
    assert accepted(system.SetTSClip(ClipRects.integers([])))
    assert accepted(system.MultiFormatStart((0,)))
    assert not accepted(system.MultiFormatStart(()))
    assert accepted(system.MultiFormatStart((), trailing=bytes(4)))
    assert accepted(fixed.SetClipPath(path=200, combine=15))
    assert not accepted(None)
    assert not accepted(interpret_record(0x4009, 0, b"\0\0\0", Limits()))


def test_object_records():
    for object_id, data, expected in ((0, b"1234", True), (63, b"1234", True), (255, b"1234", True)) + (
        (64, b"1234", False),
        (254, b"1234", False),
        (0, b"123", False),
    ):
        assert accepted(system.Object(data, object_id=object_id, object_type=1)) is expected
    assert not accepted(system.Object(b"1234", 9, object_id=0, object_type=1, continued=True))


def test_effects():
    assert effect_accepted(effects.Blur(256.0, 7))
    assert not effect_accepted(effects.Blur(256.5, 0))
    assert not effect_accepted(effects.Blur(float("nan"), 0))
    assert not effect_accepted(effects.Sharpen(1.0, 100.5))
    assert effect_accepted(effects.Levels(100, -100, 0))
    assert not effect_accepted(effects.Levels(-1, 0, 0))
    assert not effect_accepted(effects.Tint(181, 0))
    assert effect_accepted(effects.ColorMatrix((0.0,) * 25))
    assert effect_accepted(effects.RedEyeCorrection(((0, 0, 1, 1),)))
    assert not effect_accepted(effects.RedEyeCorrection(((0, 0, 1, 0),)))
    assert not effect_accepted(effects.RedEyeCorrection(()))
    assert not effect_accepted(None)


def test_effect_parameters():
    """Every effect's parameters by size, all bytes distinct."""
    sizes = {
        effects.Blur: 8,
        effects.Sharpen: 8,
        effects.ColorMatrix: 100,
        effects.BrightnessContrast: 8,
        effects.HueSaturationLightness: 12,
        effects.Levels: 12,
        effects.Tint: 8,
        effects.ColorBalance: 12,
        effects.ColorCurve: 12,
        effects.ColorLookupTable: 1024,
    }
    assert {*sizes, effects.RedEyeCorrection} == set(effects.EFFECT_CLASSES.values())
    for cls, size in sizes.items():
        data = (bytes(range(0x3C, 0x60)) * 30)[:size]
        effect = effects.read_effect(cls.guid, data, Limits())
        assert type(effect) is cls
        assert effect.to_bytes() == data
        for wrong in data[:-1], data + b"\0":
            assert system.SerializableObject(cls.guid, wrong).effect() is None
    table = effects.ColorLookupTable(bytes(256), b"\1" * 256, b"\2" * 256, b"\3" * 256)
    assert table.to_bytes()[::256] == b"\0\1\2\3"
    areas = struct.pack("<I4i", 1, 1, 2, 3, 4) + b"more"
    effect = effects.read_effect(effects.RedEyeCorrection.guid, areas, Limits())
    assert effect == effects.RedEyeCorrection(((1, 2, 3, 4),), b"more")
    assert effect.to_bytes() == areas


def metafile(*records):
    return emf.Metafile.build(records)


def test_file_header():
    header = system.Header(dual=True)
    comment = Comment(Payload((header, fixed.GetDC())).to_bytes())
    assert file_header(metafile(comment)) == header
    assert file_header(metafile(Comment(b"GDIC"), comment)) is None
    assert file_header(metafile()) is None
    for bad in (
        replace(header, dpi_x=0),
        replace(header, dpi_y=-96),
        replace(header, version=1),
        fixed.SetWorldTransform((0.0,) * 6),
    ):
        assert file_header(metafile(Comment(Payload((bad,)).to_bytes()))) is None
    short = struct.pack("<HHII", 0x4001, 0, 24, 12) + bytes(12)
    assert file_header(metafile(Comment(b"EMF+" + short))) is None


def test_interpretation_feeds_validation():
    data = replace(LINE, version=0xDBC01001).to_bytes()
    assert object_accepted(interpret_object(ObjectType.PATH, data, Limits()))
    assert not object_accepted(interpret_object(ObjectType.PATH, data[:-5], Limits()))


def test_path_types_are_checked_after_decoding_runs():
    points = Points.relative([(0, 0), (1, 1), (2, 2), (3, 3)])
    assert object_accepted(Path(points, PathTypes(4, b"\0\xc3", True)))
    assert not object_accepted(Path(points, PathTypes(4, b"\x41\xc2\x41", True)))
