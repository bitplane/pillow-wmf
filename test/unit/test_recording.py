"""Staged execution and live recording must agree without partial rejection."""

from functools import cache, partial
from pathlib import Path

import pytest

from pillow_wmf import (
    Call,
    FontCollection,
    FontFace,
    FontRequest,
    InvalidOperation,
    Limits,
    Metafile,
    RasterContext,
    RecordingContext,
    RegionGeometry,
    TraceContext,
    UnsupportedOperation,
    play,
)
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.emf import Metafile as EmfMetafile
from pillow_wmf.emf import Recorder as EmfRecorder
from pillow_wmf.emf.player import LOST
from pillow_wmf.wmf import Recorder

ROOT = Path(__file__).resolve().parents[1]
SHEETS = sorted(path for path in ROOT.rglob("*") if path.suffix in (".wmf", ".emf"))
# Playback asks a drawing for its clip box and leaves out what lies outside. A recording has no such
# box, and nor does the pair, so that its recording holds every record: it draws them all.
CULLED = {
    "emf-lines-after-arcs-down",
    "emf-record-culling-dense-unit",
    "emf-record-culling-unit",
    "emf-record-culling-up-2-5",
}


@pytest.mark.parametrize(
    "factory",
    [
        Recorder,
        EmfRecorder,
        partial(RasterContext, 16, 16),
        lambda **options: RecordingContext(RasterContext(16, 16), Recorder(), **options),
    ],
)
def test_a_context_keeps_its_calls_when_asked_to(factory):
    context = factory()
    context.move_to(1, 2)
    with pytest.raises(AttributeError, match="trace_calls=True"):
        context.calls  # noqa: B018
    traced = factory(trace_calls=True)
    traced.move_to(1, 2)
    assert traced.calls == [Call.make("move_to", x=1, y=2)]


@pytest.mark.parametrize(
    "factory", [TraceContext, partial(Recorder, trace_calls=True), partial(RasterContext, 16, 16, trace_calls=True)]
)
def test_preparation_does_not_publish_and_tokens_are_single_use(factory):
    context = factory()
    operation = Call.make("create_pen", style=0, width=1, color=0)
    first = context.prepare(operation)
    other = context.prepare(operation)
    assert not context.calls and not context._live
    assert context._next_handle == 1
    assert not getattr(context, "records", ())
    result = context.apply(first)
    assert result.serial == 1 and len(context.calls) == 1
    for stale in (first, other):
        with pytest.raises(InvalidOperation, match="stale"):
            context.apply(stale)
    assert len(context.calls) == 1


def test_preparations_cannot_cross_contexts():
    left, right = TraceContext(), TraceContext()
    token = left.prepare(Call.make("move_to", x=1, y=2))
    with pytest.raises(InvalidOperation, match="another context"):
        right.apply(token)
    assert not right.calls
    left.apply(token)


@pytest.mark.parametrize("rejecting_side", [0, 1])
def test_either_backend_can_reject_before_either_is_modified(rejecting_side):
    class Rejecting(TraceContext):
        def prepare(self, call):
            if call.name == "line_to":
                raise InvalidOperation("Rejected during preparation")
            return super().prepare(call)

    backends = [TraceContext(), TraceContext()]
    backends[rejecting_side] = Rejecting()
    context = RecordingContext(*backends, trace_calls=True)
    with pytest.raises(InvalidOperation, match="preparation"):
        context.line_to(1, 2)
    assert not context.calls and all(not backend.calls for backend in backends)
    context.move_to(3, 4)  # Ordinary rejection does not invalidate the pair.
    assert len(context.calls) == 1


def test_unrepresentable_wmf_command_does_not_draw():
    drawing, recorder = RasterContext(16, 16, trace_calls=True), Recorder()
    context = RecordingContext(drawing, recorder, trace_calls=True)
    before = context.image.tobytes()
    with pytest.raises(UnsupportedOperation, match="16 bits"):
        context.line_to(100_000, 8)
    assert context.image.tobytes() == before
    assert not drawing.calls and not recorder.records and not context.calls


def test_work_besides_drawing_counts_towards_the_limits_of_the_drawing():
    context = RecordingContext(RasterContext(16, 16, limits=Limits(max_bitmap_pixels=1)), Recorder())
    with pytest.raises(ResourceLimitError, match="work"):
        context.charge_work(1 << 40)


def test_a_failed_creation_returns_a_null_handle_and_records_nothing():
    # Natively, CreateBrushIndirect of an unknown style returns NULL.
    context = RecordingContext(RasterContext(16, 16), Recorder())
    brush = context.create_brush(999, 0, 0)
    assert context.drawing.is_null_object(context._handles[brush][0])
    context.select_object(brush)
    context.delete_object(brush)
    assert not context.recorder.records
    assert context.create_pen(0, 1, 0).serial == 2


def test_calls_on_failed_objects_record_what_null_records(face):
    """As on Windows: nothing, except the clip reset a NULL region selects."""
    from pillow_wmf.bitmap import encode_dib

    def raster():
        return RasterContext(24, 24, fonts=FontCollection([face]))

    for recorder in (Recorder(), EmfRecorder()):
        context = RecordingContext(raster(), recorder)
        rle = encode_dib(2, 2, (0, 1, 1, 0), depth=8, colors=((255, 0, 0), (0, 0, 255)), rle=True)
        failed = context.create_dib_pattern_brush(5, 0, rle)
        missing = context.create_region(None)
        context.select_object(context.create_brush(0, 0x00FF00, 0))
        region = context.create_region(RegionGeometry(((2, 2, 20, 20),)))
        black = context.create_brush(0, 0, 0)
        context.select_clip_region(region)
        empty = len(recorder.records)
        context.select_object(failed)
        context.fill_region(region, failed)
        context.frame_region(region, failed, 2, 2)
        context.fill_region(missing, black)
        context.paint_region(missing)
        context.invert_region(missing)
        context.select_object(missing)
        context.delete_object(failed)
        with pytest.raises(InvalidOperation, match="RGN_COPY"):
            context.ext_select_clip_region(missing, 1)
        assert len(recorder.records) == empty
        context.select_clip_region(missing)
        context.rectangle(0, 0, 24, 24)
        if isinstance(recorder, Recorder):
            replay = raster()
            assert play(Metafile.from_bytes(recorder.to_bytes()), replay, strict=True) == ()
            assert context.image.tobytes() == replay.image.tobytes()
        else:
            # The clip was reset: the rectangle's bounds cover the canvas.
            assert recorder.bounds == (0, 0, 23, 23)


@pytest.mark.parametrize("brush_style", [0, 1])
def test_both_contexts_fail_the_pens_extcreatepen_fails(brush_style):
    # A zero-width dashed geometric pen is not created, whatever its brush.
    context = RecordingContext(RasterContext(16, 16), EmfRecorder())
    pen = context.ext_create_pen(0x00010001, 0, 0, brush_style=brush_style)
    assert context.drawing.is_null_object(context._handles[pen][0])
    context.select_object(pen)
    assert not context.recorder.records


def test_a_utf8_font_is_recorded_as_windows_records_it():
    """WMF playback reads charset 254 as DEFAULT_CHARSET: its text is the one replay difference."""
    context = RecordingContext(RasterContext(16, 16), Recorder())
    context.select_object(context.create_font(FontRequest(charset=254)))
    (record,) = (record for record in context.recorder.records if hasattr(record, "font"))
    assert record.font.charset == 254


@pytest.mark.parametrize("failing_side", [0, 1])
def test_execution_failure_invalidates_the_pair_without_publishing_wrapper_state(failing_side):
    class Broken(TraceContext):
        def _execute(self, prepared):
            raise InvalidOperation("An unexpected execution failure")

    backends = [TraceContext(), TraceContext()]
    backends[failing_side] = Broken()
    context = RecordingContext(*backends, trace_calls=True)
    with pytest.raises(RuntimeError, match="Failed drawing effect"):
        context.create_pen(0, 1, 0)
    assert not context.calls and not context._live and context._next_handle == 1
    with pytest.raises(RuntimeError, match="unusable"):
        context.move_to(1, 2)


def test_recording_requires_fresh_exclusive_contexts():
    used = TraceContext()
    used.move_to(1, 2)
    with pytest.raises(ValueError, match="fresh"):
        RecordingContext(used, Recorder())
    fresh = TraceContext()
    with pytest.raises(ValueError, match="distinct"):
        RecordingContext(fresh, fresh)
    drawing, recorder = TraceContext(), Recorder()
    context = RecordingContext(drawing, recorder, trace_calls=True)
    token = context.prepare(Call.make("move_to", x=3, y=4))
    recorder.move_to(9, 9)
    with pytest.raises(RuntimeError, match="independently"):
        context.apply(token)
    assert not drawing.calls and not context.calls


def test_wrapper_translates_handles_and_absolute_and_relative_saved_states():
    class OffsetSaves(TraceContext):
        def prepare(self, call):
            if call.name == "restore_dc" and call.kwargs["saved_dc"] > 0:
                call = Call.make("restore_dc", saved_dc=call.kwargs["saved_dc"] - 100)
            return super().prepare(call)

        def _execute(self, prepared):
            result = super()._execute(prepared)
            return result + 100 if prepared.call.name == "save_dc" else result

    drawing, recorder = OffsetSaves(), Recorder(trace_calls=True)
    drawing._next_handle = 41
    recorder._next_handle = 81
    context = RecordingContext(drawing, recorder)
    pen = context.create_pen(0, 1, 0)
    context.select_object(pen)
    assert drawing.calls[-1].kwargs["handle"].serial == 41
    assert recorder.calls[-1].kwargs["handle"].serial == 81
    first = context.save_dc()
    context.save_dc()
    context.restore_dc(-1)
    context.restore_dc(first)
    assert not context._saved
    assert drawing._save_depth == recorder._save_depth == context._save_depth == 0
    context.delete_object(pen)
    with pytest.raises(InvalidOperation):
        context.select_object(pen)
    assert not context._handles


def test_live_image_matches_wmf_replay_exactly(face):
    def raster():
        return RasterContext(48, 40, fonts=FontCollection([face]))

    context = RecordingContext(raster(), Recorder())
    brush = context.create_brush(0, 0x3399CC, 0)
    pen = context.create_pen(0, 1, 0x000000)
    context.select_object(brush)
    context.select_object(pen)
    context.rectangle(2, 2, 45, 36)
    saved = context.save_dc()
    region = context.create_region(RegionGeometry(((8, 6, 40, 30),)))
    context.select_clip_region(region)
    context.set_viewport_origin(3, -2)
    context.set_rop2(7)
    context.move_to(0, 0)
    context.line_to(47, 39)
    context.restore_dc(saved)
    context.delete_object(region)
    font = context.create_font(FontRequest(height=-12, face_name=face.family, quality=3))
    context.select_object(font)
    context.set_background_mode(1)
    context.text_out(10, 12, b"AB")
    context.delete_object(pen)
    context.select_object(context.create_pen(0, 1, 0x00FF00))
    context.ellipse(20, 18, 38, 34)
    replay = raster()
    assert play(Metafile.from_bytes(context.recorder.to_bytes()), replay, strict=True) == ()
    assert context.image.tobytes() == replay.image.tobytes()


def arc_from_the_start(context, move):
    context.set_viewport_origin(20, 10)
    if move:
        context.move_to(0, 0)
    context.arc_to(5, 5, 35, 35, 5, 20, 20, 5)


def line_over_a_moved_page(context, style):
    context.select_object(context.create_pen(style, 1, 0))
    context.move_to(2, 5)
    context.line_to(25, 5)
    context.set_viewport_origin(0, 20)
    context.line_to(60, 5)


def extents_in_turn(context, mode):
    context.set_map_mode(mode)
    context.set_window_extent(64, 128)
    context.set_viewport_extent(64, 64)
    context.set_window_extent(100, 60)
    context.rectangle(5, 5, 60, 50)


def line_in_units(context, mode):
    context.set_map_mode(mode)
    down = 1 if mode == 1 else -1
    context.move_to(20, 20 * down)
    context.line_to(72, 150 * down)


def chord_in_a_mode(context, mode):
    context.set_graphics_mode(mode)
    context.chord(5, 5, 50, 45, 10, 10, 45, 15)


@pytest.mark.parametrize(
    "draw,parted,alike",
    (
        # test_current_position.py has the live arc, and the sheet emf-lines-from-the-start the played one.
        (arc_from_the_start, False, True),
        # The sheets coords-dashes-carry-on and emf-dashes-start-again.
        (line_over_a_moved_page, 1, 0),
        # Both sides of test_isotropic_extents.py, MM_ISOTROPIC against MM_ANISOTROPIC.
        (extents_in_turn, 7, 8),
        # MM_LOMETRIC against MM_TEXT: the live extents are in test_isotropic_extents.py too, and the sheet
        # emf-page-lometric has the played ones.
        (line_in_units, 2, 1),
        # GM_COMPATIBLE, in which WMF sheets hold the curves, against the GM_ADVANCED of the EMF sheets.
        (chord_in_a_mode, 1, 2),
    ),
)
def test_an_emf_replays_differently_only_where_windows_does(draw, parted, alike):
    """Windows answered for the drawing and for the playback of each: neither side is to be bent to the other."""
    for value in (parted, alike):
        context = RecordingContext(RasterContext(64, 64), EmfRecorder())
        context.set_graphics_mode(2)
        draw(context, value)
        replay = RasterContext(64, 64)
        # The frame of 64 pixels, in hundredths of a millimetre, so that each is played onto itself.
        recorded = Metafile.from_bytes(context.recorder.to_bytes(frame=(0, 0, 1694, 1691)))
        assert play(recorded, replay, rect=(0, 0, 64, 64)) == ()
        assert (context.image.tobytes() == replay.image.tobytes()) is (value == alike), value


def test_recording_without_call_logs_preserves_nested_state_and_replay():
    drawing = RasterContext(8, 8, trace_calls=False)
    recorder = Recorder(trace_calls=False)
    context = RecordingContext(drawing, recorder, trace_calls=False)
    outer = context.save_dc()
    context.set_viewport_origin(2, 2)
    context.save_dc()
    context.set_viewport_origin(4, 4)
    context.restore_dc(-1)
    context.set_pixel(0, 0, 255)
    context.restore_dc(outer)
    context.set_pixel(0, 0, 0)
    assert context.image.getpixel((2, 2)) == (255, 0, 0)
    assert context.image.getpixel((0, 0)) == (0, 0, 0)
    replay = RasterContext(8, 8, trace_calls=False)
    assert play(recorder.metafile(), replay, strict=True) == ()
    assert context.image.tobytes() == replay.image.tobytes()
    with pytest.raises(InvalidOperation, match="saved DC"):
        context.restore_dc(-1)
    # Exhausted restore is rejected without making the pair unusable.
    context.set_pixel(1, 1, 255)


def test_recording_detects_independent_use_without_call_logging():
    drawing = RasterContext(8, 8, trace_calls=False)
    drawing.set_pixel(0, 0, 0)
    with pytest.raises(ValueError, match="fresh"):
        RecordingContext(drawing, Recorder(trace_calls=False))
    drawing = RasterContext(8, 8, trace_calls=False)
    context = RecordingContext(drawing, Recorder(trace_calls=False))
    drawing.move_to(1, 1)
    with pytest.raises(RuntimeError, match="independently"):
        context.set_pixel(0, 0, 0)


@cache
def sheet_fonts():
    return FontCollection([FontFace.from_path(path) for path in sorted((ROOT / "fonts").glob("*.ttf"))])


class NotedFailures(RasterContext):
    """Remember whether a call failed, which leaves it out of the recording of a pair."""

    failed = False

    def prepare(self, call):
        try:
            prepared = super().prepare(call)
        except Exception:
            self.failed = True
            raise
        self.failed |= prepared.null_object
        return prepared


@pytest.mark.parametrize("path", SHEETS, ids=lambda path: path.stem)
def test_a_pair_draws_what_a_drawing_draws_and_records_what_a_recorder_records(path):
    metafile = Metafile.from_bytes(path.read_bytes(), stop_at_invalid_size=True)
    emf = isinstance(metafile, EmfMetafile)
    options = {"rect": (0, 0, 128, 128)} if emf else {}
    alone, live = (NotedFailures(128, 128, fonts=sheet_fonts()) for _ in range(2))
    recorder, recording = (EmfRecorder(fonts=sheet_fonts()) if emf else Recorder() for _ in range(2))
    left_out = play(metafile, alone, **options)
    reported = play(metafile, recorder, **options)
    # A recording also lacks what never draws.
    assert tuple(omission for omission in reported if LOST not in omission.reason) == left_out
    assert play(metafile, RecordingContext(live, recording), **options) == reported
    if not alone.failed:
        assert recording.to_bytes() == recorder.to_bytes()
    if path.stem not in CULLED:
        assert live.image.tobytes() == alone.image.tobytes()
    if not emf:
        replay = RasterContext(128, 128, fonts=sheet_fonts())
        play(Metafile.from_bytes(recorder.to_bytes()), replay)
        assert replay.image.tobytes() == alone.image.tobytes()
