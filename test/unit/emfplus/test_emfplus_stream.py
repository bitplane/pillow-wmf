"""EMF+ comments and objects split over records and comments."""

import struct
from pathlib import Path as FilePath

import pytest

from pillow_wmf import TraceContext, emf
from pillow_wmf.emf.variable import Comment as EmfComment
from pillow_wmf.emfplus import (
    FormatError,
    Limits,
    ObjectAssembler,
    ObjectType,
    Payload,
    ResourceLimitError,
    UnknownObject,
    UnknownRecord,
    assemble,
    fixed,
    payloads,
    system,
)
from pillow_wmf.emfplus.brushes import SolidBrush
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.system import MAX_PART_SIZE, MAX_RECORD_SIZE

RECORDINGS = sorted((FilePath(__file__).resolve().parent / "recordings").glob("*.emf"))
FIXTURES = sorted((FilePath(__file__).resolve().parents[2]).rglob("*.emf"))

# Header, then a solid brush in slot 0 and a fill with it, by hand.
COMMENT = bytes.fromhex(
    "454d462b"
    "0140 0100 1c000000 10000000 0210c0db 01000000 60000000 60000000"
    "0840 0001 18000000 0c000000 0210c0db 00000000 0000ffff"
    "0e40 0040 18000000 0c000000 00000000 0000 0000 0a00 0a00"
)


def part(data: bytes, total: int, object_id: int = 3, object_type: int = ObjectType.IMAGE) -> system.Object:
    return system.Object(data, total, object_id=object_id, object_type=object_type, continued=True)


def last(data: bytes, object_id: int = 3, object_type: int = ObjectType.IMAGE) -> system.Object:
    return system.Object(data, object_id=object_id, object_type=object_type)


def test_comment_by_hand():
    payload = Payload.from_bytes(COMMENT)
    header, brush, ellipse = payload.records
    assert header == system.Header(dual=True)
    assert brush.decode() == SolidBrush(0xFFFF0000)
    assert (ellipse.brush, ellipse.rect, ellipse.compressed) == (0, (0, 0, 10, 10), True)
    assert payload.valid
    assert payload.trailing == b""
    assert payload.to_bytes() == COMMENT


def test_comments_of_a_metafile():
    records = [emf.fixed.SaveDC(), EmfComment(COMMENT), EmfComment(b"other"), EmfComment(b"EMF+")]
    metafile = emf.Metafile.from_bytes(emf.Metafile.build(records).to_bytes())
    assert list(payloads(metafile)) == [(1, Payload.from_bytes(COMMENT)), (3, Payload(()))]


@pytest.mark.parametrize("path", FIXTURES, ids=lambda path: path.stem)
def test_committed_files_round_trip(path):
    data = path.read_bytes()
    metafile = emf.Metafile.from_bytes(data, stop_at_invalid_size=True)
    records = list(metafile.records)
    for index, payload in payloads(metafile):
        comment = records[index]
        records[index] = EmfComment(payload.to_bytes(), comment.padding, trailing=comment.trailing)
        assert payload.valid
    if metafile.stopped_at is None:
        assert emf.Metafile(metafile.header, tuple(records), metafile.trailing).to_bytes() == data
    assert tuple(records) == metafile.records


def test_committed_files_include_emf_plus():
    assert any(any(payloads(emf.loader.read(path.read_bytes()))) for path in FIXTURES)


@pytest.mark.parametrize("path", RECORDINGS, ids=lambda path: path.stem)
def test_recordings_of_gdiplus_decode(path):
    """Every record and object that GDI+'s own recorder wrote has a class here, and no bytes beyond it."""
    decoded = [record for _, payload in payloads(emf.loader.read(path.read_bytes())) for record in payload.records]
    assert decoded
    assert not [record for record in decoded if isinstance(record, UnknownRecord)]
    objects = [record.decode() for record in assemble(decoded) if isinstance(record, system.Object)]
    assert not [value for value in objects if isinstance(value, UnknownObject)]


def test_missing_identifier():
    for data in b"", b"EMF", b"GDIC" + COMMENT[4:]:
        with pytest.raises(FormatError, match="identifier"):
            Payload.from_bytes(data)


def test_short_tail_is_ignored():
    for length in range(1, 12):
        payload = Payload.from_bytes(COMMENT + b"\xa5" * length)
        assert len(payload.records) == 3
        assert payload.trailing == b"\xa5" * length
        assert payload.valid
        assert payload.to_bytes() == COMMENT + b"\xa5" * length


@pytest.mark.parametrize(("size", "data_size"), [(0, 0), (11, 0), (12, 4), (16, 0), (20, 8), (0xFFFFFFFF, 0xFFFFFFF3)])
def test_wrong_envelope_sizes_end_the_comment(size, data_size):
    bad = struct.pack("<HHII", 0x402B, 0, size, data_size) + b"\0" * 4
    payload = Payload.from_bytes(COMMENT + bad)
    assert len(payload.records) == 3
    assert payload.trailing == bad
    assert not payload.valid
    assert payload.to_bytes() == COMMENT + bad


def test_sizes_need_not_be_aligned():
    data = b"EMF+" + UnknownRecord(0x4003, 0, b"odd").to_bytes() + fixed.ResetClip().to_bytes()
    payload = Payload.from_bytes(data)
    assert payload.records == (system.Comment(b"odd"), fixed.ResetClip())
    assert payload.to_bytes() == data


def test_comment_limits():
    with pytest.raises(ResourceLimitError, match="Record count"):
        Payload.from_bytes(COMMENT, limits=Limits(max_records=2))
    with pytest.raises(ResourceLimitError, match="byte limit"):
        Payload.from_bytes(COMMENT, limits=Limits(max_bytes=len(COMMENT) - 1))
    lines = bytes.fromhex("454d462b 0d40 0040 18000000 0c000000 02000000") + bytes(8)
    with pytest.raises(ResourceLimitError, match="record at byte 4: DRAWLINES: Point count"):
        Payload.from_bytes(lines, limits=Limits(max_points=1))


def test_split_object_as_gdiplus_writes_it():
    image = Bitmap.from_file(bytes(range(256)) * 600)
    whole = system.Object.create(3, image)
    parts = whole.split()
    assert [len(item.to_bytes()) for item in parts] == [
        MAX_RECORD_SIZE,
        MAX_RECORD_SIZE,
        16 + 153_628 - 2 * MAX_PART_SIZE,
    ]
    assert all(item.continued and item.total_size == len(whole.data) for item in parts)
    assert parts[0].to_bytes()[:16].hex(" ", 4) == "08400385 fcfd0000 f0fd0000 1c580200"

    # Each part in a comment of its own, with another record between two of them.
    comments = [Payload((item,)).to_bytes() for item in parts]
    comments.insert(1, Payload((fixed.ResetClip(),)).to_bytes())
    records = [record for data in comments for record in Payload.from_bytes(data).records]
    assert [record.to_bytes() for record in records[:1]] == [parts[0].to_bytes()]
    assert list(assemble(records)) == [fixed.ResetClip(), whole]
    assert list(assemble(records))[1].decode() == image


def test_split_limits():
    small = last(bytes(MAX_PART_SIZE + 4))
    assert small.split() == (small,)
    assert len(small.to_bytes()) == MAX_RECORD_SIZE
    parts = last(bytes(MAX_PART_SIZE + 5)).split()
    assert [len(item.data) for item in parts] == [MAX_PART_SIZE, 5]
    with pytest.raises(ValueError, match="already a part"):
        parts[0].split()
    with pytest.raises(ValueError, match="positive"):
        small.split(0)


def test_parts_need_a_total_size():
    for record in part(b"1234", None), system.Object(b"1234", 8, object_id=0, object_type=1):
        with pytest.raises(ValueError, match="total size"):
            record.to_bytes()


def test_last_part_with_and_without_the_flag():
    for final in last(b"56"), part(b"56", 6), part(b"56", 999):
        assert list(assemble([part(b"1234", 6), final])) == [last(b"123456")]


def test_bytes_beyond_the_total_size_are_lost():
    assert list(assemble([part(b"1234", 6), last(b"5678")])) == [last(b"123456")]


def test_an_unfinished_object_waits():
    assembler = ObjectAssembler()
    assert assembler.add(part(b"1234", 12)) is None
    assert assembler.add(last(b"5678")) is None
    assert assembler.pending
    # An empty object record passes by without disturbing it.
    assert assembler.add(last(b"")) == last(b"")
    assert assembler.add(UnknownRecord(0x4008, 0x8503)) is None
    assert assembler.add(last(b"9abc")) == last(b"123456789abc"[:12])
    assert not assembler.pending


@pytest.mark.parametrize(
    "intruder",
    [
        last(b"whole", object_id=4),
        last(b"whole", object_type=ObjectType.PEN),
        part(b"5678", 12, object_id=4),
        part(b"123456789012", 12),
        UnknownRecord(0x4008, 0x8503, b"\x0c"),
    ],
)
def test_an_intruding_object_loses_both(intruder):
    assembler = ObjectAssembler()
    assert assembler.add(part(b"1234", 12)) is None
    assert assembler.add(intruder) is None
    assert not assembler.pending
    assert assembler.add(last(b"next")) == last(b"next")


def test_a_part_as_large_as_its_object_is_lost():
    for total in 0, 3, 4:
        assert list(assemble([part(b"1234", total), last(b"next")])) == [last(b"next")]


def test_a_huge_total_size_allocates_nothing():
    assembler = ObjectAssembler()
    assert assembler.add(part(b"1234", 0xFFFFFFFF)) is None
    assert assembler.pending


def test_assembled_size_is_limited():
    records = [part(b"1234", 100)] * 3
    with pytest.raises(ResourceLimitError, match="Object byte"):
        list(assemble(records, Limits(max_bytes=11)))
    assert list(assemble(records, Limits(max_bytes=12))) == []


def test_unknown_object_survives_a_split():
    value = UnknownObject(42, bytes(range(100)))
    parts = system.Object.create(1, value).split(30)
    assert len(parts) == 4
    (whole,) = assemble(parts)
    assert whole.decode() == value


def test_a_built_file_reaches_the_comment_hook_of_playback():
    brush = SolidBrush(0xFF00FF00)
    header = Payload((system.Header(),))
    drawing = Payload((*system.Object.create(0, brush).split(8), fixed.FillPath(0, path=0)))
    comments = [EmfComment(payload.to_bytes()) for payload in (header, drawing)]
    data = emf.Metafile.build(comments, frame=(0, 0, 100, 100)).to_bytes()
    metafile = emf.Metafile.from_bytes(data)
    assert metafile.to_bytes() == data

    assembler = ObjectAssembler()
    played = []

    def read(index, comment):
        played.extend(filter(None, map(assembler.add, Payload.from_bytes(comment.data).records)))

    emf.play(metafile, TraceContext(), comment=read)
    assert played == [system.Header(), system.Object.create(0, brush), fixed.FillPath(0, path=0)]
