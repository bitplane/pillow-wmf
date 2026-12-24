"""Letters that need no layout beside those that do, digits of other scripts, and characters beyond U+FFFF.

``shaped_text.json.gz`` holds what Windows made of the texts of ``scripts/probe-windows-shaped-text.py`` in its fonts:
the ink of ``latin`` and ``ends``, of those that it drew in the font asked for alone, and whether it took ``digits``
from another.
"""

import gzip
import json
import runpy
from pathlib import Path

import pytest
from kerning_font import font_bytes

from pillow_wmf import FontCollection, FontFace, RasterContext
from pillow_wmf.emf import Recorder
from pillow_wmf.objects import FontRequest, UnicodeText

SCRIPT = runpy.run_path(str(Path(__file__).parents[2] / "scripts/probe-windows-shaped-text.py"))
NATIVE = json.loads(gzip.decompress(Path(__file__).with_name("shaped_text.json.gz").read_bytes()))
FACES = {
    kind: {name: FontFace(font_bytes("Ours", *made, unicode=1, pages=1)) for name, *made in SCRIPT[fonts]()}
    for kind, fonts in (("latin", "latin_fonts"), ("ends", "end_fonts"), ("digits", "digit_fonts"))
}
FROM_THE_RIGHT = 0x80
THUMB, SKIN, FACE = "\U0001f44d", "\U0001f3fd", "\U0001f600"


def ink(image):
    """The columns with ink, those alike together, and from where to where they have any: Windows' form of the same."""
    width, height = image.size
    data, runs = image.convert("L").transpose(5).tobytes(), []
    for x in range(width):
        dark = [y for y, value in enumerate(data[x * height : (x + 1) * height]) if value != 255]
        if not dark:
            continue
        span = (dark[0], dark[-1])
        if runs and runs[-1][1:] == [x - 1, span]:
            runs[-1][1] = x
        else:
            runs.append([x, x, span])
    return " ".join(f"{first}-{last}:{top}-{bottom}" for first, last, (top, bottom) in runs)


def written(context, face, text, *, advances=(), options=0):
    request = FontRequest(height=-50, weight=400, charset=1, quality=3, face_name=face.family)
    context.select_object(context.create_font(request))
    context.set_text_alignment(24)
    context.set_background_mode(1)
    context.ext_text_out(60, 70, UnicodeText(text), options=options, advances=advances)
    return context


def drawn(face, text, **options):
    fonts = FontCollection([face])
    return ink(written(RasterContext(480, 96, fonts=fonts, background="white"), face, text, **options).image)


def recorded(faces, text, **options):
    """The bounds and the widths in the record of a text in the first of the faces."""
    recorder = Recorder(fonts=FontCollection(faces), **options)
    data = written(recorder, faces[0], text).to_bytes(frame=(0, 0, 1000, 1000))
    ((bounds, _, widths),) = (record for record in SCRIPT["text_records"](data) if isinstance(record[0], list))
    return bounds, widths


@pytest.mark.parametrize("name", NATIVE["latin"])
def test_a_faces_rules_apply_beside_letters_that_need_layout(name):
    different = []
    for text, (plain, spaced) in NATIVE["latin"][name].items():
        face, advances = FACES["latin"][name], tuple(range(30, 30 + len(text)))
        if [drawn(face, text), drawn(face, text, advances=advances)] != [plain, spaced]:
            different.append(text)
    assert not different


@pytest.mark.parametrize("name", NATIVE["ends"])
def test_the_end_of_a_wide_cell_that_a_letter_lies_at(name):
    """As it stands, with four sets of widths, and read from the right with the first."""
    face, different = FACES["ends"][name], []
    for text, native in NATIVE["ends"][name].items():
        count = range(len(text))
        sets = [tuple(60 for _ in count), tuple(40 + 15 * index for index in count)]
        sets += [tuple(100 - 10 * index for index in count), tuple(9 for _ in count)]
        ours = [drawn(face, text), *(drawn(face, text, advances=advances) for advances in sets)]
        if [*ours, drawn(face, text, advances=sets[0], options=FROM_THE_RIGHT)] != native:
            different.append(text)
    assert not different


@pytest.mark.parametrize("name", NATIVE["digits"])
def test_digits_that_windows_takes_from_another_font_are_reported(name):
    different = []
    for text, taken in NATIVE["digits"][name].items():
        fonts = FontCollection([FACES["digits"][name]])
        written(RasterContext(480, 96, fonts=fonts), FACES["digits"][name], text)
        if bool(fonts.substitutions) != taken:
            different.append(text)
    assert not different


@pytest.mark.parametrize(
    "text,widths",
    [
        (FACE, [25, 26]),
        (FACE + "\ufe0f", [17, 17, 17]),
        (f"A{FACE}A", [31, 25, 26, 31]),
        (THUMB + SKIN, [12, 13, 13, 13]),
    ],
)
def test_emoji_come_from_the_font_for_them(text, widths):
    """In widths of ours for Windows' font, which it makes as small as it ever does: three quarters."""
    face = FontFace(font_bytes("Ours", SCRIPT["BASIC"], "", unicode=1, pages=1))
    glyphs = {".notdef": (None, 1000, (0, 0, 900, 900))}
    glyphs |= {f"u{ord(one):X}": (ord(one), 1373, (0, 0, 1300, 1000)) for one in (FACE, THUMB)}
    emoji = FontFace(font_bytes("Segoe UI Emoji", glyphs, "", unicode=1, pages=1, windows=(1300, 400)))
    assert recorded([face, emoji], text, as_windows=True) == ([0, 0, -1, -1], widths)
    # Windows leaves the bounds out, without which a recording can open as an empty picture.
    (left, top, right, bottom), ours = recorded([face, emoji], text)
    assert ours == widths and (left, right) == (60, 59 + sum(widths)) and top < 70 < bottom
    fonts = FontCollection([face, emoji])
    picture = written(RasterContext(480, 96, fonts=fonts, background="white"), face, text)
    assert ink(picture.image) != drawn(face, text)
