"""Deterministic Arabic text calls for the native layout probe and its local comparison.

``cases`` yields the same sequence everywhere: a run of characters the
controlled Arabic faces can draw, the font, and the DC state it is drawn in.
The calls cover natural and explicit advances, alignment, reading order,
pages, mirrored DCs, world transforms, escapement, decorations and extra
spacing together, where fixtures cover them one at a time.
"""

import random
from dataclasses import dataclass

FACE, MARKS_FACE = "Pillow WMF Arabic", "Pillow WMF Arabic Marks"
SIZE = 128
# Letters and their neighbours, weighted toward letters; the marks face adds marks and Arabic-Indic digits.
LETTERS = "بالهـ"
PLAIN = LETTERS * 3 + "َ،‌  AA12+%"
MARKED = LETTERS * 3 + "َِّ،  A12٠١٩"
PAGES = (None, None, ((160, 160), (128, 128)), ((7, 7), (4, 4)), ((-100, 100), (128, 128)), ((100, 80), (128, 128)))
WORLDS = (
    (1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
    (0.8, 0.6, -0.6, 0.8, 30.0, -30.0),
    (1.0, 0.0, 0.5, 1.0, -20.0, 0.0),
    (1.5, 0.0, 0.0, 0.75, -20.0, 10.0),
    (-1.0, 0.0, 0.0, 1.0, 128.0, 0.0),
    (0.0, 1.0, -1.0, 0.0, 128.0, 0.0),
)


@dataclass(frozen=True)
class Case:
    """One ExtTextOutW call; ``page`` is the window and viewport extents of an anisotropic page."""

    text: str
    advances: tuple = ()
    options: int = 0
    face: str = FACE
    height: int = -20
    width: int = 0
    weight: int = 400
    escapement: int = 0
    underline: int = 0
    alignment: int = 24
    opaque: bool = False
    page: tuple | None = None
    layout: int = 0
    world: tuple | None = None
    justification: tuple = (0, 0)
    extra: int = 0
    x: int = 60
    y: int = 64


def _text(source, alphabet):
    while True:
        text = "".join(source.choice(alphabet) for _ in range(source.randint(1, 6)))
        if any(character in LETTERS for character in text) and text[0] not in "‌َِّ":
            return text


def cases(count=600, seed=36):
    source = random.Random(seed)
    for index in range(count):
        marked = index % 3 == 2
        text = _text(source, MARKED if marked else PLAIN)
        fields = {"face": MARKS_FACE if marked else FACE, "height": source.choice((-20, -20, -13, 24, -31))}
        if source.random() < 0.55:
            scale = source.choice((9, 14, 18))
            fields["advances"] = tuple(max(0, scale + source.randint(-4, 4)) for _ in text)
        fields["options"] = source.choice((0, 0, 0x80, 0x400))
        fields["alignment"] = source.choice((24, 24, 0, 2, 6, 8, 25, 26, 27, 30))
        fields["opaque"] = source.random() < 0.25
        fields["underline"] = int(source.random() < 0.12)
        fields["weight"] = 700 if source.random() < 0.1 else 400
        fields["width"] = source.choice((0, 0, 0, 0, 0, 0, 0, 12))
        kind = source.random()
        if kind < 0.35:
            fields["page"] = source.choice(PAGES)
        elif kind < 0.6:
            fields["world"] = source.choice(WORLDS)
        if source.random() < 0.15:
            fields["escapement"] = source.choice((300, 900, 2700))
        if "world" not in fields and source.random() < 0.12:
            fields["layout"] = 1
        if source.random() < 0.06:
            fields["justification"] = (7, 1)
        elif source.random() < 0.04:
            fields["extra"] = 2
        yield Case(text, **fields)


__all__ = ["FACE", "MARKS_FACE", "SIZE", "Case", "cases"]
