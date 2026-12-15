"""The engine for Hangul: clusters, dotted circles, the features of jamo and the language system for Korean."""

from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

from pillow_wmf import FontFace
from pillow_wmf.emfplus.east_asia import HANGUL
from pillow_wmf.emfplus.hangul import CIRCLE, Kind, clusters, kind
from pillow_wmf.emfplus.shaped_glyphs import Shaping
from pillow_wmf.gdi import UnsupportedOperation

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
    assert clusters(text) == expected


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        # Tone marks, which DrawString keeps in runs of their own.
        (GA + "〮", "tone marks of Hangul are not yet supported"),
        ("〯", "tone marks of Hangul are not yet supported"),
    ],
)
def test_omissions(text, reason):
    with pytest.raises(UnsupportedOperation, match=reason):
        clusters(text)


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
