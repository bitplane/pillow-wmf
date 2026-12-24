"""Ask GDI whether it applies the rules of the fonts that Windows has to Latin letters, as it does those of ours.

For each font ``installed-fonts.json.gz`` has the tags of its scripts and features, what it says of its blocks and code
pages, its version, em and head box, and the widths of a few texts by several calls: by ``GetTextExtentPoint32`` and
character by character, and as far as ``ExtTextOutW`` moves the position with ``ETO_IGNORELANGUAGE``, with glyph indices
and without either. Our own fonts, with and without such rules, are asked the same, also with and without the characters
that let a face go by whole device advances. No table, glyph or picture of a font of Windows is written.
"""

import argparse
import ctypes
import runpy
import struct
import sys
import tempfile
import traceback
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

from kerning_font import font_bytes
from windows_wmf_render import bind, check, module_versions, private_fonts, reference_surface

INDIC, WESTERN = (
    runpy.run_path(str(Path(__file__).with_name(f"probe-windows-{name}.py"))) for name in ("indic", "western")
)
# fmt: off
FAMILIES = (
    "Arial", "Times New Roman", "Courier New", "Calibri", "Cambria", "Segoe UI", "Tahoma", "Verdana", "Georgia",
    "Consolas", "Microsoft Sans Serif", "Trebuchet MS", "Comic Sans MS", "Palatino Linotype", "Candara", "Constantia",
    "Corbel", "Lucida Console", "Lucida Sans Unicode", "Sylfaen", "Impact", "Franklin Gothic Medium", "Bahnschrift",
    "Segoe Print", "Segoe UI Light", "Ebrima", "Gadugi", "Leelawadee UI", "Nirmala UI", "Arial Narrow",
)
# fmt: on
TEXTS = (
    *("AVAVA", "AV", "Tofi", "To", "fi", "ffi", "office", "A A A", "123", "1", "A", "WAVE Type", "KV", "AB", "EF"),
    *("e\u0301", "AV\u05d0", "\u05d0AV", "\u200eAV", "fi\u05d0", "\xe9V"),
)
# The height of a font and the window's and the viewport's width, so that a unit is a pixel, more and less.
SIZES = ((-13, 100, 100), (-50, 100, 100), (-1000, 100, 100), (-20, 100, 250), (-300, 1000, 130))
# The character set and quality that are asked for.
REQUESTS = ((0, 0), (1, 3))
# A face that maps these has its text placed by whole device advances.
WHOLE = {"quotedbl": '"', "M": "M", "d": "d", "r": "r"}
SANS = Path(__file__).parents[1] / "src/pillow_wmf/fonts/liberation/LiberationSans-Regular.ttf"
FAILED = 0xFFFFFFFF


def layout_tags(data):
    """The features of each script and language of a GSUB or GPOS table."""
    scripts, features = struct.unpack_from(">HH", data, 4)

    def tags(start):
        count = struct.unpack_from(">H", data, start)[0]
        return [struct.unpack_from(">4sH", data, start + 2 + 6 * at) for at in range(count)]

    names, result = [tag.decode("latin-1") for tag, _ in tags(features)], {}
    for script, offset in tags(scripts):
        start = scripts + offset
        default = struct.unpack_from(">H", data, start)[0]
        languages = [(b"dflt", default)] * bool(default) + tags(start + 2)
        for language, place in languages:
            _, required, count = struct.unpack_from(">HHH", data, start + place)
            used = struct.unpack_from(f">{count}H", data, start + place + 6)
            found = [names[at] for at in (*used, *((required,) if required != 0xFFFF else ()))]
            result[f"{script.decode('latin-1')} {language.decode('latin-1')}"] = " ".join(sorted(set(found)))
    return result


def version_text(data):
    """The version in a name table."""
    count, strings = struct.unpack_from(">HH", data, 2)
    for at in range(count):
        platform, _, _, name, length, offset = struct.unpack_from(">6H", data, 6 + 12 * at)
        if name == 5 and platform == 3:
            return data[strings + offset :][:length].decode("utf-16-be", "replace")
    return None


class Calls:
    """What GDI says of texts and of the font in a DC."""

    def __init__(self, gdi, dc):
        ptr, integer, uint, bool_ = ctypes.c_void_p, ctypes.c_int, wintypes.UINT, wintypes.BOOL
        dword, text, ansi = wintypes.DWORD, ctypes.c_wchar_p, ctypes.c_char_p

        def api(name, result, *args):
            function = bind(gdi, name, result, ptr, *args)
            return lambda *values: function(dc, *values)

        self.create = bind(gdi, "CreateFontIndirectW", ptr, ctypes.POINTER(INDIC["LogFont"]))
        self.delete = bind(gdi, "DeleteObject", bool_, ptr)
        self.select = api("SelectObject", ptr, ptr)
        self.face = api("GetTextFaceW", integer, integer, text)
        self.window = api("SetWindowExtEx", bool_, integer, integer, ptr)
        self.viewport = api("SetViewportExtEx", bool_, integer, integer, ptr)
        self.extent = api("GetTextExtentPoint32W", bool_, text, integer, ptr)
        self.ansi_extent = api("GetTextExtentPoint32A", bool_, ansi, integer, ptr)
        self.index_extent = api("GetTextExtentPointI", bool_, ptr, integer, ptr)
        self.partial = api("GetTextExtentExPointW", bool_, text, integer, integer, ptr, ptr, ptr)
        self.char_width = api("GetCharWidth32W", bool_, uint, uint, ptr)
        self.indices = api("GetGlyphIndicesW", dword, text, integer, ptr, dword)
        self.text_out = api("ExtTextOutW", bool_, integer, integer, uint, ptr, ptr, uint, ptr)
        self.ansi_out = api("ExtTextOutA", bool_, integer, integer, uint, ptr, ansi, uint, ptr)
        self.align = api("SetTextAlign", uint, uint)
        self.move = api("MoveToEx", bool_, integer, integer, ptr)
        self.position = api("GetCurrentPositionEx", bool_, ptr)
        self.font_data = api("GetFontData", dword, dword, dword, ptr, dword)
        self.language_information = api("GetFontLanguageInfo", dword)
        self.signature = api("GetTextCharsetInfo", integer, ptr, dword)
        self.kerning_pairs = api("GetKerningPairsW", dword, dword, ptr)

    @contextmanager
    def font(self, family, height, weight, charset, quality):
        wanted = INDIC["LogFont"](height=height, weight=weight, charset=charset, quality=quality, face=family)
        font = check(self.create(ctypes.byref(wanted)), "CreateFontIndirectW")
        previous = self.select(font)
        try:
            name = ctypes.create_unicode_buffer(64)
            self.face(64, name)
            yield name.value
        finally:
            self.select(previous)
            self.delete(font)

    def table(self, tag):
        number = int.from_bytes(tag.encode("ascii"), "little")
        size = self.font_data(number, 0, None, 0)
        if size == FAILED:
            return None
        data = ctypes.create_string_buffer(size)
        return data.raw if self.font_data(number, 0, data, size) == size else None

    def mapped(self, text):
        indices = (ctypes.c_ushort * len(text))()
        self.indices(text, len(text), indices, 1)  # GGI_MARK_NONEXISTING_GLYPHS
        return "".join(character for character, index in zip(text, indices, strict=True) if index != 0xFFFF)

    def described(self):
        tables = {tag: self.table(tag) for tag in ("GSUB", "GPOS", "kern", "name", "head", "morx", "DSIG")}
        signature = (wintypes.DWORD * 6)()
        charset = self.signature(ctypes.byref(signature), 0)
        return {
            **{tag: tables[tag] and layout_tags(tables[tag]) for tag in ("GSUB", "GPOS")},
            "tables": [tag for tag, data in tables.items() if data],
            "version": tables["name"] and version_text(tables["name"]),
            "revision": tables["head"] and struct.unpack_from(">i", tables["head"], 4)[0] / 65536,
            "em and box": tables["head"] and struct.unpack_from(">H16x4h", tables["head"], 18),
            "charset": charset,
            "signature": [f"{value:08x}" for value in signature],
            "language information": f"{self.language_information():#x}",
            "kerning pairs": self.kerning_pairs(0, None),
            "maps": self.mapped("".join(WHOLE.values())),
        }

    def moved(self, draw):
        self.align(24 | 1)
        self.move(0, 0, None)
        drawn, point = draw(), wintypes.POINT()
        self.position(ctypes.byref(point))
        self.align(24)
        return point.x if drawn else None

    def measured(self, text):
        size, count = wintypes.SIZE(), len(text)
        steps, characters = (ctypes.c_int * count)(), []
        indices = (ctypes.c_ushort * count)()
        self.indices(text, count, indices, 0)
        for character in text:
            value = ctypes.c_int()
            self.char_width(ord(character), ord(character), ctypes.byref(value))
            self.extent(character, 1, ctypes.byref(size))
            characters.append([value.value, size.cx])
        self.extent(text, count, ctypes.byref(size))
        result = {"W": size.cx, "characters": characters}
        self.partial(text, count, 0, None, steps, ctypes.byref(size))
        result["partial"] = list(steps)
        self.index_extent(indices, count, ctypes.byref(size))
        result["indices"] = size.cx
        for name, options in (("", 0), (" ignoring language", 0x1000)):
            result["out W" + name] = self.moved(
                lambda options=options: self.text_out(0, 0, options, None, ctypes.c_wchar_p(text), count, None)
            )
        result["out indices"] = self.moved(lambda: self.text_out(0, 0, 0x10, None, indices, count, None))
        if max(text) < "\x7f":
            data = text.encode("ascii")
            self.ansi_extent(data, count, ctypes.byref(size))
            result["A"] = size.cx
            for name, options in (("", 0), (" ignoring language", 0x1000)):
                result["out A" + name] = self.moved(
                    lambda options=options: self.ansi_out(0, 0, options, None, data, count, None)
                )
        return result

    def shaped(self, uniscribe, text):
        """The number of glyphs that Uniscribe has for each item, whether they are the characters' own, and the width."""
        items, result = uniscribe.items(text), []
        for at, item in enumerate(items):
            end = items[at + 1][0] if at + 1 < len(items) else len(text)
            part = text[item[0] : end]
            if isinstance(item[3], str):
                result.append([item[1], item[3]])
                continue
            indices = (ctypes.c_ushort * len(part))()
            self.indices(part, len(part), indices, 0)
            own = sorted(item[3]) == sorted(indices)
            result.append([item[1], len(item[3]), own, sum(item[6]) if isinstance(item[6], list) else item[6]])
        return result


def asked(native, calls, family, weight):
    """All that is asked of a font; None if Windows takes another for it."""
    dc, result = native[1], {"widths": {}}
    for charset, quality in REQUESTS:
        for height, window, viewport in SIZES:
            calls.window(window, window, None)
            calls.viewport(viewport, viewport, None)
            with calls.font(family, height, weight, charset, quality) as face:
                if face != family:
                    return {"Windows takes": face}
                if "tables" not in result:
                    result |= calls.described()
                key = f"{height} {window}:{viewport} charset {charset} quality {quality}"
                result["widths"][key] = {text: calls.measured(text) for text in TEXTS}
                if window == viewport and charset:
                    uniscribe = INDIC["Uniscribe"](dc)
                    try:
                        for text in TEXTS:
                            result["widths"][key][text]["uniscribe"] = calls.shaped(uniscribe, text)
                    finally:
                        uniscribe.close()
    return result


def controls(signature):
    """The glyphs, rules and other options of our fonts. ``signature`` has the blocks and code pages that Arial claims."""
    variants, rules, glyphs = WESTERN["VARIANTS"], WESTERN["rules"], WESTERN["glyphs"]()
    few = {"unicode": 1, "pages": 1}
    result = {
        name: (glyphs, variants[name], few) for name in ("both", "nothing", "language", "substitutions", "kerning")
    }
    every = rules((*WESTERN["BOTH"], *(f"{tag} dflt" for tag in ("arab", "cyrl", "grek", "hebr"))))
    result["all scripts"] = glyphs, every, few
    if signature:
        words = [int(value, 16) for value in signature]
        claims = {"unicode": words[0], "more_unicode": words[1], "pages": words[4] | words[5] << 32}
        result["claims of Arial"] = glyphs, variants["both"], claims
        result["all scripts, claims of Arial"] = glyphs, every, claims
    box = 60, 0, 440, 500
    whole = {**glyphs, **{name: (ord(code), 500, box) for name, code in WHOLE.items() if name not in glyphs}}
    for name in ("both", "nothing", "language", "kerning"):
        result[f"{name}, whole"] = whole, variants[name], few
    for name in WHOLE:
        lacking = {**whole, name: (None, *whole[name][1:])}
        result[f"both, whole but for {name}"] = lacking, variants["both"], few
    return result


def observe(native):
    calls = Calls(*native[:2])
    names = (
        "gdi32.dll",
        "gdi32full.dll",
        "usp10.dll",
        "lpk.dll",
        "TextShaping.dll",
        "win32kfull.sys",
        "fontdrvhost.exe",
    )
    result = {"windows": sys.getwindowsversion()[:3], "modules": module_versions(names), "installed": {}, "ours": {}}
    requests = [(family, 400) for family in FAMILIES] + [(family, 700) for family in FAMILIES[:3]]
    for family, weight in requests:
        try:
            result["installed"][f"{family} {weight}"] = asked(native, calls, family, weight)
        except Exception:
            traceback.print_exc(file=sys.stdout)
        print(f"{family} {weight}: asked", flush=True)
    signature = result["installed"].get("Arial 400", {}).get("signature")
    with tempfile.TemporaryDirectory() as folder:
        for place, (name, (glyphs, features, claims)) in enumerate(controls(signature).items()):
            family, path = f"Pillow WMF Control {place}", Path(folder) / f"{place}.ttf"
            path.write_bytes(font_bytes(family, glyphs, features, **claims))
            with private_fonts([path]):
                result["ours"][name] = asked(native, calls, family, 400)
            print(f"{name}: asked", flush=True)
    with private_fonts([SANS]):
        result["ours"]["Liberation Sans"] = asked(native, calls, "Liberation Sans", 400)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    with reference_surface(480, 96) as native:
        INDIC["save"](output / "installed-fonts.json.gz", observe(native))


if __name__ == "__main__":
    main()
