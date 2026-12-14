"""Ad-hoc audits must not count blocked records or absent PNGs as matches."""

import json

from PIL import Image

from pillow_wmf import Recorder, SystemFontCollection, render
from pillow_wmf.objects import FontRequest


def test_strict_comparison_and_review_selection(tmp_path, load_script):
    script = load_script("audit-release.py")
    root, output = tmp_path / "inputs", tmp_path / "report"
    (root / "128x128").mkdir(parents=True)
    output.mkdir()
    recorder = Recorder()
    (root / "case.wmf").write_bytes(recorder.to_bytes())
    script["initialize"](root, output, [], {"case.wmf": "old charset blocker"})
    assert script["compare"]("case.wmf")["status"] == "missing-reference"
    Image.new("RGB", (8, 9), "white").save(root / "128x128/case.png")
    exact = script["compare"]("case.wmf")
    assert exact["status"] == "exact"
    assert exact["has_text"] is False
    assert "review" not in exact
    Image.new("RGB", (8, 9), "black").save(root / "128x128/case.png")
    different = script["compare"]("case.wmf")
    assert different["status"] == "different"
    assert different["differing_pixels"] == 72
    assert different["size"] == (8, 9)
    assert (output / (different["review"] + "-ours.png")).is_file()
    script["write_page"](output, [different], {"case.wmf": "old charset blocker"}, 2)
    summary = json.loads((output / "summary.json").read_text())
    assert summary["completed"] == 1
    assert summary["total"] == 2
    assert summary["review_cases"] == 1


def test_invalid_record_remains_blocked(tmp_path, load_script):
    script = load_script("audit-release.py")
    (tmp_path / "128x128").mkdir()
    (tmp_path / "bad.wmf").write_bytes(Recorder().to_bytes()[:-2])
    Image.new("RGB", (8, 8), "white").save(tmp_path / "128x128/bad.png")
    script["initialize"](tmp_path, tmp_path, [], {})
    result = script["compare"]("bad.wmf")
    assert result["status"] == "blocked"
    assert "differing_pixels" not in result


def test_text_in_a_substituted_font_is_never_exact(tmp_path, load_script):
    script = load_script("audit-release.py")
    (tmp_path / "128x128").mkdir()
    recorder = Recorder()
    recorder.select_object(recorder.create_font(FontRequest(height=-12, face_name="Unavailable Face")))
    recorder.text_out(0, 0, b"x")
    (tmp_path / "text.wmf").write_bytes(recorder.to_bytes())
    render(recorder.to_bytes(), (8, 8), fonts=SystemFontCollection(paths=[])).save(tmp_path / "128x128/text.png")
    script["initialize"](tmp_path, tmp_path, [], {})
    # A second file does not inherit the first one's substitutions.
    for _ in range(2):
        result = script["compare"]("text.wmf")
        assert result["status"] == "substituted"
        assert result["differing_pixels"] == 0
        assert [s["requested"] for s in result["substitutions"]] == ["Unavailable Face"]
    script["write_page"](tmp_path, [result], {}, 1)
    assert json.loads((tmp_path / "summary.json").read_text())["statuses"] == {"substituted": 1}
