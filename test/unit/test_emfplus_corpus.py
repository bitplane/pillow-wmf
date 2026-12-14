"""The external corpus: its manifest, and the script that fetches and verifies it."""

import io
import json
import re
from hashlib import sha256
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from pillow_wmf import emf


@pytest.fixture
def script(load_script):
    return SimpleNamespace(**load_script("fetch-emfplus-corpus.py"))


@pytest.fixture
def manifest(script):
    return json.loads(script.MANIFEST.read_text(encoding="utf-8"))


def digest(data):
    return sha256(data).hexdigest()


def entry(path, data, source="one", purpose="document"):
    return {
        "source": source,
        "path": path,
        "sha256": digest(data),
        "bytes": len(data),
        "purpose": purpose,
        "licence": "unclear",
    }


def sample():
    stream = io.BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("set/b.wmf", b"bee")
    packed = stream.getvalue()
    sources = {
        "one": {"url": "https://example.test/{revision}/{path}", "revision": "abc"},
        "zip": {"url": "https://example.test/all.zip", "revision": "1", "archive_sha256": digest(packed)},
    }
    files = [entry("dir/a b.emf", b"ay"), entry("set/b.wmf", b"bee", "zip"), entry("c.emf", b"sea", purpose="damaged")]
    web = {
        "https://example.test/abc/dir/a%20b.emf": b"ay",
        "https://example.test/all.zip": packed,
        "https://example.test/abc/c.emf": b"sea",
    }
    return {"sources": sources, "files": files}, web


def test_manifest_is_complete_and_pinned(script, manifest):
    sources = manifest["sources"]
    for source in sources.values():
        assert source["url"].startswith("https://")
        assert source["licence"] and source["project"] and source["note"]
        pinned = source.get("archive_sha256", source["revision"])
        assert re.fullmatch(r"[0-9a-f]{40}([0-9a-f]{24})?", pinned)
    places = [(item["source"], item["path"]) for item in manifest["files"]]
    assert places == sorted(set(places))
    for item in manifest["files"]:
        assert item["source"] in sources
        assert re.fullmatch(r"[0-9a-f]{64}", item["sha256"])
        assert 0 < item["bytes"] <= script.MAX_DOWNLOAD
        assert item["purpose"] in script.PURPOSES
        assert item["licence"] in ("unclear", sources[item["source"]]["licence"])
        script.destination(script.ROOT, item)


def test_manifest_is_written_as_the_script_writes_it(script, manifest, tmp_path):
    script.write(manifest, tmp_path / "manifest.json")
    assert (tmp_path / "manifest.json").read_bytes() == script.MANIFEST.read_bytes()


def test_fetch_stores_verified_files_once(script, tmp_path):
    manifest, web = sample()
    asked = []

    def get(url):
        asked.append(url)
        return web[url]

    for expected in (3, 3):  # The second time, everything is there.
        assert script.fetch(manifest, tmp_path, set(script.PURPOSES), script.Fetcher(manifest["sources"], get)) == 0
        assert len(asked) == expected
    assert (tmp_path / "document/one/dir/a b.emf").read_bytes() == b"ay"
    assert (tmp_path / "document/zip/set/b.wmf").read_bytes() == b"bee"
    assert (tmp_path / "damaged/one/c.emf").read_bytes() == b"sea"
    assert script.check(manifest, tmp_path, set(script.PURPOSES)) == 0
    (tmp_path / "damaged/one/c.emf").write_bytes(b"see")
    assert script.check(manifest, tmp_path, set(script.PURPOSES)) == 1
    assert script.check(manifest, tmp_path, {"document"}) == 0


def test_altered_downloads_are_not_kept(script, tmp_path, capsys):
    manifest, web = sample()
    web = {url: data + b"!" for url, data in web.items()}
    fetcher = script.Fetcher(manifest["sources"], web.__getitem__)
    assert script.fetch(manifest, tmp_path, set(script.PURPOSES), fetcher) == 3
    assert "checksum" in capsys.readouterr().err
    assert not [path for path in tmp_path.rglob("*") if path.is_file()]


@pytest.mark.parametrize("path", ["../a.emf", "/etc/a.emf", "a/../../b.emf"])
def test_paths_stay_in_the_destination(script, tmp_path, path):
    with pytest.raises(ValueError, match="unsafe"):
        script.destination(tmp_path, entry(path, b""))


def test_only_https_is_fetched(script):
    for url in ("http://example.test/a", "file:///etc/hosts"):
        with pytest.raises(ValueError, match="HTTPS"):
            script.download(url)


def test_the_corpus_stays_out_of_the_repository(script, capsys):
    with pytest.raises(SystemExit):
        script.main([str(script.ROOT / "corpus")])
    with pytest.raises(SystemExit):
        script.main([])
    assert "outside the repository" in capsys.readouterr().err


def test_scan_lists_what_adds_a_metafile_and_keeps_notes(script, tmp_path):
    def picture(number):
        return emf.Metafile.build([emf.variable.Comment(b"EMF+" + bytes([number]))]).to_bytes()

    checkout = tmp_path / "checkout"
    (checkout / ".git").mkdir(parents=True)
    (checkout / ".git/z.emf").write_bytes(picture(9))
    (checkout / "a.emf").write_bytes(picture(1))
    (checkout / "copy.emf").write_bytes(picture(1))
    (checkout / "plain.emf").write_bytes(emf.Metafile.build([]).to_bytes())
    (checkout / "z.emf").write_bytes(picture(2))
    with ZipFile(tmp_path / "all.zip", "w") as archive:
        archive.writestr("b.emf", picture(1))
        archive.writestr("c.emf", picture(3))
    manifest, _ = sample()
    manifest["files"] = [
        entry("z.emf", b"old", purpose="test"),
        entry("gone.emf", b""),
        entry("kept.emf", b"", "other"),
    ]
    manifest["sources"]["other"] = {}
    result = script.scan(manifest, {"one": checkout, "zip": tmp_path / "all.zip"})
    assert [(item["source"], item["path"], item["purpose"]) for item in result["files"]] == [
        ("one", "a.emf", "document"),
        ("one", "z.emf", "test"),
        ("other", "kept.emf", "document"),
        ("zip", "c.emf", "document"),
    ]
    assert result["files"][1]["sha256"] == digest(picture(2))
    with pytest.raises(ValueError, match="unknown source"):
        script.scan(manifest, {"two": checkout})
