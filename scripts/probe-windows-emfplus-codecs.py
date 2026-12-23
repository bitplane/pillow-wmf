"""How Windows decodes the image files that the library refused at first, and what version 2 of GDI+ changes for images.

Sections and their lines:

* ``modules``: version, path and symbol-server key of GDI+ and of the codecs.
* ``codecs``: each file of ``codecs`` in emfplus_image_fixtures.py, drawn
  without a filter, against Pillow's decoding of it: how many pixels differ,
  the largest difference, and the mean difference of red, green and blue.
* ``version2``: the image fixtures drawn by GDI+ started as version 2, in a
  process of its own, against version 1.

The output directory gets the files, the EMFs and the pictures, and those of
version 2 where they differ.
"""

import argparse
import platform
import runpy
import subprocess
import sys
import traceback
from io import BytesIO
from pathlib import Path

import emfplus_image_fixtures as fixtures
import windows_wmf_render as native
from PIL import Image, ImageChops, ImageStat

SIZE = 128, 128


def attempt(source, **options):
    """A picture, or the error that stopped it."""
    try:
        return native.render_emf_plus(source, *SIZE, **options)
    except (OSError, RuntimeError) as error:
        return str(error)


def background():
    """What a picture shows where its image is transparent or missing."""
    return attempt(fixtures.Sheet().finished().to_bytes())


def difference(expected, actual):
    channels = ImageChops.difference(expected.convert("RGB"), actual.convert("RGB"))
    count = sum(any(pixel) for pixel in channels.get_flattened_data())
    if not count:
        return "same"
    pairs = zip(ImageStat.Stat(actual.convert("RGB")).sum, ImageStat.Stat(expected.convert("RGB")).sum, strict=True)
    means = " ".join(f"{(after - before) / (expected.width * expected.height):+.3f}" for before, after in pairs)
    return f"pixels={count} max={max(high for _, high in channels.getextrema())} mean={means}"


class Probe:
    def __init__(self, output):
        self.output = output
        self.identity = runpy.run_path(str(Path(__file__).with_name("probe-windows-module-ids.py")))["identity"]

    def path(self, folder, name):
        path = self.output / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def modules(self):
        # The codecs load with the first image file.
        attempt(next(fixtures.codec_pictures())[1])
        print(f"platform {platform.platform()}")
        for name in ("gdiplus", "windowscodecs"):
            try:
                path = native.loaded_path(name)
                print(f"module {path} {self.identity(Path(path))}")
            except OSError as error:
                print(f"module {name}: {error}")

    def codecs(self):
        empty = background()
        for name, source, data, (left, top) in fixtures.codec_pictures():
            self.path("files", f"{name}.{name.split('-')[0]}").write_bytes(data)
            self.path("emf", f"{name}.emf").write_bytes(source)
            picture = attempt(source)
            if isinstance(picture, str):
                print(f"codec {name} [{picture}]")
                continue
            picture.save(self.path("png", f"{name}.png"))
            expected = empty.convert("RGBA")
            try:
                with Image.open(BytesIO(data)) as image:
                    expected.alpha_composite(image.convert("RGBA"), (left, top))
                    size = image.size
            except (OSError, SyntaxError) as error:
                print(f"codec {name} pillow=[{error}] drawn={difference(empty, picture) != 'same'}")
                continue
            box = left, top, left + size[0], top + size[1]
            print(f"codec {name} {size} {difference(picture.crop(box), expected.crop(box))}")

    def version2(self):
        sources = {name: metafile.to_bytes() for name, metafile in fixtures.cases()}
        for name, source in sources.items():
            self.path("version2", f"{name}.emf").write_bytes(source)
        command = (sys.executable, __file__, "--version2", str(self.output / "version2"))
        result = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=240)
        print(f"version2 exit={result.returncode} {result.stdout.strip()} {result.stderr.strip()[:500]}")
        for name, source in sources.items():
            picture, path = attempt(source), self.output / "version2" / f"{name}.png"
            if isinstance(picture, str) or not path.is_file():
                print(f"version2 {name} [{picture if isinstance(picture, str) else 'missing'}]")
                continue
            with Image.open(path) as other:
                print(f"version2 {name} {difference(picture, other)}")


def render_version2(folder):
    for path in sorted(Path(folder).glob("*.emf")):
        picture = attempt(path.read_bytes(), version=2)
        if isinstance(picture, str):
            print(f"{path.stem}: {picture}")
        else:
            picture.save(path.with_suffix(".png"))


SECTIONS = ("modules", "codecs", "version2")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("emfplus-codecs"))
    parser.add_argument("--version2", metavar="FOLDER", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.version2:
        render_version2(args.version2)
        return 0
    probe = Probe(args.output.resolve())
    failed = []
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
