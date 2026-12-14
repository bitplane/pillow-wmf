"""Wingdings bytes mapped to Unicode character identities, not matching outlines.

Source: Unicode/WG2 N4363, mapping appendix:
https://www.unicode.org/wg2/docs/n4363.pdf
Rows start at byte 0x20. Zero marks an undefined/unencoded character; notably
0xFF is the Windows logo, not a Unicode symbol. Space is preserved separately
from the reference's printable-symbol repertoire.
"""

from itertools import groupby

from .text_encoding import BLANK_CONTROLS, UNMAPPED

FALLBACK_FAMILY = "Pillow WMF Wingdings Fallback"

_CODEPOINTS = tuple(
    int(value, 16)
    for value in """
00020 1F589 02702 02701 1F453 1F56D 1F56E 1F56F
1F57F 02706 1F582 1F583 1F4EA 1F4EB 1F4EC 1F4ED
1F5C0 1F5C1 1F5CE 1F5CF 1F5D0 1F5C4 023F3 1F5AE
1F5B0 1F5B2 1F5B3 1F5B4 1F5AB 1F5AC 02707 0270D
1F58E 0270C 1F58F 1F44D 1F44E 0261C 0261E 0261D
1F597 1F590 0263A 1F610 02639 1F4A3 1F571 1F3F3
1F3F1 02708 0263C 1F322 02744 1F546 0271E 1F548
02720 02721 0262A 0262F 1F549 02638 02648 02649
0264A 0264B 0264C 0264D 0264E 0264F 02650 02651
02652 02653 1F670 1F675 026AB 1F53E 025FC 1F78F
1F790 02751 02752 1F79F 029EB 025C6 02756 1F799
02327 02BB9 02318 1F3F5 1F3F6 1F676 1F677 00000
1F10B 02780 02781 02782 02783 02784 02785 02786
02787 02788 02789 1F10C 0278A 0278B 0278C 0278D
0278E 0278F 02790 02791 02792 02793 1F662 1F660
1F661 1F663 1F65E 1F65C 1F65D 1F65F 02219 02022
02B1D 02B58 1F786 1F788 1F78A 1F78B 1F53F 025AA
1F78E 1F7C1 1F7C5 02605 1F7CB 1F7CF 1F7D3 1F7D1
02BD0 02316 02BCE 02BCF 02BD1 0272A 02730 1F550
1F551 1F552 1F553 1F554 1F555 1F556 1F557 1F558
1F559 1F55A 1F55B 02BB0 02BB1 02BB2 02BB3 02BB4
02BB5 02BB6 02BB7 1F66A 1F66B 1F655 1F654 1F657
1F656 1F650 1F651 1F652 1F653 0232B 02326 02B98
02B9A 02B99 02B9B 02B88 02B8A 02B89 02B8B 1F868
1F86A 1F869 1F86B 1F86C 1F86D 1F86F 1F86E 1F878
1F87A 1F879 1F87B 1F87C 1F87D 1F87F 1F87E 021E6
021E8 021E7 021E9 02B04 021F3 02B01 02B00 02B03
02B02 1F8AC 1F8AD 1F5F6 02713 1F5F7 1F5F9 00000
""".split()  # noqa: SIM905 - keep the byte-indexed mapping compact
)


def decode_wingdings(data):
    """Preserve one character per byte, including supplementary-plane symbols.

    A byte without a Unicode identity becomes ``UNMAPPED`` and draws the
    missing glyph. A run of control bytes the language pack draws as nothing
    keeps its characters; any other byte in the run makes it draw them all.
    """
    characters = []
    for control, run in groupby(data, lambda byte: byte < 0x20):
        text = "".join(map(chr, run))
        if control:
            characters.append(text if BLANK_CONTROLS.issuperset(text) else UNMAPPED * len(text))
        else:
            characters.extend(chr(codepoint) if (codepoint := _CODEPOINTS[ord(c) - 32]) else UNMAPPED for c in text)
    return "".join(characters)
