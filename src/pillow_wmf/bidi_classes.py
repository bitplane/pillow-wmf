"""Uniscribe's character classes, reduced to what its bidirectional analysis tells apart.

Windows itemizes text by its own classes, close to the Unicode
bidirectional ones but not equal to them: a combining mark takes its
script's direction, a soft hyphen is a neutral, the isolates are left to
right, unassigned characters are neutral or left to right, and the digits of
a few blocks resolve apart from the others.

``KINDS`` gives each class its direction, its part in a cluster, the class
its cluster takes where a mark changes it, and how the analysis treats it;
``RANGES`` spells the class of every code point as ``class:length`` runs in
base 36, a lone code point without its length.
"""

from bisect import bisect_right
from enum import IntEnum, IntFlag, auto
from functools import lru_cache
from itertools import accumulate
from typing import NamedTuple


class Shape(IntEnum):
    """A character's part in a cluster."""

    LETTER = 0
    SPACE = 1
    MARK = 2  # A generic mark, which turns its cluster into a common one.
    VOWEL = 3  # A script's own mark.
    JOINER = 4


class Trait(IntFlag):
    """How the analysis treats a class beyond its direction."""

    CONTROL = auto()  # Drawn as a control character.
    COMPLEX = auto()  # Its presence alone sets the analysis going.
    FORMAT = auto()  # Told apart by character.
    SPLIT = auto()  # Every character is a token.
    OPEN = auto()
    CLOSE = auto()
    CLOSE_LEFT = auto()  # A closing bracket that counts as left to right when looked ahead to.
    SINGLE = auto()  # A separator alone, a neutral when its token holds more.
    DIGIT = auto()  # Takes an Arabic number's direction after an Arabic letter.
    ARABIC_DIGIT = auto()
    DIGIT_TAIL = auto()  # Takes over the token of the Arabic digits before it.
    STICKY = auto()  # Takes the class of a Syriac or Thaana letter before it.
    SYRIAC = auto()
    SELECTOR = auto()
    NUMERIC = auto()  # In a script of digits.
    RESETS = auto()  # Tibetan, which alone ends what a Syriac or Thaana letter started.


class Kind(NamedTuple):
    direction: str
    shape: Shape
    base: int
    traits: Trait


_LETTER, _SPACE, _MARK, _VOWEL, _JOINER = Shape
_T = Trait

SELF = -1
# Classes the analysis names.
LATIN, COMMON, SELECTOR, TERMINATOR = 0, 118, 24, 174
# A row's count is of classes alike but for their tokens, which do not merge.
_ROWS = (
    (17, "L", _LETTER, COMMON, _T(0)),
    (1, "L", _LETTER, SELF, _T(0)),
    (4, "L", _LETTER, 17, _T(0)),
    (1, "L", _LETTER, SELF, _T.NUMERIC),
    (1, "L", _LETTER, SELF, _T.RESETS),
    (1, "L", _LETTER, SELF, _T.SELECTOR),
    (1, "L", _LETTER, SELF, _T.FORMAT | _T.CONTROL | _T.COMPLEX),
    (1, "L", _VOWEL, COMMON, _T(0)),
    (1, "L", _VOWEL, SELF, _T(0)),
    (1, "L", _VOWEL, 0, _T(0)),
    (1, "L", _VOWEL, 167, _T(0)),
    (1, "L", _VOWEL, 17, _T(0)),
    (1, "L", _VOWEL, SELF, _T.NUMERIC),
    (1, "L", _VOWEL, 23, _T.RESETS),
    (1, "L", _VOWEL, 167, _T.COMPLEX),
    (1, "L", _VOWEL, 17, _T.COMPLEX),
    (61, "ON", _LETTER, COMMON, _T(0)),
    (1, "ON", _LETTER, SELF, _T(0)),
    (3, "ON", _LETTER, 17, _T(0)),
    (3, "ON", _LETTER, COMMON, _T.CLOSE),
    (1, "ON", _LETTER, SELF, _T.CLOSE),
    (1, "ON", _LETTER, COMMON, _T.CLOSE | _T.CLOSE_LEFT),
    (1, "ON", _LETTER, SELF, _T.CLOSE | _T.CLOSE_LEFT),
    (4, "ON", _LETTER, COMMON, _T.OPEN),
    (1, "ON", _LETTER, SELF, _T.OPEN),
    (5, "ON", _SPACE, COMMON, _T(0)),
    (1, "ON", _SPACE, SELF, _T(0)),
    (2, "ON", _MARK, 0, _T(0)),
    (16, "ET", _LETTER, COMMON, _T(0)),
    (1, "ET", _LETTER, SELF, _T(0)),
    (1, "ET", _LETTER, SELF, _T.COMPLEX),
    (5, "ES", _LETTER, COMMON, _T(0)),
    (1, "ES", _LETTER, SELF, _T(0)),
    (2, "CS", _LETTER, COMMON, _T(0)),
    (3, "CS", _LETTER, SELF, _T(0)),
    (2, "CS", _LETTER, COMMON, _T.SINGLE),
    (1, "CS", _LETTER, SELF, _T.STICKY | _T.COMPLEX),
    (1, "CS", _SPACE, COMMON, _T.SINGLE),
    (1, "EN", _LETTER, COMMON, _T(0)),
    (1, "EN", _LETTER, COMMON, _T.DIGIT),
    (1, "EN", _LETTER, COMMON, _T.DIGIT | _T.DIGIT_TAIL | _T.NUMERIC),
    (1, "EN", _LETTER, COMMON, _T.DIGIT | _T.NUMERIC),
    (1, "EN", _LETTER, COMMON, _T.NUMERIC),
    (1, "EN", _LETTER, SELF, _T.NUMERIC),
    (1, "EN", _LETTER, SELF, _T.DIGIT_TAIL | _T.NUMERIC | _T.COMPLEX),
    (1, "AL", _LETTER, COMMON, _T.COMPLEX),
    (1, "AL", _LETTER, SELF, _T.COMPLEX),
    (1, "AL", _LETTER, SELF, _T.SYRIAC | _T.COMPLEX),
    (1, "AL", _LETTER, SELF, _T.STICKY | _T.COMPLEX),
    (1, "AL", _LETTER, 160, _T.STICKY | _T.COMPLEX),
    (1, "AL", _MARK, 160, _T.COMPLEX),
    (1, "AL", _VOWEL, 160, _T.COMPLEX),
    (1, "AL", _VOWEL, 161, _T.SYRIAC | _T.COMPLEX),
    (1, "R", _LETTER, SELF, _T.COMPLEX),
    (1, "R", _LETTER, SELF, _T.FORMAT | _T.CONTROL | _T.STICKY | _T.COMPLEX),
    (1, "R", _VOWEL, 167, _T.COMPLEX),
    (1, "R", _VOWEL, 161, _T.SYRIAC | _T.COMPLEX),
    (1, "AN", _LETTER, SELF, _T.COMPLEX),
    (1, "AN", _LETTER, SELF, _T.DIGIT_TAIL | _T.NUMERIC | _T.COMPLEX),
    (1, "AN", _LETTER, SELF, _T.ARABIC_DIGIT | _T.NUMERIC | _T.COMPLEX),
    (1, "B", _LETTER, 174, _T.CONTROL | _T.COMPLEX | _T.SPLIT),
    (1, "BN", _LETTER, COMMON, _T.CONTROL),
    (1, "BN", _LETTER, SELF, _T.CONTROL),
    (1, "BN", _LETTER, 17, _T.COMPLEX),
    (1, "BN", _LETTER, SELF, _T.FORMAT | _T.CONTROL | _T.COMPLEX),
    (1, "BN", _LETTER, 179, _T.FORMAT | _T.CONTROL | _T.COMPLEX | _T.SPLIT),
    (5, "BN", _LETTER, SELF, _T.FORMAT | _T.CONTROL | _T.COMPLEX),
    (1, "BN", _JOINER, SELF, _T.COMPLEX),
    (1, "BN", _JOINER, SELF, _T.CONTROL | _T.COMPLEX),
)
KINDS = tuple(Kind(*row) for count, *row in _ROWS for _ in range(count))

RANGES = """
4y:9 4z 4u 4y 33 4u 4y:e 4u:3 4y 34 z 10 3b 3c 3d 11 12 2y 2w 13 3t 44 3u 45 3z 4a:a 45 14 15 13 15 16 11 0:q
2y 17 2w 11:3 0:q 2z 18 2s 11 4y:6 4u 4y:q 47 19 3e 3f:3 19:4 0 1a 19 1b 19:2 3g 3h 4b:2 1c 0 19:3 4b 0 1a
19:4 0:n 1d 0:v 1d 0:ch 1e:2 1:7 1e:5 1d 1c 1d:3 1c 1d 1e:2 1:2 1e:6 1d:4 1e 1d 1e 1c 0:5 1e:5 2o:2 1e:2 1
1e:h 3a:27 39 3a:c 39:7 3a:d 2:4 1e 1f 2:2 2o:2 2:4 1g 2 2o:4 1f 1e 2 1e 2:3 2o 2 2o 2:k 2o 2:1r 3:e 2:6 1f
2:9 4:3n s:2 3a:2 s:3 4:4m 2o 5:12 2o:2 5:1c 6 1h 2o:2 1i:2 3i 2o 4p:19 4n 4p 4n 4p:2 4n 4p:2 4n 4p 2o:8 4n:r
2o:4 4n:6 2o:b 4t:4 4s 4t 2o:2 4g 3s:2 4g 46 4g 2o:2 4k:b 4i 4g:3 4i 4g:w 4j 4g:a 4k:l 4t:a 3s 4s:2 4g:3 4k
4g:2t 4k:7 4t 2o 4k:6 4g:2 4k:2 2o 4k:4 4g:2 4e:a 4g:6 4h:e 2o 55 4h 4m 4h:u 4m:r 2o:2 4h:3 4g:1c 4h:12 4q:b
4h 2o:e 4n:17 x:9 4n:2 2o:4 4n 2o:2 x 4n:o t:4 4n t:9 4n t:3 4n t:5 2o:2 4n:f 2o 4n:p t:3 2o:2 4n 2o 4h:b 2o:5
4g:v 2o 4s:2 2o:5 4k:9 4g:16 4k:o 4t 4k:t u:4 h:1i u:3 h u:i h u:2 3a:2 u:3 h:a u:2 i:2 m:a h:h u:3 2o h:8
2o:2 h:2 2o:2 h:m 2o h:7 2o h 2o:3 h:4 2o:2 u h u:7 2o:2 u:2 2o:2 u:3 h 2o:8 u 2o:4 h:2 2o h:3 u:2 2o:2 m:a
h:2 3r:2 h:7 3r h:2 u 2o:2 u:3 2o h:6 2o:4 h:2 2o:2 h:m 2o h:7 2o h:2 2o h:2 2o h:2 2o:2 u 2o u:5 2o:4 u:2
2o:2 u:3 2o:3 u 2o:7 h:4 2o h 2o:7 m:a u:2 h:3 u h 2o:a u:3 2o h:9 2o h:3 2o h:m 2o h:7 2o h:2 2o h:5 2o:2 u h
u:8 2o u:3 2o u:3 2o:2 h 2o:f h:2 u:2 2o:2 m:a h 3r 2o:7 h u:6 2o u:3 2o h:8 2o:2 h:2 2o:2 h:m 2o h:7 2o h:2
2o h:5 2o:2 u h u:7 2o:2 u:2 2o:2 u:3 2o:7 u:3 2o:4 h:2 2o h:3 u:2 2o:2 m:a h:8 2o:a u h 2o h:6 2o:3 h:3 2o
h:4 2o:3 h:2 2o h 2o h:2 2o:3 h:2 2o:3 h:3 2o:3 h:c 2o:4 u:5 2o:3 u:3 2o u:4 2o:2 h 2o:6 u 2o:e m:a h:3 2p:6
3r 2p 2o:5 u:5 h:8 2o h:3 2o h:n 2o h:g 2o:2 u h u:7 2o u:3 2o u:4 2o:7 u:2 2o h:3 2o:2 h 2o:2 h:2 u:2 2o:2
m:a 2o:7 h 2o:7 h:2 u:3 h:9 2o h:3 2o h:n 2o h:a 2o h:5 2o:2 u h u:7 2o u:3 2o u:4 2o:7 u:2 2o:6 h:2 2o h:2
u:2 2o:2 m:a 2o h:2 u 2o:c u:4 h:9 2o h:3 2o h:15 u:2 h u:7 2o u:3 2o u:4 h:2 2o:4 h:3 u h:a u:2 2o:2 m:a h:g
2o u:3 2o h:i 2o:3 h:o 2o h:9 2o h 2o:2 h:7 2o:3 u 2o:4 u:6 2o u 2o u:8 2o:6 h:a 2o:2 u:2 h 2o:c h:1c u h:2
u:7 2o:4 3j h:7 u:8 h m:a h:2 2o:11 h:2 2o h 2o h:5 2o h:o 2o h 2o h:a u h:2 u:9 h 2o:2 h:5 2o h 2o u:7 2o m:a
2o:2 h:4 2o:w n:o w:2 n:r w n w n w 32 2x 32 2x w:2 n:8 2o n:10 2o:4 w:e n w:5 n w:2 n:5 w:b 2o w:10 2o n:8 w
n:6 2o n:7 1:4 n:2 2o:11 h:17 u:e r u:5 h:n u:4 h:4 u:3 h u:3 h:2 u:7 h:3 u:4 h:d u:c h u h:a u:4 h:2 7:12 2o
7 2o:5 7 2o:2 7:1c j:2o k:20 l:2g h:21 2o h:4 2o:2 h:7 2o h 2o h:4 2o:2 h:15 2o h:4 2o:2 h:x 2o h:4 2o:2 h:7
2o h 2o h:4 2o:2 h:f 2o h:1l 2o h:4 2o:2 h:1v 2o:2 u:3 h:t 2o:3 h:g 2q:a 2o:6 h:2e 2o:2 h:6 2o:3 h:ii 32 2v
2o:3 h:2h 2o:7 h:i u:4 2o:9 h:j u:3 h:2 2o:9 h:i u:2 2o:c h:d 2o h:3 2o u:2 2o:c h:1g u:v v h:7 3r h u 2o:2
m:a 2o:6 2r:a 2o:h y:3 4x y m:a 2o:6 h:2h 2o:7 h:5 y:2 h:y y h 2o:5 h:1y 2o:a h:v 2o u:c 2o:4 u:c 2o:a m:a h:u
2o:2 h:5 2o:b h:18 2o:4 h:q 2o:6 m:b 2o:5 2r:w h:n u:5 2o:2 h:1k r h r:7 2o r h r h:2 r:8 h:6 r:a 2o:2 u h:a
2o:6 h:a 2o:6 h:e 2o:2 3a:v 2o:1d u:5 h:1b u:g h:9 2o h:t u:9 h:c u:3 h:u u:d h:2 m:a h:18 u:c h:2 2o:8 h:14
u:k 2o:3 h:5 m:a 2o:3 h:3 m:a h:12 4:b 2o:5 7:17 2o:2 7:3 h:8 2o:8 3a:3 1 3a:d p 3a:7 1:4 3a 1:6 3a 1:2 p 3a:2
1 2o:5 0:12 2:5 4 0:1d 2:5 0:4 2:5 0:d 4 0:1y 2 3a:d 39 3a:1a 39 3a:3 0:74 2:m 2o:2 2:6 2o:2 2:12 2o:2 2:6
2o:2 2:8 2o 2 2o 2 2o 2 2o 2:v 2o:2 2:1h 2o 2:7 1f 2 1f:3 2:3 2o 2:7 1f:3 2:4 2o:2 2:6 2o 1f:3 2:d 1f:3 2o:2
2:3 2o 2:7 1j 1f 2o 35:7 36 35:3 56:3 p 4o 1k 1l 1k:2 1m 1n 1o:2 1p:2 1q 1p:3 1q 1p 1n:2 1r 1o 1s 1t:2 1k 33
4u 50 51 52 53 54 37 3k 3l 3k:2 3l 1u:3 1o 1v:2 1n 1w:2 1o:6 40 30 2t 1w:3 1o:c 1k 1u 1k:4 1o 1k:2 35 56 4v:4
2o 8 9 a b 4y:6 4b c 2o:2 4b:6 3v:2 1o 30 2t c 4b:a 3v:2 1o 30 2t 2o 0:d 2o:3 3f:7 3e 3f 3r 3m 3n 3f:a 3e 3f:4
3e 3f:2 3e 3f 3e 3f:f 3a:x 2o:f 1o:2 c 1x 1o:3 c 1o 1u c:a 1o c 1y 1o:2 c:5 1o:3 1n 1o:2 c 1o c 1o c 1o c:4 3o
c:a h 1o:2 c:4 1z 1o:4 c:5 1o:4 c:2 20:4 1e:2 20:5 1e 20:2 1e:2 h:c 0:4 h:a 0:f 1d 1e:2 2o:4 1n:4 1o:1q 1n 1o
1n 1o:17 1n 1z 21:2 1z 1o:2 1n 21 1z:2 21 1z:2 1o:3 21 3w 3p 1o 1z:2 1o:3 21 1z:2 21 1n 21:2 1z:2 1o 1z 1n 1z
1n:4 21:2 1z 21 1z:5 1n:2 1o:3 1z 1o 1z:2 21 1z:f 1o:5 21 1z:3 1o:9 1z 21 1n 1z 1o 1z:2 21:2 1z:2 21:2 1o 1z:l
21:2 1z:2 21:2 1z:5 1o:2 1z:4 1o:5 1z 1o:9 1z:2 1o 1n 1z:j 1o:5 1z 21 1o:9 1z:5 1o:2 1z:2 1o:4 1z:o 1o 1s 1z:g
1o:8 30 2t 30 2t 1o:6 1n 1o:7 2o:2 1o:4 1z:2 1o:6 2o 32 2x 1o:b c:1x 1o:q c 1o:1l 2o 1o:p 2o:b 1o:4 2o:3 1o:18
1e:3 2o:m 1o:b 2o:l 1n:14 49:k d:26 1n:q 1o:8 1n 1o:2 1n:2 1o:2 1n:2 1o:2 1n:2 1o:2 1n:3 1o:2 1n 1o:2 1n:3
1o:2 1n 1o:2 1n:2 1o:2 1n:2 1o:2 1n:2 1o:2 1n:2 1o:2 1n:2 1o:2 1n 1o:2 1n 1o:8 1n 1o:2c 1n:2 1o:g 1n:2 1o:8
1n:2 1o:8 1n:2 1o:3 1n 1o:2 1n:2 1o:v 1n 1o:d 2o:2 1o 2o:5 1n:9 2o 1n:2 2o 1n:2 2o:2 22:2 2o 1n:3 23 2o 23 1n
2o 1n 2o:2 1n:2 2o 1n:3 2o 1n:3 2o:2 1n:8 2o:3 24 1o 1n:3 2o 1n 2o 1n:5 2o:c 1n:b 2o:2 1o:2 2o 1o 2o:2 1o 2o
1o 1n 1o:2 1n 1o 1n 1o:b 2o 1o:2 2o:2 1o:a 2o:6 1o:2 2o:6 1o 2o 1o 2o:2 1o 1d:2 2o:2 1o:5 2o 1o:2 2o:2 c 1o:3
2o:2 1o:b 2o:2 23 24:4 2o:2 23:2 2o 1n:4 23 2o:2 23 2o 1n 2o:2 1n:3 23:2 1n:2 23 1n:2 23:3 1o 1n 1o:4 1n 2o:2
1n:5 2o:6 1n 2o:4 1n:2 2o 23:2 25 1n 2o 1n:2 2o 1n:2 2o:6 1n 2o 1n:2 2o 1n 2o 1n 2o 1n:6 2o 1n:3 2o 1n:6 2o
1n:a 2o:2 1n:f 2o 1n:2 2o 1n:4 2o 1n 2o 1n:4 2o:3 1n 2o 1n:3 26:4 1p:2 1n 27 2o:2 1n:3 30 2t 30 2t 30 2t 30 2t
30 2t 30 2t 30 2t 1n:v 2o:3 1n:9 2o 1n:e 2o 1n:e 2o 1z 1o:2 1z:2 30 2t 1o 1z:2 1o 28 1z 28 1o:5 1z:4 1o:5 1z:3
1o:3 1z:4 30 2t 30 2t 30 2t 30 2t 30 2t 1o:g h:74 1o:3n 30 2t 30 2t 30 2t 30 2t 30 2t 30 2t 30 2t 30 2t 30 2t
30 2t 30 2t 1o:2 1z:6 1o 1z:e 1o:8 1z 1o:7 1z:6 1o:3 1z 1o:4 1z:5 1o 1z:2 1o:2 30 2t 30 2t 1z 1o:4 1z 1o 1z:3
1o:2 1z:2 1o:a 1z:6 1o:2 30 2t 1o:c 1z:j 1o 1z:4 1o:2 1z 1o 1z 1o:2 1z 1o 1z:4 1o:5 1z:2 1o:6 1z:3 1o:o 1z:2
1o:b 1z:2 1o:4 1z:4 1o 1z:2 1o:2 1z:2 1o:4 1z:17 1o:2 1z:8 1o 1z:14 1o:5 1z 1o 1z 1o:3 1z:5 1o:5 1z:3 1o:4 1z
1o:3 1z:5 1o 1z 1o:t 2o:2 1o:1c 1e:3 2o 1o:4 2o 1n:4 1e:q 2o:2 1e:w 2o 1e:2v 28 1e h:2o 0:w 3:2t 29:6 3:4 q:3
3:2 2o:5 2a 2b:3 29 2a 2b 7:12 2o 7 2o:5 7 2o:2 h:1k 2o:7 h:2 2o:e u h:n 2o:9 h:7 2o h:7 2o h:7 2o h:7 2o h:7
2o h:7 2o h:7 2o h:7 2o s:w 2c:2 1a:4 2c:3 1a:2 2c 1a:2 2d:8 1e 2d 2e 2d 1e:2 1a:2 1e:2 1a:2 31 2u 31 2u 31 2u
31 2u 2d:4 2f 1e 2d:2 1e 2d:2 1e:5 2g:2 2d:3 1e 2d:2 2h 2d:8 1e 2d 1e 2d:2 1e:3 2f:2 31 2i 31 2i 31 2i 31 2i
2d 2o:bm 38 2o:4 h:3 32 2x 32 2x 32 2x 32 2x 32 2x 2o:2 32 2x 32 2x 32 2x 32 2x 2o:5 h:9 u:4 r:2 2o h:4 r 2o:2
h:5 2o:4 h:2e 2o:2 r:2 2o:2 h:3 2o h:2i 2o h:4 2o:5 h:17 2o h:2m 2o h:1c 2o:1c h:19 2o:3 h:14 e:8 2o:g h:s
2o:3 h:1e 2o:f h:c 2o:4 h:4n 2o:4 h:2r 2o:2 h:v 2o h:534 2o:1s h:h3h 2o:1v h:8t 2o:3 h:g m:a h:2 2o:k 4:1b s:4
2o s:a 2o:2 4:u s:2 h:28 u:2 h:6 2o:8 1e:y 0:2u 1e 1:2 0:1v 2o:2 0:2 2o 0 2o 0:8 2o:l 0:e h:2 u h:3 u h:4 u
h:n u:5 2o:4 u 2o:3 1:8 3e 3q 2o:6 h:1g 2o:c u:2 h:1e u:i 2o:8 h:2 m:a 2o:6 u:i h:d u m:a h:s u:8 f h:o u:d
2o:b h j:t 2o:3 u:4 h:1b u:d h:e 2o f h:a 2o:4 h:7 r h:p 2o h:15 u:e 2o:9 h:3 u h:8 u:2 2o:2 h:a 2o:2 h:v u r
h:1f r h r:3 h:2 r:2 h:5 r:2 h r h 2o:o h:g u:5 h:5 u:2 2o:a h:6 2o:2 h:6 2o:2 h:6 2o:9 h:7 2o h:7 2o 0:17 1
0:9 2 0:4 1e:2 2o:4 h:37 u:8 h u:2 2o:2 h:a 2o:6 h:8mc 2o:c k:n 2o:4 l:1d 2o:4 h:6su 2o:2 h:2y 2o:12 0:7 2o:c
5:5 2o:5 4n 4p 4n:a 3x 4n:d 2o 4n:5 2o 4n 2o 4n:2 2o 4n:2 2o 4n:a 4g:37 2o:g 4g:a3 2o:i 4g:1s 2o:2 4g:1i 2o:14
4g:d 2o:3 o:g 2o:g 39 3a 39 3a 39 3a 39:2 3a 39 3a 39 3a 39 h s 2o:w 41 2o 42 2o:2 42 2o:3 32 2x 32 2x 32 2x
3r 2o:2 3y:2 2o:5 3r:2 2o:5 4g:5 2o 4g:3r 2o:2 56 2o:3 3r:3 2o:2 32 2x 2o 3y 41 3y 42 43 4d:a 42 2o:6 h:q 32
2o 2x 2o:3 h:q 32 2o 2x 2o 32 2x 2o 32 2v 2o:2 h:2h 2o:3 h:6 2o:2 h:6 2o:2 h:6 2o:2 h:3 2o:3 3r:2 2o:3 3r:2
2o:i 2j:3 2k 1d 2o:2 h:74 f 2d f h:1p 2o:23 1f:2 2:2 h 2o:c 1e h:3 1f h:2k u h:6a 3a 4b:r h:3e u:5 h:85 m:a
h:k6 0:6 h 0:16 h 0:9 h:1x 4n:6 h:2 4n h 4n:18 h 4n:2 h:3 4n h:2 4n:n h 4n:20 h:8 4n:9 h:1c 4n:j h 4n:2 h:5
4n:x h:3 2o 4n:q h:5 4n h:1s 4n:1k h:4 4n:k h:2 4n:1b 4p:3 h 4p:2 h:5 4p:4 4n:4 h 4n:3 h 4n:t h:2 4p:3 h:4 4p
4n:9 h:7 4n:9 h:7 4n:1s h:w 4n:11 4p:2 h:4 4n:c h:9 4n:1i h:3 2o:7 4n:m h:2 4n:r h:5 4n:q h:7 4n:4 h:c 4n:7
h:28 4n:21 h:1j 4n:1f h:d 4n:1f h:7 4n:6 4g:10 4l:4 h:8 4r:a h:6 4r:a 4n:s h:3 t:5 2o 4n:n h:8 4n:2 h:5s 4s:v
h 4n:16 h 4p:2 4n h:2 4n:2 h:g 4g:3 h:1j 4k:4 4n:14 h:8 4g:m 4l:b 4g:9 h:m 4n:i 4p:4 4n:4 h:12 4n:s h:k 4n:n
h:9 u:3 h:1h u:e h:c 2o:k h:a u h:2 u:2 h:b u:3 h:19 u:b h:7 u h:1p u:3 h:10 u:e h:g u:2 h:18 u h:c u:3 h:1c
u:e h:8 u:4 h u:2 h:2k u:c h:6 u h:2 u h:4d u:c h:l u:4 h:1j 3a u h u:7 h:2 u:2 h:2 u:2 h:a u h:a u:2 h:2 u:7
h:3 u:5 h:1v u:9 h u h:2 u h u:4 h u:4 h:2 u h:e u:2 h:2a u:i h:n u h:29 u:k h:6j u:7 h:2 u:9 h:r u:2 h:2a u:h
h:v 2o:d h:1q u:d h:2t u h u h:2 u:4 h u:5 h:4 m:a h:6q u:f h:6t u:6 h u:2 h:2 u:3 h:2 u h u:2 h:3x u:7 h:2
u:7 h:3 u h:s u:a h:14 u:7 h u:4 h:8 u h:9 u:b h:1a u:g h:b9 u:8 h u:8 h:2a u:m h u:e h:3e u:6 h:3 u h u:2 h
u:7 h u h:1u u:5 h u:2 h u:5 h:9n u:4 h:9 u:2 h u h:1c u:7 h:3 u:4 h:o u h:3e 2p:8 3r:4 2p:h h:40e u h:6 u:f
h:8ug u:i h:1xc u:5 h:1n u:7 h:t4 u h u:1j h:7 u:4 h:27 2o h:d r:2 h:f57 u:2 h 4y:4 h:318 1e:5y 1:q 4c:a h:6
1e:c4 h:24 3a:1a h:2 3a:n h:9 1:38 h:bl u:5 h:3 u:6 4w:8 u:8 h:2 u:7 h:u u:4 h:1c 1:b 1e:2 h:l 2o:1u q:3 2o
h:3e 1:k h:c 1:k h:c 2o:2f h:w 1:2 h:3r g:2d h g:1z h g:2 h:2 g h:2 g:2 h:2 g:4 h g:c h g h g:7 h g:1t h g:4
h:2 g:8 h g:7 h g:s h g:4 h g:5 h g h:3 g:7 h g:9g h:2 g:p 2l g:p 2m g:v 2l g:p 2m g:v 2l g:p 2m g:v 2l g:p 2m
g:v 2l g:p 2m g:8 h:2 48:1e h:e8 u:1j h:4 u:1e h:8 u h:e u h:m u:5 h u:f h:uo 0:v h:6 0:6 h:5x u:7 h u:h h:2
u:7 h u:2 h u:5 h:5 4:1q h:x s h:4g u:7 h:af u h:1p u:4 h:f 3r h:do u:4 h:72 u:2 h:eo 4n:5h h:2 4n:9 4p:7 h:15
4n:1w 4p:7 4n h:4 4n:a h:4 4n:2 h:lt 4j:1n 4f 4j:3 4f 4j:4 h:24 4j:1p h:5e 4g:4 h 4g:r h 4g:2 h 4g h:2 4g h
4g:a h 4g:4 h 4g h 4g h:6 4g h:4 4g h 4g h 4g h 4g:3 h 4g:2 h 4g h:2 4g h 4g h 4g h 4g h 4g h 4g:2 h 4g h:2
4g:4 h 4g:7 h 4g:4 h 4g:4 h 4g h 4g:a h 4g:h h:5 4g:3 h 4g:5 h 4g:h h:1g 2o:2 h:7i 24:4 2o 24:13 h:4 24:2s h:c
24:f h:2 24:e 25 h 24:e 2o h 24:f 25:m h:a 49:b 20:2 1e:3 d:u c 1e d:1m 1e:6 h:2 d:c h:2 d:e h d:2 h:a e:i 1e
h:4y 2o:6 h:4a 2o:y 24:2 2o:34 24:2 2o:2 24 2o:3 1o:2 2o:2b 24:2 2o:3 24 2o:93 1o:b 2o:6 24 2o:o 24:7 2o:2
24:2 2o:8 24:c 2o 24:2 2o:4 24:2 2o 24:4 2o:2 24:d 2o:2 24:2 2o 24:8 2o:2 24:9 2o 24:5 2o:3 24:c 2o:3 1o:8
2o:3 24:2 2o 24 2o 24:4 2o 24:6 2o 24:3 2o 1o:6 2o:2e 1e:12 2c:3 2n:3 1e:4 2o:1y 24:5 2o:8 24:2 2o:3 h:4 2o:a
24:3 2o 24 2o:2 h:3 2o 24:2 2o:a h:3 1o:38 24:3 h:4 24:5 1o:2d 24:5 h:6 2o:c h:4 2o h:f 1o:c h:4 1o:1k h:8
1o:a h:6 1o:14 h:8 1o:u h:2 1o:c h:4 1o:2 h:1q 1o:c 2o:1b 24 2o:a 24 2o:55 1o:2c h:c 24:e h:2 2o:d h:3 2o:a
h:5 2o:1k h:7 2o:f h:2 2o:b h:6 2o:9 h:7 1e:43 h 1e:2k 4c:a h:gvlz 4w h:u 4w:2o h:3k o:6o h:47bk
"""


@lru_cache(maxsize=1)
def _table():
    runs = [run.partition(":") for run in RANGES.split()]
    starts = [0, *accumulate(int(length or "1", 36) for _, _, length in runs)]
    return starts, [int(kind, 36) for kind, _, _ in runs]


@lru_cache(4096)
def kind_of(code):
    """The index in ``KINDS`` of a code point's class."""
    starts, kinds = _table()
    return kinds[bisect_right(starts, code) - 1]
