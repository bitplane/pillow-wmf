"""The writer groups records into comments as GDI+'s recorder does."""

import pytest

from pillow_wmf import emf
from pillow_wmf.emfplus import Payload, UnknownObject, UnknownRecord, Writer, assemble, payloads
from pillow_wmf.emfplus.constants import ObjectType, SmoothingMode
from pillow_wmf.emfplus.drawing import DrawLines, FillRects, Points
from pillow_wmf.emfplus.fixed import EndOfFile, GetDC, ResetClip, SetAntiAliasMode
from pillow_wmf.emfplus.system import MAX_PART_SIZE, MAX_RECORD_SIZE, Header, Object
from pillow_wmf.emfplus.validation import file_header

FILL = FillRects(0xFF102030, ((1, 2, 3, 4),), compressed=True, color_brush=True)
SMOOTH = SetAntiAliasMode(anti_alias=True, mode=SmoothingMode.ANTI_ALIAS_8X4)
GDI = emf.fixed.Rectangle(1, 2, 3, 4)


def written(writer):
    """The EMF records, with each EMF+ comment as a list of its records, after a round trip."""
    metafile = writer.metafile(bounds=(0, 0, 9, 9), frame=(0, 0, 100, 100))
    decoded = emf.Metafile.from_bytes(metafile.to_bytes())
    assert decoded == metafile
    comments = {index: list(payload.records) for index, payload in payloads(decoded)}
    return [comments.get(index, record) for index, record in enumerate(decoded.records)]


def filler(size):
    """A record of ``size`` bytes."""
    return UnknownRecord(0x4003, 0, bytes(size - 12))


def test_header_flags_select_dual_or_emf_plus_only():
    for dual in (False, True):
        writer = Writer(dual=dual, dpi=(120, 72))
        metafile = writer.metafile(bounds=(0, 0, 9, 9), frame=(0, 0, 100, 100))
        header = file_header(metafile)
        assert header == Header(dpi_x=120, dpi_y=72, dual=dual)
        assert (header.version, header.device_flags, header.flags) == (0xDBC01002, 1, int(dual))
        assert Payload.from_bytes(metafile.records[0].data).records == (header,)


def test_emf_plus_only_files_share_comments():
    writer = Writer()
    writer.add(SMOOTH, FILL, FILL)
    writer.add(ResetClip())
    header, records, end, eof = written(writer)
    assert records == [SMOOTH, FILL, FILL, ResetClip()]
    assert end == [EndOfFile()] and isinstance(header[0], Header) and isinstance(eof, emf.variable.Eof)


def test_drawing_ends_a_comment_of_a_dual_file():
    writer = Writer(dual=True)
    lines = DrawLines(Points.integers(((0, 0), (5, 5))), pen=0)
    writer.add(SMOOTH, FILL)
    writer.gdi(GDI)
    writer.add(FILL, lines, SMOOTH)
    assert written(writer)[1:-1] == [[SMOOTH, FILL], GDI, [FILL], [lines], [SMOOTH], [EndOfFile()]]


@pytest.mark.parametrize("dual", (False, True))
def test_get_dc_ends_a_comment_before_its_gdi_records(dual):
    writer = Writer(dual=dual)
    writer.add(SMOOTH)
    writer.get_dc(GDI, GDI)
    writer.add(SMOOTH)
    assert written(writer)[1:-1] == [[SMOOTH, GetDC()], GDI, GDI, [SMOOTH], [EndOfFile()]]


def test_a_comment_is_filled_exactly():
    writer = Writer()
    writer.add(
        filler(MAX_RECORD_SIZE - 100), filler(100), filler(12), filler(MAX_RECORD_SIZE - 8), filler(MAX_RECORD_SIZE)
    )
    sizes = [[len(record.to_bytes()) for record in comment] for comment in written(writer)[1:-2]]
    assert sizes == [[MAX_RECORD_SIZE - 100, 100], [12], [MAX_RECORD_SIZE - 8], [MAX_RECORD_SIZE]]


def test_records_follow_the_last_part_of_a_split_object():
    value = UnknownObject(ObjectType.IMAGE, bytes(range(256)) * 600)
    writer = Writer()
    writer.add(SMOOTH)
    assert writer.define(5, value) == 5
    writer.add(FILL)
    comments = written(writer)[1:-2]
    whole = Object.create(5, value)
    count = -(-len(whole.data) // MAX_PART_SIZE)
    assert comments == [[SMOOTH], *([part] for part in whole.split()[:-1]), [whole.split()[-1], FILL]]
    assert count == len(whole.split()) == 3
    assert all(len(Payload(records).to_bytes()) == MAX_RECORD_SIZE + 4 for records in comments[1:-1])
    assert list(assemble(record for comment in comments for record in comment)) == [SMOOTH, whole, FILL]


def test_only_objects_exceed_a_comment():
    writer = Writer()
    with pytest.raises(ValueError, match="Only objects"):
        writer.add(filler(MAX_RECORD_SIZE + 4))


def test_a_finished_file_can_be_continued():
    writer = Writer()
    writer.add(SMOOTH)
    assert written(writer) == written(writer)
    writer.add(FILL)
    assert written(writer)[1:-1] == [[SMOOTH], [FILL], [EndOfFile()]]
