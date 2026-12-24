"""Ad-hoc audits must not count blocked records or absent PNGs as matches."""

import io
import json
import logging
import tarfile
from hashlib import sha256
from pathlib import Path

import pytest
from PIL import Image

from pillow_wmf import Recorder, SystemFontCollection, render
from pillow_wmf.objects import FontRequest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def log_level():
    """The audit silences the package's log, which other tests read."""
    logger = logging.getLogger("pillow_wmf")
    level = logger.level
    yield
    logger.setLevel(level)


def test_strict_comparison(tmp_path, load_script):
    script = load_script("audit-release.py")
    root, output = tmp_path / "inputs", tmp_path / "report"
    (root / "128x128").mkdir(parents=True)
    output.mkdir()
    recorder = Recorder()
    (root / "case.wmf").write_bytes(recorder.to_bytes())
    script["initialize"](root, [])
    assert script["compare"]("case.wmf")["status"] == "missing-reference"
    Image.new("RGB", (8, 9), "white").save(root / "128x128/case.png")
    exact = script["compare"]("case.wmf")
    assert exact["status"] == "exact"
    assert exact["has_text"] is False
    Image.new("RGB", (8, 9), "black").save(root / "128x128/case.png")
    different = script["compare"]("case.wmf")
    assert different["status"] == "different"
    assert different["differing_pixels"] == 72
    assert different["size"] == (8, 9)
    script["write_summary"](output, [different], 2)
    summary = json.loads((output / "summary.json").read_text())
    assert summary["completed"] == 1
    assert summary["total"] == 2


def test_invalid_record_remains_blocked(tmp_path, load_script):
    script = load_script("audit-release.py")
    (tmp_path / "128x128").mkdir()
    (tmp_path / "bad.wmf").write_bytes(Recorder().to_bytes()[:-2])
    Image.new("RGB", (8, 8), "white").save(tmp_path / "128x128/bad.png")
    script["initialize"](tmp_path, [])
    result = script["compare"]("bad.wmf")
    assert result["status"] == "blocked"
    assert "differing_pixels" not in result


def test_a_wmf_that_carries_an_emf_is_drawn_from_its_own_records(tmp_path, load_script):
    """As Windows' pictures were: the EMF in the comments shows something else here."""
    script, carrying = load_script("audit-release.py"), load_script("embedded_emf_cases.py")
    red_square, comments = carrying["red_square"], carrying["chunks"](carrying["emf"]())
    data, records = (carrying["wmf"](steps).to_bytes() for steps in ([*comments, red_square], [red_square]))
    (tmp_path / "128x128").mkdir()
    (tmp_path / "carrying.wmf").write_bytes(data)
    size = 64, 64
    assert render(data, size).tobytes() != render(records, size).tobytes()
    render(records, size).save(tmp_path / "128x128/carrying.png")
    script["initialize"](tmp_path, [])
    assert script["compare"]("carrying.wmf")["status"] == "exact"


def test_text_in_a_substituted_font_is_never_exact(tmp_path, load_script):
    script = load_script("audit-release.py")
    (tmp_path / "128x128").mkdir()
    recorder = Recorder()
    recorder.select_object(recorder.create_font(FontRequest(height=-12, face_name="Unavailable Face")))
    recorder.text_out(0, 0, b"x")
    (tmp_path / "text.wmf").write_bytes(recorder.to_bytes())
    render(recorder.to_bytes(), (8, 8), fonts=SystemFontCollection(paths=[])).save(tmp_path / "128x128/text.png")
    script["initialize"](tmp_path, [])
    # A second file does not inherit the first one's substitutions.
    for _ in range(2):
        result = script["compare"]("text.wmf")
        assert result["status"] == "substituted"
        assert result["differing_pixels"] == 0
        assert [s["requested"] for s in result["substitutions"]] == ["Unavailable Face"]
    script["write_summary"](tmp_path, [result], 1)
    assert json.loads((tmp_path / "summary.json").read_text())["statuses"] == {"substituted": 1}


def test_fonts_are_checked_against_the_manifest(tmp_path, load_script):
    script = load_script("audit-release.py")
    (tmp_path / "set").mkdir()
    (tmp_path / "set/a.ttf").write_bytes(b"a")
    fonts = {"package": "fonts", "directory": "set", "files": {"a.ttf": sha256(b"a").hexdigest()}}
    assert script["font_paths"](fonts, tmp_path) == [tmp_path / "set/a.ttf"]
    (tmp_path / "set/a.ttf").write_bytes(b"b")
    with pytest.raises(ValueError, match="a.ttf"):
        script["font_paths"](fonts, tmp_path)


def test_comparison_of_two_audits(load_script):
    script = load_script("audit-release.py")

    def result(name, status, pixels=None, text=False):
        item = {"file": name, "status": status, "has_text": text}
        return item if pixels is None else item | {"differing_pixels": pixels}

    previous = [
        result("kept.wmf", "exact", 0),
        result("lost.wmf", "exact", 0),
        result("gained.wmf", "different", 3),
        result("worse.wmf", "different", 3),
        result("worse-text.wmf", "different", 3, text=True),
        result("fixed.wmf", "blocked"),
        result("absent.wmf", "missing-reference"),
    ]
    current = [
        result("kept.wmf", "exact", 0),
        result("lost.wmf", "different", 2),
        result("gained.wmf", "exact", 0),
        result("worse.wmf", "different", 4),
        result("worse-text.wmf", "substituted", 5, text=True),
        result("fixed.wmf", "different", 1),
        result("absent.wmf", "missing-reference"),
        result("new.wmf", "error"),
    ]
    comparison = script["compare_audits"](previous, current)
    assert comparison["files"] == {
        "lost_exact": ["lost.wmf"],
        "new_exact": ["gained.wmf"],
        "worse": ["lost.wmf", "worse-text.wmf", "worse.wmf"],
        "better": ["gained.wmf"],
        "new_errors": [],
        "fixed_errors": ["fixed.wmf"],
    }
    assert comparison["worse_without_text"] == ["lost.wmf", "worse.wmf"]


def test_fetched_archives_stay_inside_their_folder(tmp_path, load_script):
    script = load_script("fetch-wmf-corpus.py")
    archive = tmp_path / "a.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        info = tarfile.TarInfo("other/x.wmf")
        tar.addfile(info, io.BytesIO(b""))
    with pytest.raises(ValueError, match="outside corpus/"):
        script["unpack"](archive, tmp_path / "out", "corpus")


def test_manifest_pins_every_archive(load_script):
    manifest = json.loads((ROOT / "scripts/wmf-corpus.json").read_text())
    assert manifest["release"]["licence"] == "unclear"
    for entry in manifest["corpora"].values():
        assert set(entry) == {"files", "pictures"}
        assert all(len(digest) == 64 for digest in entry.values())
    assert all(len(digest) == 64 for digest in manifest["fonts"]["files"].values())
