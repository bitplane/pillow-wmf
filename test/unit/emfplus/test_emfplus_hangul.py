"""The engine for Hangul: clusters, dotted circles, the features of jamo and the language system for Korean."""

from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

from pillow_wmf import FontCollection, FontFace, hangul, play
from pillow_wmf.emfplus import Graphics, Points, Writer, fixed
from pillow_wmf.emfplus.constants import DriverStringOption, TextRenderingHint
from pillow_wmf.emfplus.constants import StringFormatFlag as Flag
from pillow_wmf.emfplus.drawing import DrawDriverString, DrawString
from pillow_wmf.emfplus.objects import Font, StringFormat
from pillow_wmf.hangul import CIRCLE, Kind, clusters, kind
from pillow_wmf.mapping import ReferenceDevice
from pillow_wmf.scripts import HANGUL
from pillow_wmf.shaped_glyphs import Shaping

FONT = Path(__file__).resolve().parents[2] / "fonts" / "hangul.ttf"
L, V, T, OLD_L, OLD_V, OLD_T = "ᄀ", "ᅡ", "ᆨ", "ᄓ", "ᅶ", "ᇃ"
GA, NA, ACUTE = "가", "나", "́"


def test_classes():
    assert [kind(c) for c in (GA, L, V, T, OLD_L, OLD_V, OLD_T, "〮", ACUTE, "-", "ㄱ")] == [
        Kind.SYLLABLE,
        Kind.LEADING,
        Kind.VOWEL,
        Kind.TRAILING,
        Kind.OLD_LEADING,
        Kind.OLD_VOWEL,
        Kind.OLD_TRAILING,
        Kind.TONE,
        Kind.MARK,
        Kind.BASE,
        Kind.OTHER,
    ]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Syllables and modern jamo are clusters of their own, also all three of a syllable.
        (GA + NA, [(GA, None, True), (NA, None, True)]),
        (L + V + T, [(L, None, True), (V, None, True), (T, None, True)]),
        # An old jamo among them makes one cluster with the features of the three parts.
        (OLD_L + OLD_V + OLD_T, [(OLD_L, "ljmo", True), (OLD_V, "vjmo", False), (OLD_T, "tjmo", False)]),
        (L + OLD_V + GA, [(L, "ljmo", True), (OLD_V, "vjmo", False), (GA, None, True)]),
        (L + V + OLD_T, [(L, "ljmo", True), (V, "vjmo", False), (OLD_T, "tjmo", False)]),
        (OLD_L + "A", [(OLD_L, None, True), ("A", None, True)]),
        # A mark that nothing carries stands on a dotted circle. A hyphen carries the marks after it.
        (GA + ACUTE, [(GA, None, True), (CIRCLE, None, True), (ACUTE, None, False)]),
        ("-" + ACUTE + ACUTE, [("-", None, True), (ACUTE, None, False), (ACUTE, None, False)]),
        ("-A", [("-", None, True), ("A", None, True)]),
        # What follows the marks of a hyphen begins a cluster.
        ("-" + ACUTE + "A", [("-", None, True), (ACUTE, None, False), ("A", None, True)]),
        (
            GA + "-" + ACUTE + ACUTE + GA,
            [(GA, None, True), ("-", None, True), *[(ACUTE, None, False)] * 2, (GA, None, True)],
        ),
    ],
)
def test_clusters(text, expected):
    assert [(shown.character, shown.feature, shown.begins) for shown in clusters(text)] == expected


@pytest.mark.parametrize(
    ("text", "expected", "sources"),
    [
        (GA + "\u302e", "\u302e" + GA, [1, 0]),
        (OLD_L + OLD_V + "\u302f" + GA, "\u302f" + OLD_L + OLD_V + GA, [2, 0, 1, 3]),
        ("-" + ACUTE + "\u302e", "\u302e-" + ACUTE, [2, 0, 1]),
        # Modern jamo carry none, nor does what already has one.
        (L + V + "\u302e", L + V + "\u302e" + CIRCLE, [0, 1, 2, 2]),
        (GA + "\u302e\u302f", "\u302e" + GA + "\u302f" + CIRCLE, [1, 0, 2, 2]),
    ],
)
def test_tone_marks_go_before_what_carries_them(text, expected, sources):
    shown = clusters(text)
    assert "".join(one.character for one in shown) == expected
    assert [one.source for one in shown] == sources


@pytest.fixture(scope="module")
def shaped():
    face, shaping = FontFace.from_path(FONT), Shaping()
    with TTFont(FONT) as font:
        names = font.getGlyphOrder()
    cmap = lambda text: [face.cmap.get(ord(c), 0) for c in text]  # noqa: E731
    return lambda text: (lambda run: ([names[g] for g in run.glyphs], run.clusters))(
        shaping.shape(face, text, HANGUL, cmap)
    )


def test_features_of_korean(shaped):
    """The language system for Korean has its own ccmp. Features of jamo reach only jamo in clusters."""
    assert shaped(GA + NA) == (["ga.kor", "na"], [0, 1])
    assert shaped(L + V + T) == (["kiyeok_a", "trailing"], [0, 0, 1])
    assert shaped(L + OLD_V + T) == (["kiyeok.ljmo", "oldvowel.vjmo", "trailing.tjmo"], [0, 0, 0])
    assert shaped(GA + ACUTE) == (["ga.kor", "circle", "acute"], [0, 1])


TONE, TONES = "\u302e", "\u302f"
# Tone marks after a syllable, leading jamo, clusters of modern and old jamo, a hyphen with and without marks and a
# dotted circle; at the start, twice, after marks, a hidden ampersand, joiners and digits, and before more Hangul.
TONED = (
    GA + TONE + NA + TONES,
    TONE + "A " + TONES + GA,
    L + TONE + V + TONES + T + TONE,
    L + V + TONE + L + V + T + TONES,
    OLD_L + TONES + OLD_L + OLD_V + TONE + GA,
    OLD_L + OLD_V + OLD_T + TONES + TONE + TONE,
    L + OLD_V + TONE + L + V + OLD_T + TONES,
    "-" + TONE + "A -" + TONES + NA,
    "-" + ACUTE + TONE + GA + "\u25cc" + TONES,
    GA + ACUTE + TONE + ACUTE + TONES,
    GA + "&" + TONE + L + "&" + TONES,
    GA + "\u200d" + TONE + GA + " \u200d" + TONES + "\u200c" + GA,
    GA + "1" + TONE + "2" + TONES + GA,
)


def test_playback_never_gives_the_engine_a_tone_mark(monkeypatch):
    """``DrawString`` puts Hangul's tone marks in runs of the script of ideographs, whatever comes before or after
    them: in both directions and vertical text, with digits substituted, hotkeys hidden, and with and without fonts
    falling back. ``DrawDriverString`` shapes nothing. Only GDI's text has them there."""
    given = []
    monkeypatch.setattr(hangul, "clusters", lambda text: given.append(text) or clusters(text))
    faces = [FontFace.from_path(FONT.parent / name) for name in ("hangul.ttf", "hangul-more.ttf")]
    writer = Writer()
    flags = (0, Flag.DIRECTION_RIGHT_TO_LEFT, Flag.DIRECTION_VERTICAL, Flag.NO_FONT_FALLBACK)
    for index, flag in enumerate(flags, 1):
        format = StringFormat(flags=flag, hotkey_prefix=1, digit_substitution=3, digit_language=0x01)
        writer.define(index, format)
    driven = (DriverStringOption.CMAP_LOOKUP, DriverStringOption.CMAP_LOOKUP | DriverStringOption.VERTICAL)
    for hint in (TextRenderingHint.SINGLE_BIT_PER_PIXEL_GRID_FIT, TextRenderingHint.ANTIALIAS):
        writer.add(fixed.SetTextRenderingHint(hint=hint))
        for family in ("Pillow WMF Hangul", "Pillow WMF Hangul More"):
            font = writer.define(0, Font(12.0, 0, 0, family))
            for text in TONED:
                for index in range(1, len(flags) + 1):
                    writer.add(DrawString(0xFF000000, index, (2, 2, 40, 120), text, font=font, color_brush=True))
                    writer.add(DrawString(0xFF000000, index, (2, 2, 120, 120), text, font=font, color_brush=True))
                for options in driven:
                    at = Points.floats([(4 + 9 * step, 20) for step in range(len(text))])
                    codes = tuple(map(ord, text))
                    writer.add(DrawDriverString(0xFF000000, options, codes, at, font=font, color_brush=True))
    device = ReferenceDevice((1280, 1024), (320, 256))
    metafile = writer.metafile(bounds=(0, 0, 127, 127), frame=(0, 0, 3175, 3175), device=device)
    assert [omission.reason for omission in play(metafile, Graphics(128, 128, fonts=FontCollection(faces)))] == []
    assert given
    assert not any(TONE in text or TONES in text for text in given)
