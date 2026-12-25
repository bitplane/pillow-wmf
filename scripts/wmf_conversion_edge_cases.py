"""More WMFs for ``wmf_to_emf_cases.py``: damaged ones, compressed pictures, frames wider than their box, runs of text.

The cases of ``runs`` differ from a plain run in one thing each.
"""

import struct
from base64 import b64decode

from verbatim_recorder import EagerRecorder as Recorder

from pillow_wmf.objects import BitmapData, FontRequest

SIZED = 8, 5000, 2500
# Pictures of 8 by 8 pixels, as their encoders may write them differently elsewhere.
PNG = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAIklEQVR42mPUsDnBAAPfUkrgbCYGHIB0CcYTGhpUMgqnBACqKAQhGsyMgwAAAABJRU5E"
    "rkJggg=="
)
JPEG = b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAA0JCgsKCA0LCgsODg0PEyAVExISEyccHhcgLikxMC4pLSwzOko+MzZGNywtQFdBRkxOUlNSMj5aYVpQYEpR"
    "Uk//2wBDAQ4ODhMREyYVFSZPNS01T09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09PT0//wAARCAAIAAgDAREAAhEB"
    "AxEB/8QAFAABAAAAAAAAAAAAAAAAAAAABf/EABsQAAEEAwAAAAAAAAAAAAAAABIAAQQRE0Jh/8QAFQEBAQAAAAAAAAAAAAAAAAAAAQT/xAAfEQABAwMF"
    "AAAAAAAAAAAAAAARAAQSAwUUIiNBoeH/2gAMAwEAAhEDEQA/AB474C2KuIevcqOkA8qyrYJjc69X/9k="
)


def recorded(draw) -> bytes:
    dc = Recorder()
    draw(dc)
    return dc.to_bytes()


def _boxes(dc):
    """A red box, a green one and a blue one, side by side."""
    for index, colour in enumerate((0x0000FF, 0x00FF00, 0xFF0000)):
        dc.select_object(dc.create_brush(0, colour, 0))
        dc.rectangle(8 + 40 * index, 8, 40 + 40 * index, 100)


def damaged():
    """WMFs of three boxes with a bad record ahead of the third, or of the first, or of the end."""
    data = recorded(_boxes)
    offsets, offset = [], 18
    while offset < len(data):
        offsets.append(offset)
        offset += 2 * struct.unpack_from("<I", data, offset)[0]
    third, end = offsets[-4], offsets[-1]
    envelope = struct.Struct("<IH").pack
    records = {
        "size0": envelope(0, 0),
        "size0-mode": envelope(0, 0x102),
        "size0-rectangle": envelope(0, 0x41B) + struct.pack("<4h", 100, 40, 8, 8),
        "size1": envelope(1, 0x102),
        "size2": envelope(2, 0x102),
        "size2-end": envelope(2, 0),
        "beyond": envelope(4000, 0x102) + b"\1\0",
        "size-negative": envelope(0xFFFFFFFF, 0x102),
        "size-half": envelope(0x80000000, 0x102),
        "size-wraps": envelope(0x80000003, 0x102),
    }
    for name, bad in records.items():
        yield f"{name}-third", data[:third] + bad + data[third:]
        yield f"{name}-first", data[:18] + bad + data[18:]
        yield f"{name}-last", data[:end] + bad + data[end:]
        yield f"{name}-only", data[:end] + bad
    for cut in range(1, 7):
        yield f"cut{cut}", data[:-cut]
    for left in (1, 2, 4, 6, 8, 13):
        yield f"cut-in-rectangle{left}", data[: offsets[-2] + left]
    # Records behind the size that the header gives.
    short = data[:6] + struct.pack("<I", third // 2) + data[10:]
    yield "short", short
    yield "short-size0", short[:third] + envelope(0, 0) + short[third:]
    yield "short-cut", short[:third]
    yield "good", data


def _compressed(data: bytes, compression: int, *, bits=0, size=None, height=8, width=8) -> BitmapData:
    size = len(data) if size is None else size
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, bits, compression, size, 0, 0, 0, 0)
    return BitmapData("dib", header + data + bytes(-len(data) % 2))


def pictures():
    """Bitmaps that are a whole PNG or JPEG, for every record that takes a DIB."""
    sources = {}
    for kind, data, compression in (("png", PNG, 5), ("jpeg", JPEG, 4)):
        sources |= {
            kind: _compressed(data, compression),
            f"{kind}-24": _compressed(data, compression, bits=24),
            f"{kind}-top-down": _compressed(data, compression, height=-8),
            f"{kind}-no-size": _compressed(data, compression, size=0),
            f"{kind}-short-size": _compressed(data, compression, size=len(data) - 9),
            f"{kind}-other-width": _compressed(data, compression, width=16),
            f"{kind}-cut": _compressed(data[: len(data) // 2], compression),
            f"{kind}-junk": _compressed(b"not a picture at all", compression),
        }
    copy, paint = 0xCC0020, 0xEE0086

    def brush(dc, source):
        dc.select_object(dc.create_dib_pattern_brush(5, 0, source))
        dc.rectangle(10, 10, 60, 50)

    calls = {
        "stretch": lambda dc, source: dc.stretch_dib(10, 10, 40, 30, 0, 0, 8, 8, copy, 0, source),
        "stretch-part": lambda dc, source: dc.stretch_dib(10, 10, 40, 30, 2, 1, 4, 5, copy, 0, source),
        "stretch-paint": lambda dc, source: dc.stretch_dib(10, 10, 40, 30, 0, 0, 8, 8, paint, 0, source),
        "stretch-same": lambda dc, source: dc.stretch_dib(10, 10, 8, 8, 0, 0, 8, 8, copy, 0, source),
        "device": lambda dc, source: dc.set_dib_to_device(10, 10, 8, 8, 0, 0, 0, 8, 0, source),
        "device-part": lambda dc, source: dc.set_dib_to_device(10, 10, 5, 4, 1, 2, 0, 8, 0, source),
        "blit": lambda dc, source: dc.dib_bit_blt(10, 10, 8, 8, 0, 0, copy, source),
        "blit-stretch": lambda dc, source: dc.dib_stretch_blt(10, 10, 40, 30, 0, 0, 8, 8, copy, source),
        "brush": brush,
    }
    for name, source in sources.items():
        for call, draw in calls.items():
            if call in ("stretch", "device", "blit", "blit-stretch", "brush") or name in ("png", "jpeg"):
                yield f"{call}-{name}", recorded(lambda dc, draw=draw, source=source: draw(dc, source))


def frames():
    """Shapes with an inside-frame pen from thin to wider than their box, on three pages."""
    shapes = {
        "rectangle": lambda dc: dc.rectangle(40, 30, 60, 42),
        "ellipse": lambda dc: dc.ellipse(40, 30, 60, 42),
        "round": lambda dc: dc.round_rect(40, 30, 60, 42, 6, 4),
        "pie": lambda dc: dc.pie(40, 30, 60, 42, 60, 30, 40, 30),
    }
    for page, extent in (("same", 100), ("double", 200), ("uneven", 130)):
        for shape, draw in shapes.items():
            for width in (1, 2, 3, 6, 10, 11, 12, 13, 14, 19, 20, 21, 22, 30, 60):

                def picture(dc, draw=draw, width=width, extent=extent):
                    _page(dc, extent, extent)
                    dc.select_object(dc.create_pen(6, width, 0xFF0000))
                    draw(dc)

                yield f"{shape}-{page}-{width}", recorded(picture)


def _page(dc, across, down):
    """Map a hundred units to so many pixels."""
    dc.set_map_mode(8)
    dc.set_window_extent(100, 100)
    dc.set_viewport_extent(across, down)


def _run(face, *texts, height=-20, page=(100, 100), align=24, extra=0, breaks=(0, 0), options=0, advances=None, **font):
    """Texts in one font at places of their own; with an alignment of odd number, each goes on where the last ended."""

    def draw(dc):
        _page(dc, *page)
        request = FontRequest(height=height, **({"quality": 3} | font), face_name=f"Pillow WMF {face}")
        dc.select_object(dc.create_font(request))
        dc.set_text_alignment(align)
        dc.set_text_character_extra(extra)
        dc.set_text_justification(*breaks)
        dc.move_to(100, 100)
        for row, content in enumerate(texts):
            given = () if advances is None else advances(len(content))
            dc.ext_text_out(100, 100 + 40 * row, content, options, None, given)

    return recorded(draw)


ANGLES = 0, 300, 900, 1500, 1800, 2700, 3300
LETTERS = b"A", b"AB", b"ABA", b"ABAB"
ROUND, UNEVEN = (160, 160), (160, 85)


def runs():
    turned = {
        angle: {"escapement": angle, "orientation": angle} for angle in (0, 300, 900, 1200, 1500, 1800, 2700, 3300)
    }
    for face in ("CFF", "Bars"):
        texts = (b"ABC", b"A", b"AB") if face == "CFF" else (b"L6", b"3G", b"4RS")
        for angle in (0, 900, 1200, 1800, 2700):
            for height in (-20, -29):
                yield f"postscript/{face}-{angle}{height}", _run(face, *texts, height=height, **turned[angle])
    given = {
        "own": {},
        "same": {"advances": lambda n: (15,) * n},
        "level": {"options": 0x2000, "advances": lambda n: (15, 0) * n},
        "rising": {"options": 0x2000, "advances": lambda n: (15, 3) * n},
        "back": {"options": 0x2000, "advances": lambda n: ((15, 3) * n)[: 2 * n - 2] + (-6, 1)},
    }
    for quality in (3, 4):
        for angle in (0, 900, 1800, 2700):
            for kind, options in given.items():
                for name, page in (("", (100, 100)), ("-scaled", (142, 142))):
                    yield (
                        f"smoothed/{angle}-{kind}-quality{quality}{name}",
                        _run("Test", *LETTERS, page=page, quality=quality, **turned[angle], **options),
                    )
    for percent in (80, 100, 125, 150, 200, 250, 251, 300, 330):
        for quality in (3, 4, 5):
            for align in (24, 30, 26):
                yield (
                    f"centred/{percent}-quality{quality}-align{align}",
                    _run("Reach", b"2B", b"2", b"B", b"2B2", b"B2", height=-6, page=(percent,) * 2, align=align,
                         quality=quality),
                )  # fmt: skip
    bars = b"|", b"||", b"|||", b"||||", b"| |", b"A", b"AB", b"A|"
    for percent in (50, 67, 80, 100, 150, 200):
        for italic in (0, 1):
            for weight in (400, 700):
                for options in (0, 0x80):
                    yield (
                        f"italic/{percent}-{italic}-{weight}-{options}",
                        _run("Raster", *bars, height=14, page=(percent,) * 2, italic=italic, weight=weight,
                             options=options),
                    )  # fmt: skip
    hebrew = b"A \xe0\xe1", b"\xe0 \xe1", b"A A", b"\xe0\xe1 B ", b" ", b"A"
    for breaks in ((0, 0), (1, 5), (2, 3), (1, 1), (1, -2), (3, 7), (7, 3)):
        for extra in (0, 1, -1):
            for face, charset in (("Hebrew", 177), ("Test", 0)):
                yield (
                    f"justified/{face}{breaks[0]}-{breaks[1]}-extra{extra}",
                    _run(face, *hebrew, height=-9, page=(128, 128), charset=charset, breaks=breaks, extra=extra),
                )
    for face, charset in (("Test", 0), ("Bidi", 177)):
        for angle in (0, 900, 1800, 2700):
            for underline in (0, 1):
                for align in (24, 25):
                    for name, page in (("", (100, 100)), ("-uneven", UNEVEN), ("-other", (85, 160))):
                        yield (
                            f"updating/{face}{angle}-underline{underline}-align{align}{name}",
                            _run(face, b"A", b"A A", b"A", b"A", height=-8, page=page, align=align, charset=charset,
                                 underline=underline, **turned[angle]),
                        )  # fmt: skip
    for name, page in (("", (100, 100)), ("-round", ROUND), ("-uneven", UNEVEN)):
        for angle in ANGLES:
            for extra in (-2, -1, 0, 1, 2, 3):
                yield (
                    f"spaced/{angle}-extra{extra}{name}",
                    _run("Test", *LETTERS, height=-9, page=page, extra=extra, **turned[angle]),
                )
        for face in ("Several", "Bidi Vector", "Raster"):
            for angle in (0, 300, 900):
                for extra in (-1, 0, 2):
                    yield (
                        f"spaced/{face}{angle}-extra{extra}{name}",
                        _run(
                            face,
                            *LETTERS,
                            height=-12,
                            page=page,
                            extra=extra,
                            charset=177 * (face == "Bidi Vector"),
                            **turned[angle],
                        ),
                    )
        for quality in (3, 4, 5):
            for height in (-6, -8, -11):
                yield (
                    f"whole/{height}-quality{quality}{name}",
                    _run("Accent", b"A iB", b"A", b"i", b" ", b"B", b"A ", b"iB", b"AB", height=height, page=page,
                         quality=quality),
                )  # fmt: skip


def cases():
    """The cases as ``wmf_to_emf_cases.py`` has them. The damaged ones, which may end or stop a process, are last."""
    for name, data in frames():
        yield f"frame/{name}", data, None, "none"
    for name, data in runs():
        yield name, data, None, "none"
    for name, data in pictures():
        for device in ("none", "memory", "printer"):
            yield f"picture/{name}-{device}", data, SIZED, device
    for name, data in damaged():
        yield f"damaged/{name}", data, None, "none"
        yield f"damaged/{name}-sized", data, SIZED, "none"
