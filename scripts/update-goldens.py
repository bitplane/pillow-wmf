"""Render WMF and EMF fixtures missing a Windows reference image.

Fixtures with EMF+ text come last, in a process of their own: their fonts are
installed for the user while it runs, and GDI would find them as well. See
emfplus_fonts.py. So do those that GDI+ draws as version 2, whose settings
last as long as the process.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from reference_cases import image_size, playback_of, reference_cases, uses_gdiplus, version_of

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "test" / "compatibility"


def with_emf_plus_text(source: Path) -> bool:
    """Whether GDI+ draws the fixture with fonts that it looks up itself."""
    if source.suffix.lower() != ".emf" or not uses_gdiplus(source):
        return False
    from emfplus_fonts import metafile_families

    return bool(metafile_families(source.read_bytes()))


def target_of(source: Path) -> dict:
    """What GDI+ draws the fixture on, if it is not its own bitmap."""
    return {"window": True} if playback_of(source) == "gdi+window" else {}


def save(image, png: Path) -> None:
    png.parent.mkdir(parents=True, exist_ok=True)
    image.save(png, format="PNG")
    print(f"rendered: {png}", flush=True)


def names_font(source: bytes, paths) -> bool:
    """Whether a metafile names a family of these font files, level or for vertical text."""
    from emfplus_fonts import font_family

    names = [font_family(path) for path in paths]
    return any(f"{name}\0".encode(code) in source for name in names for code in ("utf-16-le", "latin-1"))


@contextmanager
def links_of(cases, fonts):
    """The links that GDI needs for these fixtures, while the context lasts."""
    from emfplus_fonts import font_family, linked_fonts
    from kerning_font import LINKS
    from windows_wmf_render import gdi_links

    bases = [path for path in fonts if path.suffix != ".fon" and font_family(path) in LINKS]
    needed = [path for path in bases if any(names_font(source.read_bytes(), [path]) for source, _, _ in cases)]
    links, _ = linked_fonts(fonts, needed, LINKS)
    if not links:
        yield
        return
    with gdi_links(links, fonts):
        yield


def render_emf_plus_text(cases, fonts, broken=()) -> None:
    from emfplus_fonts import fonts_for, installed_fonts, linked_fonts, required_families, system_links
    from kerning_font import LINKS
    from windows_wmf_render import private_fonts, render_emf_plus

    sources = {fixture: fixture.read_bytes() for fixture, _, _ in cases}
    # GDI+ finds the broken faces that a fixture names too, which GDI may not load.
    needed = fonts_for(sources.values(), [*fonts, *broken])
    links, linked = linked_fonts(fonts, needed, LINKS)
    with system_links(links), installed_fonts([*needed, *linked]) as available, private_fonts(fonts):
        for fixture, png, size in cases:
            source = sources[fixture]
            families = required_families(source, available)
            save(render_emf_plus(source, *size, families=families, **target_of(fixture)), png)


def render_version_2(cases) -> None:
    from windows_wmf_render import render_emf_plus, render_wmf_plus

    for fixture, png, size in cases:
        if with_emf_plus_text(fixture):
            raise ValueError(f"{fixture.name}: the fonts of EMF+ text are only installed for version 1")
        draw = render_emf_plus if fixture.suffix.lower() == ".emf" else render_wmf_plus
        save(draw(fixture.read_bytes(), *size, version=2, **target_of(fixture)), png)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=FIXTURES)
    parser.add_argument("--size", type=image_size, help="Create a WIDTHxHEIGHT reference directory")
    parser.add_argument("--check", action="store_true", help="Linux-safe missing-reference preflight")
    parser.add_argument("--emf-plus-text", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--version-2", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    cases = list(reference_cases(args.root, args.size))
    if not cases:
        parser.error("No metafile fixtures found")
    missing = [(source, png, size) for source, png, size in cases if not png.is_file()]
    if args.check:
        print(f"{len(missing)} missing Windows reference images")
        if output := os.environ.get("GITHUB_OUTPUT"):
            with open(output, "a", encoding="utf-8") as stream:
                stream.write(f"missing={str(bool(missing)).lower()}\n")
        return 0
    if os.name != "nt":
        raise SystemExit("Native reference rendering requires Windows")
    version_2 = [case for case in missing if version_of(case[0]) == 2]
    if args.version_2:
        render_version_2(version_2)
        return 0
    from windows_wmf_render import private_fonts, render_emf, render_emf_plus, render_wmf, render_wmf_plus

    fonts = [path for suffix in ("ttf", "otf", "fon") for path in sorted((ROOT / "test/fonts").glob(f"*.{suffix}"))]
    fonts.append(ROOT / "src/pillow_wmf/fonts/liberation/LiberationSans-Regular.ttf")  # One with instructions.
    # Fonts with broken tables, which Windows may refuse.
    broken = sorted((ROOT / "test/fonts/broken").glob("*.ttf"))
    text = [case for case in missing if case not in version_2 and with_emf_plus_text(case[0])]
    if args.emf_plus_text:
        render_emf_plus_text(text, fonts, broken)
        return 0
    refused = []
    with private_fonts(fonts, broken, refused):
        for path in refused:
            print(f"::warning::Windows loads no font from {path.name}: the pictures that name it are left out")
        own = [case for case in missing if case not in (*text, *version_2)]
        with links_of(own, fonts):
            for fixture, png, size in own:
                if names_font(fixture.read_bytes(), refused):
                    print(f"left out: {fixture.name}", flush=True)
                    continue
                enhanced = fixture.suffix.lower() == ".emf"
                if uses_gdiplus(fixture):
                    draw = render_emf_plus if enhanced else render_wmf_plus
                    image = draw(fixture.read_bytes(), *size, **target_of(fixture))
                elif enhanced:
                    image = render_emf(fixture.read_bytes(), *size)
                else:
                    image = render_wmf(fixture.read_bytes(), *size, require_success=False)
                save(image, png)
    for option, separate in (("--emf-plus-text", text), ("--version-2", version_2)):
        if not separate:
            continue
        command = [sys.executable, __file__, option, "--root", str(args.root)]
        if args.size:
            command += ["--size", "{}x{}".format(*args.size)]
        subprocess.run(command, check=True)
    updated = sum(png.is_file() for _, png, _ in missing)
    print(f"Updated {updated} of {len(cases)} reference images")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
