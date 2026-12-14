"""Check Uniscribe's bidirectional analysis against this renderer's data.

The language pack analyses a run with ScriptStringAnalyse: its script
control holds the user's digit-substitution language, fLegacyBidiClass and
fMergeNeutralItems, and the paragraph level is 1 when the run reads right to
left. This probe itemizes strings the same way with ScriptItemize:

- every string of ``test/unit/bidi_levels.json``, printing each whose levels
  differ from the file's and a count;
- each code point of the planes the analysis tells apart, within a few
  contexts. ``classes.txt`` holds a line ``START LEVELS...`` wherever a code
  point's levels differ from those of the one before it: per context, the
  levels in a left-to-right and in a right-to-left paragraph.

It also draws ``bidi_cases.probe_cases``, whose glyphs may come from a
fallback face, saving each as an image. The first lines report the digit
substitution.
"""

import ctypes
import json
import runpy
from ctypes import wintypes
from pathlib import Path

from windows_wmf_render import bind, private_fonts, render_wmf

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = Path("bidi")
CASES = ROOT / "test/unit/bidi_levels.json"
LEGACY = 0x1800000
DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"
# Around each code point: alone, after and before letters and numbers of each
# direction, after a separator and a space, in a bracket pair, and after Syriac.
CONTEXTS = (
    ("", ""),
    ("A", "1"),
    ("\u05d0", "1"),
    ("\u05d01", "2"),
    ("\u0628", "\u05d1A"),
    ("A ", "\u05d0"),
    ("\u05d0,", "|A"),
    ("(", ")\u05d0"),
    ("\u0710", "A"),
)


class ScriptItem(ctypes.Structure):
    _fields_ = (("position", ctypes.c_int), ("analysis", ctypes.c_ushort), ("state", ctypes.c_ushort))


class DigitSubstitute(ctypes.Structure):
    _fields_ = (("languages", wintypes.DWORD), ("substitute", wintypes.DWORD), ("reserved", wintypes.DWORD))


def itemizer():
    """A function giving a UTF-16 string's levels, one base-36 digit per unit, in a paragraph of a given level."""
    usp = ctypes.WinDLL("usp10", use_last_error=True)
    ptr, integer, hresult = ctypes.c_void_p, ctypes.c_int, ctypes.c_long
    itemize = bind(usp, "ScriptItemize", hresult, ptr, integer, integer, ptr, ptr, ptr, ptr)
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
    control.value |= LEGACY
    print(f"control={control.value:#010x} state={state.value:#06x}", flush=True)
    items = (ScriptItem * 256)()
    found = integer()

    def levels(text, level):
        data = text.encode("utf-16-le", "surrogatepass")
        script_state = ctypes.c_ushort(state.value & ~0x1F | level)
        result = itemize(
            data,
            len(data) // 2,
            len(items) - 1,
            ctypes.byref(control),
            ctypes.byref(script_state),
            items,
            ctypes.byref(found),
        )
        if result:
            return f"error{result & 0xFFFFFFFF:#x}"
        return "".join(
            DIGITS[items[index].state & 0x1F] * (items[index + 1].position - items[index].position)
            for index in range(found.value)
        )

    return levels


def main():
    OUTPUT.mkdir(exist_ok=True)
    levels = itemizer()
    cases = json.loads(CASES.read_text())
    wrong = 0
    for text, expected in cases.items():
        native = [levels(text, level) for level in (0, 1)]
        if native != expected:
            wrong += 1
            print(f"differs {ascii(text)} native={native} expected={expected}", flush=True)
    print(f"levels: {wrong} of {len(cases)} strings differ", flush=True)
    previous = None
    with open(OUTPUT / "classes.txt", "w", encoding="ascii") as classes:
        for codes in (range(0xD800), range(0xE000, 0x20000), range(0xE0000, 0xE0200)):
            for code in codes:
                line = " ".join(
                    levels(before + chr(code) + after, level) for before, after in CONTEXTS for level in (0, 1)
                )
                if line != previous:
                    classes.write(f"{code:X} {line}\n")
                    previous = line
    fonts = [path for kind in ("*.ttf", "*.fon") for path in sorted((ROOT / "test/fonts").glob(kind))]
    with private_fonts(fonts):
        for name, recorder in runpy.run_path(str(ROOT / "scripts/bidi_cases.py"))["probe_cases"]():
            render_wmf(recorder.to_bytes(), 128, 128, require_success=False).save(OUTPUT / f"{name}.png")
            print(f"drawn {name}", flush=True)


if __name__ == "__main__":
    main()
