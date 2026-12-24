"""Numbers that a call takes but the 16 bits of a WMF don't hold."""

import pytest

from pillow_wmf import FontRequest, UnsupportedOperation, emf, play, wmf
from pillow_wmf.emf import fixed


@pytest.mark.parametrize(
    "draw",
    [
        lambda dc: dc.line_to(40000, 5),
        lambda dc: dc.set_window_extent(100000, 5),
        lambda dc: dc.rectangle(0, 0, 5, -40000),
        lambda dc: dc.polyline(((0, 0), (5, 32768))),
        lambda dc: dc.poly_polygon((((0, 0), (5, 32768), (1, 1)),)),
        lambda dc: dc.text_out(40000, 5, b"a"),
        lambda dc: dc.set_text_justification(1, 70000),
        lambda dc: dc.select_object(dc.create_font(FontRequest(-40000, 0))),
        lambda dc: dc.select_object(dc.create_pen(0, 40000, 0)),
    ],
)
def test_a_number_beyond_16_bits_is_refused_and_leaves_the_file_as_it_was(draw):
    recorder = wmf.Recorder()
    recorder.move_to(1, 2)
    with pytest.raises(UnsupportedOperation, match="A WMF has only 16 bits for a number"):
        draw(recorder)
    recorder.line_to(32767, -32768)
    assert [type(record).__name__ for record in recorder.records] == ["MoveTo", "LineTo"]


def test_a_played_emf_says_which_record_does_not_fit():
    source = emf.Metafile.build(
        [fixed.MoveToEx(1, 2), fixed.LineTo(40000, 5), fixed.LineTo(7, 8)], frame=(0, 0, 999, 999)
    )
    recorder = wmf.Recorder()
    [omission] = [omission for omission in play(source, recorder) if omission.record_index >= 0]
    assert (omission.record_index, "16 bits" in omission.reason) == (1, True)
    assert type(recorder.records[-1]).__name__ == "LineTo"
