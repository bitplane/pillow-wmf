"""Print the bidirectional levels Uniscribe resolves for the language pack.

The language pack analyses a run with ScriptStringAnalyse: its script
control holds the user's digit-substitution language, fLegacyBidiClass and
fMergeNeutralItems, and the paragraph level is 1 when the run reads right to
left. This probe itemizes strings the same way with ScriptItemize and prints
each character's level (its item's), for every string of up to four
characters drawn from one representative of each class:

    L A, R alef, a beh (AL), E 1 (EN), n Arabic-Indic one (AN), + (ES),
    % (ET), , (CS), m combining grave (NSM), ! (ON), _ space (WS),
    t tab (S), j ZWJ (BN)

Each line is ``CLASSES LTR RTL STD-LTR STD-RTL``: the class letters, then
the levels in a left-to-right and a right-to-left paragraph, then the same
with fUseStandardBidi. The first lines report the digit substitution.
"""

import ctypes
import itertools
from ctypes import wintypes

from windows_wmf_render import bind

CLASSES = {
    "L": "A",
    "R": "א",
    "a": "ب",
    "E": "1",
    "n": "١",
    "+": "+",
    "%": "%",
    ",": ",",
    "m": "̀",
    "!": "!",
    "_": " ",
    "t": "\t",
    "j": "‍",
}
LENGTH = 4
LEGACY = 0x1800000
STANDARD = 1 << 25


class ScriptItem(ctypes.Structure):
    _fields_ = (("position", ctypes.c_int), ("analysis", ctypes.c_ushort), ("state", ctypes.c_ushort))


class DigitSubstitute(ctypes.Structure):
    _fields_ = (("languages", wintypes.DWORD), ("substitute", wintypes.DWORD), ("reserved", wintypes.DWORD))


def main():
    usp = ctypes.WinDLL("usp10", use_last_error=True)
    ptr, integer, hresult = ctypes.c_void_p, ctypes.c_int, ctypes.c_long
    itemize = bind(usp, "ScriptItemize", hresult, ctypes.c_wchar_p, integer, integer, ptr, ptr, ptr, ptr)
    record = bind(usp, "ScriptRecordDigitSubstitution", hresult, wintypes.DWORD, ptr)
    apply = bind(usp, "ScriptApplyDigitSubstitution", hresult, ptr, ptr, ptr)
    digits = DigitSubstitute()
    status = record(0x400, ctypes.byref(digits))
    mode = digits.substitute & 0xFF
    print(f"digits status={status:#x} languages={digits.languages:#010x} substitute={mode}", flush=True)
    control, state = wintypes.DWORD(0), ctypes.c_ushort(0)
    if mode == 1:
        # No substitution: the language pack takes the national digit language alone.
        control.value = digits.languages & 0xFFFF
    else:
        apply(ctypes.byref(digits), ctypes.byref(control), ctypes.byref(state))
        control.value &= ~(1 << 16)
    print(f"control={control.value:#010x} state={state.value:#06x}", flush=True)
    items = (ScriptItem * (LENGTH + 2))()
    found = integer()

    def levels(text, flags, level):
        script_control = wintypes.DWORD(control.value | flags)
        script_state = ctypes.c_ushort(state.value & ~0x1F | level)
        result = itemize(
            text,
            len(text),
            LENGTH + 1,
            ctypes.byref(script_control),
            ctypes.byref(script_state),
            items,
            ctypes.byref(found),
        )
        if result:
            return f"error{result & 0xFFFFFFFF:#x}"
        out = []
        for index in range(found.value):
            out.extend(str(items[index].state & 0x1F) * (items[index + 1].position - items[index].position))
        return "".join(out)

    for length in range(1, LENGTH + 1):
        for classes in itertools.product(CLASSES, repeat=length):
            text = "".join(CLASSES[name] for name in classes)
            print(
                "".join(classes),
                levels(text, LEGACY, 0),
                levels(text, LEGACY, 1),
                levels(text, LEGACY | STANDARD, 0),
                levels(text, LEGACY | STANDARD, 1),
            )


if __name__ == "__main__":
    main()
