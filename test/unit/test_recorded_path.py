"""Paths as they are recorded: long ones grow without copying, and those SaveDC kept stay as they were."""

import random

import pytest

from pillow_wmf import RasterContext
from pillow_wmf.emf import Recorder
from pillow_wmf.raster_state import RecordedPath


def _line(*points):
    return tuple(zip(points, points[1:], strict=False))


def _figures(path):
    """What the path should hold, by adding to copies of plain lists."""
    figures = []
    for step in path:
        if step == "close":
            if figures and not figures[-1][1]:
                commands, _ = figures[-1]
                start, end = commands[0][0], commands[-1][-1]
                figures[-1] = (commands + (((end, start),) if start != end else ()), True)
            continue
        commands, closed, extend = step
        if extend and figures and not figures[-1][1] and figures[-1][0][-1][-1] == commands[0][0]:
            figures[-1] = (figures[-1][0] + commands, closed)
        else:
            figures.append((commands, closed))
    return figures


def test_paths_that_share_a_beginning_stay_apart():
    generator = random.Random(426)
    paths = [((), RecordedPath())]
    for _ in range(3000):
        steps, path = paths[-1] if generator.random() < 0.8 else generator.choice(paths)
        if len(steps) > 40:
            steps, path = paths[0]
        if generator.random() < 0.2:
            step, path = "close", path.with_closed_figure()
        else:
            points = [(generator.randrange(3), generator.randrange(2)) for _ in range(generator.randint(2, 4))]
            step = _line(*points), generator.random() < 0.2, generator.random() < 0.8
            path = path.added(step[0], step[1], extend=step[2])
        paths.append(((*steps, step), path))
    for steps, path in paths:
        assert list(path) == _figures(steps)
        assert bool(path) == bool(_figures(steps))


def test_a_growing_path_is_not_copied():
    path = RecordedPath()
    pieces = path._pieces
    for x in range(50):
        path = path.added(_line((x, 0), (x + 1, 0)), False, extend=True)
    assert path._pieces is pieces
    assert list(path) == [(_line(*((x, 0) for x in range(51))), False)]


def _bracket(dc, *, saved):
    dc.begin_path()
    dc.move_to(10, 10)
    dc.line_to(30, 10)
    if saved:
        dc.save_dc()
        dc.line_to(60, 60)
        dc.save_dc()
        dc.close_figure()
        dc.rectangle(1, 2, 62, 50)
        dc.restore_dc(-1)
        dc.line_to(5, 60)
        dc.restore_dc(-1)
    dc.line_to(30, 40)
    if saved:
        # Two levels at once, and a path that ended before it is restored open.
        dc.save_dc()
        dc.line_to(50, 9)
        dc.save_dc()
        dc.end_path()
        dc.restore_dc(-2)
    dc.line_to(12, 35)
    dc.close_figure()
    dc.end_path()


def test_restoring_inside_a_path_drops_what_was_added_since():
    plain, saved = (RasterContext(64, 64) for _ in range(2))
    _bracket(plain, saved=False)
    _bracket(saved, saved=True)
    (figure,) = saved.state.path
    assert [point[0] for point in figure[0]] == [(160, 160), (480, 160), (480, 640), (192, 560)] and figure[1]
    assert saved.state.path == plain.state.path
    for dc in plain, saved:
        dc.stroke_and_fill_path()
    assert saved.image.tobytes() == plain.image.tobytes() != RasterContext(64, 64).image.tobytes()


@pytest.mark.parametrize("use", ["fill_path", "stroke_path", "stroke_and_fill_path", "widen_path"])
def test_a_recording_dc_restores_its_path_too(use):
    recorders = []
    for saved in False, True:
        recorder = Recorder()
        _bracket(recorder, saved=saved)
        getattr(recorder, use)()
        recorder.select_clip_path(5)
        recorders.append(recorder.metafile())
    plain, saved = ([record for record in metafile.records] for metafile in recorders)
    # The bounds of the drawing come from the path the recorder kept.
    assert [repr(record) for record in saved[-3:]] == [repr(record) for record in plain[-3:]]
