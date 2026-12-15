"""Where words of Thai and Lao end, by ICU's dictionaries.

Thai and Lao have no blanks between words. GDI+ breaks a line inside such text
where Uniscribe's dictionary finds the end of a word, and that dictionary is
Microsoft's own. These breaks come from ICU's word lists instead, so a line can
end after another word than on Windows.

The algorithm is that of ``ThaiBreakEngine`` and ``LaoBreakEngine`` in ICU's
``icu4c/source/common/dictbe.cpp``, ported to Python. In each run of Thai or
Lao letters and marks it takes the longest word of the dictionary that is
followed by two more, or by one, or else the longest. Text that begins no word
joins the short word before it, up to a place where one can begin. A word never
ends before a mark, and in Thai it keeps a paiyannoi or maiyamok after it. Runs
of four characters at most in Thai, or three in Lao, stay whole.

The word lists are ``thaidict.txt`` and ``laodict.txt`` of ICU release 79.1,
which ``scripts/build-dictionaries.py`` stores in ``dictionaries``. ICU, its
code and data are copyright Unicode, Inc. and others, under the Unicode License
v3; the Lao word list is also copyright Brian Eugene Wilson and Robert Martin
Campbell, under its own terms. Both are in ``dictionaries/LICENSE``.
"""

import re
import zlib
from bisect import bisect_left
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from importlib.resources import files

LOOKAHEAD = 3  # How many words in a row are good enough.
ROOT_COMBINE_THRESHOLD = 3  # Text that begins no word joins a word before it only if that is shorter.
PREFIX_COMBINE_THRESHOLD = 3  # Nor if it begins this much of a word.
CANDIDATES = 20  # The most words that ICU finds in one place.
PAIYANNOI, MAIYAMOK = "ฯ", "ๆ"
BASE = 0x0E00  # The packaged words have each character as its distance from this one.
_WIDEN = {code: BASE + code for code in range(256)}


@dataclass(frozen=True)
class Language:
    """ICU's sets of characters for one language, and the shortest run that it breaks."""

    name: str
    letters: str  # As in a regular expression: those of the language that need a dictionary to break.
    marks: frozenset[str]
    ends: frozenset[str]  # What a word can end with, and begin with, where no dictionary word follows.
    begins: frozenset[str]
    suffixes: frozenset[str] = frozenset()
    shortest: int = 5


def _characters(*spans: tuple[int, int]) -> frozenset[str]:
    return frozenset(chr(code) for first, last in spans for code in range(first, last + 1))


_THAI = _characters((0x0E01, 0x0E3A), (0x0E40, 0x0E4E))
_LAO = _characters(
    (0x0E81, 0x0E82), (0x0E84, 0x0E84), (0x0E86, 0x0E8A), (0x0E8C, 0x0EA3), (0x0EA5, 0x0EA5), (0x0EA7, 0x0EBD)
) | _characters((0x0EC0, 0x0EC4), (0x0EC6, 0x0EC6), (0x0EC8, 0x0ECE), (0x0EDC, 0x0EDF))
THAI = Language(
    "thai",
    "ก-ฺเ-๎",
    _characters((0x0E31, 0x0E31), (0x0E34, 0x0E3A), (0x0E47, 0x0E4E)),
    _THAI - _characters((0x0E31, 0x0E31), (0x0E40, 0x0E44)),
    _characters((0x0E01, 0x0E2E), (0x0E40, 0x0E44)),
    frozenset((PAIYANNOI, MAIYAMOK)),
)
LAO = Language(
    "lao",
    "".join(sorted(_LAO)),
    _characters((0x0EB1, 0x0EB1), (0x0EB4, 0x0EBC), (0x0EC8, 0x0ECE)),
    _LAO - _characters((0x0EC0, 0x0EC4)),
    _characters((0x0E81, 0x0EAE), (0x0EDC, 0x0EDD), (0x0EC0, 0x0EC4)),
    shortest=4,
)


class Dictionary:
    """Words in order, which a text is matched against from one place on."""

    def __init__(self, words: list[str]):
        self.words = words

    @classmethod
    def packaged(cls, name: str) -> "Dictionary":
        """The words of a file in ``dictionaries``: for each, how much it shares with the one before, then the rest."""
        data = zlib.decompress(files(__package__).joinpath("dictionaries", name).read_bytes())
        words, previous, at = [], "", 0
        while at < len(data):
            shared, count = data[at], data[at + 1]
            previous = previous[:shared] + data[at + 2 : at + 2 + count].decode("latin-1").translate(_WIDEN)
            words.append(previous)
            at += 2 + count
        return cls(words)

    def matches(self, text: str, start: int, end: int) -> tuple[list[int], int]:
        """The lengths of the words that begin the text at ``start``, and how many characters were looked at.

        That is as far as the text begins some word, and one more if it then
        begins none. It is what ICU's ``DictionaryMatcher`` reads.
        """
        words, lengths, read, low = self.words, [], 0, 0
        for stop in range(start + 1, end + 1):
            read += 1
            piece = text[start:stop]
            low = bisect_left(words, piece, low)
            if low == len(words) or not words[low].startswith(piece):
                break
            if words[low] == piece:
                if len(lengths) < CANDIDATES:
                    lengths.append(stop - start)
                if low + 1 == len(words) or not words[low + 1].startswith(piece):
                    break  # No longer word begins so.
        return lengths, read


@lru_cache(2)
def dictionary(language: Language) -> Dictionary:
    return Dictionary.packaged(f"{language.name}.zlib")


@dataclass
class _Possible:
    """The words that begin at one place, and which of them is looked at and which preferred."""

    offset: int = -1
    lengths: list[int] = field(default_factory=list)
    prefix: int = 0  # How many characters the dictionary looked at.
    current: int = 0
    mark: int = 0


class _Range:
    """A run of one language's letters as ICU's break engine goes through it."""

    def __init__(self, text: str, start: int, end: int, language: Language, words: Dictionary):
        self.text, self.end, self.language, self.dictionary = text, end, language, words
        self.position = start
        self.words = [_Possible() for _ in range(LOOKAHEAD)]

    def candidates(self, number: int) -> int:
        """Find the words at the position, look at the longest, and go after it if there is one."""
        word = self.words[number % LOOKAHEAD]
        start = self.position
        if start != word.offset:
            word.offset = start
            word.lengths, word.prefix = self.dictionary.matches(self.text, start, self.end)
        if word.lengths:
            self.position = start + word.lengths[-1]
        word.current = word.mark = len(word.lengths) - 1
        return len(word.lengths)

    def accept(self, number: int) -> int:
        """Go after the preferred word, and return its length."""
        word = self.words[number % LOOKAHEAD]
        self.position = word.offset + word.lengths[word.mark]
        return word.lengths[word.mark]

    def back_up(self, number: int) -> bool:
        """Look at the next shorter word, if there is one, and go after it."""
        word = self.words[number % LOOKAHEAD]
        if word.current <= 0:
            return False
        word.current -= 1
        self.position = word.offset + word.lengths[word.current]
        return True

    def choose(self, number: int) -> None:
        """Prefer the longest word that two more words follow, or else one more."""
        if self.position >= self.end:
            return
        first = self.words[number % LOOKAHEAD]
        while True:
            if self.candidates(number + 1) > 0:
                first.mark = first.current
                if self.position >= self.end:
                    return
                while True:
                    if self.candidates(number + 2) > 0:
                        first.mark = first.current
                        return
                    if not self.back_up(number + 1):
                        break
            if not self.back_up(number):
                return

    def breaks(self) -> list[int]:
        """The ends of the words but the last, as ``divideUpDictionaryRange`` finds them."""
        text, end, language = self.text, self.end, self.language
        if end - self.position < language.shortest:
            return []
        found, result = 0, []
        while (current := self.position) < end:
            length = 0
            count = self.candidates(found)
            if count:
                if count > 1:
                    self.choose(found)
                length = self.accept(found)
                found += 1
            # Text that begins no word, after a short word or none, goes up to where a word could begin.
            if self.position < end and length < ROOT_COMBINE_THRESHOLD:
                following = self.words[found % LOOKAHEAD]
                if self.candidates(found) <= 0 and (length == 0 or following.prefix < PREFIX_COMBINE_THRESHOLD):
                    remaining, characters = end - (current + length), 0
                    while True:
                        before = text[self.position]
                        self.position += 1
                        characters += 1
                        remaining -= 1
                        if remaining <= 0:
                            break
                        after = text[self.position]
                        if before in language.ends and after in language.begins:
                            count = self.candidates(found + 1)
                            self.position = current + length + characters
                            if count > 0:
                                break
                    if length <= 0:
                        found += 1
                    length += characters
                else:
                    self.position = current + length
            # Never before a combining mark.
            while self.position < end and text[self.position] in language.marks:
                self.position += 1
                length += 1
            if language.suffixes and self.position < end and length > 0:
                if self.candidates(found) <= 0 and text[self.position] in language.suffixes:
                    length += self._suffixes()
                else:
                    self.position = current + length
            if length > 0:
                result.append(current + length)
        if result and result[-1] >= end:
            result.pop()
        return result

    def _suffixes(self) -> int:
        """Take a paiyannoi, then a maiyamok, after a word that does not end with one. Return how many."""
        text, taken = self.text, 0
        character = text[self.position]
        if character == PAIYANNOI and text[self.position - 1] not in self.language.suffixes:
            self.position += 1
            taken += 1
            # ICU looks beyond the run here.
            character = text[self.position] if self.position < len(text) else ""
        if character == MAIYAMOK and text[self.position - 1] != MAIYAMOK:
            self.position += 1
            taken += 1
        return taken


@lru_cache(8)
def _runs(language: Language) -> re.Pattern:
    return re.compile(f"[{language.letters}]+")


def word_breaks(text: str, words: Mapping[Language, Dictionary] | None = None) -> Iterator[int]:
    """Where words end inside runs of Thai or Lao, as indices of the character after each.

    ``words`` can take the place of the packaged dictionaries.
    """
    for language in (THAI, LAO):
        found = None
        for run in _runs(language).finditer(text):
            if found is None:
                found = words[language] if words is not None else dictionary(language)
            yield from _Range(text, run.start(), run.end(), language, found).breaks()
