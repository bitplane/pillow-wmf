"""Play a few public corpus files through the reference harness and report where their glyphs land.

The files come from govdocs.tar.gz of the public bitplane/wmf-test-data v2
release, fetched at run time and checked against a known SHA-256. Only the
named members are extracted, to a temporary directory; nothing from the corpus
belongs in this repository. Each file plays through ``render_wmf`` at 128 by
128, as references do. Before each text record, playing the records one at a
time on the same surface, the probe reports the DC's mapping and the selected
font's widths and extents; after playback, the ink column spans in each run's
band and the pen of each glyph that its black box origin implies.
"""

import argparse
import ctypes
import hashlib
import platform
import struct
import tarfile
import tempfile
import urllib.request
from ctypes import wintypes
from pathlib import Path

from windows_wmf_render import bind, check, reference_surface, render_wmf

ARCHIVE = "https://github.com/bitplane/wmf-test-data/releases/download/v2/govdocs.tar.gz"
SHA256 = "f164feb1fe358e429474b5981d6a418fd90039d7f4719d8cf0456718b5c85c2e"
FILES = (
    "govdocs/090/090099-169.wmf",
    "govdocs/064/064922-15.wmf",
    "govdocs/066/066103-30.wmf",
    "govdocs/020/020029-11.wmf",
)
SIZE = (128, 128)
TEXTOUT, EXTTEXTOUT = 0x0521, 0x0A32


class TextMetrics(ctypes.Structure):
    _fields_ = [
        (name, wintypes.LONG)
        for name in (
            "height",
            "ascent",
            "descent",
            "internal_leading",
            "external_leading",
            "average_width",
            "maximum_width",
            "weight",
            "overhang",
            "aspect_x",
            "aspect_y",
        )
    ] + [("rest", ctypes.c_ubyte * 16)]


class GlyphMetrics(ctypes.Structure):
    _fields_ = [
        ("width", wintypes.UINT),
        ("height", wintypes.UINT),
        ("origin", wintypes.POINT),
        ("advance_x", ctypes.c_short),
        ("advance_y", ctypes.c_short),
    ]


def fetch(directory):
    """The named members of the checked archive, extracted under ``directory``."""
    archive = directory / "govdocs.tar.gz"
    with urllib.request.urlopen(ARCHIVE, timeout=300) as response:  # noqa: S310 -- a fixed https URL
        archive.write_bytes(response.read())
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest != SHA256:
        raise RuntimeError(f"Unexpected corpus archive: {digest}")
    with tarfile.open(archive) as bundle:
        for name in FILES:
            member = bundle.getmember(name)
            target = directory / Path(name).name
            target.write_bytes(bundle.extractfile(member).read())
    archive.unlink()
    return [directory / Path(name).name for name in FILES]


def text_record(record):
    """(x, y, options, text) of a TextOut or ExtTextOut record at ``record``, or None."""
    size = ctypes.c_uint32.from_address(record).value * 2
    data = ctypes.string_at(record, size)
    function = struct.unpack_from("<H", data, 4)[0]
    if function == TEXTOUT:
        (count,) = struct.unpack_from("<h", data, 6)
        text = data[8 : 8 + count]
        y, x = struct.unpack_from("<hh", data, 8 + count + (count & 1))
        return x, y, 0, text
    if function == EXTTEXTOUT:
        y, x, count, options = struct.unpack_from("<hhhH", data, 6)
        start = 14 + (8 if options & 6 else 0)
        return x, y, options, data[start : start + count]
    return None


def observe(source):
    """The mapping, font and widths before each text record, played one record at a time."""
    runs = []
    with reference_surface(*SIZE) as (gdi, dc, _):
        ptr = ctypes.c_void_p
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_int, ptr, ptr, ptr, ctypes.c_int, ctypes.c_ssize_t)
        enum = bind(gdi, "EnumMetaFile", wintypes.BOOL, ptr, ptr, callback_type, ctypes.c_ssize_t)
        play = bind(gdi, "PlayMetaFileRecord", wintypes.BOOL, ptr, ptr, ptr, ctypes.c_uint)
        set_bits = bind(gdi, "SetMetaFileBitsEx", ptr, wintypes.UINT, ptr)
        delete = bind(gdi, "DeleteMetaFile", wintypes.BOOL, ptr)
        point_type = ctypes.POINTER(wintypes.POINT)
        size_type = ctypes.POINTER(wintypes.SIZE)
        map_mode = bind(gdi, "GetMapMode", ctypes.c_int, ptr)
        graphics_mode = bind(gdi, "GetGraphicsMode", ctypes.c_int, ptr)
        align = bind(gdi, "GetTextAlign", wintypes.UINT, ptr)
        window_origin = bind(gdi, "GetWindowOrgEx", wintypes.BOOL, ptr, point_type)
        window_extent = bind(gdi, "GetWindowExtEx", wintypes.BOOL, ptr, size_type)
        viewport_origin = bind(gdi, "GetViewportOrgEx", wintypes.BOOL, ptr, point_type)
        viewport_extent = bind(gdi, "GetViewportExtEx", wintypes.BOOL, ptr, size_type)
        to_device = bind(gdi, "LPtoDP", wintypes.BOOL, ptr, point_type, ctypes.c_int)
        face = bind(gdi, "GetTextFaceW", ctypes.c_int, ptr, ctypes.c_int, ctypes.c_wchar_p)
        metrics = bind(gdi, "GetTextMetricsW", wintypes.BOOL, ptr, ctypes.POINTER(TextMetrics))
        char_width = bind(gdi, "GetCharWidth32A", wintypes.BOOL, ptr, wintypes.UINT, wintypes.UINT, ptr)
        extent_ex = bind(
            gdi, "GetTextExtentExPointA", wintypes.BOOL, ptr, ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ptr, ptr, ptr
        )
        glyph_metrics = bind(
            gdi, "GetGlyphOutlineA", wintypes.DWORD, ptr, wintypes.UINT, wintypes.UINT, ptr, wintypes.DWORD, ptr, ptr
        )
        identity = ctypes.create_string_buffer(struct.pack("<HhHhHhHh", 0, 1, 0, 0, 0, 0, 0, 1))
        errors = []

        @callback_type
        def callback(hdc, handles, record, count, _):
            try:
                found = text_record(record)
                if found is not None:
                    x, y, options, text = found
                    origin, extent = wintypes.POINT(), wintypes.SIZE()
                    view_origin, view_extent = wintypes.POINT(), wintypes.SIZE()
                    check(window_origin(hdc, ctypes.byref(origin)), "GetWindowOrgEx")
                    check(window_extent(hdc, ctypes.byref(extent)), "GetWindowExtEx")
                    check(viewport_origin(hdc, ctypes.byref(view_origin)), "GetViewportOrgEx")
                    check(viewport_extent(hdc, ctypes.byref(view_extent)), "GetViewportExtEx")
                    point = wintypes.POINT(x, y)
                    check(to_device(hdc, ctypes.byref(point), 1), "LPtoDP")
                    selected = ctypes.create_unicode_buffer(64)
                    check(face(hdc, len(selected), selected), "GetTextFaceW")
                    value = TextMetrics()
                    check(metrics(hdc, ctypes.byref(value)), "GetTextMetricsW")
                    widths, origins, advances = [], [], []
                    for byte in text:
                        width = ctypes.c_int()
                        check(char_width(hdc, byte, byte, ctypes.byref(width)), "GetCharWidth32A")
                        widths.append(width.value)
                        glyph = GlyphMetrics()
                        if glyph_metrics(hdc, byte, 0, ctypes.byref(glyph), 0, None, identity) == 0xFFFFFFFF:
                            raise OSError("GetGlyphOutlineA failed")
                        origins.append(glyph.origin.x)
                        advances.append(glyph.advance_x)
                    prefixes = (ctypes.c_int * max(1, len(text)))()
                    total = wintypes.SIZE()
                    check(
                        extent_ex(hdc, text, len(text), 0x7FFFFFFF, None, prefixes, ctypes.byref(total)),
                        "GetTextExtentExPointA",
                    )
                    run = {
                        "text": text,
                        "logical": (x, y),
                        "options": options,
                        "device": (point.x, point.y),
                        "map_mode": map_mode(hdc),
                        "graphics_mode": graphics_mode(hdc),
                        "align": align(hdc),
                        "window": ((origin.x, origin.y), (extent.cx, extent.cy)),
                        "viewport": ((view_origin.x, view_origin.y), (view_extent.cx, view_extent.cy)),
                        "face": selected.value,
                        "height": value.height,
                        "ascent": value.ascent,
                        "descent": value.descent,
                        "char_widths": widths,
                        "logical_prefixes": list(prefixes)[: len(text)],
                        "device_advances": advances,
                        "black_box_origins": origins,
                    }
                    runs.append(run)
                check(play(hdc, handles, record, count), "PlayMetaFileRecord")
                return 1
            except Exception as error:  # noqa: BLE001 -- cannot raise across a ctypes callback
                errors.append(error)
                return 0

        buffer = ctypes.create_string_buffer(source)
        metafile = check(set_bits(len(source), buffer), "SetMetaFileBitsEx")
        try:
            result = enum(dc, metafile, callback, 0)
            if errors:
                raise errors[0]
            check(result, "EnumMetaFile")
        finally:
            delete(metafile)
    return runs


def ink_spans(image, top, bottom):
    """The column spans with any non-white pixel between rows ``top`` and ``bottom``."""
    columns = [
        any(image.getpixel((x, y)) != (255, 255, 255) for y in range(max(0, top), min(image.height, bottom)))
        for x in range(image.width)
    ]
    spans, x = [], 0
    while x < len(columns):
        if columns[x]:
            start = x
            while x < len(columns) and columns[x]:
                x += 1
            spans.append((start, x - 1))
        else:
            x += 1
    return spans


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    print(f"Windows: {platform.platform()}", flush=True)
    with tempfile.TemporaryDirectory() as directory:
        for path in fetch(Path(directory)):
            source = path.read_bytes()
            print(f"\n[{path.name}] placeable={source[:4] == bytes.fromhex('d7cdc69a')}", flush=True)
            if source[:4] == bytes.fromhex("d7cdc69a"):
                print(f"placeable bounds={struct.unpack_from('<hhhhH', source, 6)}", flush=True)
            runs = observe(source[22:] if source[:4] == bytes.fromhex("d7cdc69a") else source)
            image = render_wmf(source, *SIZE, require_success=False).convert("RGB")
            image.save(args.output / f"{path.stem}.png")
            for run in runs:
                print({key: value for key, value in run.items()}, flush=True)
                # The band of the run's cell on the device, by the viewport's share of the window.
                (_, (_, wy)), (_, (_, vy)) = run["window"], run["viewport"]
                scale = abs(vy / wy) if wy else 1
                vertical = run["align"] & 24
                baseline = run["device"][1] + {0: round(run["ascent"] * scale), 8: -round(run["descent"] * scale)}.get(
                    vertical, 0
                )
                top, bottom = baseline - round(run["ascent"] * scale), baseline + round(run["descent"] * scale)
                print(f"  band rows {top}..{bottom} ink columns {ink_spans(image, top, bottom)}", flush=True)


if __name__ == "__main__":
    main()
