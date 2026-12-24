"""The program of a PostScript Type 1 font, read for what it defines rather than run, as every rasterizer does.

"Adobe Type 1 Font Format" lays down how such a program is written, so that this can be done.
"""

import re
from dataclasses import dataclass, field

from fontTools.misc.eexec import decrypt

from .binary import FormatError
from .budget import WorkClock

EEXEC_KEY, CHARSTRING_KEY = 55665, 4330
# The segments of a .pfb file: their first byte, then the kind.
SEGMENT, TEXT, BINARY, END = 0x80, 1, 2, 3
# In units of about 10 nanoseconds, as a ``WorkClock`` counts: each token, and each byte that is decrypted.
TOKEN_WORK, BYTE_WORK = 200, 20
# The designs of several masters are arrays of arrays of arrays, and an encoding has 256 names.
DEPTH, LONGEST = 8, 4096
# How deep the choices within each other of a procedure are kept. An axis may have eleven parts, each a choice.
CHOICES = 32
SPACE = re.compile(rb"[\s\0]*")
WORD = re.compile(rb"/?[^\s\0()<>\[\]{}/%]*")
IN_STRING = re.compile(rb"[()\\]")
COMMENT = re.compile(rb"%[^\r\n]*")
# What may be between the word eexec and what it decrypts, and what tells that that is in digits.
BREAK, DIGITS, HEX = re.compile(rb"[ \t\r\n]*"), re.compile(rb"[0-9A-Fa-f]{4}"), re.compile(rb"[0-9A-Fa-f\s]*")
RADIX = re.compile(rb"(\d{1,2})#([0-9A-Za-z]{1,10})")
NUMBER = re.compile(rb"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d{1,3})?")
OPENING, CLOSING = (b"[", b"{"), (b"]", b"}")
# What is kept of a program, and how deep the arrays of its value are, None for text. In a multiple master font each
# also has a value for every master, which is one deeper.
VALUES = (
    dict.fromkeys((b"FontName", b"FullName", b"FamilyName", b"Weight"))
    | dict.fromkeys((b"ItalicAngle", b"UnderlinePosition", b"UnderlineThickness", b"isFixedPitch"), 0)
    | dict.fromkeys((b"PaintType", b"StrokeWidth"), 0)
    | dict.fromkeys((b"lenIV", b"BlueScale", b"BlueShift", b"BlueFuzz", b"ForceBold", b"ForceBoldThreshold"), 0)
    | dict.fromkeys((b"LanguageGroup", b"ExpansionFactor"), 0)
    | dict.fromkeys((b"FontMatrix", b"FontBBox", b"WeightVector", b"StdHW", b"StdVW"), 1)
    | dict.fromkeys((b"BlueValues", b"OtherBlues", b"FamilyBlues", b"FamilyOtherBlues", b"StemSnapH", b"StemSnapV"), 1)
    | {b"BlendDesignPositions": 2, b"BlendDesignMap": 3}
)
# The procedures that work out how much of each master a design has.
PROCEDURES = b"NormalizeDesignVector", b"ConvertDesignVector"


def is_program(data: bytes) -> bool:
    """Whether a file may be a Type 1 font."""
    return data[:2] == bytes((SEGMENT, TEXT)) or data[:2] == b"%!"


def _joined(data: bytes) -> bytes:
    """The program without the headers of the segments that Windows' fonts are in."""
    if data[:1] != bytes((SEGMENT,)):
        return data
    parts, at = [], 0
    while data[at : at + 1] == bytes((SEGMENT,)) and data[at + 1 : at + 2] in (b"\1", b"\2"):
        size = int.from_bytes(data[at + 2 : at + 6], "little")
        parts.append(data[at + 6 : at + 6 + size])
        at += 6 + size
        if at > len(data):
            raise FormatError("It is cut off")
    return b"".join(parts)


def _number(token: bytes) -> float | bool | None:
    """The number or truth value that a token stands for."""
    if NUMBER.fullmatch(token) and len(token) < 100:
        value = float(token)
        return int(value) if value.is_integer() else value
    if radix := RADIX.fullmatch(token):
        try:
            return int(radix[2], int(radix[1]))
        except ValueError:
            return None
    return {b"true": True, b"false": False}.get(token)


def _depth(value) -> int | None:
    """How deep the arrays of a value are, None for text."""
    depth = 0
    while isinstance(value, list):
        depth, value = depth + 1, value[0] if value else 0
    return None if isinstance(value, bytes | None) else depth


def _numbers(value) -> bool:
    return all(map(_numbers, value)) if isinstance(value, list) else isinstance(value, int | float)


@dataclass
class Type1Program:
    """What a font defines. Values of its dictionaries are by their names, whichever of the dictionaries has them."""

    values: dict[bytes, object] = field(default_factory=dict)
    # Of a multiple master font, the values of all masters.
    blends: dict[bytes, list] = field(default_factory=dict)
    # Of procedures, their words and numbers, and lists for those in them.
    procedures: dict[bytes, list] = field(default_factory=dict)
    # The names of the glyphs by their codes; empty for one of the standard encodings.
    encoding: dict[int, str] = field(default_factory=dict)
    glyphs: dict[str, bytes] = field(default_factory=dict)
    subroutines: dict[int, bytes] = field(default_factory=dict)

    @classmethod
    def read(cls, data: bytes, clock: WorkClock) -> "Type1Program":
        """Raises ``FormatError`` for a damaged font, and ``ResourceLimitError`` if there is no time to read it."""
        program = cls()
        _Reader(_joined(data), program, clock).read()
        if not program.glyphs:
            raise FormatError("It has no glyphs")
        return program

    def text(self, name: bytes) -> str:
        return self.values.get(name, b"").decode("latin-1").strip()


class _Reader:
    def __init__(self, data: bytes, program: Type1Program, clock: WorkClock):
        self._data, self._at, self._program, self._clock = data, 0, program, clock

    def _token(self) -> bytes | None:
        """The next token, None at the end. A string begins with its parenthesis and does without the last."""
        self._clock.spend(TOKEN_WORK)
        data = self._data
        at = SPACE.match(data, self._at).end()
        while comment := COMMENT.match(data, at):
            self._clock.spend(TOKEN_WORK)
            at = SPACE.match(data, comment.end()).end()
        if at >= len(data):
            self._at = at
            return None
        if data[at : at + 1] == b"(":
            return self._string(at)
        self._at = max(WORD.match(data, at).end(), at + 1)
        return data[at : self._at]

    def _string(self, start: int) -> bytes:
        depth, at = 0, start
        while found := IN_STRING.search(self._data, at):
            self._clock.spend(TOKEN_WORK)
            at = found.end()
            if found[0] == b"\\":
                at += 1
            else:
                depth += 1 if found[0] == b"(" else -1
                if not depth:
                    self._at = at
                    return self._data[start : at - 1]
        raise FormatError("It is cut off")

    def _value(self):
        """The value after a name: a number, bytes, or a list of them. None where a word is no value."""
        token = self._token()
        if token not in OPENING:
            number = _number(token or b"")
            return token if number is None and token and token[:1] in b"(/" else number
        result = []
        arrays, count = [result], 0
        while arrays:
            token, count = self._token(), count + 1
            if token is None:
                raise FormatError("It is cut off")
            if count > LONGEST or len(arrays) > DEPTH:
                raise FormatError("Its arrays are too long")
            if token in OPENING:
                arrays[-1].append([])
                arrays.append(arrays[-1][-1])
            elif token in CLOSING:
                arrays.pop()
            else:
                number = _number(token)
                arrays[-1].append(token if number is None else number)
        return result

    def _skip(self, depth: int = 1) -> None:
        """Past a procedure whose start has been read, or so many within each other."""
        while depth and (token := self._token()) is not None:
            depth += (token == b"{") - (token == b"}")

    def _procedure(self) -> list | None:
        """A procedure whose start has been read. None for one that is longer or deeper than those which are of use."""
        nested, count = [[]], 0
        while (token := self._token()) is not None:
            count += 1
            if count > LONGEST or len(nested) > CHOICES:
                self._skip(len(nested) - (token == b"}") + (token == b"{"))
                return None
            if token == b"{":
                nested[-1].append([])
                nested.append(nested[-1][-1])
            elif token == b"}":
                done = nested.pop()
                if not nested:
                    return done
            else:
                number = _number(token)
                nested[-1].append(token if number is None else number)
        return None

    def read(self) -> None:
        while (token := self._token()) not in (None, b"closefile"):
            if token == b"eexec":
                self._decrypt()
            elif token == b"{":
                self._skip()
            elif token[:1] == b"/":
                self._define(token[1:])

    def _define(self, name: bytes) -> None:
        """Keep the value that follows a name, if it has one here that counts."""
        start, program = self._at, self._program
        if name == b"Encoding":
            self._encoding()
            return
        if name in (b"Subrs", b"CharStrings"):
            if type(_number(self._token() or b"")) is int:
                # A font that has them again has those for another font made from it.
                if name == b"Subrs":
                    self._subroutines({} if program.subroutines else program.subroutines)
                else:
                    self._glyphs({} if program.glyphs else program.glyphs)
                return
        elif name in PROCEDURES and self._token() == b"{":
            if procedure := self._procedure():
                program.procedures[name] = procedure
            return
        elif name in VALUES:
            value, depth = self._value(), VALUES[name]
            if depth is None and isinstance(value, bytes):
                program.values[name] = value[1:]
                return
            if depth is not None and value is not None and _numbers(value):
                blended = _depth(value) - depth
                if blended in (0, 1):
                    (program.blends if blended else program.values)[name] = value
                    return
        self._at = start

    def _encoding(self) -> None:
        start = self._at
        value = self._value()
        if isinstance(value, list):
            self._program.encoding = {
                code: name[1:].decode("latin-1")
                for code, name in enumerate(value[:256])
                if isinstance(name, bytes) and name[:1] == b"/" and name != b"/.notdef"
            }
            return
        if type(value) is not int:
            self._at = start  # The name of one, or not its definition.
            return
        found = {}
        while (token := self._token()) not in (None, b"def", b"readonly", b"eexec"):
            if token == b"{":
                self._skip()
            elif token == b"dup":
                code, name = _number(self._token() or b""), self._token() or b""
                if type(code) is int and name[:1] == b"/":
                    found[code] = name[1:].decode("latin-1")
        if token == b"eexec":
            self._at -= len(token)
        self._program.encoding = {code: name for code, name in found.items() if 0 <= code < 256 and name != ".notdef"}

    def _binary(self, size: bytes | None) -> bytes:
        """A charstring of a size, after the word that reads it and one space."""
        length = _number(size or b"")
        self._token()
        start = self._at + 1
        if type(length) is not int or length < 0 or start + length > len(self._data):
            raise FormatError("Its glyphs are damaged")
        self._at = start + length
        skipped = self._program.values.get(b"lenIV", 4)
        code = self._data[start : self._at]
        if skipped < 0:
            return code
        self._clock.spend(BYTE_WORK * length)
        return decrypt(code, CHARSTRING_KEY)[0][int(skipped) :]

    def _subroutines(self, found: dict[int, bytes]) -> None:
        self._token()  # array
        while True:
            start = self._at
            if self._token() != b"dup":
                self._at = start
                return
            number = _number(self._token() or b"")
            code = self._binary(self._token())
            if type(number) is int:
                found[number] = code
            if self._token() in (b"noaccess", b"readonly", b"executeonly"):  # Otherwise one word does all.
                self._token()

    def _glyphs(self, found: dict[str, bytes]) -> None:
        while (token := self._token()) not in (None, b"end"):
            if token[:1] == b"/":
                found[token[1:].decode("latin-1")] = self._binary(self._token())

    def _decrypt(self) -> None:
        """Go on in the part that is encrypted, in binary or in hexadecimal digits."""
        data = self._data[BREAK.match(self._data, self._at).end() :]
        if DIGITS.match(data):
            digits = HEX.match(data)[0].translate(None, b" \t\r\n\f\v")
            data = bytes.fromhex(digits[: len(digits) // 2 * 2].decode())
        self._clock.spend(BYTE_WORK * len(data))
        self._data, self._at = decrypt(data, EEXEC_KEY)[0], 4
