import pytest

from pillow_wmf.binary import FormatError, Limits, Reader, ResourceLimitError
from pillow_wmf.emfplus import ClipRects, PathTypes, PointEncoding, Points
from pillow_wmf.emfplus.encodings import pack_delta, read_delta

LIMITS = Limits()
RELATIVE = 0x0800


@pytest.mark.parametrize(
    ("value", "encoded"),
    [
        (0, "80"),
        (1, "81"),
        (63, "bf"),
        (-1, "ff"),
        (-64, "c0"),
        (64, "0040"),
        (-65, "7fbf"),
        (16383, "3fff"),
        (-16384, "4000"),
    ],
)
def test_relative_integers(value, encoded):
    data = bytes.fromhex(encoded)
    assert pack_delta(value) == data
    assert read_delta(data, 0) == (value, len(data))


def test_every_relative_integer_round_trips():
    for value in range(-0x4000, 0x4000):
        data = pack_delta(value)
        assert read_delta(data, 0) == (value, len(data))
    for value in -0x4001, 0x4000:
        with pytest.raises(ValueError, match="15 bits"):
            pack_delta(value)


def test_relative_points_keep_a_longer_encoding():
    data = bytes.fromhex("0001 81 80 0002")
    points = Points.read(Reader(data + b"rest"), 2, RELATIVE, LIMITS)
    assert points == Points(PointEncoding.RELATIVE, 2, data)
    assert points.coordinates == ((1, 1), (1, 3))
    assert Points.relative(points.coordinates).data == bytes.fromhex("81 81 80 82")


def test_relative_points_add_up_in_16_bits():
    data = bytes.fromhex("3fff 80 3fff 80 3fff 80")
    points = Points(PointEncoding.RELATIVE, 3, data)
    assert points.coordinates == ((16383, 0), (32766, 0), (-16387, 0))


def test_truncated_relative_points_are_malformed():
    for data in (b"\x81", b"\x81\x01", b"\x81\x81\x81", b""):
        with pytest.raises(FormatError):
            Points.read(Reader(data), 2, RELATIVE, LIMITS)


def test_compact_chooses_the_smallest_exact_encoding():
    assert Points.compact([(0, 0), (10, 5)]).encoding is PointEncoding.RELATIVE
    assert Points.compact([(1000, 1000), (5000, 9000)]).encoding is PointEncoding.INTEGER
    assert Points.compact([(-30000, 0), (30000, 0)]).encoding is PointEncoding.INTEGER
    assert Points.compact([(0, 0.5)]).encoding is PointEncoding.FLOAT
    assert Points.compact([(40000, 0)]).encoding is PointEncoding.FLOAT
    assert Points.compact([(float("inf"), float("nan"))]).encoding is PointEncoding.FLOAT
    for points in [(0.0, 0.0), (10.0, 5.0)], [(1.5, 2.0)]:
        assert Points.compact(points).coordinates == tuple(points)


def test_point_limit_is_checked_before_the_points_are_read():
    with pytest.raises(ResourceLimitError, match="Point count"):
        Points.read(Reader(bytes(80)), 10, 0, Limits(max_points=9))
    with pytest.raises(FormatError) as error:
        Points.read(Reader(bytes(80)), 11, 0, Limits(max_points=9))
    assert not isinstance(error.value, ResourceLimitError)


def test_run_length_types_by_hand():
    # A start point, 3 Bezier points, 2 line points and a closing line point.
    data = bytes.fromhex("00 c3 42 81")
    types = PathTypes.read(Reader(data + b"\xff"), 7, True)
    assert types == PathTypes(7, data, True)
    assert types.values == bytes.fromhex("00 03 03 03 01 01 81")
    assert PathTypes.runs(types.values) == types


def test_long_runs_are_split():
    types = PathTypes.runs(b"\0" + b"\3" * 130)
    assert types.data == bytes.fromhex("00 ff ff c4")
    assert types.values == b"\0" + b"\3" * 130


def test_run_length_errors():
    for data, count in ((b"\x43", 2), (b"\x00", 2), (b"\x40\x40", 1)):
        with pytest.raises(FormatError):
            PathTypes.read(Reader(data), count, True)
    with pytest.raises(ValueError, match="bit 6"):
        PathTypes.runs(b"\x41")
    # An empty run is valid, though no writer needs one.
    assert PathTypes.read(Reader(b"\x40\x00"), 1, True).values == b"\0"


def test_compressed_clip_rectangles_by_hand():
    # (10, 20, 30, 60): top counts from the previous bottom, bottom from top.
    first = "8a 94 9e a8"
    # (12, 50, 33, 55), from left 10, bottom 60 and right 30.
    second = "82 f6 83 85"
    data = bytes.fromhex(first + second)
    rects = ClipRects.read(Reader(data), 2, True, LIMITS)
    assert rects.rectangles == ((10, 20, 30, 60), (12, 50, 33, 55))
    assert ClipRects.relative(rects.rectangles) == rects
    with pytest.raises(FormatError):
        ClipRects.read(Reader(data[:-1]), 2, True, LIMITS)


def test_clip_rectangles_as_integers():
    rects = ClipRects.integers([(-1, 2, 70000, 4)])
    assert rects.data.hex(" ", 4) == "ffffffff 02000000 70110100 04000000"
    assert rects.rectangles == ((-1, 2, 70000, 4),)
