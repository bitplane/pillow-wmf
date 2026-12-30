"""Ask which font draws a combining accent that a font lacks, and its letter, in level, turned and vertical text.

Each of ``missing_accent_cases.cases`` is drawn, and recorded in a metafile. ``windows.json.gz`` has the names of the
fonts and the texts recorded, and the bounds and sizes of the ink's parts and of the paper, with Windows' own font for
the accents. No picture of it is kept. Then one of ``stand_ins`` is loaded by that font's name; where Windows takes it
for the name, which its bytes tell, ``NAME.json.gz`` has the same and ``NAME.zip`` the pictures.

``--kana`` asks about ``missing_kana_cases`` instead. Its marks and kana may come from a font that Windows links to
its own, which ``windows.json.gz`` names. The last stand-in has a made-up font linked to it. ``--controls`` asks about
``missing_control_cases``, with a second stand-in beside each, ``--hangul`` about ``missing_hangul_cases``, and
``--outlines`` about ``outline_control_cases``.
"""

import argparse
import ctypes
import importlib.util
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path

import missing_accent_cases as asked
import missing_control_cases
import missing_hangul_cases
import missing_kana_cases
import outline_control_cases
from missing_accent_cases import SIDE, parts
from PIL import Image
from windows_wmf_render import bind, private_fonts, reference_surface


def _script(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


faces, fallback = _script("probe-windows-vertical-faces"), _script("probe-windows-default-fallback")
CENTER, EM = 160, 40
TAGS = "GDEF", "GPOS", "GSUB", "kern", "morx"


class Asking:
    def __init__(self, gdi, dc, bits):
        self.gdi, self.dc, self.bits = gdi, dc, bits
        self.fonts, self.api = faces.Fonts(gdi, dc), fallback.Gdi(gdi)
        integer, pointer = ctypes.c_int, ctypes.c_void_p
        self.graphics = bind(gdi, "SetGraphicsMode", integer, pointer, integer)
        self.world = bind(gdi, "SetWorldTransform", integer, pointer, pointer)
        self.justify = bind(gdi, "SetTextJustification", integer, pointer, integer, integer)
        self.space = bind(gdi, "SetTextCharacterExtra", integer, pointer, integer)
        self.modify = bind(gdi, "ModifyWorldTransform", integer, pointer, pointer, ctypes.c_uint32)

    def bytes_of(self, family, charset):
        """The bytes of the file of the font that Windows takes for a name."""
        with self.fonts.chosen(family, EM, charset=charset) as face:
            size = self.fonts.data(self.dc, 0, 0, None, 0)
            if size in (0, 0xFFFFFFFF):
                return face, b""
            data = ctypes.create_string_buffer(size)
            self.fonts.data(self.dc, 0, 0, data, size)
            return face, data.raw

    def numbers(self, family):
        """The heights and widths of a font at an em of 2048, the sizes of its tables, and its letters' boxes."""
        with self.fonts.chosen(family, 2048) as face:
            metric = fallback.TextMetric()
            self.api.GetTextMetricsW(self.dc, ctypes.byref(metric))
            tables = {tag: self.fonts.data(self.dc, int.from_bytes(tag.encode(), "little"), 0, None, 0) for tag in TAGS}
            letters = "ABe \u00e9\u0438\u0300\u0301\u0306\u0323\u304b\u3099\u309a\u304c\u4e00\u302a"
            letters += getattr(asked, "CONTROLS", "")
            indices = (ctypes.c_uint16 * len(letters))()
            self.fonts.numbers(self.dc, ctypes.create_unicode_buffer(letters), len(letters), indices, 1)
            boxes = {letter: self.fonts.glyph_metrics(ord(letter)) for letter in letters}
            return {
                "face": face,
                "metric": metric.describe(),
                "tables": tables,
                "missing": [letter for letter, index in zip(letters, indices, strict=True) if index == 0xFFFF],
                "boxes": boxes,
            }

    def put(self, dc, case):
        """Draw a text; the name of the font chosen for it."""
        family, vertical, turn, text, alignment = case
        mode, world, angle, *orientation = asked.TURNS[turn]
        text, widths, *breaks = (asked.TEXTS | asked.KANA)[text]
        self.graphics(dc, 2 if world else mode)
        if world:
            self.world(dc, (ctypes.c_float * 6)(*world, CENTER, CENTER))
        at = 0 if world else CENTER
        fonts = self.fonts
        fonts.align(dc, alignment)
        fonts.mode(dc, 2)
        fonts.paper(dc, 0x808080)
        height = asked.height(family)
        handle = fonts.create(
            height,
            0,
            angle,
            *(orientation or (angle,)),
            400,
            0,
            0,
            0,
            128 if vertical else 0,
            0,
            0,
            3,
            0,
            ("@" if vertical else "") + family,
        )
        previous = fonts.select(dc, handle)
        try:
            name = ctypes.create_unicode_buffer(64)
            fonts.face(dc, 64, name)
            self.justify(dc, *(breaks[0][::-1] if breaks else (0, 0)))
            self.space(dc, breaks[1] if breaks[1:] else 0)
            given = (ctypes.c_int * len(widths))(*widths) if widths else None
            # A buffer, as a text can have a null.
            fonts.draw(dc, at, at, 0, None, ctypes.create_unicode_buffer(text), len(text), given)
            return name.value
        finally:
            self.justify(dc, 0, 0)
            self.space(dc, 0)
            fonts.select(dc, previous)
            fonts.delete(handle)
            if world:
                self.modify(dc, None, 1)
            self.graphics(dc, 1)

    def recorded(self, case):
        dc = self.api.CreateEnhMetaFileW(self.dc, None, None, None)
        self.put(dc, case)
        metafile = self.api.CloseEnhMetaFile(dc)
        length = self.api.GetEnhMetaFileBits(metafile, 0, None)
        buffer = ctypes.create_string_buffer(length)
        self.api.GetEnhMetaFileBits(metafile, length, buffer)
        self.api.DeleteEnhMetaFile(metafile)
        return fallback.records(buffer.raw)

    def answers(self, archive=None, solid=False, ours=()):
        """The answers to all cases, and pictures. ``solid`` says that no kana come from a font of Windows."""
        result = []
        for number, case in enumerate(asked.cases()):
            ctypes.memset(self.bits, 255, SIDE * SIDE * 4)
            face = self.put(self.dc, case)
            self.fonts.flush()
            data = ctypes.string_at(self.bits, SIDE * SIDE * 4)[::4]
            records = self.recorded(case)
            result.append([*case, face.removeprefix("@") == case[0], records, *parts(data)])
            own = {case[0], asked.WINDOWS, *ours}
            names = {record[1].removeprefix("@") for record in records if record[0] == "font"}
            if archive is not None and names <= own and (solid or case[3] in getattr(asked, "WEST", asked.TEXTS)):
                stream = BytesIO()
                Image.frombytes("L", (SIDE, SIDE), data).save(stream, "PNG")
                archive.writestr(f"{number}.png", stream.getvalue())
        return result

    def solid(self):
        """Whether each letter of East Asia that Windows' own font draws is one full box, as only ours are."""
        result = []
        for letter in getattr(asked, "BOXES", "\u304b\u306f\u30ab\u4e00\u3105\uac00"):
            ctypes.memset(self.bits, 255, SIDE * SIDE * 4)
            with self.fonts.chosen(asked.WINDOWS, EM):
                self.fonts.align(self.dc, 24)
                self.fonts.mode(self.dc, 1)
                self.fonts.draw(self.dc, CENTER, CENTER, 0, None, letter, 1, None)
            self.fonts.flush()
            found, _ = parts(ctypes.string_at(self.bits, SIDE * SIDE * 4)[::4])
            result.append(len(found) == 1 and boxed(found[0]))
        return result


def boxed(part):
    left, top, right, bottom, count = part
    return count == (right - left) * (bottom - top)


def system_links(asking):
    """What the registry links to Windows' own font, and the boxes of kana in it and in fonts for Japanese."""
    import winreg

    with winreg.OpenKey(
        winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\FontLink\SystemLink"
    ) as key:
        links = winreg.QueryValueEx(key, asked.WINDOWS)[0]
    print("links", links, flush=True)
    families = asked.WINDOWS, "MS UI Gothic", "MS PGothic", "MS Gothic", "Yu Gothic UI", "Meiryo UI", "Yu Gothic"
    boxes = {}
    for family in families:
        with asking.fonts.chosen(family, 2048) as face:
            boxes[family] = [face, *(asking.fonts.glyph_metrics(ord(one)) for one in "\u304b\u3099\u309a\u4e00")]
        print(family, boxes[family], flush=True)
    return {"links": links, "boxes": boxes}


def link(gdi, path):
    """Link a font file to Windows' own font for this session."""
    load = bind(gdi, "EudcLoadLinkW", ctypes.c_int, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_int)
    print("linked:", load(asked.WINDOWS, str(path), 0, 0), flush=True)


def main():
    global asked
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--kana", action="store_true")
    parser.add_argument("--controls", action="store_true")
    parser.add_argument("--hangul", action="store_true")
    parser.add_argument("--outlines", action="store_true")
    arguments = parser.parse_args()
    output, others_beside = arguments.output, arguments.controls or arguments.hangul
    kana = arguments.kana or others_beside or arguments.outlines
    if arguments.hangul:
        asked = missing_hangul_cases
    elif arguments.outlines:
        asked = outline_control_cases
    elif kana:
        asked = missing_control_cases if arguments.controls else missing_kana_cases
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, reference_surface(SIDE, SIDE) as native:
        paths = []
        for number, data in enumerate(asked.fonts().values()):
            paths.append(Path(folder) / f"{number}.{'fon' if data[:2] == b'MZ' else 'ttf'}")
            paths[-1].write_bytes(data)
        with private_fonts(paths):
            asking = Asking(*native)
            numbers = asking.numbers(asked.WINDOWS)
            if arguments.hangul:
                numbers["hangul"] = asking.numbers(asked.HANGUL)["metric"]
                print("hangul", numbers["hangul"], flush=True)
            if kana:
                numbers |= system_links(asking)
            faces.save(output / "windows.json.gz", {"font": numbers, "cases": asking.answers()})
            for name, data in asked.stand_ins().items():
                path = Path(folder) / f"{name}.ttf"
                path.write_bytes(data)
                others = asked.beside(name) if others_beside else {}
                more = [Path(folder) / f"{name}{number}.ttf" for number in range(len(others))]
                for other, data_beside in zip(more, others.values(), strict=True):
                    other.write_bytes(data_beside)
                with private_fonts([path, *more]):
                    asking = Asking(*native)
                    taken = [asking.bytes_of(asked.WINDOWS, charset) for charset in (0, 1, 204)]
                    ours = [found == data for _, found in taken]
                    print(name, "taken for its name:", ours, [(face, len(found)) for face, found in taken], flush=True)
                    made = [family for family, other in others.items() if asking.bytes_of(family, 1)[1] == other]
                    print(name, "beside it:", made, flush=True)
                    if name == "linked":
                        path = Path(folder) / "link.ttf"
                        path.write_bytes(asked.linked())
                        link(native[0], path)
                    solid = asking.solid() if kana else []
                    print(name, "draws boxes:", solid, flush=True)
                    if all(ours):
                        with zipfile.ZipFile(output / f"{name}.zip", "w", zipfile.ZIP_DEFLATED) as archive:
                            answers = asking.answers(archive, kana and all(solid), made)
                        faces.save(output / f"{name}.json.gz", {"font": numbers, "cases": answers})
    print(f"{len(asked.cases())} cases", flush=True)


if __name__ == "__main__":
    main()
