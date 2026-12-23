"""Shared fonts give identical results when used from several threads."""

import pickle
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from pillow_wmf import Font, FontCollection, FontFace, RasterContext, Recorder, render
from pillow_wmf.constants import GM_ADVANCED

LAYOUT = Path(__file__).resolve().parents[1] / "fonts/layout.ttf"
HEIGHTS = tuple(range(-12, -28, -1))
THREADS = 8


def _wmf(height, quality):
    recorder = Recorder(trace_calls=False)
    recorder.select_object(recorder.create_font(Font(height=height, quality=quality, face_name=b"Pillow WMF Test")))
    recorder.text_out(0, 0, b"AB BA AAB")
    return recorder.to_bytes()


def _concurrently(work):
    # Release every worker at once so realizations overlap.
    barrier = threading.Barrier(THREADS)

    def run(worker):
        barrier.wait()
        return work(worker)

    with ThreadPoolExecutor(THREADS) as pool:
        return list(pool.map(run, range(THREADS)))


def test_shared_collection_renders_match_serial_renders():
    jobs = [(height, quality) for height in HEIGHTS for quality in (3, 5)]
    expected = {
        job: render(_wmf(*job), (160, 48), fonts=FontCollection([FontFace.from_path(LAYOUT)])).tobytes() for job in jobs
    }
    shared = FontCollection([FontFace.from_path(LAYOUT)])

    def work(worker):
        # Each worker visits every size, starting at a different one.
        order = jobs[worker * len(jobs) // THREADS :] + jobs[: worker * len(jobs) // THREADS]
        return [job for job in order if render(_wmf(*job), (160, 48), fonts=shared).tobytes() != expected[job]]

    assert _concurrently(work) == [[]] * THREADS


def test_shared_face_glyphs_match_serial_glyphs():
    reference = FontFace.from_path(LAYOUT)
    expected = {height: reference.at_size(height, quality=4).glyph("A", 1 << 20) for height in range(8, 40)}
    shared = FontFace.from_path(LAYOUT)

    def work(worker):
        return [
            height
            for height in sorted(expected, key=lambda h: (h * (worker + 1)) % 37)
            if shared.at_size(height, quality=4).glyph("A", 1 << 20) != expected[height]
        ]

    assert _concurrently(work) == [[]] * THREADS


@pytest.fixture
def switching():
    """Threads that take turns often enough to meet inside a glyph."""
    interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-5)
    yield
    sys.setswitchinterval(interval)


def _path(fonts, text):
    context = RasterContext(8, 8, fonts=fonts)
    context.select_object(context.create_font(Font(height=-20, quality=3, face_name=b"Liberation Sans")))
    context.begin_path()
    context.text_out(0, 0, text)
    context.end_path()
    return context.state.path_figures(close=True)


def test_shared_collection_paths_match_serial_paths(switching):
    texts = [bytes(range(first, first + 8)) for first in range(0x41, 0x41 + 4 * THREADS, 4)]
    expected = {text: _path(FontCollection([FontFace.bundled_sans()]), text) for text in texts}
    shared = FontCollection([FontFace.bundled_sans()])

    def work(worker):
        order = texts[worker:] + texts[:worker]
        return [text for text in order * 3 if _path(shared, text) != expected[text]]

    assert _concurrently(work) == [[]] * THREADS


def test_shared_collection_turned_text_matches_serial_text(switching):
    def draw(fonts, turn, text):
        context = RasterContext(160, 120, fonts=fonts)
        context.set_graphics_mode(GM_ADVANCED)
        context.set_world_transform(1, turn, -turn, 1, 30, 20)
        context.select_object(context.create_font(Font(height=-20, quality=5, face_name=b"Liberation Sans")))
        context.text_out(0, 0, text)
        return context.image.tobytes()

    jobs = [(turn, text) for turn in (0.25, 0.5) for text in (b"ABCDEF", b"DEFGHI", b"GHIJKL", b"JKLMNO")]
    expected = {job: draw(FontCollection([FontFace.bundled_sans()]), *job) for job in jobs}
    shared = FontCollection([FontFace.bundled_sans()])

    def work(worker):
        return [job for job in jobs[worker:] + jobs[:worker] if draw(shared, *job) != expected[job]]

    assert _concurrently(work) == [[]] * THREADS


def test_a_font_and_its_reflection_share_one_glyph_slot(switching):
    def fonts():
        face = FontFace.bundled_sans()
        font = face.at_size(20).path_outlines
        font.path_figures(0)
        return [font, font.reflected(True, False)], [face.cmap[code] for code in range(0x41, 0x5B)]

    pair, indices = fonts()
    expected = [[font.path_figures(index) for index in indices] for font in pair]
    pair, _ = fonts()

    def work(worker):
        font, figures = pair[worker % 2], expected[worker % 2]
        order = indices[worker:] + indices[:worker]
        return [index for index in order * 3 if font.path_figures(index) != figures[indices.index(index)]]

    assert _concurrently(work) == [[]] * THREADS


def test_fonts_remain_picklable_without_realized_sizes():
    face = FontFace.from_path(LAYOUT)
    face.at_size(16).glyph("A", 1 << 20)
    copy = pickle.loads(pickle.dumps(face))
    assert copy._sizes == {} and copy.at_size(16).glyph("A", 1 << 20) == face.at_size(16).glyph("A", 1 << 20)
    collection = pickle.loads(pickle.dumps(FontCollection([face], symbol_fallback=True)))
    assert collection.resolve(Font(face_name=b"Symbol")).symbol
