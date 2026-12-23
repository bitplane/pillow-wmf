"""The probe that compares GDI+ on a bitmap with GDI+ on device contexts, without Windows."""

from contextlib import nullcontext
from pathlib import Path

import pytest
from PIL import Image

from pillow_wmf import FontCollection, FontFace, emf, play
from pillow_wmf.emfplus import Graphics

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def probe(load_script):
    return load_script("probe-windows-emfplus-dc-target.py")


def test_pictures_play(probe):
    fonts = FontCollection([FontFace.from_path(path) for path in probe["FONTS"]])
    names = [name for name, _, _ in probe["pictures"]()]
    assert len(set(names)) == len(names)
    for name, source, reference in probe["pictures"]():
        metafile = emf.Metafile.from_bytes(source)
        assert metafile.to_bytes() == source, name
        if reference is not None:
            assert reference.is_file(), name
            continue
        graphics = Graphics(*probe["SIZE"], fonts=fonts)
        assert play(metafile, graphics) == (), name
        assert len(graphics.image.getcolors(1 << 14)) > 1, name


def test_differences_are_reported_and_saved(probe, monkeypatch, tmp_path, capsys):
    names = probe["draw_all"].__globals__
    white, dotted = Image.new("RGB", (128, 128), "white"), Image.new("RGB", (128, 128), "white")
    dotted.putpixel((5, 7), (255, 250, 255))
    translucent = white.convert("RGBA")
    translucent.putalpha(40)

    def refuse(*_):
        raise OSError("refused")

    targets = {"bitmap": translucent, "rgb": white, "dib": dotted}
    monkeypatch.setitem(
        names, "TARGETS", {name: lambda *_, image=image: image for name, image in targets.items()} | {"none": refuse}
    )
    reference = tmp_path / "reference.png"
    translucent.save(reference)
    monkeypatch.setitem(names, "pictures", lambda: [("one", b"emf", reference)])
    monkeypatch.setitem(names, "check_fonts", lambda: None)
    for module, name in (("emfplus_fonts", "installed_fonts"), ("native", "private_fonts")):
        monkeypatch.setattr(names[module], name, lambda paths: nullcontext(()))
    for name in ("gdiplus_session", "gdiplus_metafile"):
        monkeypatch.setattr(names["native"], name, lambda *_: nullcontext())
    output = tmp_path / "output"
    output.mkdir()
    assert probe["draw_all"](output) == 1
    assert capsys.readouterr().out.splitlines() == [
        "picture one none failed: refused",
        "picture one reference=same",
        "picture one rgb pixels=0 largest=0 box=None",
        "picture one dib pixels=1 largest=5 box=(5, 7, 6, 8)",
    ]
    assert {path.name for path in output.iterdir()} == {
        *("one.emf", "one-bitmap.png", "one-rgb.png", "one-dib.png", "one-dib-differs.png"),
    }
