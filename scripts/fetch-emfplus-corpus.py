#!/usr/bin/env python3
"""Fetch the external corpus of real EMF+ files that emfplus-corpus.json lists.

    python -I scripts/fetch-emfplus-corpus.py DESTINATION [--purpose document]
    python -I scripts/fetch-emfplus-corpus.py DESTINATION --check
    python -I scripts/fetch-emfplus-corpus.py --scan SOURCE=CHECKOUT...

Files go to DESTINATION/PURPOSE/SOURCE/PATH, each only once its checksum
matches. ``--scan`` instead rewrites the manifest's file list from checkouts of
the sources at their pinned revisions; give every source, since copies are
found only among those scanned together.

``document`` files were made by an application for its own use, and only they
say what real files need; ``test`` files test another renderer, and
``damaged`` ones are corrupt. The licence of a file is ``unclear`` unless its
own history shows that someone who could license it did so, so no corpus file
may be added to this repository.
"""

import argparse
import io
import json
import os
import sys
import urllib.parse
import urllib.request
import warnings
import zipfile
from collections.abc import Callable, Iterator
from hashlib import sha256
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

MANIFEST = ROOT / "scripts/emfplus-corpus.json"
PURPOSES = {
    "document": "made by an application for its own use",
    "test": "made or cut down to test a renderer",
    "damaged": "corrupted, by accident, by hand or by a fuzzer",
}
MAX_DOWNLOAD = 64 * 1024 * 1024
AGENT = "emfplus-corpus"


def download(url: str) -> bytes:
    if not url.startswith("https://"):
        raise ValueError(f"not an HTTPS address: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = response.read(MAX_DOWNLOAD + 1)
    if len(data) > MAX_DOWNLOAD:
        raise ValueError(f"too large: {url}")
    return data


def verified(data: bytes, expected: str, name: str) -> bytes:
    if (found := sha256(data).hexdigest()) != expected:
        raise ValueError(f"checksum of {name} is {found}, not {expected}")
    return data


def destination(root: Path, entry: dict) -> Path:
    path = PurePosixPath(entry["source"], entry["path"])
    if path.is_absolute() or ".." in path.parts or entry["purpose"] not in PURPOSES:
        raise ValueError(f"unsafe manifest entry {entry['path']}")
    return root / entry["purpose"] / path


def present(root: Path, entry: dict) -> bool:
    path = destination(root, entry)
    return path.is_file() and sha256(path.read_bytes()).hexdigest() == entry["sha256"]


class Fetcher:
    """Downloads single files, or an archive once for all its members."""

    def __init__(self, sources: dict[str, dict], get: Callable[[str], bytes] = download):
        self.sources = sources
        self.get = get
        self.archives: dict[str, zipfile.ZipFile] = {}

    def read(self, entry: dict) -> bytes:
        name, path = entry["source"], entry["path"]
        source = self.sources[name]
        if "archive_sha256" not in source:
            url = source["url"].format(revision=source["revision"], path=urllib.parse.quote(path))
            return verified(self.get(url), entry["sha256"], path)
        if name not in self.archives:
            data = verified(self.get(source["url"]), source["archive_sha256"], source["url"])
            self.archives[name] = zipfile.ZipFile(io.BytesIO(data))
        archive = self.archives[name]
        if archive.getinfo(path).file_size > MAX_DOWNLOAD:
            raise ValueError(f"too large: {path}")
        return verified(archive.read(path), entry["sha256"], path)


def store(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_bytes(data)
    os.replace(partial, path)


def fetch(manifest: dict, root: Path, purposes: set[str], fetcher: Fetcher) -> int:
    """Fetch what is missing or altered, and return how many files failed."""
    failed = fetched = kept = 0
    for entry in manifest["files"]:
        if entry["purpose"] not in purposes:
            continue
        if present(root, entry):
            kept += 1
            continue
        try:
            store(destination(root, entry), fetcher.read(entry))
            fetched += 1
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
            failed += 1
            print(f"{entry['source']}/{entry['path']}: {error}", file=sys.stderr)
    print(f"{fetched} files fetched, {kept} already present, {failed} failed")
    return failed


def check(manifest: dict, root: Path, purposes: set[str]) -> int:
    wrong = [entry for entry in manifest["files"] if entry["purpose"] in purposes and not present(root, entry)]
    for entry in wrong:
        print(f"{entry['source']}/{entry['path']}: missing or altered", file=sys.stderr)
    return len(wrong)


def members(checkout: Path) -> Iterator[tuple[str, bytes]]:
    """The files of a checkout or of a ZIP archive, in a fixed order."""
    if checkout.is_file():
        with zipfile.ZipFile(checkout) as archive:
            for name in sorted(name for name in archive.namelist() if not name.endswith("/")):
                yield name, archive.read(name)
        return
    for directory, names, files in os.walk(checkout):
        names[:] = sorted(name for name in names if name != ".git")
        for name in sorted(files):
            path = Path(directory, name)
            if path.is_file() and not path.is_symlink():
                yield path.relative_to(checkout).as_posix(), path.read_bytes()


def scan(manifest: dict, checkouts: dict[str, Path]) -> dict:
    """The manifest with the files of ``checkouts`` that hold EMF+, keeping what was noted about known ones.

    A file adds nothing, and is left out, if each of its EMF+ metafiles is in
    a file before it.
    """
    from embedded_metafiles import find, has_emf_plus

    known = {(entry["source"], entry["path"]): entry for entry in manifest["files"]}
    files = [entry for entry in manifest["files"] if entry["source"] not in checkouts]
    seen = set()
    for source, checkout in checkouts.items():
        if source not in manifest["sources"]:
            raise ValueError(f"unknown source {source}")
        for path, data in members(checkout):
            found = {sha256(metafile).digest() for _, metafile in find(data) if has_emf_plus(metafile)}
            if not found - seen:
                continue
            seen |= found
            digest = sha256(data).hexdigest()
            entry = {"source": source, "path": path, "sha256": digest, "bytes": len(data)}
            notes = known.get((source, path), {"purpose": "document", "licence": "unclear"})
            files.append(entry | {key: value for key, value in notes.items() if key not in entry})
    files.sort(key=lambda entry: (entry["source"], entry["path"]))
    return manifest | {"files": files}


def write(manifest: dict, path: Path):
    """The manifest with one file to a line, which keeps its changes readable."""
    lines = ",\n".join(f"  {json.dumps(entry, ensure_ascii=False)}" for entry in manifest["files"])
    head = json.dumps({key: value for key, value in manifest.items() if key != "files"}, indent=1, ensure_ascii=False)
    path.write_text(f'{head[:-2]},\n "files": [\n{lines}\n ]\n}}\n', encoding="utf-8")


def checkout_argument(text: str) -> tuple[str, Path]:
    source, found, path = text.partition("=")
    if not found or not Path(path).exists():
        raise argparse.ArgumentTypeError(f"expected SOURCE=CHECKOUT, not {text}")
    return source, Path(path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("destination", type=Path, nargs="?", help="directory for the corpus, outside the repository")
    parser.add_argument("--purpose", choices=PURPOSES, action="append", help="only these; repeat for more")
    parser.add_argument("--check", action="store_true", help="verify the files without fetching any")
    parser.add_argument("--scan", type=checkout_argument, nargs="+", metavar="SOURCE=CHECKOUT")
    args = parser.parse_args(argv)
    if (args.scan is None) == (args.destination is None):
        parser.error("give either a destination or --scan")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if args.scan:
        warnings.simplefilter("ignore")  # The zip module warns about damaged documents.
        write(scan(manifest, dict(args.scan)), MANIFEST)
        return 0
    if args.destination.resolve().is_relative_to(ROOT):
        parser.error("the corpus must stay outside the repository")
    purposes = set(args.purpose or PURPOSES)
    if args.check:
        return 1 if check(manifest, args.destination, purposes) else 0
    return 1 if fetch(manifest, args.destination, purposes, Fetcher(manifest["sources"])) else 0


if __name__ == "__main__":
    sys.exit(main())
