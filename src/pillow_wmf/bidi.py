"""Visual order of a run the language pack lays out.

GDI hands the language pack a run that holds right-to-left or other complex
characters, or neutrals read against the DC's mirroring. Uniscribe lays the
run out as one paragraph, right to left exactly when the reading order
differs from the mirroring: its bidirectional analysis gives each character
an embedding level, and the run is drawn in visual order.

The analysis predates the Unicode algorithm's current form and departs from
it. It works on tokens, not characters:

* Characters of one class form a token (``bidi_classes``). A generic
  combining mark turns its whole token into a common one, which takes the
  direction of the last strong character; after a space it starts a left to
  right token. A script's own marks take the script's direction. Joiners
  belong to the token before them.
* A repeated separator joins numbers as one would, except that a repeated
  comma, full stop, colon or no-break space is a neutral, as is one that
  carries a mark or a joiner.
* Control characters, zero-width spaces and other formatting characters
  take the paragraph's level and end every embedding; a tab takes it too,
  but keeps the embedding. Neutrals and numbers resolve past them all, as if
  they were not there. The marks LRM and RLM, embeddings, overrides and
  their end work as in Unicode, except that an initiator takes the level
  before it.
* Brackets pair while every opening one finds its partner; the first that
  does not ends pairing for the run. A pair takes its direction from the
  strong characters inside and the next strong one after it.
* A run without right-to-left, control or other complex characters, read
  left to right, is not analysed at all.

Levels resolve through a state machine over the tokens' directions. It keeps
the tokens whose level is still open, and settles them when a direction
decides it: numbers rise a level or two, neutrals take the direction around
them, else the embedding's.
"""

from dataclasses import dataclass, field, replace
from itertools import pairwise
from typing import NamedTuple

from .bidi_classes import COMMON, KINDS, LATIN, SELECTOR, SELF, TERMINATOR, Shape, Trait, kind_of
from .bidi_mirrors import MIRRORS
from .character_scripts import COMMON as COMMON_SCRIPT
from .character_scripts import NUMBER, SHARED_SIGNS, SPACES, WESTERN, script_beside, script_of
from .characters import FORMATTING, GRAPHEME_JOINER, JOINERS, VARIATION_SELECTORS, ZERO_WIDTH_SPACE

_LTR, _RTL = "L", "R"
_RIGHT = frozenset(("AL", "R", "AN"))
_RIGHT_TO_LEFT_FORMATS = frozenset("\u200f\u202b\u202e")
# A repeated separator is a neutral of the class of these.
_REPEATED = {kind_of(ord(one)): kind_of(ord(many)) for one, many in (".*", ",;", "\xa0&")}
_LEFT_EMBEDDINGS = frozenset(map(kind_of, (0x202A, 0x202D)))
_RIGHT_EMBEDDINGS = frozenset(map(kind_of, (0x202B, 0x202E)))
_EMBEDDING_END = kind_of(0x202C)
DIGITS = kind_of(ord("0"))
# Zero-width characters a text run may hold besides the control characters.
ZERO_WIDTH = frozenset((*FORMATTING, GRAPHEME_JOINER, ZERO_WIDTH_SPACE, *"\u061c\u180b\u180c\u180d\u180e\ufeff"))
# The selectors of a character's variation, and the tones of an emoji's skin.
VARIATIONS = VARIATION_SELECTORS.union(map(chr, range(0x1F3FB, 0x1F400)))
# A script's mark joins the placeholders that stand in for its letter.
_PLACEHOLDERS = frozenset((0xD7, *range(0x2012, 0x2016), 0x2022, *range(0x25FB, 0x25FF), 0x25CC))

# The state machine over token directions: for each, the state each state
# moves to and what it settles there.
_DIRECTIONS = ("L", "ON", "ET", "ES", "CS", "EN", "AL", "R", "AN", "B", "BN")
_NEXT = dict(
    zip(
        _DIRECTIONS,
        (
            "000000000",
            "111111111",
            "456445655",
            "117111111",
            "117811111",
            "222222222",
            "000000000",
            "000000000",
            "333333333",
            "000000000",
            "012345678",
        ),
        strict=True,
    )
)
# Settle the lone open token by its own direction.
_LONE = 0x8
# Settle open tokens as European numbers, or as Arabic ones.
_EUROPEAN, _ARABIC = 0x1, 0x2
# Settle open tokens as neutrals: between the last strong direction and left
# to right, the embedding's, or right to left.
_NEUTRAL_LAST, _NEUTRAL_LEFT, _NEUTRAL_RIGHT = 0x10, 0x20, 0x30
# Settle only as far as the marked token; mark this token.
_TO_MARK, _SET_MARK = 0x100, 0x200
_SETTLE = dict(
    zip(
        _DIRECTIONS,
        (
            (0x8, 0x20, 0x1, 0x2, 0x20, 0x20, 0x1, 0x21, 0x22),
            (0x8, 0x0, 0x1, 0x2, 0x0, 0x0, 0x1, 0x101, 0x102),
            (0x8, 0x200, 0x0, 0x2, 0x0, 0x0, 0x0, 0x301, 0x102),
            (0x8, 0x0, 0x200, 0x2, 0x0, 0x0, 0x1, 0x101, 0x102),
            (0x8, 0x0, 0x200, 0x200, 0x0, 0x0, 0x1, 0x101, 0x102),
            (0x8, 0x10, 0x0, 0x2, 0x0, 0x110, 0x0, 0x0, 0x12),
            (0x8, 0x30, 0x1, 0x2, 0x30, 0x30, 0x1, 0x31, 0x32),
            (0x8, 0x30, 0x1, 0x2, 0x30, 0x30, 0x1, 0x31, 0x32),
            (0x8, 0x30, 0x1, 0x0, 0x30, 0x30, 0x1, 0x31, 0x0),
            (0x8, 0x20, 0x1, 0x2, 0x20, 0x20, 0x1, 0x21, 0x22),
            (0x8, 0x0, 0x0, 0x0, 0x0, 0x0, 0x0, 0x0, 0x0),
        ),
        strict=True,
    )
)
# How far each kind of token rises above an even and an odd level.
_LEFT, _RIGHTWARD, _ARABIC_NUMBER, _NUMBER, _NUMBER_AFTER_EVEN = range(5)
_RISE = ((0, 1, 2, 2, 2), (1, 0, 1, 1, 1))
_DEEPEST = 30
_MOST_BRACKETS = 100


@dataclass(slots=True)
class _Token:
    """Consecutive characters the analysis resolves together."""

    start: int
    kind: int
    # The kind of the last strong character as the token began.
    strong: int
    script: str = WESTERN
    direction: str = ""

    @property
    def traits(self):
        return KINDS[self.kind].traits


def _code_points(characters):
    """Each UTF-16 unit's code point: both units of a surrogate pair hold the pair's."""
    codes = [ord(character) for character in characters]
    index = 0
    while index < len(codes) - 1:
        high, low = codes[index], codes[index + 1]
        if 0xD800 <= high < 0xDC00 <= low < 0xE000:
            codes[index] = codes[index + 1] = 0x10000 + ((high - 0xD800) << 10) + low - 0xDC00
            index += 1
        index += 1
    return codes


def _tokenize(codes, every):
    """The tokens of a run, whose characters' kinds are ``every``."""
    tokens, count = [], len(codes)
    classes = [(kind, script_of(chr(code))) for kind, code in zip(every, codes, strict=True)]
    western = LATIN, WESTERN
    start, held, strong, recent = 0, western, LATIN, western
    # What the open token may take next: nothing is open yet, it has a
    # letter, it ends in a space, or it ends in a joiner.
    empty, letters, spaced, joined = range(4)
    phase = empty

    def close(end):
        nonlocal start
        if start < end:
            tokens.append(_Token(start, held[0], strong, held[1]))
            start = end

    def based(kind, script):
        """What a token of a class becomes with a mark on it, or the class of the letters that a mark goes with."""
        base = KINDS[kind].base
        script = COMMON_SCRIPT if base == COMMON else WESTERN if base == LATIN else script
        return kind if base == SELF else base, script

    index = 0
    while index < count:
        own = classes[index]
        if codes[index] in SHARED_SIGNS:
            own = own[0], script_beside(codes[index], recent[1])
        traits = KINDS[own[0]].traits
        # Some characters take the class of a Syriac or Thaana letter before them.
        if traits & Trait.RESETS:
            recent = own
        elif not KINDS[recent[0]].traits & Trait.SYRIAC:
            if KINDS[own[0]].direction in ("L", "AL", "R"):
                recent = own
        elif traits & Trait.STICKY:
            own = recent
            traits = KINDS[own[0]].traits
        shape = KINDS[own[0]].shape
        end = index + 1
        if not traits & (Trait.OPEN | Trait.CLOSE):
            while end < count and classes[end] == classes[index]:
                end += 1
        if traits & Trait.SINGLE and end - index > 1:
            own = _REPEATED[own[0]], own[1]
            _, shape, _, traits = KINDS[own[0]]
        if traits & Trait.SPLIT:
            close(index)
            held, strong = own, recent[0]
            for position in range(index + 1, end + 1):
                close(position)
            held, phase = western, empty
        elif traits & Trait.SELECTOR:
            # One variation selector belongs to the character before it.
            first = index + (2 if codes[index] >= 0x10000 else 1) if index else index
            if first != end:
                close(first)
                held, strong = own, SELECTOR
                close(end)
        elif shape == Shape.SPACE:
            if phase != spaced:
                close(index)
                held, strong, phase = own, recent[0], spaced
        elif shape == Shape.JOINER:
            if phase == letters:
                phase = joined
            elif phase == spaced:
                # A joiner between a space and a script's mark takes the space along.
                follows = end < count and KINDS[every[end]].shape == Shape.VOWEL
                close(index - 1 if follows else index)
                phase = empty
        elif phase == spaced:
            if shape == Shape.LETTER:
                close(index)
                strong = recent[0]
            else:
                # A mark takes the space before it along.
                close(index - 1)
            held, phase = own if shape == Shape.LETTER else based(*own), letters
        elif shape == Shape.LETTER:
            if phase == empty:
                held, strong = own, recent[0]
            elif own != held or phase == letters and traits & (Trait.OPEN | Trait.CLOSE):
                if phase == joined or not (traits & Trait.DIGIT_TAIL and KINDS[held[0]].traits & Trait.ARABIC_DIGIT):
                    close(index)
                held, strong = own, recent[0]
            phase = letters
        elif shape == Shape.MARK:
            if phase == empty:
                held, strong = own, recent[0]
            elif phase == letters and KINDS[held[0]].shape != Shape.MARK:
                held = based(*held)
            phase = letters
        else:
            base = based(*own)
            if phase == letters and base != held and base[0] != COMMON:
                if not _on_placeholder(codes, index):
                    close(index)
                held = base
            elif phase == joined and base != held:
                close(index)
                held = base
            elif phase == empty:
                held = base
            phase = letters
        index = end
    close(count)
    return tokens


def _on_placeholder(codes, index):
    """Whether the character a script's mark follows stands in for a letter, past variation selectors."""
    before = codes[index - 1]
    if index >= 2 and 0xFE00 <= before <= 0xFE0F:
        before = codes[index - 2]
    elif index >= 3 and 0xE0100 <= before < 0xE01F0 and 0xE0100 <= codes[index - 2] < 0xE01F0:
        before = codes[index - 3]
    return before in _PLACEHOLDERS


@dataclass(slots=True)
class _Analysis:
    """The embedding state as tokens are settled, and the placements settled so far."""

    characters: str
    tokens: list
    paragraph: int
    # One ``(level, leftward, digits)`` per settled token: its embedding level,
    # whether the text that follows it lies to its left, and for one counting
    # as part of a number the token of the last digits it was settled with, if any.
    placed: list = field(default_factory=list)
    # The embedding level, which the settled text follows, and its depth
    # counting embeddings too deep to take effect.
    level: int = 0
    depth: int = 0
    override: bool = False
    last: int = 0  # The last strong direction: 1 right to left.
    open_levels: int = 0
    overrides: int = 0

    def __post_init__(self):
        self.level = self.depth = self.last = self.paragraph
        self.open_levels = 1 << self.paragraph

    def _place(self, how):
        odd = self.level & 1
        if self.override:
            return self.level, bool(odd)
        return self.level + _RISE[odd][how], how in (_RIGHTWARD, _ARABIC_NUMBER)

    def settle(self, how, control, digits=None):
        """Settle the next token as ``how``, in a number with the token ``digits`` unless that is None.

        A control character acts on the embedding instead if ``control``.
        """
        token = self.tokens[len(self.placed)]
        if control:
            self.placed.append((*self._control(self.characters[token.start], how), None))
            return
        level, leftward = self._place(how)
        numeric = token.traits | (0 if digits is None else digits.traits)
        self.placed.append((level, leftward or bool(self.last and numeric & Trait.NUMERIC), digits))

    def settle_lone(self):
        """Settle the one open token by its own direction, which becomes the last strong one."""
        token = self.tokens[len(self.placed)]
        if token.traits & Trait.CONTROL:
            self.settle(self.last, True)
        else:
            rightward = int(token.direction in ("AL", "R"))
            self.settle(_RIGHTWARD if rightward else _LEFT, False)
            self.last = rightward

    def _embed(self, level, override):
        if level >= _DEEPEST:
            self.depth = max(self.depth + 1, _DEEPEST)
            return
        self.level = self.depth = level
        self.override = override
        self.open_levels |= 1 << level
        self.overrides |= override << level
        self.last = level & 1

    def _control(self, character, how):
        """Place a formatting or control character, which may change the embedding."""
        before = self.placed[-1][0] if self.placed else self.level
        if character in "\u202a\u202d":
            self._embed((self.level + 2) & ~1, character == "\u202d")
            return before, False
        if character in "\u202b\u202e":
            self._embed((self.level + 1) | 1, character == "\u202e")
            return before, True
        if character == "\u202c":
            leftward = bool(self.level & 1)
            self._leave()
            return before, leftward
        if character in "\t\v\x1f":
            self.last = int(self.level != 0)
            return self.paragraph, self._place(self.last)[1]
        if character in JOINERS or "\u206a" <= character <= "\u206f":
            return self._place(how)
        if character in "\u200e\u200f":
            self.last = int(character == "\u200f")
            return self._place(_RIGHTWARD if self.last else _LEFT)
        # Anything else ends every embedding.
        self.level = self.depth = self.last = self.paragraph
        self.override = not self.paragraph and bool(self.overrides & 1)
        self.open_levels &= 3
        self.overrides &= 0xFF
        return self.paragraph, bool(self.paragraph)

    def _leave(self):
        """End the innermost embedding."""
        if self.depth <= self.paragraph:
            return
        if self.depth < _DEEPEST:
            self.open_levels &= ~(1 << self.depth)
            self.overrides &= ~(1 << self.depth)
        self.depth -= 1
        if self.depth >= _DEEPEST:
            return
        if not self.open_levels >> self.depth & 1:
            self.depth -= 1
        self.last = self.level & 1
        self.level = self.depth
        self.override = bool(self.overrides >> self.level & 1)


class _Directions:
    """Give each token its direction in turn, from the embedding depth as it stands."""

    def __init__(self, characters, tokens, paragraph):
        self.characters, self.tokens, self.paragraph = characters, tokens, paragraph
        self.arabic = False  # An Arabic letter was the last strong character.
        self.leftward = not paragraph & 1  # The last strong direction was left to right.
        self.pairing = True
        self.pairs = []

    def of(self, index, depth):
        token = self.tokens[index]
        embedding = _RTL if depth & 1 else _LTR
        direction, _, _, traits = KINDS[token.kind]
        if direction == "B":
            self.arabic = False
            return embedding
        if token.kind == COMMON:
            return KINDS[token.strong].direction
        if traits & Trait.DIGIT:
            return "AN" if self.arabic else "EN"
        if traits & Trait.FORMAT:
            return self._format(self.characters[token.start], depth, embedding)
        if traits & Trait.SINGLE:
            end = self.tokens[index + 1].start
            return direction if end - token.start < 2 else "ON"
        if traits & Trait.OPEN:
            return self._open(index, depth)
        if traits & Trait.CLOSE:
            if self.pairing and self.pairs:
                direction = self.pairs.pop()
                if direction != "ON":
                    self.leftward = direction == _LTR
            else:
                self.pairing = False
            return direction
        if direction in ("L", "R", "AL"):
            self.arabic = direction == "AL"
        if direction in _RIGHT:
            self.leftward = False
        elif direction == "L":
            self.leftward = True
        return direction

    def _format(self, character, depth, embedding):
        if character == "\u200e":
            self.arabic = False
            return _LTR
        if character == "\u200f":
            return _RTL
        if character in "\u202a\u202d\u202b\u202e":
            self.leftward = character in "\u202a\u202d"
        elif character == "\u202c":
            return embedding if self.paragraph < depth < _DEEPEST else "ON"
        return "BN"

    def _open(self, index, depth):
        """The direction an opening bracket and its partner take."""
        pair = self._find_partner(index) if self.pairing and len(self.pairs) < 101 else None
        if pair is None:
            self.pairing = False
            return "ON"
        partner, left, right, leftward = pair
        leftward_embedding = not depth & 1
        leftward = self._next_strong(partner + 1, leftward_embedding, leftward)
        direction = "ON"
        if left and right:
            direction = _LTR if leftward_embedding else _RTL
        elif left:
            if leftward_embedding or leftward or self.leftward:
                direction = _LTR
        elif right:
            if not (leftward_embedding and leftward and self.leftward):
                direction = _RTL
        elif self.leftward != leftward:
            direction = _LTR if leftward_embedding else _RTL
        if direction != "ON":
            self.leftward = direction == _LTR
        self.pairs.append(direction)
        return direction

    def _find_partner(self, index):
        """The closing bracket's token, whether either direction is inside, and whether the last one is left to right."""
        openings = [self.characters[self.tokens[index].start]]
        left = right = False
        leftward, nested = self.leftward, 0
        for position in range(index + 1, len(self.tokens) - 1):
            token = self.tokens[position]
            character = self.characters[token.start]
            traits = token.traits
            length = self.tokens[position + 1].start - token.start
            if traits & Trait.CLOSE:
                opening = openings.pop()
                if character != MIRRORS.get(opening, opening) or nested:
                    return None
                if not openings:
                    return position, left, right, leftward
            elif traits & Trait.OPEN:
                openings.append(character)
                if len(openings) + len(self.pairs) > _MOST_BRACKETS:
                    return None
            elif token.kind in _LEFT_EMBEDDINGS:
                nested += length
                left = leftward = True
            elif token.kind in _RIGHT_EMBEDDINGS:
                nested += length
                right, leftward = True, False
            elif token.kind == _EMBEDDING_END:
                if nested < length:
                    return None
                nested -= length
            elif not nested:
                direction = KINDS[token.kind].direction
                if direction == "L":
                    left = leftward = True
                elif direction in _RIGHT:
                    right, leftward = True, False
        return None

    def _next_strong(self, position, embedding, inside):
        """Whether the next strong direction is left to right; a number takes ``inside``'s."""
        for at in range(position, len(self.tokens)):
            token = self.tokens[at]
            traits = token.traits
            if traits & Trait.CLOSE:
                return bool(traits & Trait.CLOSE_LEFT)
            if token.kind in _LEFT_EMBEDDINGS or token.kind == _EMBEDDING_END:
                return True
            if token.kind in _RIGHT_EMBEDDINGS:
                return False
            direction = KINDS[token.kind].direction
            if direction == "L":
                return True
            if direction == "EN":
                return inside
            if direction in _RIGHT:
                return False
        return embedding


def _analyse(characters, reversed_reading):
    """The run's tokens, and each one's level and whether the text after it lies to its left."""
    paragraph = 1 if reversed_reading else 0
    codes = _code_points(characters)
    every = [kind_of(code) for code in codes]
    tokens = _tokenize(codes, every)
    if not paragraph and not any(KINDS[kind].traits & Trait.COMPLEX for kind in every):
        if len(tokens) > 1 and tokens[0].script == SPACES and not tokens[1].traits & Trait.CONTROL:
            # A space that the text starts with goes with what follows, which elsewhere it doesn't with digits.
            tokens[:2] = [replace(tokens[1], start=0)]
        return [*tokens, _Token(len(characters), TERMINATOR, LATIN)], [(0, False, None)] * len(tokens)
    # The paragraph's end takes part as a separator.
    tokens.append(_Token(len(characters), TERMINATOR, LATIN))
    analysis = _Analysis(characters, tokens, paragraph)
    directions = _Directions(characters, tokens, paragraph)
    placed = analysis.placed
    state = mark = 0
    for index, token in enumerate(tokens):
        token.direction = direction = directions.of(index, analysis.depth)
        settle, state = _SETTLE[direction][state], int(_NEXT[direction][state])
        if settle & _LONE:
            if len(placed) < index:
                analysis.settle_lone()
            continue
        if settle & (_EUROPEAN | _ARABIC):
            end = index
            if settle & 0x1F0:
                settle &= ~_TO_MARK
                end = mark
            if settle & _ARABIC:
                how = _ARABIC_NUMBER
            else:
                how = _NUMBER_AFTER_EVEN if placed and not placed[-1][0] & 1 else _NUMBER
            digits = _Token(0, DIGITS, LATIN, NUMBER)
            while len(placed) < end:
                # A terminator or separator counts with the number before it.
                token = tokens[len(placed)]
                if token.direction in ("EN", "AN"):
                    digits = token
                analysis.settle(how, token.direction in ("B", "BN"), digits)
        if settle & 0xF0:
            end = mark if settle & _TO_MARK else index
            embedded = analysis.level & 1
            if settle & 0xF0 == _NEUTRAL_LAST:
                how = analysis.last
            elif settle & 0xF0 == _NEUTRAL_LEFT:
                how = int(embedded and analysis.last)
            else:
                how = int(embedded or analysis.last)
            while len(placed) < end:
                analysis.settle(how, bool(tokens[len(placed)].traits & Trait.CONTROL))
        if settle & _SET_MARK:
            mark = index
    return tokens, placed


def resolved_levels(characters, reversed_reading=True):
    """Each character's resolved embedding level, in a right-to-left paragraph or a left-to-right one."""
    tokens, placed = _analyse(characters, reversed_reading)
    return [
        level
        for token, after, (level, _, _) in zip(tokens, tokens[1:], placed, strict=False)
        for _ in range(after.start - token.start)
    ]


class Cluster(NamedTuple):
    """Consecutive characters the analysis keeps together, and the script they count as."""

    indices: range
    script: str


def _spans(characters, reversed_reading):
    """The spans of one level in logical order, each control character alone.

    Each is its start and end, its level, whether the text after it lies to
    its left, whether it is a control character, and its clusters.
    """
    tokens, placed = _analyse(characters, reversed_reading)
    spans = []
    for token, after, (level, leftward, digits) in zip(tokens, tokens[1:], placed, strict=False):
        control = bool(token.traits & Trait.CONTROL)
        cluster = Cluster(range(token.start, after.start), (digits or token).script)
        if spans and not control and spans[-1][2:5] == [level, leftward, False]:
            spans[-1][1] = after.start
            spans[-1][5].append(cluster)
        else:
            spans.append([token.start, after.start, level, leftward, control, [cluster]])
    return spans


def level_runs(characters, reversed_reading=True):
    """The spans of one level, left to right: whether each reads right to left, its clusters, and whether it is a control character."""
    spans = _spans(characters, reversed_reading)
    order = _visual_order([span[2] for span in spans])
    return [(level % 2 == 1, clusters, control) for _, _, level, _, control, clusters in (spans[i] for i in order)]


@dataclass(frozen=True, slots=True)
class Run:
    """Characters of one level, read one way, that the language pack shapes together."""

    backward: bool
    indices: tuple  # Logical indices in visual order.
    # The part the language pack draws the run in. Parts are numbered in the
    # order it draws them, each run lying next to the others of its part.
    part: int
    # Whether the part draws its glyphs at the far ends of their cells: its
    # logically first run reads right to left.
    far: bool = False
    # Whether Uniscribe passes the run to GDI as glyphs it placed, rather than
    # as characters GDI measures.
    glyphs: bool = True
    control: bool = False


def visual_runs(
    characters, reversed_reading=True, *, apart=lambda text, backward, control: not backward and not control
):
    """The runs of ``characters``, left to right, and whether the language pack draws them in one call.

    ``reversed_reading`` lays the characters out as a right-to-left
    paragraph, otherwise a left-to-right one. A level change ends a run, and
    each control character is a run. Runs the language pack finds side by
    side as it goes through them in logical order, rightward or leftward as
    the first one reads, are drawn in one part. ``apart`` tells from a run's
    characters, whether they read right to left and whether it is a control
    character whether the run is always drawn alone. One call draws every run
    when they all lie rightward of the first in one part, unless the level
    changes after every character, the last one too.
    """
    spans = _spans(characters, reversed_reading)
    order = _visual_order([span[2] for span in spans])
    rank = {logical: visual for visual, logical in enumerate(order)}
    alone = [apart(characters[start:end], level % 2 == 1, control) for start, end, level, _, control, _ in spans]
    parts, firsts, first = [0] * len(spans), [0] * len(spans), 0
    for index in range(1, len(spans)):
        step = -1 if spans[first][3] else 1
        if alone[first] or alone[index] or rank[index] != rank[index - 1] + step:
            first = index
            parts[index] = parts[index - 1] + 1
        else:
            parts[index] = parts[index - 1]
        firsts[index] = first
    runs = []
    for index in order:
        start, end, level, _, control, _ = spans[index]
        indices = range(start, end)
        backward = level % 2 == 1
        if backward:
            indices = _reversed_units(characters, indices)
        far = spans[firsts[index]][2] % 2 == 1
        runs.append(Run(backward, tuple(indices), parts[index], far, backward or not alone[index], control))
    # The end of the text takes the paragraph's level, 0 where the first run reads rightward.
    levels = [level for start, end, level, *_ in spans for _ in range(start, end)] + [0]
    alternating = all(here != after for here, after in pairwise(levels))
    whole = not spans[0][3] and parts[-1] == 0 and not alone[0] and not alternating
    return runs, len(spans) == 1 or whole


def _visual_order(levels):
    """Logical indices in visual order: every stretch at or above each level is reversed, the highest first."""
    order = list(range(len(levels)))
    for level in range(max(levels, default=0), 0, -1):
        index = 0
        while index < len(order):
            end = index
            while end < len(order) and levels[order[end]] >= level:
                end += 1
            order[index:end] = order[index:end][::-1]
            index = end + 1
    return order


def _reversed_units(characters, indices):
    """Logical indices right to left, keeping the units of each surrogate pair in order."""
    result = list(reversed(indices))
    for position in range(len(result) - 1):
        low, high = (characters[result[position + offset]] for offset in (0, 1))
        if "\ud800" <= high < "\udc00" <= low < "\ue000":
            result[position : position + 2] = result[position + 1], result[position]
    return result


def reorders(characters, reversed_reading):
    """Whether a run can hold text that reads right to left: it does itself, or a character in it does."""
    return reversed_reading or any(
        KINDS[kind_of(code)].direction in _RIGHT or chr(code) in _RIGHT_TO_LEFT_FORMATS
        for code in _code_points(characters)
    )


def zero_width(character):
    """Whether Uniscribe draws a character as the font's blank glyph without its advance, whatever glyph it has.

    The word joiner belongs to the text beside it and draws its own glyph.
    """
    if character in ZERO_WIDTH:
        return True
    return character >= "\xa0" and character != "\u2060" and bool(KINDS[kind_of(ord(character))].traits & Trait.CONTROL)


def combining(character):
    """Whether a character joins the cluster of the one before it, outside the scripts with engines of their own."""
    kind = KINDS[kind_of(ord(character))]
    return kind.shape in (Shape.MARK, Shape.VOWEL) and kind.direction in ("L", "ON")


def mirrored(character):
    """The character whose glyph one read right to left draws."""
    return MIRRORS.get(character, character)
