"""Windows text code pages and source-byte spans."""

import unicodedata
from functools import cache

from .dbcs import LEAD_RANGES, DecodedText, decode_dbcs
from .environment_codepages import CODECS, decode_environment

C1_CONTROLS = "".join(map(chr, range(0x80, 0xA0)))

# LOGFONT charset -> Windows code page and OpenType OS/2 coverage bit.
# DEFAULT_CHARSET (1) uses the explicitly configured ANSI environment.
SINGLE_BYTE_CHARSETS = {
    0: (1252, 0),
    238: (1250, 1),
    204: (1251, 2),
    161: (1253, 3),
    162: (1254, 4),
    186: (1257, 7),
    177: (1255, 5),
    178: (1256, 6),
    163: (1258, 8),
    222: (874, 16),
}
TEXT_CHARSETS = SINGLE_BYTE_CHARSETS | {
    128: (932, 17),
    134: (936, 18),
    129: (949, 19),
    136: (950, 20),
    130: (1361, 21),
}
CODEPAGE_BITS = dict(TEXT_CHARSETS.values())

# Windows NLS retains vendor mappings absent from Python's codec tables.
# Other undefined bytes map to the same-valued Unicode character.
UNDEFINED_BYTE_MAPPINGS = {
    1253: {0xAA: 0xF8F9, 0xD2: 0xF8FA, 0xFF: 0xF8FB},
    1255: {
        0xCA: 0x05BA,
        **dict(zip(range(0xD9, 0xE0), range(0xF88D, 0xF894), strict=True)),
        0xFB: 0xF894,
        0xFC: 0xF895,
        0xFF: 0xF896,
    },
    1257: {0xA1: 0xF8FC, 0xA5: 0xF8FD},
    874: {
        **dict(zip(range(0xDB, 0xDF), range(0xF8C1, 0xF8C5), strict=True)),
        **dict(zip(range(0xFC, 0x100), range(0xF8C5, 0xF8C9), strict=True)),
    },
}


def decode_single_byte(data: bytes, codepage: int) -> str:
    """Decode using Windows NLS mappings, including undefined/vendor bytes."""
    if codepage in CODECS:
        return decode_environment(data, codepage)
    if codepage not in CODEPAGE_BITS or codepage in LEAD_RANGES:
        # Charsets and the environments FontCollection accepts name only table pages.
        raise ValueError(f"No single-byte table for code page {codepage}")
    decoded = data.decode(f"cp{codepage}", errors="surrogateescape")
    overrides = UNDEFINED_BYTE_MAPPINGS.get(codepage, {})
    return "".join(
        chr(overrides.get(ord(c) - 0xDC00, ord(c) - 0xDC00)) if 0xDC80 <= ord(c) <= 0xDCFF else c for c in decoded
    )


UTF8_CODEPAGE = 65001
SYMBOL_CODEPAGE = 42
# Stands for a code that selects no glyph: a noncharacter, which no face maps.
UNMAPPED = "\uffff"
# The language pack draws these as nothing, whatever glyphs a face has for them,
SEPARATORS = frozenset("\x1c\x1d\x1e\x1f")
# and these too where the face has none.
BLANK_CONTROLS = SEPARATORS | frozenset("\t\n\r")


def is_control(character):
    """Whether the language pack shapes a character as a control; the form feed counts as text."""
    return character < " " and character != "\f" or "\x7f" <= character <= "\x9f"


def blank_control(character, cmap):
    """Whether the language pack draws a character as nothing in a face with this ``cmap``."""
    if character in SEPARATORS or "\x80" <= character <= "\x9f":
        return True
    return character in BLANK_CONTROLS and not cmap.get(ord(character))


def lacked_controls(characters, cmap):
    """The control characters that the language pack looks for in another font than one with this ``cmap``.

    It finds nothing in any font from U+0010 to U+001F.
    """
    codes = (one for one in characters if is_control(one) or one == "\f")
    found = lambda one: cmap.get(ord(one)) and not "\x10" <= one <= "\x1f"  # noqa: E731
    return [one for one in codes if not (blank_control(one, cmap) or found(one))]


def decode_utf8(data):
    """CP_UTF8 text: each malformed sequence becomes U+FFFD; advances index characters."""
    text, lengths, position = [], [], 0
    while position < len(data):
        for size in (1, 2, 3, 4):
            chunk = data[position : position + size]
            try:
                character = chunk.decode("utf-8")
            except UnicodeDecodeError:
                continue
            break
        else:
            character, size = "\ufffd", 1
        text.append(character)
        lengths.append(size)
        position += size
    units = "".join(text).encode("utf-16-le", "surrogatepass")
    if len(units) // 2 != len(text):
        # A supplementary character is a surrogate pair of code units.
        expanded_text, expanded_lengths = [], []
        for character, size in zip(text, lengths, strict=True):
            pair = character.encode("utf-16-le", "surrogatepass")
            codes = [chr(int.from_bytes(pair[i : i + 2], "little")) for i in range(0, len(pair), 2)]
            expanded_text += codes
            expanded_lengths += [size] + [0] * (len(codes) - 1)
        text, lengths = expanded_text, expanded_lengths
    return DecodedText("".join(text), tuple(lengths), byte_indexed_advances=False)


@cache
def single_byte_characters(codepage):
    """The characters of a single-byte code page's 256 bytes."""
    return frozenset(decode_single_byte(bytes(range(256)), codepage))


def decode_codepage(data, codepage):
    """Decode characters and their source spans through one code-page policy."""
    if codepage == UTF8_CODEPAGE:
        return decode_utf8(data)
    if codepage == SYMBOL_CODEPAGE:
        # Control bytes keep their values; the others lie at U+F020-U+F0FF.
        return DecodedText.single_byte("".join(chr(byte if byte < 0x20 else 0xF000 | byte) for byte in data))
    if codepage in LEAD_RANGES:
        return decode_dbcs(data, codepage)
    return DecodedText.single_byte(decode_single_byte(data, codepage))


def glyph_code_character(code, codepage):
    """The character one raster-font glyph code stands for; a double-byte page's lead byte stands for none."""
    if any(low <= code <= high for low, high in LEAD_RANGES.get(codepage, ())):
        return UNMAPPED
    return decode_codepage(bytes((code,)), codepage).text


# The script flags GDI tests before it hands a run to the language pack:
# complex (always tested), an ASCII digit (tested with ETO_NUMERICSLOCAL) and
# a neutral (tested when the DC's mirroring and the reading order differ).
COMPLEX, DIGIT, NEUTRAL = 1, 2, 4
# Symbols outside Latin-1 that GDI treats as complex though Unicode calls them
# neutral: those the East Asian character sets share.
_COMPLEX_SYMBOLS = frozenset("ˆ˜΄΅·―†‡⁄∞∩≡■─│┌┐└┘├┤┬┴┼")
# Outside every code page and yet neutral: the en, em and thin spaces and the
# non-breaking hyphen.
_NEUTRAL_SPACES = frozenset("\u2002\u2003\u2009\u2011")
_code_page_characters = None


def private_use(codepoint) -> bool:
    """Whether each font gives a character a meaning of its own."""
    return 0xE000 <= codepoint <= 0xF8FF or codepoint >= 0xF0000


def language_flags(character):
    """GDI's script flags for a character, or None outside its single-byte code pages.

    Latin-1 follows the Unicode bidirectional class: strong left-to-right
    letters and European digits other than ASCII are plain, ASCII digits are
    digits, other neutrals and separators are neutral, and the remaining
    classes (controls, right-to-left and combining characters) are complex.
    Beyond Latin-1, a few blocks differ: Thai and format characters are
    complex, as are the symbols the East Asian character sets share; Arabic
    presentation forms are plain and private-use characters neutral.
    """
    global _code_page_characters
    codepoint = ord(character)
    if codepoint >= 0x100:
        if _code_page_characters is None:
            every = bytes(range(256))
            pages = [page for page, _ in SINGLE_BYTE_CHARSETS.values()] + list(CODECS)
            _code_page_characters = frozenset("".join(decode_single_byte(every, page) for page in pages))
        if character in _NEUTRAL_SPACES:
            return NEUTRAL
        if character not in _code_page_characters:
            return None
        if 0x0E00 <= codepoint < 0x0E80 or character in _COMPLEX_SYMBOLS or unicodedata.category(character) == "Cf":
            return COMPLEX
        if 0xFE70 <= codepoint < 0xFEFF:
            return 0
        if private_use(codepoint):
            return NEUTRAL
    kind = unicodedata.bidirectional(character)
    if kind == "L" or (kind == "EN" and not "0" <= character <= "9") or character == "₫":
        return 0
    if "0" <= character <= "9":
        return DIGIT
    if kind in ("ON", "WS", "CS", "ES", "ET") or character == "\xad":
        return NEUTRAL
    return COMPLEX
