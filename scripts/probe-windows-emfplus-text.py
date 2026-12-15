"""How GDI+ finds fonts for the text in a metafile, and how it draws that text.

Sections and their lines:

* ``private``: whether GDI+ finds the fonts that only the process has added.
* ``installed``: the same inside ``installed_fonts``, which names them in the
  user's list of fonts, with the file that DirectWrite takes each family from.
  ``gdi`` tells how many fonts GDI itself lists for each family before, during
  and after, one for each charset. Windows loads and unloads them for GDI too,
  a moment after the list has changed.
* ``after``: what is left in the registry, and what a new process finds.
* ``defaults``: the system's font smoothing, on which the default rendering
  hint depends, and the family that GDI+ takes for one it does not find.
* ``pictures``: every picture of emfplus_text_fixtures.py and
  emfplus_string_fixtures.py, ``fixture-*.png``, and of emfplus_text_probe_cases.py, in the output directory with its EMF.

Nothing stays installed, and no file is copied.
"""

import argparse
import ctypes
import subprocess
import sys
import traceback
from ctypes import wintypes
from pathlib import Path

import emfplus_fonts
import emfplus_string_fixtures
import emfplus_text_fixtures
import emfplus_text_probe_cases
import windows_wmf_render as native
from windows_wmf_render import HANDLE_OUT

ROOT = Path(__file__).resolve().parents[1]
FONTS = [
    *(
        ROOT / f"test/fonts/{name}.ttf"
        for name in (
            "layout",
            "kerning",
            "bidi",
            "hebrew",
            "arabic",
            "arabic-marks",
            "arabic-numbers",
            "legacy-arabic",
            "marks",
            "plain-marks",
            "upright",
            "upright-positions",
            "upright-anchors",
            "upright-joins",
            "upright-vert",
            "upright-vert-gsub",
            "upright-vert-gdef",
            "upright-vert-gpos",
            "upright-vert-kern",
            "upright-vrt2-gsub",
            "upright-vrt2",
            "upright-vert-vrt2",
            "upright-vert-vrt2-gpos",
            "upright-vert-kana",
            "upright-vert-dflt",
            "upright-vert-first",
            "upright-vrt2-first",
            "upright-vert-ccmp-first",
            "upright-vert-ccmp-last",
            "upright-vert-unused",
            "upright-vert-mark-class",
            "upright-vert-split",
            "upright-mark-heights",
            "upright-widths",
            "upright-mark-shapes",
            "dbcs",
            "fallback",
            "state",
            "symbols",
            "controls",
            "turned-arabic",
            "turned-deletion",
            "turned-alternate",
            "specials",
            "gaps",
            "hangul",
            "syriac",
            "nko",
            "universal",
            "khmer-myanmar",
            "syllabics",
            "thaana",
            "plain-thaana",
            "astral",
            "thai",
            "plain-thai",
            "devanagari",
            "indic",
            "indic-more",
            "plain-scripts",
            "old-devanagari",
            "hyphens",
            "hyphens-large",
            "hyphens-dash",
            "hyphens-notdef",
            "returns",
            "indic-positions",
            "indic-alternates",
            "hangul-more",
            "system",
            "ms-sans-serif",
            "courier",
            "terminal",
            "fixedsys",
        )
    ),
    ROOT / "test/fonts/upright-cff.otf",
    ROOT / "src/pillow_wmf/fonts/liberation/LiberationSans-Regular.ttf",
]
SIZE = 128, 128
API = {"GdipGetGenericFontFamilySansSerif": (HANDLE_OUT,)}


def found(family):
    """``found``, or why GDI+ does not find a family."""
    try:
        with native.gdiplus_session() as gdiplus:
            native.check_gdiplus_family(gdiplus, family)
    except (OSError, RuntimeError) as error:
        return str(error)
    return "found"


def left_in_registry():
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, emfplus_fonts.KEY) as key:
            count = winreg.QueryInfoKey(key)[1]
            return [name for name, *_ in (winreg.EnumValue(key, index) for index in range(count))]
    except FileNotFoundError:
        return []


class Probe:
    def __init__(self, output):
        self.output = output
        self.families = [emfplus_fonts.font_family(path) for path in FONTS]

    def child(self, action):
        """What a process that has not used GDI+ yet prints."""
        command = (sys.executable, __file__, "--child", action, "--output", str(self.output))
        result = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=600)
        print(f"{result.stdout.strip()}\nexit {result.returncode} {result.stderr.strip()[-2000:]}")
        return result.returncode

    def private(self):
        with native.private_fonts(FONTS):
            for family in self.families:
                print(f"private {family!r}: {found(family)}")

    def gdi(self, moment):
        counts = {family: emfplus_fonts.gdi_fonts(family) for family in self.families}
        print(f"gdi {moment} {counts}")

    def installed(self):
        self.gdi("before")
        with emfplus_fonts.installed_fonts(FONTS):
            for family in self.families:
                with emfplus_fonts.DirectWrite() as write:
                    print(f"installed {family!r}: {found(family)} file={write.font_file(family)}")
            self.gdi("during")
        self.gdi("after")

    def absent(self):
        for family in self.families:
            print(f"after {family!r}: {found(family)}")

    def defaults(self):
        user = ctypes.WinDLL("user32", use_last_error=True)
        for name, action in (("smoothing", 0x4A), ("type", 0x200A), ("contrast", 0x200C), ("orientation", 0x2012)):
            value = wintypes.UINT()
            user.SystemParametersInfoW(action, 0, ctypes.byref(value), 0)
            print(f"default {name}={value.value}")
        with (
            native.gdiplus_session(api=API) as gdiplus,
            gdiplus.created("GdipGetGenericFontFamilySansSerif", delete="GdipDeleteFontFamily") as family,
        ):
            name = ctypes.create_unicode_buffer(32)
            gdiplus("GdipGetFamilyName", family, name, 0)
            print(f"default sans serif family={name.value!r}")

    def pictures(self):
        fixtures = *emfplus_text_fixtures.cases(), *emfplus_string_fixtures.cases()
        cases = [(f"fixture-{name}", metafile.to_bytes()) for name, metafile in fixtures]
        with emfplus_fonts.installed_fonts(FONTS) as available:
            for name, source in (*cases, *emfplus_text_probe_cases.cases()):
                (self.output / f"{name}.emf").write_bytes(source)
                families = emfplus_fonts.required_families(source, available)
                native.render_emf_plus(source, *SIZE, families=families).save(self.output / f"{name}.png")
                print(f"picture {name} families={families}")


# Each runs in a process of its own, since GDI+ reads the list of fonts once.
ACTIONS = ("private", "installed", "absent", "defaults", "pictures")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("emfplus-text"))
    parser.add_argument("--child", choices=ACTIONS, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    probe = Probe(output)
    if args.child:
        try:
            getattr(probe, args.child)()
        except Exception:
            traceback.print_exc(file=sys.stdout)
            return 1
        return 0
    print(f"versions {native.module_versions(('gdiplus.dll', 'DWrite.dll', 'gdi32.dll', 'gdi32full.dll'))}")
    failed = []
    for action in ACTIONS:
        print(f"== {action}", flush=True)
        if probe.child(action):
            failed.append(action)
        print(f"registry {left_in_registry()}")
    print(f"failed sections: {failed or 'none'}")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
