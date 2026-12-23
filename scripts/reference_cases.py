"""Filesystem-only reference discovery, shared by Linux preflight and tests.

Each directory containing metafiles (WMF or EMF) has WIDTHxHEIGHT reference
subdirectories. Every active profile requires every local metafile.

The beginning of a metafile's name tells what draws its reference:

* ``emfplus-window-``: GDI+ in a window, on a device context. These are copies of
  those ``emfplus-`` files whose picture is another one there;
* ``emfplus-``: GDI+ on a bitmap of its own. Without a copy for the window the
  reference is for both;
* any other: GDI, which ignores EMF+ records.

With ``version2-`` after the prefix, GDI+ is started as version 2, or else as
version 1.
"""

import argparse
import re
from pathlib import Path


def image_size(value):
    if not re.fullmatch(r"[1-9][0-9]*x[1-9][0-9]*", value):
        raise argparse.ArgumentTypeError("Expected positive WIDTHxHEIGHT, e.g. 257x193")
    return tuple(map(int, value.split("x")))


METAFILE_SUFFIXES = (".wmf", ".emf")
EMF_PLUS_PREFIX, WINDOW_PREFIX, VERSION_2 = "emfplus-", "emfplus-window-", "version2-"


def playback_of(source):
    """The playback mode of pillow_wmf that the reference of a metafile is for."""
    source = Path(source)
    if source.suffix.lower() not in METAFILE_SUFFIXES or not source.name.startswith(EMF_PLUS_PREFIX):
        return "gdi"
    return "gdi+window" if source.name.startswith(WINDOW_PREFIX) else "gdi+"


def uses_gdiplus(source):
    """Whether GDI+, rather than GDI, draws the references of this metafile."""
    return playback_of(source) != "gdi"


def version_of(source):
    """The version that GDI+ is started as for the references of this metafile."""
    name = Path(source).name
    return 2 if name.startswith((EMF_PLUS_PREFIX + VERSION_2, WINDOW_PREFIX + VERSION_2)) else 1


def window_name(name):
    """The name of the copy of an ``emfplus-`` file that is drawn in a window."""
    return WINDOW_PREFIX + name.removeprefix(EMF_PLUS_PREFIX)


def comparisons(pairs):
    """(Metafile, PNG, playback mode) for each pair, and in a window for those without a copy for that."""
    known = {source for source, _ in pairs}
    for source, png in pairs:
        playback = playback_of(source)
        yield source, png, playback
        if playback == "gdi+" and source.with_name(window_name(source.name)) not in known:
            yield source, png, "gdi+window"


def sources(root):
    return sorted(p for p in Path(root).rglob("*") if p.is_file() and p.suffix.lower() in METAFILE_SUFFIXES)


def reference_cases(root, size=None):
    """Yield (metafile, PNG, generation size), including absent expected PNGs."""
    inputs = sources(root)
    groups = {}
    for source in inputs:
        groups.setdefault(source.parent, []).append(source)
    for directory, local_sources in sorted(groups.items()):
        if len({p.stem.casefold() for p in local_sources}) != len(local_sources):
            raise ValueError(f"Ambiguous metafile basenames in {directory}")
        if size is not None:
            profiles = [(directory / f"{size[0]}x{size[1]}", size)]
        else:
            profiles = []
            for child in sorted(directory.iterdir()):
                if child.is_dir() and re.fullmatch(r"[1-9][0-9]*x[1-9][0-9]*", child.name):
                    profiles.append((child, image_size(child.name)))
            if not profiles:
                raise ValueError(f"No size profiles in {directory}; generate references with --size WIDTHxHEIGHT")
        for profile, dimensions in profiles:
            for source in local_sources:
                yield source, profile / f"{source.stem}.png", dimensions


def discover_pairs(root):
    """Require missing references and reject orphan PNGs rather than skip them."""
    pairs = [(source, png) for source, png, _ in reference_cases(root)]
    expected = {png for _, png in pairs}
    orphans = sorted(p for p in Path(root).rglob("*") if p.suffix.lower() == ".png" and p not in expected)
    if orphans:
        raise ValueError(f"PNG without a matching metafile/profile: {orphans[0]}")
    return pairs


def selected_pairs(paths):
    """Resolve selected inputs across all their directory's size profiles."""
    paths = set(paths)
    return sorted({pair for root in {p.parent for p in paths} for pair in discover_pairs(root) if pair[0] in paths})
