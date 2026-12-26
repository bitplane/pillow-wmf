"""Characters that the engines of several scripts treat specially."""

import unicodedata

CIRCLE = "\u25cc"  # What a mark without a letter stands on.
ZWNJ, ZWJ = "\u200c", "\u200d"
JOINERS = (ZWNJ, ZWJ)
FORMATTING = "\u200c\u200d\u200e\u200f"
NO_BREAK_SPACE = "\u00a0"
SOFT_HYPHEN = "\u00ad"
WORD_JOINER = "\u2060"
ZERO_WIDTH_SPACE = "\u200b"
GRAPHEME_JOINER = "\u034f"
VARIATION_SELECTORS = frozenset(map(chr, range(0xFE00, 0xFE10)))


def is_mark(character: str) -> bool:
    """Whether Unicode has a character as a mark, with or without a width, or around its letter."""
    return unicodedata.category(character)[0] == "M"
