"""EMF+ object layouts, specified by hand rather than by the encoder."""

import random
import struct
from dataclasses import replace

import pytest

from pillow_wmf import emf, wmf
from pillow_wmf.emfplus import (
    OBJECT_CLASSES,
    Limits,
    ObjectType,
    PathTypes,
    PointEncoding,
    Points,
    ResourceLimitError,
    UnknownObject,
    decode_object,
    interpret_object,
    system,
    validation,
)
from pillow_wmf.emfplus.brushes import (
    BlendColors,
    BlendFactors,
    HatchBrush,
    LinearGradientBrush,
    PathGradientBrush,
    SolidBrush,
    TextureBrush,
)
from pillow_wmf.emfplus.constants import (
    VERSION_1,
    BitmapType,
    BrushType,
    CombineMode,
    CustomLineCapType,
    ImageType,
    LineCap,
    LineJoin,
    MetafileType,
    PixelFormat,
    RegionNodeType,
    UnitType,
)
from pillow_wmf.emfplus.images import Bitmap, MetafileImage, Palette
from pillow_wmf.emfplus.objects import Font, ImageAttributes, StringFormat
from pillow_wmf.emfplus.paths import AdjustableArrowCap, CustomLineCap, Path
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.regions import Region, RegionNode

LIMITS = Limits()
VERSION = "0210c0db"
MATRIX = (1.0, 0.0, 0.0, 1.0, 2.0, 3.0)
MATRIX_BYTES = "0000803f 00000000 00000000 0000803f 00000040 00004040"

# A triangle in 16-bit coordinates that reaches below the origin.
TRIANGLE = Path(Points.integers([(-2, -4), (0, 0), (2, -4)]), PathTypes.plain(b"\0\1\x81"), winding=True)
TRIANGLE_BYTES = VERSION + "03000000 00600000 feff fcff 0000 0000 0200 fcff 000181 00"

# Four points by distance and their types as a run: one Bezier segment.
CURVE = Path(Points.relative([(0, 0), (1, 0), (2, 0), (3, 100)]), PathTypes.runs(b"\0\3\3\3"))
CURVE_BYTES = VERSION + "04000000 00180000 8080 8180 8180 81 0064 000000 00c3 0000"

SOLID = SolidBrush(0xFF112233)
SOLID_BYTES = VERSION + "00000000 332211ff"

ARROW = AdjustableArrowCap(2.0, 3.0, 1.0, 1, join=LineJoin.ROUND)
ARROW_BYTES = (
    VERSION
    + "01000000 00000040 00004040 0000803f 01000000 00000000 00000000 02000000 00002041 0000803f"
    + "00000000" * 4
)

PIXELS = bytes.fromhex("0000ff00 00ff0000")
BITMAP = Bitmap(1, 2, 4, PixelFormat.RGB_32BPP, PIXELS)
BITMAP_BYTES = VERSION + "01000000 01000000 02000000 04000000 09200200 00000000" + PIXELS.hex()
INDEXED = Bitmap(9, 1, 4, PixelFormat.INDEXED_1BPP, b"\xaa\x80\0\0", Palette((0xFF000000, 0xFFFFFFFF), 2))
INDEXED_BYTES = (
    VERSION + "01000000 09000000 01000000 04000000 01010300 00000000" + "02000000 02000000 000000ff ffffffff aa800000"
)

EXAMPLES = [
    (SOLID, SOLID_BYTES),
    (HatchBrush(6, 0xFF000000, 0x80FFFFFF), VERSION + "01000000 06000000 000000ff ffffff80"),
    (
        TextureBrush(1, BITMAP, MATRIX, gamma_corrected=True, do_not_transform=True),
        VERSION + "02000000 82010000 01000000" + MATRIX_BYTES + BITMAP_BYTES,
    ),
    (
        LinearGradientBrush.create(
            (0.0, 1.0, 2.0, 4.0),
            0xFF0000FF,
            0xFFFF0000,
            wrap_mode=4,
            transform=MATRIX,
            preset_colors=BlendColors((0.0, 1.0), (1, 2)),
            horizontal_blend=BlendFactors((0.0, 1.0), (0.5, 2.0)),
            vertical_blend=BlendFactors((1.0,), (3.0,)),
            gamma_corrected=True,
        ),
        VERSION
        + "04000000 9e000000 04000000 00000000 0000803f 00000040 00008040"
        + "ff0000ff 0000ffff ff0000ff 0000ffff"
        + MATRIX_BYTES
        + "02000000 00000000 0000803f 01000000 02000000"
        + "02000000 00000000 0000803f 0000003f 00000040"
        + "01000000 0000803f 00004040",
    ),
    (
        PathGradientBrush(0, 0xFF0000FF, (1.0, 2.0), (3, 4), TRIANGLE, focus_scales=(0.5, 0.5)),
        VERSION
        + "03000000 41000000 00000000 ff0000ff 0000803f 00000040 02000000 03000000 04000000"
        + "1c000000"
        + TRIANGLE_BYTES
        + "02000000 0000003f 0000003f",
    ),
    (
        PathGradientBrush(
            0,
            5,
            (1.0, 2.0),
            (),
            Points.floats([(1, 2)]),
            MATRIX,
            BlendColors((0.0,), (7,)),
            BlendFactors((1.0,), (3.0,)),
        ),
        VERSION
        + "03000000 0e000000 00000000 05000000 0000803f 00000040 00000000"
        + "01000000 0000803f 00000040"
        + MATRIX_BYTES
        + "01000000 00000000 07000000"
        + "01000000 0000803f 00004040",
    ),
    (Pen(2.0, SOLID, UnitType.PIXEL), VERSION + "00000000 00000000 02000000 00000040" + SOLID_BYTES),
    (
        Pen(
            2.0,
            SOLID,
            transform=MATRIX,
            start_cap=LineCap.CUSTOM,
            end_cap=LineCap.ROUND,
            join=LineJoin.BEVEL,
            miter_limit=4.0,
            line_style=5,
            dash_cap=3,
            dash_offset=1.0,
            dash_pattern=(3.0, 1.0),
            alignment=4,
            compound=(0.0, 0.5),
            custom_start_cap=ARROW,
            custom_end_cap=ARROW,
        ),
        VERSION
        + "00000000 ff1f0000 00000000 00000040"
        + MATRIX_BYTES
        + "ff000000 02000000 01000000 00008040 05000000 03000000 0000803f"
        + "02000000 00004040 0000803f"
        + "04000000"
        + "02000000 00000000 0000003f"
        + ("3c000000" + ARROW_BYTES) * 2
        + SOLID_BYTES,
    ),
    (TRIANGLE, TRIANGLE_BYTES),
    (CURVE, CURVE_BYTES),
    (
        Path.create([(0, 1), (2, 3)], [0, 0x21]),
        VERSION + "02000000 00000000 00000000 0000803f 00000040 00004040 0021 0000",
    ),
    (Region.infinite(), VERSION + "00000000 03000010"),
    (
        # (rectangle AND path) OR empty: each combination precedes its left and right sides.
        Region.combined(
            CombineMode.UNION,
            Region.combined(CombineMode.INTERSECT, Region.rect(1.0, 2.0, 3.0, 4.0), Region.path(TRIANGLE)),
            Region.empty(),
        ),
        VERSION
        + "04000000"
        + "02000000 01000000"
        + "00000010 0000803f 00000040 00004040 00008040"
        + "01000010 1c000000"
        + TRIANGLE_BYTES
        + "02000010",
    ),
    (BITMAP, BITMAP_BYTES),
    (INDEXED, INDEXED_BYTES),
    (
        Bitmap.from_file(b"\x89PNG\r"),
        VERSION + "01000000 00000000 00000000 00000000 00000000 01000000 89504e47 0d000000",
    ),
    (
        MetafileImage(MetafileType.EMF, b"EMF data"),
        VERSION + "02000000 03000000 08000000" + b"EMF data".hex(),
    ),
    (
        MetafileImage(MetafileType.WMF_PLACEABLE, b"WMF", bytes(range(24))),
        VERSION + "02000000 02000000 03000000" + bytes(range(24)).hex() + b"WMF\0".hex(),
    ),
    (
        Font(10.0, UnitType.POINT, 1, "Arial"),
        VERSION + "00002041 03000000 01000000 00000000 05000000 41007200690061006c00 0000",
    ),
    (
        StringFormat(
            flags=0x1000,
            language=0x0409,
            alignment=1,
            line_alignment=2,
            digit_substitution=1,
            digit_language=0x0401,
            first_tab_offset=1.0,
            hotkey_prefix=2,
            leading_margin=0.5,
            trailing_margin=2.0,
            tracking=1.0,
            trimming=3,
            tab_stops=(4.0,),
            ranges=((1, 2), (-1, 3)),
        ),
        VERSION
        + "00100000 09040000 01000000 02000000 01000000 01040000 0000803f 02000000"
        + "0000003f 00000040 0000803f 03000000 01000000 02000000"
        + "00008040 01000000 02000000 ffffffff 03000000",
    ),
    (
        ImageAttributes(4, 0xFF0000FF, 1, (5, 6)),
        VERSION + "05000000 04000000 ff0000ff 01000000 06000000",
    ),
    (
        CustomLineCap(LineCap.FLAT, 1.0, TRIANGLE, CURVE, start_cap=1, end_cap=2, join=3, fill_hot_spot=(1.0, 2.0)),
        VERSION
        + "00000000 03000000 00000000 0000803f 01000000 02000000 03000000 00002041 0000803f"
        + "0000803f 00000040 00000000 00000000"
        + "1c000000"
        + TRIANGLE_BYTES
        + "1c000000"
        + CURVE_BYTES,
    ),
    (ARROW, ARROW_BYTES),
]
NAMES = [type(value).__name__ for value, _ in EXAMPLES]


def decode(value, data: bytes, limits: Limits = LIMITS):
    return decode_object(value.object_type, data, limits)


@pytest.mark.parametrize(("value", "data"), EXAMPLES, ids=NAMES)
def test_hand_specified_object(value, data):
    expected = bytes.fromhex(data)
    assert value.to_bytes() == expected
    assert decode(value, expected) == value
    record = system.Object.create(5, value)
    assert (record.object_type, record.object_id) == (value.object_type, 5)
    assert record.decode() == record.interpret() == value


def test_every_object_type_has_a_class_and_an_example():
    expected = {(kind, None) for kind in ObjectType if kind}
    for kind, variants in (
        (ObjectType.BRUSH, BrushType),
        (ObjectType.IMAGE, (ImageType.BITMAP, ImageType.METAFILE)),
        (ObjectType.CUSTOM_LINE_CAP, CustomLineCapType),
    ):
        expected.remove((kind, None))
        expected |= {(kind, variant) for variant in variants}
    assert set(OBJECT_CLASSES) == expected
    assert {type(value) for value, _ in EXAMPLES} == set(OBJECT_CLASSES.values())


@pytest.mark.parametrize(("value", "data"), EXAMPLES, ids=NAMES)
def test_truncated_extended_and_damaged_objects_are_lossless(value, data):
    data = bytes.fromhex(data)
    for length in range(len(data)):
        assert decode(value, data[:length]).to_bytes() == data[:length]
    for extra in b"\xa5", b"\0\0\0\0", b"\xa5" * 9:
        decoded = decode(value, data + extra)
        assert decoded.to_bytes() == data + extra
        assert not isinstance(decoded, UnknownObject)
    source = random.Random(44)
    for _ in range(300):
        damaged = bytearray(data)
        for _ in range(source.randrange(1, 4)):
            damaged[source.randrange(len(data))] = source.choice((0, 1, 0x40, 0x7F, 0x80, 0xFF))
        damaged = bytes(damaged)
        assert decode(value, damaged).to_bytes() == damaged
        interpreted = interpret_object(value.object_type, damaged, LIMITS)
        assert isinstance(validation.object_accepted(interpreted), bool)


def test_unknown_types_stay_opaque():
    for kind, data in (
        (0, VERSION),
        (10, VERSION),
        (127, VERSION),
        (ObjectType.BRUSH, VERSION + "05000000"),
        (ObjectType.IMAGE, VERSION + "00000000"),
        (ObjectType.CUSTOM_LINE_CAP, VERSION + "02000000"),
    ):
        data = bytes.fromhex(data)
        assert decode_object(kind, data, LIMITS) == UnknownObject(kind, data)
        assert interpret_object(kind, data, LIMITS) is None
        record = system.Object.create(1, UnknownObject(kind, data))
        assert (record.object_type, record.data) == (kind, data)


def test_any_version_is_kept():
    data = SolidBrush(1, version=0x12345678).to_bytes()
    assert decode_object(ObjectType.BRUSH, data, LIMITS).version == 0x12345678
    assert SolidBrush(1, version=VERSION_1).to_bytes()[:4] == bytes.fromhex("0110c0db")


def test_run_length_types_are_independent_of_relative_points():
    """GDI+ gives each its own flag, which the specification merges."""
    points = [(0, 0), (1, 0), (2, 0)]
    for stored in Points.floats(points), Points.integers(points), Points.relative(points):
        for types in PathTypes.plain(b"\0\1\1"), PathTypes.runs(b"\0\1\1"):
            path = Path(stored, types)
            decoded = decode_object(ObjectType.PATH, path.to_bytes(), LIMITS)
            assert decoded == path
            assert decoded.points.coordinates == tuple(points)
            assert decoded.types.values == b"\0\1\1"


def test_path_keeps_both_paddings_and_reserved_flags():
    data = bytearray(bytes.fromhex(CURVE_BYTES))
    data[12 - 4 : 12] = struct.pack("<I", 0x00015880)
    data[21:24] = b"abc"
    data[-2:] = b"de"
    path = decode_object(ObjectType.PATH, bytes(data), LIMITS)
    assert path.to_bytes() == data
    assert (path.points_padding, path.padding, path.reserved_flags) == (b"abc", b"de", 0x14080)
    assert path.points.encoding is PointEncoding.RELATIVE


def test_path_needs_one_type_per_point():
    with pytest.raises(ValueError, match="one type"):
        Path(Points.floats([(0, 0)]), PathTypes.plain(b"\0\1")).to_bytes()


def test_nested_object_sizes_are_checked():
    cap = bytes.fromhex(VERSION + "00000000 01000000" + "00000000" * 11)
    for size in 0, 26, 29, 0xFFFFFFFF:
        data = cap + struct.pack("<I", size) + bytes.fromhex(TRIANGLE_BYTES)
        decoded = decode_object(ObjectType.CUSTOM_LINE_CAP, data, LIMITS)
        assert decoded == UnknownObject(ObjectType.CUSTOM_LINE_CAP, data), size
    # Bytes after the path but within its size belong to it.
    data = cap + struct.pack("<I", 30) + bytes.fromhex(TRIANGLE_BYTES) + b"xy"
    assert decode_object(ObjectType.CUSTOM_LINE_CAP, data, LIMITS).fill_path.trailing == b"xy"


def test_pen_without_a_brush_is_malformed():
    data = bytes.fromhex(VERSION + "00000000 00000000 02000000 00000040")
    assert decode_object(ObjectType.PEN, data, LIMITS) == UnknownObject(ObjectType.PEN, data)


def test_pen_flags_outside_the_published_ones_survive():
    pen = Pen(1.0, SOLID, join=0, pen_type=3, reserved_flags=0xFFFFE000)
    assert decode_object(ObjectType.PEN, pen.to_bytes(), LIMITS) == pen
    with pytest.raises(ValueError, match="overlap"):
        replace(pen, reserved_flags=1).to_bytes()


def test_texture_without_an_image_is_kept_though_gdiplus_refuses_it():
    data = bytes.fromhex(VERSION + "02000000 00000000 00000000")
    brush = decode_object(ObjectType.BRUSH, data, LIMITS)
    assert brush == TextureBrush(0, None)
    assert brush.to_bytes() == data
    assert not validation.object_accepted(brush)


def test_deep_region_is_decoded_compared_and_evaluated_without_recursion():
    depth = 50_000
    region = Region(
        tuple(RegionNode(RegionNodeType.OR) for _ in range(depth))
        + tuple(RegionNode(RegionNodeType.RECT, (float(i), 0.0, 1.0, 1.0)) for i in range(depth + 1))
    )
    data = region.to_bytes()
    decoded = decode_object(ObjectType.REGION, data, LIMITS)
    assert decoded == region
    assert decoded.evaluate(lambda node: 1, lambda mode, left, right: left + right) == depth + 1
    with pytest.raises(ResourceLimitError, match="Region node"):
        decode_object(ObjectType.REGION, data, Limits(max_points=2 * depth))


def test_region_evaluation_keeps_the_sides_apart():
    leaves = [Region.rect(i, 0, 1, 1) for i in range(3)]
    left = Region.combined(CombineMode.EXCLUDE, Region.combined(CombineMode.UNION, leaves[0], leaves[1]), leaves[2])
    right = Region.combined(CombineMode.EXCLUDE, leaves[0], Region.combined(CombineMode.UNION, leaves[1], leaves[2]))

    def text(region):
        return region.evaluate(lambda node: str(node.value[0]), lambda mode, a, b: f"({a} {mode} {b})")

    assert text(left) == "((0 2 1) 4 2)"
    assert text(right) == "(0 4 (1 2 2))"


def test_region_node_count_must_match_the_tree():
    rect = "00000010" + "00000000" * 4
    for count, nodes in (
        (1, rect),  # Counts a node that is not there.
        (0, "01000000" + rect + rect),  # Counts too few.
        (1, "01000000" + rect + rect),
        (2, "01000000" + rect),  # Lacks the right side.
        (0xFFFFFFFF, rect),
        (0, ""),
    ):
        data = bytes.fromhex(VERSION + struct.pack("<I", count).hex() + nodes)
        assert decode_object(ObjectType.REGION, data, LIMITS) == UnknownObject(ObjectType.REGION, data), count


def test_region_with_an_unpublished_leaf():
    data = bytes.fromhex(VERSION + "00000000 07000010")
    region = decode_object(ObjectType.REGION, data, LIMITS)
    assert region.nodes == (RegionNode(0x10000007),)
    assert region.to_bytes() == data


def test_region_nodes_must_form_one_tree():
    rect = Region.rect(0, 0, 1, 1).nodes
    for nodes in (), rect * 2, (RegionNode(1), *rect):
        with pytest.raises(ValueError, match="one tree"):
            Region(nodes).to_bytes()
    with pytest.raises(ValueError, match="combining mode"):
        Region.combined(CombineMode.REPLACE, Region.empty(), Region.empty())


def test_object_counts_must_fit_the_data_and_the_limits():
    string_format = bytes.fromhex(VERSION + "00000000" * 12)
    cases = [
        (ObjectType.PATH, bytes.fromhex(VERSION), bytes(4), b"\0" * 100, 12),
        (ObjectType.BRUSH, bytes.fromhex(VERSION + "03000000") + bytes(20), b"", bytes(100), 4),
        (ObjectType.IMAGE, bytes.fromhex(INDEXED_BYTES)[:32], b"", bytes(100), 4),
        (ObjectType.STRING_FORMAT, string_format, bytes(4), bytes(100), 4),
        (ObjectType.STRING_FORMAT, string_format + bytes(4), b"", bytes(100), 8),
    ]
    for kind, head, tail, items, size in cases:
        for count in 200 // size, 0x80000000, 0xFFFFFFFF:
            data = head + struct.pack("<I", count) + tail + items
            assert isinstance(decode_object(kind, data, Limits(max_points=3)), UnknownObject)
        data = head + struct.pack("<I", 4) + tail + items
        assert not isinstance(decode_object(kind, data, LIMITS), UnknownObject)
        with pytest.raises(ResourceLimitError):
            decode_object(kind, data, Limits(max_points=3))


def test_bitmap_palette_belongs_to_uncompressed_indexed_formats():
    with pytest.raises(ValueError, match="palette"):
        replace(BITMAP, palette=Palette(())).to_bytes()
    with pytest.raises(ValueError, match="palette"):
        replace(INDEXED, palette=None).to_bytes()
    # A compressed image ignores its format, and GDI+ tests one bit of the type.
    bitmap = Bitmap(0, 0, 0, PixelFormat.INDEXED_8BPP, b"\xff\xd8\xff", bitmap_type=3)
    assert bitmap.compressed
    assert decode_object(ObjectType.IMAGE, bitmap.to_bytes(), LIMITS) == bitmap
    assert replace(BITMAP, bitmap_type=2).compressed is False


@pytest.mark.parametrize(
    ("width", "pixel_format", "expected"),
    [
        (1, PixelFormat.INDEXED_1BPP, 4),
        (33, PixelFormat.INDEXED_1BPP, 8),
        (3, PixelFormat.RGB_24BPP, 12),
        (3, PixelFormat.RGB565_16BPP, 8),
        (3, PixelFormat.PARGB_64BPP, 24),
    ],
)
def test_bitmap_row_size(width, pixel_format, expected):
    palette = Palette((0,)) if pixel_format == PixelFormat.INDEXED_1BPP else None
    bitmap = Bitmap.create(width, 1, pixel_format, bytes(expected), palette)
    assert bitmap.row_size == bitmap.stride == expected
    assert bitmap.bitmap_type == BitmapType.PIXEL


def test_embedded_metafiles():
    picture = emf.Metafile.build([emf.fixed.MoveToEx(2, -3)])
    image = MetafileImage(MetafileType.EMF_PLUS_ONLY, picture.to_bytes())
    decoded = decode_object(ObjectType.IMAGE, image.to_bytes(), LIMITS)
    assert decoded.metafile() == picture

    drawing = wmf.Metafile.build([], placeable=wmf.PlaceableHeader(0, 0, 100, 200))
    image = MetafileImage.from_placeable(drawing.to_bytes())
    decoded = decode_object(ObjectType.IMAGE, image.to_bytes(), LIMITS)
    assert decoded.metafile().to_bytes() == drawing.to_bytes()
    assert len(decoded.data) == len(drawing.to_bytes()) - 22
    with pytest.raises(ValueError, match="24 bytes"):
        replace(image, placeable=b"").to_bytes()


def test_metafile_size_must_fit():
    data = MetafileImage(MetafileType.EMF, b"1234").to_bytes()
    for size in 5, 0xFFFFFFFF:
        damaged = data[:12] + struct.pack("<I", size) + data[16:]
        assert decode_object(ObjectType.IMAGE, damaged, LIMITS) == UnknownObject(ObjectType.IMAGE, damaged)


def test_signalling_nan_in_an_object():
    """Some Python versions cannot keep it, and then the object must stay opaque."""
    data = Pen(1.0, SOLID).to_bytes().replace(struct.pack("<f", 1.0), bytes.fromhex("0100807f"))
    assert decode_object(ObjectType.PEN, data, LIMITS).to_bytes() == data
    assert interpret_object(ObjectType.PEN, data, LIMITS).brush == SOLID


def test_parts_are_not_decoded():
    part = system.Object(b"\0" * 8, 100, object_id=1, object_type=2, continued=True)
    with pytest.raises(ValueError, match="assembled"):
        part.decode()
    with pytest.raises(ValueError, match="assembled"):
        part.interpret()
