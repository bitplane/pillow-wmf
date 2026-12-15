"""Build the packaged Thai and Lao word lists from ICU's dictionaries.

Usage: ``python -I scripts/build-dictionaries.py thaidict.txt laodict.txt LICENSE``

The inputs are ``icu4c/source/data/brkitr/dictionaries/thaidict.txt``,
``laodict.txt`` and ``LICENSE`` of ICU release 79.1
(https://github.com/unicode-org/icu, tag ``release-79.1``). The licence, which
also has the terms of the Lao word list, is copied as it is. Each word list
becomes its sorted words, front coded and compressed, as
``pillow_wmf.emfplus.dictionary_breaks`` reads them.
"""

import hashlib
import sys
import zlib
from pathlib import Path

OUTPUT = Path(__file__).resolve().parents[1] / "src/pillow_wmf/emfplus/dictionaries"
SOURCES = {
    "thai.zlib": "3166abde40c0f44ab91c28f5ce96d7d1472cb7882e1c0bda0a72f8f69dba4274",
    "lao.zlib": "3c876934a3fa81031d2333525eafaca6a7c9f842e3b98f18c38880420afb5d36",
    "LICENSE": "e09827667e0bb3c808b2a463548ba814a5e6249b67353234d70c8dfc2bcc417d",
}
BASE = 0x0E00  # Each character is stored as its distance from this one.


def words(data: bytes) -> list[str]:
    """The words of a dictionary, one to a line, without comments, as ICU's ``gendict`` reads them."""
    result = set()
    for line in data.decode("utf-8-sig").splitlines():
        word = line.split("#", 1)[0].strip()
        if word:
            if any(not BASE <= ord(character) <= BASE + 0xFF for character in word) or len(word) > 0xFF:
                raise ValueError(f"unexpected word {word!r}")
            result.add(word)
    return sorted(result)


def encoded(sorted_words: list[str]) -> bytes:
    """Each word as the length it shares with the one before, the length of the rest, and the rest."""
    result, previous = bytearray(), ""
    for word in sorted_words:
        shared = 0
        while shared < min(len(word), len(previous)) and word[shared] == previous[shared]:
            shared += 1
        rest = word[shared:]
        result += bytes((shared, len(rest))) + bytes(ord(character) - BASE for character in rest)
        previous = word
    return zlib.compress(bytes(result), 9)


def main(paths: list[str]) -> None:
    for (name, digest), path in zip(SOURCES.items(), paths, strict=True):
        data = Path(path).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise SystemExit(f"{path} is not the file of ICU release 79.1")
        (OUTPUT / name).write_bytes(data if name == "LICENSE" else encoded(words(data)))


if __name__ == "__main__":
    main(sys.argv[1:])
