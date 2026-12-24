"""Text whose advances are narrower or wider than its letters, in Thai, Lao and Arabic.

The windows are those on which other ways to share out the advances would draw most runs otherwise.
"""

from dataclasses import replace

from level_text_cases import _rows
from vertical_text_cases import ARABIC, BASELINE, CENTER, DOWN, LEFT, RIGHT, THAI, UP, UPDATE, Run, emf, wmf

# What each character takes of an em in thousandths, and what a run takes of that in hundredths.
WIDTHS = dict(zip("กปะาำเ", (560, 560, 300, 420, 520, 260), strict=True))
WIDTHS |= dict(zip("ກຂະາຳເ", (560, 540, 300, 420, 520, 260), strict=True))
WIDTHS |= {" ": 300, "A": 620, "ا": 300, "ب": 440, "ل": 520, "ه": 540, "\u064e": 0}
FACTORS = (100,), (80,), (50,), (120,), (50, 130, 70), (150, 60)
ALIGNMENTS = LEFT, RIGHT, CENTER, UPDATE

# Letters alone, marks over and under them, sara am, and others at the end, each beside other letters or alone.
THAI_WORDS = (
    *("กป", "กปA", "ปะ A", "กาก", "ก\u0e48A", "กำ", "ป\u0e34\u0e48", "กำA"),
    *("เก\u0e49า", "Aก\u0e38A", "ก ", "ปะ", "กป\u0e48A", "ป\u0e49ำA", "กA ป", "ก\u0e48 A"),
)
LAO_WORDS = "ກຂ", "ກຂA", "ກ\u0ec8A", "ກຳA", "ກະ A", "ເກ\u0eb4", "ຂ\u0eb8", "Aກຂ"
ARABIC_WORDS = (
    *("ببب", "بب A", "با ب", "لا", "بلب", "ب\u064eب", "ههه", "Aبب"),
    *("بب", "اب", "لاب", "هب ا", "ببA", "ب بب", "ب\u064e", "بهب"),
)
TURNED_WORDS = "ببب", "Aبب", "با", "A ب ب", "กปA", "ก\u0e48A", "ببA", "ههب"

THAI_WINDOWS = (
    *((110, 60), (90, 140), (90, 140), (90, 120), (90, 120), (150, 120), (150, 60), (60, 140)),
    *((130, 100), (110, 150), (150, 60), (110, 140), (130, 60), (60, 140), (150, 120), (90, 80)),
    *((100, 150), (130, 120), (90, 120), (60, 100), (80, 120), (80, 140), (80, 100), (150, 80)),
    *((110, 60), (110, 60), (90, 60), (150, 150), (80, 80), (130, 150), (130, 140), (130, 60)),
)
ARABIC_WINDOWS = (
    *((110, 60), (80, 100), (60, 120), (90, 120), (90, 120), (150, 120), (150, 60), (100, 100)),
    *((90, 100), (110, 150), (150, 60), (110, 140), (130, 60), (90, 140), (80, 60), (90, 80)),
    *((100, 150), (130, 120), (80, 150), (60, 100), (80, 120), (80, 140), (80, 100), (100, 60)),
    *((110, 60), (110, 60), (90, 60), (150, 150), (80, 80), (130, 150), (130, 140), (60, 60)),
)
TURNED_WINDOWS = (
    *((80, 150), (80, 100), (80, 150), (80, 110), (160, 60), (160, 60), (80, 110), (80, 150)),
    *((80, 110), (80, 150), (80, 160), (160, 80), (160, 60), (160, 60), (80, 110), (160, 150)),
    *((80, 150), (80, 150)),
)
# Runs that Windows spaced by widths it seems to keep from other text, which a file alone can't show. The sheets have a
# single letter there.
REUSING = {"emf-text-fitted-thai": (26,), "emf-text-fitted-arabic": (16, 23, 29)}


def _fitted(text, size, factors):
    """The advances in pixels."""
    widths = (WIDTHS.get(character, 0) * size / 1000 for character in text)
    return tuple(round(width * factors[at % len(factors)] / 100) for at, width in enumerate(widths))


def _words(words, family, size, windows, start=0):
    for number, window in enumerate(windows, start):
        text = words[number % len(words)]
        # Each word comes narrower at first, and then otherwise.
        factors = FACTORS[(1, 2, 4, 5, 3, 0)[(number + number // len(words) * 2) % 6]]
        advances = _fitted(text, size, factors)
        yield Run(
            text,
            turn=0,
            family=family,
            size=size,
            window=window,
            alignment=ALIGNMENTS[(number + number // 4) % 4] | BASELINE,
            advances=advances,
            length=sum(advances),
            opaque=number // 2 % 2 == 0,
        )


def _thai():
    yield from _words(THAI_WORDS, THAI, 11, THAI_WINDOWS[:20])
    yield from _words(LAO_WORDS, THAI, 11, THAI_WINDOWS[20:])


def _turned():
    """Runs that rise and fall. Many letters are as wide as a whole number of the page's units."""
    for number, run in enumerate(_words(TURNED_WORDS, ARABIC, 19, TURNED_WINDOWS)):
        run = replace(run, font={"charset": 178})
        turn, (row, column) = (UP, DOWN)[number // 2 % 2], divmod(number, 6)
        if "\u0e00" <= run.text[0] < "\u0e80":
            advances = _fitted(run.text, 14, FACTORS[number % 6])
            run = replace(run, family=THAI, size=14, advances=advances, length=sum(advances), font={"charset": 222})
        side = {LEFT: -1, RIGHT: 1, CENTER: 0}[run.alignment & 6] * run.length // 2
        middle = 21 + 42 * row
        at = (column * 21 + 16, middle - side) if turn == UP else (column * 21 + 5, middle + side)
        yield replace(run, turn=turn, at=at)


def wmf_cases():
    yield "text-fitted-turned", wmf(_turned())


def emf_cases():
    sheets = {
        "emf-text-fitted-thai": _thai(),
        "emf-text-fitted-arabic": _words(ARABIC_WORDS, ARABIC, 11, ARABIC_WINDOWS),
    }
    for name, runs in sheets.items():
        rows = list(_rows(runs, 4, 0, 16))
        for number in REUSING[name]:
            rows[number] = replace(rows[number], text="A", advances=rows[number].advances[:1])
        yield name, emf(rows)
