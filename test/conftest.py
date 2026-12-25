"""Shared test inputs; development utilities remain ordinary scripts."""

import ctypes
import runpy
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from pillow_wmf import FontFace

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def face():
    """Fresh controlled layout face, with no cache shared between tests."""
    return FontFace.from_path(ROOT / "test/fonts/layout.ttf")


@pytest.fixture
def registered_fonts(monkeypatch):
    """The values of Windows's registry for fonts, those of the machine and those of the user, None for an absent key.

    Drive C: is a disk, Z: a server, and there are no others.
    """
    hives = {"machine": [], "user": []}

    def open_key(hive, name):
        assert name == r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
        if hives[hive] is None:
            raise FileNotFoundError(name)
        return nullcontext(hives[hive])

    winreg = SimpleNamespace(
        HKEY_LOCAL_MACHINE="machine",
        HKEY_CURRENT_USER="user",
        OpenKey=open_key,
        QueryInfoKey=lambda values: (0, len(values), 0),
        EnumValue=lambda values, index: (f"Font {index}", values[index], 1),
    )
    drives = SimpleNamespace(GetDriveTypeW=lambda root: {"C:\\": 3, "Z:\\": 4}.get(root, 1))
    monkeypatch.setitem(sys.modules, "winreg", winreg)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=drives), raising=False)
    return hives


@pytest.fixture
def load_script(monkeypatch):
    scripts = ROOT / "scripts"
    monkeypatch.syspath_prepend(str(scripts))

    def load(name):
        return runpy.run_path(str(scripts / name))

    return load
