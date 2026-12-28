"""Vector text turned half round from its glyphs on pages mirrored left to right.

The run goes against its glyphs as on any page, though mirroring the two angles alone would bring them together.
"""

from verbatim_recorder import EagerRecorder as Recorder

from pillow_wmf import Font

FAMILY = "Pillow WMF Several"
ETO_PDY = 0x2000
# The font's escapement and orientation, and where in its column a run starts on a page mirrored left to right, and
# on one mirrored both ways.
ROWS = (
    (1800, 0, (22, 18), (22, 18)),
    (0, 1800, (8, 24), (8, 24)),
    (2100, 300, (20, 72), (24, 66)),
    (900, 2700, (24, 98), (6, 122)),
)
# The page's signs, its viewport for a window of 100, and a run's advances: natural, single or paired.
COLUMNS = (
    ((-1, 1), 100, ()),
    ((-1, -1), 128, ()),
    ((-1, 1), 128, (11, 8)),
    ((-1, -1), 100, (11, 2, 8, 0)),
)


def cases():
    r = Recorder()
    r.set_background_color(0xC0E0F0)
    r.set_map_mode(8)
    r.set_window_extent(100, 100)
    for escapement, orientation, *starts in ROWS:
        font = Font(
            face_name=FAMILY.encode().ljust(32, b"\0"),
            height=13,
            weight=400,
            escapement=escapement,
            orientation=orientation,
        )
        r.select_object(r.create_font(font))
        for column, ((sx, sy), size, advances) in enumerate(COLUMNS):
            r.set_viewport_extent(sx * size, sy * size)
            x, y = starts[sy < 0]
            r.set_viewport_origin(32 * column + x, y)
            # The mark after the run shows the current position it leaves.
            r.set_text_alignment(25)
            r.move_to(0, 0)
            r.ext_text_out(0, 0, b"AB", options=ETO_PDY * (len(advances) == 4), advances=advances)
            r.text_out(0, 0, b"|")
    yield "vector-half-turned-mirrored", r
    yield "vector-no-width", without_width()
    yield "vector-bold-paired", bold_paired()


def without_width():
    """Letters asked for in a width that the page makes less than half a pixel, each row turned another way."""
    r = Recorder()
    r.set_background_color(0xC0E0F0)
    r.set_map_mode(8)
    r.set_window_extent(1000, 100)
    r.set_viewport_extent(100, 100)
    r.set_text_alignment(25)
    for row, (escapement, orientation) in enumerate(((0, 0), (0, 450), (450, 450), (2700, 0))):
        columns = ((400, 0, 4, ()), (700, 0, 4, ()), (700, 1, 4, ()), (700, 0, 4, (80, 50)), (700, 0, 6, ()))
        for column, (weight, italic, width, advances) in enumerate(columns):
            font = Font(
                face_name=FAMILY.encode().ljust(32, b"\0"),
                # No size twice, as GDI keeps the widths of one.
                height=10 + 5 * row + column,
                width=width,
                weight=weight,
                italic=italic,
                escapement=escapement,
                orientation=orientation,
            )
            r.select_object(r.create_font(font))
            r.set_viewport_origin(25 * column + 5, 32 * row + 22 - 14 * (escapement == 2700))
            r.move_to(0, 0)
            r.ext_text_out(0, 0, b"AB", advances=advances)
            r.text_out(0, 0, b"|")
    return r


def bold_paired():
    """Bold and italic letters turned apart from their run, whose advances also go up and down, on a background."""
    r = Recorder()
    r.set_background_color(0xC0E0F0)
    r.set_text_alignment(24)
    for row, (escapement, orientation) in enumerate(((0, 450), (0, 900), (2700, 300), (450, 0))):
        for column, (weight, italic) in enumerate(((400, 0), (700, 0), (400, 1), (700, 1))):
            font = Font(
                face_name=FAMILY.encode().ljust(32, b"\0"),
                # No size twice, as GDI keeps the widths of one.
                height=7 + 4 * column + row,
                weight=weight,
                italic=italic,
                escapement=escapement,
                orientation=orientation,
            )
            r.select_object(r.create_font(font))
            x, y = 31 * column + 9, 32 * row + (6 if escapement == 2700 else 22)
            r.ext_text_out(x, y, b"AB", options=ETO_PDY, advances=(9, 3, 7, -2))
    return r
