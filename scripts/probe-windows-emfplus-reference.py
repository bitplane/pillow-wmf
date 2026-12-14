"""What the GDI+ reference of EMF+ fixtures depends on.

Draws the pictures of emfplus_probe_cases.py as ``render_emf_plus`` does, and
compares variants with that result pixel by pixel. Sections and their lines:

* ``modules``: version, path and symbol-server key of GDI+ and DirectWrite.
* ``targets``: other pixel formats and resolutions of the bitmap, ``display``
  being the resolution that a new bitmap has by itself.
* ``callers``: the same files converted by .NET in Windows PowerShell
  (``powershell``) and PowerShell 7 (``pwsh``), and by GDI+ started as version
  2, each in a process of its own.
* ``placement``: the bounds that GDI+ reports, and the box that a rectangle
  covers beside the one that docs/emfplus.md predicts.
* ``duals``: the box of the red EMF+ and of the blue GDI drawing, in GDI+ and
  in GDI. ``type`` 3 is EMF, 4 is EMF+ only and 5 is dual.
* ``paths``: paths in relative and run-length encodings against the same paths
  stored in full.
* ``fonts``: whether GDI+ finds the private fonts by name, and whether it draws
  the file's own glyphs then. ``absent`` repeats it in a process without them.

A comparison prints ``same``, or the number of pixels that differ and the
largest difference of a channel. The output directory gets every EMF file, the
picture of each and the variants that differ from it. Nothing is installed or
configured: the fonts are private to this process and its child, and GDI+ is
shut down after every picture.
"""

import argparse
import ctypes
import math
import platform
import runpy
import shutil
import subprocess
import sys
import traceback
from pathlib import Path

import emfplus_probe_cases as cases
import windows_wmf_render as native
from PIL import Image, ImageChops
from windows_wmf_render import HANDLE, HANDLE_OUT, INT, REAL, UINT

ROOT = Path(__file__).resolve().parents[1]
FONTS = sorted((ROOT / "test/fonts").glob("*.ttf")) + [ROOT / "test/fonts/raster.fon"]
SIZE = 128, 128
RED, BLUE = (255, 0, 0, 255), (0, 0, 255, 255)

TARGETS = {
    "pargb": {"pixel_format": native.PIXEL_FORMAT_32BPP_PARGB},
    "rgb32": {"pixel_format": native.PIXEL_FORMAT_32BPP_RGB},
    "rgb24": {"pixel_format": native.PIXEL_FORMAT_24BPP_RGB},
    "display": {"dpi": None},
    "dpi72": {"dpi": 72},
    "dpi120": {"dpi": 120},
    "dpi192": {"dpi": 192},
}


class RectF(ctypes.Structure):
    _fields_ = [("x", REAL), ("y", REAL), ("width", REAL), ("height", REAL)]


API = {
    "GdipGetMetafileHeaderFromMetafile": (HANDLE, HANDLE),
    "GdipGetImageBounds": (HANDLE, ctypes.POINTER(RectF), ctypes.POINTER(INT)),
    "GdipCreateFontFamilyFromName": (ctypes.c_wchar_p, HANDLE, HANDLE_OUT),
    "GdipDeleteFontFamily": (HANDLE,),
    "GdipNewPrivateFontCollection": (HANDLE_OUT,),
    "GdipDeletePrivateFontCollection": (HANDLE_OUT,),
    "GdipPrivateAddFontFile": (HANDLE, ctypes.c_wchar_p),
    "GdipCreateFont": (HANDLE, REAL, INT, INT, HANDLE_OUT),
    "GdipDeleteFont": (HANDLE,),
    "GdipCreateSolidFill": (UINT, HANDLE_OUT),
    "GdipDeleteBrush": (HANDLE,),
    "GdipDrawString": (HANDLE, ctypes.c_wchar_p, INT, HANDLE, ctypes.POINTER(RectF), HANDLE, HANDLE),
}

# Converts every EMF of a directory as a .NET program would.
CONVERT = """
param([string]$Source, [string]$Target, [int]$Width, [int]$Height)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
foreach ($file in Get-ChildItem -LiteralPath $Source -Filter *.emf) {
  $image = [System.Drawing.Image]::FromFile($file.FullName)
  $bitmap = [System.Drawing.Bitmap]::new($Width, $Height)
  $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
  $graphics.Clear([System.Drawing.Color]::White)
  $graphics.DrawImage($image, [System.Drawing.Rectangle]::new(0, 0, $Width, $Height))
  $graphics.Dispose()
  $bitmap.Save((Join-Path $Target ($file.BaseName + '.png')), [System.Drawing.Imaging.ImageFormat]::Png)
  $resolution = $bitmap.HorizontalResolution
  $bitmap.Dispose()
  $image.Dispose()
}
$module = (Get-Process -Id $PID).Modules | Where-Object { $_.ModuleName -ieq 'gdiplus.dll' }
"powershell=$($PSVersionTable.PSVersion) resolution=$resolution gdiplus=$($module.FileName)"
"""


def difference(expected, actual):
    """``same``, or how far two pictures are apart, alpha included."""
    channels = ImageChops.difference(expected.convert("RGBA"), actual.convert("RGBA"))
    pixels = list(channels.get_flattened_data())
    count = sum(any(pixel) for pixel in pixels)
    return f"pixels={count} max={max(map(max, pixels))}" if count else "same"


def box(image, color):
    """Left, top, right and bottom of the pixels of a colour, right and bottom exclusive, or None."""
    mask = Image.new("L", image.size)
    mask.putdata([255 * (pixel == color) for pixel in image.convert("RGBA").get_flattened_data()])
    return mask.getbbox()


def attempt(draw, *args, **options):
    """A picture, or the error that stopped it."""
    try:
        return draw(*args, **options)
    except (OSError, RuntimeError) as error:
        return str(error)


class Probe:
    def __init__(self, output):
        self.output = output
        self.identity = runpy.run_path(str(Path(__file__).with_name("probe-windows-module-ids.py")))["identity"]

    def directory(self, name):
        path = self.output / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def save(self, name, picture):
        if isinstance(picture, Image.Image):
            picture.save(self.directory("png") / f"{name}.png")

    def draw(self, name, source, size=SIZE):
        """The picture of a file as the reference has it. Both are saved."""
        (self.directory("emf") / f"{name}.emf").write_bytes(source)
        picture = attempt(native.render_emf_plus, source, *size)
        self.save(name, picture)
        return picture

    def compare(self, name, variant, expected, actual):
        """One comparison as text. A variant that differs is saved."""
        if isinstance(expected, str) or isinstance(actual, str):
            return f"{variant}=[{expected if isinstance(expected, str) else actual}]"
        result = difference(expected, actual)
        if result != "same":
            self.save(f"{name}--{variant}", actual)
        return f"{variant}={result}" if result == "same" else f"{variant}=({result})"

    def modules(self):
        print(f"platform {platform.platform()}")
        print(f"versions {native.module_versions(('gdiplus.dll', 'DWrite.dll', 'gdi32.dll', 'gdi32full.dll'))}")
        for name in ("gdiplus", "DWrite"):
            path = native.loaded_path(name)
            print(f"module {path} {self.identity(Path(path))}")

    def targets(self):
        for name, source in cases.targets():
            expected = self.draw(name, source)
            mode = expected if isinstance(expected, str) else expected.mode
            results = [
                self.compare(name, variant, expected, attempt(native.render_emf_plus, source, *SIZE, **target))
                for variant, target in TARGETS.items()
            ]
            print(f"target {name} mode={mode} {' '.join(results)}")

    def callers(self):
        sources = dict(cases.targets())
        folder = self.directory("callers")
        for name, source in sources.items():
            (folder / f"{name}.emf").write_bytes(source)
        script = folder / "convert.ps1"
        script.write_text(CONVERT, encoding="utf-8")
        commands = {"version2": (sys.executable, __file__, "--render", str(folder))}
        for shell in ("powershell", "pwsh"):
            if found := shutil.which(shell):
                options = ("-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script))
                commands[shell] = (found, *options, str(folder))
            else:
                print(f"caller {shell} is not installed")
        drawn = {}
        for caller, command in commands.items():
            drawn[caller] = target = self.directory(f"callers/{caller}")
            result = subprocess.run(
                (*command, str(target), *map(str, SIZE)), capture_output=True, text=True, errors="replace", timeout=240
            )
            print(f"caller {caller} exit={result.returncode} {result.stdout.strip()} {result.stderr.strip()[:500]}")
        for name, source in sources.items():
            expected = attempt(native.render_emf_plus, source, *SIZE)
            results = []
            for caller, target in drawn.items():
                path = target / f"{name}.png"
                # .NET has no private fonts here, so its text cannot agree.
                if caller != "version2" and name.startswith("text"):
                    continue
                picture = Image.open(path) if path.is_file() else "missing"
                results.append(self.compare(name, caller, expected, picture))
            print(f"callers {name} {' '.join(results)}")

    def image_header(self, source):
        """The metafile type, and the source rectangle that GDI+ uses for the whole image."""
        with (
            native.gdiplus_session(api=API) as gdiplus,
            native.gdiplus_metafile(gdiplus, source) as metafile,
        ):
            header, bounds, unit = (INT * 64)(), RectF(), INT()
            gdiplus("GdipGetMetafileHeaderFromMetafile", metafile, header)
            gdiplus("GdipGetImageBounds", metafile, ctypes.byref(bounds), ctypes.byref(unit))
        return header[0], (bounds.x, bounds.y, bounds.width, bounds.height)

    def placement(self):
        for name, source, origin, frame, rect in cases.placements():
            print(f"placement {name} frame={origin + frame} bounds={attempt(self.image_header, source)}")
            for size in (SIZE, (257, 193)):
                # Frame pixels onto the canvas less one. A pixel is filled if its integer point is inside.
                edges = [
                    (rect[axis] + far * rect[axis + 2] - origin[axis]) * (size[axis] - 1) / frame[axis]
                    for far in (0, 1)
                    for axis in (0, 1)
                ]
                predicted = tuple(math.ceil(round(edge * 16) / 16) for edge in edges)
                picture = self.draw(f"placement-{name}-{size[0]}x{size[1]}", source, size)
                found = picture if isinstance(picture, str) else box(picture, RED)
                exact = ",".join(f"{edge:.3f}" for edge in edges)
                print(f"  {size[0]}x{size[1]} box={found} predicted={predicted} edges={exact} {found == predicted}")

    def duals(self):
        for name, source in cases.duals():
            header = attempt(self.image_header, source)
            kind = header if isinstance(header, str) else header[0]
            results = []
            for api, picture in {
                "gdiplus": self.draw(f"dual-{name}", source),
                "gdi": attempt(native.render_emf, source, *SIZE),
            }.items():
                if isinstance(picture, str):
                    results.append(f"{api}=[{picture}]")
                else:
                    results.append(f"{api}: red={box(picture, RED)} blue={box(picture, BLUE)}")
                if api == "gdi":
                    self.save(f"dual-{name}--gdi", picture)
            print(f"dual {name} type={kind} {' '.join(results)}")

    def paths(self):
        controls = {}
        for name, source in cases.paths():
            shape = name.split("-")[0]
            picture = self.draw(f"path-{name}", source)
            filled = picture if isinstance(picture, str) else box(picture, RED)
            result = self.compare(f"path-{name}", "control", controls.setdefault(shape, picture), picture)
            print(f"path {name} box={filled} {result}")

    def fonts(self):
        private = self.named_text(None)
        for path in FONTS:
            # The controlled fonts name their family in both name tables, which fontTools reads.
            family = font_family(path)
            found = attempt(self.family_status, family)
            print(f"font {path.name} family={family!r} found={found}")
        print(f"font control family={cases.UNKNOWN_FAMILY!r} found={attempt(self.family_status, cases.UNKNOWN_FAMILY)}")
        by_file = self.named_text(ROOT / "test/fonts/layout.ttf")
        self.save("font-by-file", by_file)
        self.save("font-by-name", private)
        by_file_result = self.compare("font", "name-against-file", by_file, private)
        picture = self.draw("font-metafile", dict(cases.targets())["text"])
        unknown = self.draw("font-metafile-unknown-family", cases.text_in_unknown_family())
        # A difference here means that the metafile did not fall back to another font.
        fallback = self.compare("font", "metafile-against-unknown-family", unknown, picture)
        metafile = self.compare("font", "metafile-against-file", by_file, picture)
        print(f"font text {by_file_result} {metafile} {fallback}")
        command = (sys.executable, __file__, "--absent")
        result = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=240)
        print(f"font {result.stdout.strip()} {result.stderr.strip()[:500]}")

    @staticmethod
    def family_status(family):
        """True, or the error of looking for an installed family."""
        with (
            native.gdiplus_session(api=API) as gdiplus,
            gdiplus.created("GdipCreateFontFamilyFromName", family, None, delete="GdipDeleteFontFamily"),
        ):
            return True

    @staticmethod
    def named_text(path):
        """The text of the ``text`` picture, drawn without a metafile with a font of the process or of a file."""

        def draw_text(gdiplus, graphics, collection):
            with (
                gdiplus.created(
                    "GdipCreateFontFamilyFromName", cases.FONT_FAMILY, collection, delete="GdipDeleteFontFamily"
                ) as family,
                gdiplus.created("GdipCreateFont", family, 30, 0, 0, delete="GdipDeleteFont") as font,
                gdiplus.created("GdipCreateSolidFill", 0xFF000000, delete="GdipDeleteBrush") as brush,
            ):
                layout = RectF(4, 20, 124, 60)
                text = cases.TEXT
                gdiplus("GdipDrawString", graphics, text, len(text), font, ctypes.byref(layout), None, brush)

        def draw():
            with native.gdiplus_session(api=API) as gdiplus:
                collection = HANDLE()
                if path is not None:
                    gdiplus("GdipNewPrivateFontCollection", ctypes.byref(collection))
                try:
                    if path is not None:
                        gdiplus("GdipPrivateAddFontFile", collection, str(path))
                    return native.gdiplus_render(
                        gdiplus, *SIZE, lambda graphics: draw_text(gdiplus, graphics, collection)
                    )
                finally:
                    if path is not None:
                        gdiplus("GdipDeletePrivateFontCollection", ctypes.byref(collection))

        return attempt(draw)


def font_family(path):
    if path.suffix == ".fon":
        return "Pillow WMF Raster"
    from fontTools.ttLib import TTFont

    with TTFont(path) as font:
        return font["name"].getDebugName(1)


def render_directory(source, target, width, height):
    """The child process of ``callers``: GDI+ as version 2, with the same private fonts."""
    with native.private_fonts(FONTS):
        for path in sorted(Path(source).glob("*.emf")):
            picture = attempt(native.render_emf_plus, path.read_bytes(), int(width), int(height), version=2)
            if isinstance(picture, str):
                print(f"{path.stem}: {picture}")
            else:
                picture.save(Path(target) / f"{path.stem}.png")


SECTIONS = ("modules", "duals", "placement", "paths", "targets", "fonts", "callers")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("emfplus-reference"))
    parser.add_argument("--render", nargs=4, metavar=("SOURCE", "TARGET", "WIDTH", "HEIGHT"), help=argparse.SUPPRESS)
    parser.add_argument("--absent", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.render:
        render_directory(*args.render)
        return 0
    if args.absent:
        print(f"absent family={cases.FONT_FAMILY!r} found={attempt(Probe.family_status, cases.FONT_FAMILY)}")
        return 0
    probe = Probe(args.output.resolve())
    failed = []
    # The fonts come before the first use of GDI+, as in update-goldens.py.
    with native.private_fonts(FONTS):
        for section in SECTIONS:
            print(f"== {section}", flush=True)
            try:
                getattr(probe, section)()
            except Exception:
                traceback.print_exc(file=sys.stdout)
                failed.append(section)
            sys.stdout.flush()
    print(f"failed sections: {failed or 'none'}")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
