"""Missing fonts are substituted, recorded and logged once, by host and supplied collections alike."""

import hashlib
import logging
import subprocess
import sys
from importlib.resources import files
from io import BytesIO

import pytest
from PIL import Image

from pillow_wmf import Font, FontCollection, FontFace, Recorder, SystemFontCollection, render
from pillow_wmf.font_requests import STOCK_FONTS
from pillow_wmf.text import default_face

SIZE = (160, 48)


@pytest.fixture
def host_without_fonts(monkeypatch, tmp_path, registered_fonts):
    """No fontconfig, and font directories that do not exist."""

    def absent(*args, **kwargs):
        raise FileNotFoundError("fc-list")

    monkeypatch.setattr("pillow_wmf.system_fonts.subprocess.run", absent)
    monkeypatch.setattr("pillow_wmf.system_fonts.sys.platform", "win32")
    monkeypatch.setenv("WINDIR", str(tmp_path / "windows"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    SystemFontCollection.clear_cache()
    yield
    SystemFontCollection.clear_cache()


def text_metafile(*fonts, text=b"Text", runs=1):
    recorder = Recorder()
    for font in fonts:
        recorder.select_object(recorder.create_font(font))
        for _ in range(runs):
            recorder.text_out(4, 8, text)
    if not fonts:
        recorder.text_out(4, 8, text)
    return recorder.to_bytes()


def request(name, **fields):
    return Font(height=-24, face_name=name.ljust(32, b"\0"), **fields)


def warnings(caplog):
    return [record.getMessage() for record in caplog.records if record.name == "pillow_wmf"]


REQUESTS = {
    "default": (),
    "arial": (request(b"Arial"),),
    "unknown": (request(b"No Such Font", weight=700, italic=1, pitch_and_family=0x12),),
    "fixed": (request(b"No Such Font", pitch_and_family=0x31),),
    "shift-jis": (request(b"MS Mincho", charset=128),),
    "undefined-charset": (request(b"No Such Font", charset=77),),
    "oem": (request(b"Terminal", charset=255, pitch_and_family=0x31),),
    "outline-only": (request(b"No Such Font", out_precision=7),),
    "symbol": (request(b"Symbol", charset=2),),
    "wingdings": (request(b"Wingdings", charset=2),),
    "wingdings-ansi": (request(b"Wingdings", charset=0),),
    "webdings": (request(b"Webdings", charset=2),),
    "webdings-default": (request(b"Webdings", charset=1),),
    "webdings-fixed": (request(b"Webdings", charset=2, pitch_and_family=1),),
    "webdings-roman": (request(b"Webdings", charset=2, pitch_and_family=0x11),),
    "unknown-symbol": (request(b"No Such Font", charset=2, pitch_and_family=1),),
}


@pytest.mark.parametrize("fonts", REQUESTS.values(), ids=REQUESTS)
def test_every_request_draws_on_a_host_without_fonts(host_without_fonts, fonts):
    data = text_metafile(*fonts)
    image = render(data, SIZE)
    assert SystemFontCollection().inventory == ()
    assert image.info["wmf_font_substitutions"]
    assert len(set(image.get_flattened_data())) > 1
    with Image.open(BytesIO(data)) as opened:
        opened.load(size=SIZE)
        assert opened.tobytes() == image.tobytes()
        assert opened.info["wmf_font_substitutions"] == image.info["wmf_font_substitutions"]
    # A collection of supplied fonts, here none, ends on the bundled faces too.
    supplied = render(data, SIZE, fonts=FontCollection())
    assert supplied.info["wmf_font_substitutions"]
    assert len(set(supplied.get_flattened_data())) > 1


def test_stock_fonts_draw_on_a_host_without_fonts(host_without_fonts):
    for stock in (10, 11, 12, 13, 14, 16, 17):
        fonts = SystemFontCollection()
        face = fonts.resolve(STOCK_FONTS[stock])
        assert face.family == "Liberation Sans"


def test_one_warning_for_a_font_used_many_times(caplog):
    data = text_metafile(*[request(b"No Such Font"), request(b"Another Font")] * 20, runs=5)
    with caplog.at_level(logging.WARNING, logger="pillow_wmf"):
        image = render(data, SIZE, fonts=SystemFontCollection(paths=[]))
    assert warnings(caplog) == [
        "Font substitution: 'No Such Font' drawn with 'Liberation Sans' (bundled font)",
        "Font substitution: 'Another Font' drawn with 'Liberation Sans' (bundled font)",
    ]
    assert {record.levelno for record in caplog.records} == {logging.WARNING}
    assert len(image.info["wmf_font_substitutions"]) == 2


def test_no_warning_without_a_substitution(caplog, face):
    with caplog.at_level(logging.DEBUG, logger="pillow_wmf"):
        render(text_metafile(request(face.family.encode()), text=b"AB"), SIZE, fonts=FontCollection([face]))
    assert not caplog.records


def test_substitution_survives_warnings_as_errors_and_configures_no_handler(tmp_path):
    (tmp_path / "text.wmf").write_bytes(text_metafile(request(b"No Such Font")))
    script = """
import logging, sys
from PIL import Image
import pillow_wmf
from pillow_wmf import SystemFontCollection
logger = logging.getLogger("pillow_wmf")
assert not logger.handlers and not logging.getLogger().handlers
assert logger.level == logging.NOTSET and logger.propagate
with Image.open(sys.argv[1]) as image:
    image.load(fonts=SystemFontCollection(paths=[]))
assert not logger.handlers and not logging.getLogger().handlers
"""
    result = subprocess.run(
        [sys.executable, "-W", "error", "-c", script, str(tmp_path / "text.wmf")], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    # Python's last-resort handler shows the warning where no logging is set up.
    assert result.stderr.splitlines() == [
        "Font substitution: 'No Such Font' drawn with 'Liberation Sans' (bundled font)"
    ]


def test_control_characters_in_a_font_name_stay_escaped_in_the_log(caplog):
    with caplog.at_level(logging.WARNING, logger="pillow_wmf"):
        render(text_metafile(request(b"Bad\nName\x1b[0m")), SIZE, fonts=SystemFontCollection(paths=[]))
    (message,) = warnings(caplog)
    assert "\n" not in message and "\x1b" not in message


def test_bundled_face_simulates_styles():
    fonts = SystemFontCollection(paths=[])
    plain, bold, italic = (
        render(text_metafile(request(b"Arial", **style)), SIZE, fonts=fonts).tobytes()
        for style in ({}, {"weight": 700}, {"italic": 1})
    )
    assert len({plain, bold, italic}) == 3


def test_bundled_text_face_is_the_unmodified_licensed_release():
    root = files("pillow_wmf").joinpath("fonts", "liberation")
    face = FontFace.bundled_sans()
    assert hashlib.sha256(face.data).hexdigest() == "76d04c18ea243f426b7de1f3ad208e927008f961dc5945e5aad352d0dfde8ee8"
    assert face.family == "Liberation Sans" and not face.symbol
    licence = root.joinpath("LICENSE").read_text()
    assert "with Reserved Font Name Liberation" in licence
    assert "SIL OPEN FONT LICENSE Version 1.1" in licence
    # Arial's widths, in its 2048 units per em.
    font = face.at_size(2048)
    assert [font.glyph(c, 1 << 24).advance for c in "Ai 0W"] == [1366, 455, 569, 1139, 1933]
    for encoding in (f"cp{page}" for page in (437, 850, 852, 866, 1250, 1251, 1252, 1253, 1254, 1255, 1257)):
        letters = {c for c in bytes(range(0x80, 0x100)).decode(encoding, "ignore") if c.isalpha()}
        assert not {c for c in letters if not face.cmap.get(ord(c))}, encoding


def test_comparison_never_counts_a_substituted_font_as_exact(tmp_path, load_script, capsys):
    script = load_script("reference_compare.py")
    source, reference = tmp_path / "text.wmf", tmp_path / "text.png"
    source.write_bytes(text_metafile(request(b"No Such Font")))
    fonts = SystemFontCollection(paths=[])
    render(source.read_bytes(), SIZE, fonts=fonts).save(reference)
    result = script["compare_reference"](source, reference, fonts=fonts)
    assert result.differing_pixels == 0
    assert script["comparison_status"](result.differing_pixels, result.substitutions) == "substituted"
    assert script["run_comparisons"]([(source, reference)], fonts=fonts) == 1
    assert "not exact evidence: 'No Such Font' drawn with 'Liberation Sans'" in capsys.readouterr().out
    assert script["comparison_status"](0) == "exact"
    assert script["comparison_status"](3) == "different"
    # Without supplied fonts the host's are not consulted: the bundled face stands in, and does not count as exact.
    result = script["compare_reference"](source, reference)
    assert [(s.requested, s.selected) for s in result.substitutions] == [("No Such Font", "Liberation Sans")]
    assert script["comparison_status"](result.differing_pixels, result.substitutions) == "substituted"


# Windows' selections for a missing family.
@pytest.mark.parametrize(
    ("charsets", "hint", "expected"),
    [
        ((0, 1), 0x22, "Arial"),
        ((0, 1), 0x32, "Arial"),
        ((0, 1, 77, 161, 204, 238, 255), 0x30, "Courier New"),
        ((77, 161, 162, 163, 177, 178, 186, 204, 238, 255), 0x32, "Courier New"),
        ((0, 1, 77, 161, 204, 238, 255), 0x11, "Courier New"),
        ((0, 1, 77, 161, 204, 238, 255), 0x12, "Times New Roman"),
        ((128,), 0x31, "MS Gothic"),
        ((128,), 0x32, "MS PGothic"),
        ((129,), 0x30, "GulimChe"),
        ((134,), 0x01, "NSimSun"),
        ((136,), 0x21, "MingLiU"),
        ((136,), 0x22, "PMingLiU"),
        ((2,), 0x22, "Wingdings"),
    ],
)
def test_default_faces_are_those_windows_selects(charsets, hint, expected):
    for charset in charsets:
        assert default_face(charset, hint) == expected
