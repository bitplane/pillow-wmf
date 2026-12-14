"""The GDI+ reference renderer and its probe against a stub of the flat API.

The stub is made of C callbacks with the declared signatures, so ctypes
converts every argument as it does on Windows. It tests ownership, order and
error handling, not what GDI+ draws.
"""

import ctypes
import runpy
from pathlib import Path
from types import SimpleNamespace

import emfplus_probe_cases
import pytest
import windows_wmf_render as native

from pillow_wmf import emf, emfplus
from pillow_wmf.emfplus.validation import file_header

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
WIDTH, HEIGHT = 3, 2
# What deletes the handles that a function returns.
DELETED_BY = {
    "GdipCreateMetafileFromEmf": "GdipDisposeImage",
    "GdipCreateMetafileFromFile": "GdipDisposeImage",
    "GdipCreateBitmapFromScan0": "GdipDisposeImage",
    "GdipGetImageGraphicsContext": "GdipDeleteGraphics",
    "GdipCreateFontFamilyFromName": "GdipDeleteFontFamily",
    "GdipCreateFont": "GdipDeleteFont",
    "GdipCreateSolidFill": "GdipDeleteBrush",
}


class StubWindows:
    """gdi32 and gdiplus, recording (function, arguments). ``failing`` maps a function to its status."""

    def __init__(self, api, pixel=b"\x10\x20\x30\xff"):
        self.api, self.pixel = api, pixel
        self.calls, self.failing, self.alive, self.kept, self.violations = [], {}, {}, [], []
        self.family = "Family".ljust(31, "\0")
        self.next_handle = 0x1_0000_0000  # Beyond 32 bits, as handles of a 64-bit process are.

    def names(self):
        return [name for name, _ in self.calls]

    def arguments(self, name):
        return [args for called, args in self.calls if called == name]

    def load(self, module, use_last_error=False):
        return SimpleNamespace(**{name: self.function(name, *types) for name, types in self.signatures(module).items()})

    def signatures(self, module):
        if module == "gdi32":
            return {
                "SetEnhMetaFileBits": (native.HANDLE, native.UINT, native.HANDLE),
                "DeleteEnhMetaFile": (native.INT, native.HANDLE),
            }
        assert module == "gdiplus"
        functions = {name: (native.INT, *types) for name, types in self.api.items()}
        return functions | {"GdiplusShutdown": (None, ctypes.c_size_t)}

    def create(self, name):
        self.next_handle += 8
        self.alive[self.next_handle] = name
        return self.next_handle

    def function(self, name, result, *types):
        def call(*args):
            shown = [ctypes.string_at(args[1], args[0])] if name == "SetEnhMetaFileBits" else args
            self.calls.append((name, tuple(shown)))
            # A failing function that deletes or ends something still counts as called for it.
            if name in self.failing and not name.startswith(("GdipDelete", "GdipDispose", "DeleteEnh")):
                return self.failing[name]
            try:
                returned = self.run(name, args) or 0
            except Exception as error:  # ctypes would only print it.
                self.violations.append(f"{name}: {error!r}")
                return 0
            return self.failing.get(name, returned)

        # Nothing else keeps the callback alive while its C function is in use.
        self.kept.append(ctypes.CFUNCTYPE(result, *types)(call))
        return self.kept[-1]

    def run(self, name, args):
        if name == "SetEnhMetaFileBits":
            return self.create(name)
        if name == "GdiplusStartup":
            token, options, output = args
            self.startup = options[0].version, options[0].suppress_background_thread, output
            token[0] = 77
        elif name == "GdipGetFamilyName":
            ctypes.memmove(args[1], ctypes.create_unicode_buffer(self.family), 64)
        elif name == "GdipGetMetafileHeaderFromMetafile":
            ctypes.memset(args[1], 0, 140)
        elif name in DELETED_BY:
            if name == "GdipCreateMetafileFromFile":
                self.file = Path(args[0])
                self.loaded = self.file.name, self.file.read_bytes()
            args[-1][0] = self.create(name)
        elif name == "GdipNewPrivateFontCollection":
            args[0][0] = self.create(name)
        elif name == "GdipDeletePrivateFontCollection":
            assert self.alive.pop(args[0][0]) == "GdipNewPrivateFontCollection"
        elif name == "DeleteEnhMetaFile":
            assert "GdipCreateMetafileFromEmf" not in self.alive.values()
            assert self.alive.pop(args[0]) == "SetEnhMetaFileBits"
            return 1
        elif name in DELETED_BY.values():
            assert DELETED_BY[self.alive.pop(args[0])] == name
        elif name == "GdipBitmapLockBits":
            width, height = self.arguments("GdipCreateBitmapFromScan0")[-1][:2]
            buffer = ctypes.create_string_buffer(self.pixel * (width * height))
            self.kept.append(buffer)
            data = args[-1][0]
            data.width, data.height, data.stride = width, height, 4 * width
            data.scan0 = ctypes.addressof(buffer)
        elif name == "GdiplusShutdown":
            assert args == (77,)
            assert not self.alive


@pytest.fixture
def windows(monkeypatch):
    stub = StubWindows(dict(native.GDIPLUS_API))
    monkeypatch.setattr(native, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(ctypes, "WinDLL", stub.load, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 123, raising=False)
    yield stub
    assert not stub.violations


CALLS = [
    "GdiplusStartup",
    "SetEnhMetaFileBits",
    "GdipCreateMetafileFromEmf",
    "GdipCreateBitmapFromScan0",
    "GdipBitmapSetResolution",
    "GdipGetImageGraphicsContext",
    "GdipGraphicsClear",
    "GdipDrawImageRectI",
    "GdipDeleteGraphics",
    "GdipBitmapLockBits",
    "GdipBitmapUnlockBits",
    "GdipDisposeImage",
    "GdipDisposeImage",
    "DeleteEnhMetaFile",
    "GdiplusShutdown",
]


def test_reference_is_drawn_as_dotnet_draws_a_metafile(windows):
    image = native.render_emf_plus(b"metafile", WIDTH, HEIGHT)
    assert image.mode == "RGB" and image.size == (WIDTH, HEIGHT)
    assert image.tobytes() == b"\x30\x20\x10" * 6  # BGRA in memory.
    assert windows.names() == CALLS
    assert not windows.alive
    assert windows.startup == (1, 0, None)
    assert windows.arguments("SetEnhMetaFileBits") == [(b"metafile",)]
    ((_, owned, _),) = windows.arguments("GdipCreateMetafileFromEmf")
    assert owned == 0
    ((*size, stride, pixel_format, scan0, _),) = windows.arguments("GdipCreateBitmapFromScan0")
    assert (size, stride, pixel_format, scan0) == ([WIDTH, HEIGHT], 0, 0x26200A, None)
    ((bitmap, *dpi),) = windows.arguments("GdipBitmapSetResolution")
    assert dpi == [96.0, 96.0]
    ((graphics, color),) = windows.arguments("GdipGraphicsClear")
    assert color == 0xFFFFFFFF
    ((target, metafile, *rectangle),) = windows.arguments("GdipDrawImageRectI")
    assert target == graphics and rectangle == [0, 0, WIDTH, HEIGHT]
    assert windows.arguments("GdipDisposeImage") == [(bitmap,), (metafile,)]
    ((locked, rectangle, mode, pixel_format, _),) = windows.arguments("GdipBitmapLockBits")
    assert (locked, rectangle, mode, pixel_format) == (bitmap, None, 1, 0x26200A)


@pytest.mark.parametrize("failure", [name for name in dict.fromkeys(CALLS) if name != "GdiplusShutdown"])
def test_every_failure_is_reported_and_everything_is_released(windows, failure):
    # The two GDI functions return zero for failure, and those of GDI+ a status.
    windows.failing[failure] = 2 if failure.startswith("Gdi") else 0
    with pytest.raises(OSError, match=failure):
        native.render_emf_plus(b"metafile", WIDTH, HEIGHT)
    assert not windows.alive
    names = windows.names()
    assert names.count("GdiplusShutdown") == (failure != "GdiplusStartup")
    if failure != "GdiplusStartup":
        assert names[-1] == "GdiplusShutdown"
    assert names.count("GdipBitmapUnlockBits") == (
        failure in ("GdipBitmapUnlockBits", "GdipDisposeImage", "DeleteEnhMetaFile")
    )


def test_a_failure_names_its_status_and_the_windows_error(windows):
    windows.failing["GdipDrawImageRectI"] = 7
    with pytest.raises(native.GdiplusError, match=r"GdipDrawImageRectI .* status 7 \(Windows error 123\)") as caught:
        native.render_emf_plus(b"metafile", WIDTH, HEIGHT)
    assert caught.value.status == 7


def test_a_picture_that_is_not_opaque_keeps_its_alpha(windows):
    windows.pixel = b"\x10\x20\x30\x80"
    image = native.render_emf_plus(b"metafile", WIDTH, HEIGHT)
    assert image.mode == "RGBA" and image.getpixel((0, 0)) == (0x30, 0x20, 0x10, 0x80)


def test_a_wmf_is_loaded_from_a_file_as_dotnet_loads_it(windows):
    image = native.render_wmf_plus(b"drawing", WIDTH, HEIGHT)
    assert image.size == (WIDTH, HEIGHT)
    # GDI+ goes by the suffix first. The file is gone afterwards, and so is everything else.
    assert windows.loaded == ("drawing.wmf", b"drawing")
    assert not windows.file.exists() and not windows.alive
    calls = [name for name in CALLS if "EnhMetaFile" not in name and name != "GdipCreateMetafileFromEmf"]
    assert windows.names() == [calls[0], "GdipCreateMetafileFromFile", *calls[1:]]
    windows.failing["GdipCreateMetafileFromFile"] = 1
    with pytest.raises(native.GdiplusError, match="GdipCreateMetafileFromFile"):
        native.render_wmf_plus(b"drawing", WIDTH, HEIGHT)


def test_fonts_are_checked_before_drawing(windows):
    native.render_emf_plus(b"metafile", WIDTH, HEIGHT, families=["Family"])
    names = windows.names()
    assert names.index("GdipGetFamilyName") < names.index("GdipDrawImageRectI") and not windows.alive
    windows.calls.clear()
    with pytest.raises(RuntimeError, match="'Family' for 'Another'"):
        native.render_emf_plus(b"metafile", WIDTH, HEIGHT, families=["Another"])
    windows.failing["GdipCreateFontFamilyFromName"] = 14
    with pytest.raises(native.GdiplusError, match="status 14"):
        native.render_emf_plus(b"metafile", WIDTH, HEIGHT, families=["Family"])
    assert "GdipDrawImageRectI" not in windows.names() and not windows.alive


def test_structures_have_their_native_layout():
    # Offsets in a 64-bit process.
    startup, data = native.GdiplusStartupInput, native.GdiplusBitmapData
    assert [getattr(startup, name).offset for name, _ in startup._fields_] == [0, 8, 16, 20, 24]
    assert [getattr(data, name).offset for name, _ in data._fields_] == [0, 4, 8, 12, 16, 24]
    assert ctypes.sizeof(data) == 32


def test_invalid_requests_never_reach_gdiplus(windows):
    for source, width, height in ((b"", 1, 1), (b"metafile", 0, 1), (b"metafile", 1, -1)):
        with pytest.raises(ValueError):
            native.render_emf_plus(source, width, height)
    assert not windows.calls


def probe_pictures():
    yield from emfplus_probe_cases.targets()
    yield from emfplus_probe_cases.paths()
    yield from emfplus_probe_cases.duals()
    yield from ((name, source) for name, source, *_ in emfplus_probe_cases.placements())


def test_probe_pictures_are_valid_and_distinct():
    pictures = list(probe_pictures())
    assert len({name for name, _ in pictures}) == len(pictures)
    for name, source in pictures:
        metafile = emf.Metafile.from_bytes(source)
        assert metafile.to_bytes() == source
        assert file_header(metafile) is not None, name
        for _, payload in emfplus.payloads(metafile):
            assert payload.valid
            assert emfplus.Payload(payload.records).to_bytes() == payload.to_bytes()


def test_probe_paths_decode_alike():
    """The encodings of a path that GDI+ should read have the points and types of its control."""
    decoded = {}
    for name, source in emfplus_probe_cases.paths():
        records = [r for _, p in emfplus.payloads(emf.Metafile.from_bytes(source)) for r in p.records]
        path = next(r for r in records if isinstance(r, emfplus.system.Object)).decode()
        shape, encoding = name.split("-", 1)
        if encoding not in ("relative-unpadded", "published-runs"):
            decoded.setdefault(shape, set()).add((path.points.coordinates, path.types.values))
    assert {shape: len(variants) for shape, variants in decoded.items()} == {"shape": 1, "ring": 1}


def test_probe_runs_every_section(windows, monkeypatch, tmp_path, capsys):
    script = runpy.run_path(str(SCRIPTS / "probe-windows-emfplus-reference.py"))
    windows.api |= script["API"]
    probe = script["Probe"](tmp_path)
    probe.identity = lambda path: "identity"
    commands = []

    def run(command, **options):
        if command[0] != "uname":  # From platform.platform().
            commands.append(command)
        return SimpleNamespace(returncode=0, stdout="done", stderr="")

    for name, value in {
        "loaded_path": lambda name: f"{name}.dll",
        "module_versions": lambda names: dict.fromkeys(names, "1.0"),
    }.items():
        monkeypatch.setattr(native, name, value)
    monkeypatch.setattr(native, "render_emf", native.render_emf_plus)
    monkeypatch.setattr(script["subprocess"], "run", run)
    monkeypatch.setattr(script["shutil"], "which", lambda shell: shell)
    for section in script["SECTIONS"]:
        getattr(probe, section)()
    output = capsys.readouterr().out
    assert not windows.alive
    assert "target fills mode=RGB pargb=same" in output
    assert "path shape-relative box=None control=same" in output
    assert "font layout.ttf family='Pillow WMF Test' found=True" in output
    assert "callers fills version2=[missing]" in output
    assert len(commands) == 4  # The fonts' child, version 2 and both shells.
    assert (tmp_path / "png/fills.png").is_file() and (tmp_path / "emf/path-ring-runs.emf").is_file()
