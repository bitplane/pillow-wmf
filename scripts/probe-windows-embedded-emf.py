"""Native use of an enhanced metafile embedded in WMF comments.

Each case of ``embedded_emf_cases.py`` (a red WMF square, a blue embedded EMF
ellipse) is rendered at a non-default size two ways:

* ``wmf``: SetMetaFileBitsEx and PlayMetaFile into the reference surface;
* ``set-win``: SetWinMetaFileBits, then PlayEnhMetaFile fitted to the canvas.

For ``set-win`` the probe reports whether the returned EMF is byte-identical
to the embedded one, or else its frame and record types. Then the same EMF is
converted natively with GetWinMetaFileBits, and the result's comment layout
and word sum are reported and rendered the same two ways. Lines:

    case NAME api=API loaded=L played=P red=N blue=N other=N blue_box=BOX
    set-win NAME embedded=True|False size=S frame=F types=T
    native records=N comments=(I,...) words_sum=S checksum_word=C

PNGs and the native WMF are written to the output directory.
"""

import argparse
import ctypes
import platform
import struct
from ctypes import wintypes
from pathlib import Path

from embedded_emf_cases import SIZE, cases, emf
from PIL import Image
from windows_wmf_render import bind, module_versions, reference_surface

WIDTH, HEIGHT = 96, 48
MM_ANISOTROPIC = 8


def summary(image):
    counts = {"red": 0, "blue": 0, "other": 0}
    blue = []
    for index, pixel in enumerate(image.getdata()):
        if pixel == (255, 0, 0):
            counts["red"] += 1
        elif pixel == (0, 0, 255):
            counts["blue"] += 1
            blue.append(index)
        elif pixel != (255, 255, 255):
            counts["other"] += 1
    box = None
    if blue:
        xs, ys = [i % WIDTH for i in blue], [i // WIDTH for i in blue]
        box = (min(xs), min(ys), max(xs), max(ys))
    return counts, box


def records(data):
    position, kinds = 0, []
    while position + 8 <= len(data):
        kind, size = struct.unpack_from("<II", data, position)
        kinds.append(kind)
        if size < 8:
            break
        position += size
    return kinds


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("embedded-emf"))
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    print(f"Windows embedded EMF probe: {platform.platform()}")
    print(f"Module versions: {module_versions()}")
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    ptr = ctypes.c_void_p
    uint = wintypes.UINT
    set_bits = bind(gdi, "SetMetaFileBitsEx", ptr, uint, ptr)
    delete_meta = bind(gdi, "DeleteMetaFile", wintypes.BOOL, ptr)
    play_meta = bind(gdi, "PlayMetaFile", wintypes.BOOL, ptr, ptr)
    set_win = bind(gdi, "SetWinMetaFileBits", ptr, uint, ptr, ptr, ptr)
    set_enh = bind(gdi, "SetEnhMetaFileBits", ptr, uint, ptr)
    get_enh = bind(gdi, "GetEnhMetaFileBits", uint, ptr, uint, ptr)
    get_win = bind(gdi, "GetWinMetaFileBits", uint, ptr, uint, ptr, ctypes.c_int, ptr)
    delete_enh = bind(gdi, "DeleteEnhMetaFile", wintypes.BOOL, ptr)
    play_enh = bind(gdi, "PlayEnhMetaFile", wintypes.BOOL, ptr, ptr, ctypes.POINTER(wintypes.RECT))

    def enhanced_bytes(handle):
        size = get_enh(handle, 0, None)
        buffer = ctypes.create_string_buffer(size)
        get_enh(handle, size, buffer)
        return buffer.raw

    def render(name, source, api, expected):
        with reference_surface(WIDTH, HEIGHT) as (_, dc, bits):
            buffer = ctypes.create_string_buffer(source)
            if api == "wmf":
                handle = set_bits(len(source), buffer)
                played = bool(play_meta(dc, handle)) if handle else None
                if handle:
                    delete_meta(handle)
            else:
                handle = set_win(len(source), buffer, dc, None)
                played = None
                if handle:
                    played = bool(play_enh(dc, handle, ctypes.byref(wintypes.RECT(0, 0, WIDTH, HEIGHT))))
                    data = enhanced_bytes(handle)
                    frame = struct.unpack_from("<4i", data, 24)
                    kinds = records(data)
                    shown = kinds if len(kinds) <= 40 else [*kinds[:40], "..."]
                    print(f"set-win {name} embedded={data == expected} size={len(data)} frame={frame} types={shown}")
                    delete_enh(handle)
            gdi.GdiFlush()
            pixels = ctypes.string_at(bits, WIDTH * HEIGHT * 4)
        image = Image.frombytes("RGB", (WIDTH, HEIGHT), pixels, "raw", "BGRX")
        image.save(output / f"{name}-{api}.png")
        counts, box = summary(image)
        print(
            f"case {name} api={api} loaded={bool(handle)} played={played} "
            f"red={counts['red']} blue={counts['blue']} other={counts['other']} blue_box={box}"
        )

    for name, recorder, embedded in cases():
        for api in ("wmf", "set-win"):
            render(name, recorder.to_bytes(), api, embedded)

    picture = emf()
    with reference_surface(SIZE, SIZE) as (_, reference, _bits):
        buffer = ctypes.create_string_buffer(picture)
        handle = set_enh(len(picture), buffer)
        size = get_win(handle, 0, None, MM_ANISOTROPIC, reference)
        native = ctypes.create_string_buffer(size)
        get_win(handle, size, native, MM_ANISOTROPIC, reference)
        delete_enh(handle)
    native = native.raw
    (output / "native.wmf").write_bytes(native)
    position, index, comments, checksum = 18, 0, [], None
    while position + 6 <= len(native):
        words, function = struct.unpack_from("<IH", native, position)
        if function == 0x0626 and native[position + 10 : position + 14] == b"WMFC":
            comments.append(index)
            if checksum is None:
                checksum = struct.unpack_from("<H", native, position + 22)[0]
        if words < 3:
            break
        position += words * 2
        index += 1
    total = sum(struct.unpack(f"<{len(native) // 2}H", native[: len(native) // 2 * 2])) & 0xFFFF
    print(f"native records={index + 1} comments={tuple(comments)} words_sum={total:#06x} checksum_word={checksum}")
    print(f"native wmf={native.hex()}")
    for api in ("wmf", "set-win"):
        render("native-converted", native, api, picture)


if __name__ == "__main__":
    main()
