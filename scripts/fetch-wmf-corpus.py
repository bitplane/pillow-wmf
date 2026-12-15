#!/usr/bin/env python3
"""Fetch the real WMFs and Windows' pictures of them that wmf-corpus.json pins.

    python -I scripts/fetch-wmf-corpus.py DESTINATION [--corpus NAME ...]

Each archive is checked against its checksum before it is unpacked, so
DESTINATION/CORPUS/... holds the files and DESTINATION/128x128/CORPUS/... the
pictures, as ``scripts/audit-release.py`` reads them. The licences of these
files are unclear: nothing fetched, nor any render of it, may be added to this
repository or published.
"""

import argparse
import json
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from hashlib import sha256
from pathlib import Path

MANIFEST = Path(__file__).resolve().parent / "wmf-corpus.json"
AGENT = "wmf-corpus"
CHUNK = 1 << 20


def download(url: str, target: Path, expected: str) -> None:
    if not url.startswith("https://"):
        raise ValueError(f"not an HTTPS address: {url}")
    digest = sha256()
    request = urllib.request.Request(url, headers={"User-Agent": AGENT})
    with urllib.request.urlopen(request, timeout=60) as response, target.open("wb") as stream:
        while chunk := response.read(CHUNK):
            digest.update(chunk)
            stream.write(chunk)
    if (found := digest.hexdigest()) != expected:
        raise ValueError(f"checksum of {url} is {found}, not {expected}")


def unpack(archive: Path, destination: Path, top: str) -> None:
    with tarfile.open(archive) as tar:
        for member in tar.getmembers():
            if member.name.split("/", 1)[0] != top:
                raise ValueError(f"{archive.name} holds {member.name} outside {top}/")
        tar.extractall(destination, filter="data")


def fetch(manifest: dict, destination: Path, corpora: list[str]) -> None:
    release, size = manifest["release"], manifest["size"]
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination) as scratch:
        for name in corpora:
            entry = manifest["corpora"][name]
            for suffix, key, top in (("", "files", name), (f"-{size}", "pictures", size)):
                asset = f"{name}{suffix}.tar.gz"
                url = release["url"].format(repository=release["repository"], tag=release["tag"], asset=asset)
                archive = Path(scratch, asset)
                print(f"fetching {asset}", flush=True)
                download(url, archive, entry[key])
                unpack(archive, destination, top)
                archive.unlink()


def main() -> int:
    manifest = json.loads(MANIFEST.read_text())
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--corpus", action="append", choices=sorted(manifest["corpora"]), help="Fetch only these")
    args = parser.parse_args()
    corpora = args.corpus or sorted(manifest["corpora"])
    for name in corpora:
        shutil.rmtree(args.destination / name, ignore_errors=True)
        shutil.rmtree(args.destination / manifest["size"] / name, ignore_errors=True)
    fetch(manifest, args.destination, corpora)
    return 0


if __name__ == "__main__":
    sys.exit(main())
