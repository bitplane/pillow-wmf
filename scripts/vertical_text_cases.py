"""Turned text on pages stretched more one way than the other.

The advances of a run turned by 90 or 270 degrees lie along the page's y axis, while its letters rise along x. The
sheets hold columns of such runs, on pages stretched either way, from reference points between pixels. One holds runs
upside down.
"""

import struct
from dataclasses import dataclass, field, replace
from itertools import cycle, product
from math import cos, prod, radians, sin, sqrt

from emf_feature_fixtures import TEXT_SCALES, ext_text_a, ext_text_w
from verbatim_recorder import EagerRecorder as Recorder

from pillow_wmf import Font
from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.emf.objects import LogFont
from pillow_wmf.mapping import REFERENCE_DEVICE

OUTLINE, VECTOR, STROKED, RASTER = (
    "Pillow WMF Test",
    "Pillow WMF Several",
    "Pillow WMF Bidi Vector",
    "Pillow WMF Raster",
)
BIDI, READING, ARABIC, THAI = "Pillow WMF Bidi", "Pillow WMF Reading", "Pillow WMF Arabic", "Pillow WMF Thai"
KERNED = "Pillow WMF Kerning"
CODECS = {177: "cp1255", 178: "cp1256", 222: "cp874"}
MM_ANISOTROPIC, TRANSPARENT, OPAQUE = 8, 1, 2
LEFT, UPDATE, RIGHT, CENTER, BOTTOM, BASELINE = 0, 1, 2, 6, 8, 24
ETO_PDY, ETO_RTLREADING = 0x2000, 0x80
SIDE, COLUMNS = 128, 12
TURNS = UP, DOWN = 900, 2700
OVER = 1800
SLANTS = 300, 2000
# Windows of a viewport as wide as high: stretched across, and down.
WINDOWS = (80, 150), (150, 80)
ALIGNMENTS = LEFT, RIGHT, CENTER
COLORS, PAPER, MARK = (0x000000, 0x0000C0, 0xC00000), 0xC0E0F0, 0x00A000
# The advances of four letters in pixels, and their rises in logical units.
STEPS, RISES = (9, 5, 8, 4), (2, -3, 1, 2)


@dataclass(frozen=True)
class Run:
    """One text call."""

    text: str = "ABAB"
    turn: int = UP
    window: tuple = WINDOWS[0]
    alignment: int = LEFT | BASELINE
    # In pixels, where ``rises`` are logical.
    advances: tuple = ()
    rises: tuple = ()
    options: int = 0
    # Whether TextOut draws it.
    plain: bool = False
    # Whether an EMF has it in bytes of a code page.
    coded: bool = False
    extra: int = 0
    justification: tuple = (0, 0)
    opaque: bool = False
    signs: tuple = (1, 1)
    layout: int = 0
    # An EMF record's graphics mode and world transform.
    mode: int = 1
    world: tuple = (1, 0, 0, 1)
    family: str = OUTLINE
    # The em, and how far the run reaches, in pixels.
    size: int = 8
    length: int = 0
    # The pixel near which it has its reference point, if not in a column.
    at: tuple = ()
    # Whether it goes on where the mark after the run before it ends, on the same page.
    follows: bool = False
    font: dict = field(default_factory=dict)

    @property
    def scales(self):
        return tuple(SIDE / extent for extent in self.window)

    @property
    def level(self):
        """Whether the run lies level from left to right in its cell, as a raster font's does unless upside down."""
        return not self.turn or self.family == RASTER and self.turn != OVER

    @property
    def steps(self):
        steps = tuple(round(value / self.scales[self.turn != OVER and not self.level]) for value in self.advances)
        if not self.rises:
            return steps
        return tuple(value for pair in zip(steps, self.rises, strict=True) for value in pair)

    @property
    def fields(self):
        # An outline font's em follows the page's y scale, either way it turns.
        scale = sqrt(prod(self.scales)) if self.family in (VECTOR, STROKED) else self.scales[1]
        turn = 0 if self.world != (1, 0, 0, 1) else self.turn
        turn = {"escapement": turn, "orientation": turn}
        return {"height": -round(self.size / scale), "weight": 400, "quality": 3} | turn | self.font

    def origin(self, cell, rows):
        """The pixel near which the run of a cell has its reference point."""
        if self.at:
            return self.at
        row, column = divmod(cell, COLUMNS)
        length = self.length or sum(self.advances) or 19
        side = {LEFT: -1, RIGHT: 1, CENTER: 0}[self.alignment & 6] * length // 2
        down = 1 if self.alignment & 24 == 0 else 8
        middle, across = (2 * row + 1) * SIDE // (2 * rows), column * SIDE // COLUMNS
        if self.level:
            return middle + side, across + down
        if self.turn % 900:
            angle = radians(self.turn / 10)
            return round(across + 5 + side * cos(angle)), round(middle - side * sin(angle))
        if self.turn == OVER:
            return middle - side, across + 10 - down
        if self.turn == UP:
            return across + down, middle - side * self.signs[1]
        return across + 10 - down, middle + side * self.signs[1]


def points(cell):
    """The reference point in logical units, which puts it between pixels."""
    return cell % 3 - 1, cell % 5 - 2


def wmf(runs, rows=4):
    r = Recorder()
    r.set_map_mode(MM_ANISOTROPIC)
    for cell, run in enumerate(runs):
        x, y = points(cell)
        if not run.follows:
            r.set_layout(run.layout)
            r.set_window_extent(*run.window)
            r.set_viewport_extent(*(SIDE * sign for sign in run.signs))
            r.set_viewport_origin(*run.origin(cell, rows))
        r.select_object(r.create_font(Font(face_name=run.family.encode().ljust(32, b"\0"), **run.fields)))
        r.set_background_mode(OPAQUE if run.opaque else TRANSPARENT)
        r.set_background_color(PAPER)
        r.set_text_color(COLORS[cell % 3])
        r.set_text_alignment(run.alignment)
        r.set_text_character_extra(run.extra)
        r.set_text_justification(*run.justification)
        if not run.follows:
            r.move_to(x, y)
        text = run.text.encode(CODECS.get(run.font.get("charset"), "cp1252"))
        if run.plain:
            r.text_out(x, y, text)
        else:
            r.ext_text_out(x, y, text, options=run.options | ETO_PDY * bool(run.rises), advances=run.steps)
        if run.alignment & UPDATE:
            # Another letter shows the current position that the run leaves.
            r.set_text_color(MARK)
            r.text_out(0, 0, b"A")
    return r


def emf(runs, rows=4):
    records = [fixed.SetMapMode(MM_ANISOTROPIC), fixed.SetBkColor(PAPER)]
    for cell, run in enumerate(runs):
        logfont = LogFont(face_name=run.family.encode("utf-16-le").ljust(64, b"\0"), **run.fields)
        x, y = points(cell)
        # The recording page's scales, in hundredths of a millimetre to a logical unit.
        recorded = {"mode": run.mode, "scales": tuple(a * b for a, b in zip(TEXT_SCALES, run.scales, strict=True))}
        if not run.follows:
            records += [
                fixed.SetWindowExtEx(*run.window),
                fixed.SetViewportExtEx(*(SIDE * sign for sign in run.signs)),
                fixed.SetViewportOrgEx(*run.origin(cell, rows)),
                fixed.SetWorldTransform(*run.world, 0, 0),
            ]
        records += [
            variable.ExtCreateFontIndirectW(cell + 1, logfont, bytes(256) + struct.pack("<II", 0x08007664, 0)),
            fixed.SelectObject(cell + 1),
            fixed.SetBkMode(OPAQUE if run.opaque else TRANSPARENT),
            fixed.SetTextColor(COLORS[cell % 3]),
            fixed.SetTextAlign(run.alignment),
        ]
        if run.justification[0]:
            count, extra = run.justification
            records.append(fixed.SetTextJustification(extra, count))
        options = run.options | ETO_PDY * bool(run.rises)
        if not run.follows:
            records.append(fixed.MoveToEx(x, y))
        draw, text = (ext_text_a, run.text.encode("cp1252")) if run.coded else (ext_text_w, run.text)
        records.append(draw(None, x, y, text, advances=run.steps, options=options, **recorded))
        if run.alignment & UPDATE:
            # Another letter shows the current position that the run leaves.
            records += [fixed.SetTextColor(MARK), ext_text_w(None, 0, 0, "A", **recorded)]
    # A frame of as many reference pixels plays them one to one.
    device = zip(REFERENCE_DEVICE.millimetres, REFERENCE_DEVICE.pixels, strict=True)
    frame = (0, 0, *(round(SIDE * 100 * millimetres / pixels) for millimetres, pixels in device))
    return Metafile.build(records, frame=frame, device=REFERENCE_DEVICE)


def _on_pages(variants, turns=TURNS):
    """Each variant in a column or two, stretched and turned each way."""
    variants = tuple(variants)
    for window, turn in product(WINDOWS, turns):
        yield from (replace(run, window=window, turn=turn) for run in variants)


def _aligned(base, advances=STEPS):
    """A run aligned each way, with advances and without."""
    for alignment, steps in product(ALIGNMENTS, (advances, ())):
        yield replace(base, alignment=alignment | base.alignment & 24, advances=steps)


def aligned(base):
    """Runs from their baseline and their top."""
    return _on_pages((*_aligned(base), *_aligned(replace(base, alignment=0))))


def spaced(base, turns=TURNS):
    """Runs with character extra, break extra and paired advances."""
    words, steps = "A B A", (8, 4, 7, 3, 6)
    return _on_pages(
        (
            replace(base, extra=2, length=26),
            replace(base, extra=2, alignment=RIGHT | BASELINE, length=26),
            replace(base, extra=-1, alignment=CENTER | BASELINE),
            replace(base, extra=2, advances=(6, 4, 7, 3), length=28),
            replace(base, extra=-1, advances=(9, 6, 10, 5), alignment=RIGHT | BASELINE, length=26),
            replace(base, text=words, justification=(2, 7), length=26),
            replace(base, text=words, justification=(2, 5), alignment=CENTER | BASELINE),
            replace(base, text=words, justification=(2, 5), extra=1, alignment=RIGHT | BASELINE, length=28),
            replace(base, text=words, justification=(2, 9), advances=steps),
            replace(base, advances=STEPS, rises=RISES),
            replace(base, advances=STEPS, rises=RISES, alignment=RIGHT | BASELINE),
            replace(base, advances=STEPS, rises=RISES, alignment=CENTER | BASELINE),
        ),
        turns,
    )


def celled(base, turns=TURNS):
    """Opaque runs, some with rules, and the current positions that runs leave."""
    opaque, rules = replace(base, opaque=True), {"underline": 1, "strikeout": 1}
    marked = replace(base, text="AB", length=16, alignment=UPDATE | BASELINE)
    return _on_pages(
        (
            opaque,
            replace(opaque, advances=STEPS),
            replace(opaque, advances=STEPS, alignment=RIGHT),
            replace(opaque, alignment=CENTER | BOTTOM),
            replace(opaque, advances=STEPS, rises=RISES),
            replace(base, font=rules),
            replace(opaque, font=rules, advances=STEPS, alignment=RIGHT | BASELINE),
            replace(base, font=rules, advances=STEPS, rises=RISES),
            marked,
            replace(marked, advances=(9, 6)),
            replace(marked, alignment=UPDATE | RIGHT | BASELINE, advances=(9, 6)),
            replace(marked, advances=(9, 6), rises=(2, -3)),
        ),
        turns,
    )


def upside_down(world=(1, 0, 0, 1)):
    """An outline and a vector font upside down, by their font or by ``world``, with breaks and paired advances."""
    words = {"text": "A B A", "justification": (2, 5)}
    paired = {"advances": STEPS, "rises": RISES}
    for window, base in product(WINDOWS, (Run(), Run(family=VECTOR, size=7))):
        base = replace(base, mode=2, turn=OVER, window=window, world=world)
        yield from _aligned(base)
        for alignment in ALIGNMENTS:
            yield replace(base, alignment=alignment | BASELINE, **words)
            yield replace(base, alignment=alignment | BASELINE, opaque=alignment == LEFT, **paired)


def ruled():
    """Underlined runs of an outline font, level and upside down, and of a raster font turned each way."""
    across, down = WINDOWS
    groups = (
        (Run(), (0, across), (OVER, down)),
        (Run(mode=2), (0, across), (OVER, across)),
        (Run(family=RASTER), (0, across), (OVER, down), (UP, across), (DOWN, across)),
        (Run(family=RASTER, mode=2), (0, down), (OVER, across), (UP, across), (DOWN, down)),
    )
    for base, *turns in groups:
        for turn, window in turns:
            run = replace(base, turn=turn, window=window, font={"underline": 1})
            yield run
            yield replace(run, advances=STEPS)
            yield replace(run, advances=STEPS, rises=RISES)


def ruled_scripts():
    """Underlined Latin letters, in a font of a Latin charset and of a Hebrew one, and the positions they leave."""
    fonts = Run(length=8), Run(family=BIDI, size=12, length=8, font={"charset": 177})
    return _on_pages(
        replace(base, text=text, alignment=update | BASELINE, plain=bool(plain), font=base.font | {"underline": 1})
        for base in fonts
        for text, updates in (("A", (LEFT, LEFT)), ("A", (UPDATE, UPDATE)), ("A A", (LEFT, UPDATE)))
        for plain, update in enumerate(updates)
    )


def charsets():
    """Latin letters in fonts of the charsets that the language pack draws, some with rules, turned and level."""
    underline, strikeout = {"underline": 1}, {"strikeout": 1}
    hebrew = Run(text="A A A", family=BIDI, size=10, length=24, font={"charset": 177})
    # Their letters tell only by where the next run starts.
    marked = Run(text="A A", length=18, alignment=UPDATE | BASELINE)
    arabic = replace(marked, family=ARABIC, size=12, font={"charset": 178})
    thai = replace(marked, family=THAI, size=12, font={"charset": 222})
    variants = (
        hebrew,
        replace(hebrew, font=hebrew.font | underline),
        replace(hebrew, font=hebrew.font | strikeout),
        replace(hebrew, font=underline),
        replace(hebrew, font=hebrew.font | underline, extra=1),
        replace(hebrew, font=hebrew.font | underline, advances=(6, 3, 6, 4, 5)),
        replace(hebrew, font={"charset": 204} | underline, family=KERNED),
        arabic,
        replace(arabic, font=arabic.font | underline),
        thai,
        replace(thai, font=thai.font | underline),
        replace(marked, size=8, length=12),
    )
    yield from _on_pages(variants, (UP,))
    # The level ones fill the lower half, four abreast.
    for cell, run in enumerate(_on_pages(variants, (0,))):
        row, column = divmod(cell, 4)
        yield replace(run, at=(column * 32 + 2, 74 + row * 10))


def mirrored():
    """Runs on pages mirrored either way or both, and in a mirrored layout."""
    base = Run(text="ABA", size=7)
    mirrors = ((-1, 1), 0), ((1, -1), 0), ((-1, -1), 0), ((1, 1), 1)
    for index, ((signs, layout), turn) in enumerate(product(mirrors, TURNS)):
        window = WINDOWS[(index + index // 4) % 2]
        yield from _aligned(replace(base, signs=signs, layout=layout, turn=turn, window=window), (7, 5, 6))


def hebrew():
    """Hebrew among other letters, which the language pack draws in parts."""
    base = Run(text="A\u05d0\u05d1|", family=READING, font={"charset": 177}, length=36, size=16)
    return _on_pages(_aligned(base, (10, 8, 11, 7)))


def stroked_hebrew():
    """The same in a stroke font, at another size on each page."""
    base = Run(text="A\u05d0\u05d1|", family=STROKED, font={"charset": 177}, length=36)
    pages = zip((8, 12, 10, 14), product(WINDOWS, TURNS), strict=True)
    for size, (window, turn) in pages:
        yield from _aligned(replace(base, size=size, window=window, turn=turn), (10, 8, 11, 7))


def apart():
    """The same with its letters turned another way than the baseline."""
    base = Run(text="A\u05d0\u05d1|", family=STROKED, font={"charset": 177}, length=36, size=10)
    for run, orientation in zip(_on_pages(_aligned(base, (10, 8, 11, 7))), cycle((0, OVER, 300)), strict=False):
        yield replace(run, font=run.font | {"orientation": orientation})


def arabic():
    base = Run(text="A\u0628\u0628 1", family=ARABIC, font={"charset": 178}, size=16, length=40)
    steps = (10, 9, 8, 5, 8)
    return _on_pages(
        (
            base,
            replace(base, advances=steps),
            replace(base, alignment=RIGHT | BASELINE),
            replace(base, alignment=CENTER | BASELINE, options=ETO_RTLREADING, advances=steps),
            replace(base, text="\u0628\u0628\u0628", opaque=True, font=base.font | {"underline": 1}),
            replace(base, text="\u0628\u0628", alignment=UPDATE | BASELINE, length=24),
        )
    )


def cases():
    outline, vector, raster = Run(), Run(family=VECTOR, size=7), Run(family=RASTER)
    yield "text-vertical-aligned", wmf(aligned(outline))
    yield "text-vertical-spaced", wmf(spaced(outline))
    yield "text-vertical-cells", wmf(celled(outline))
    yield "text-vertical-mirrored", wmf(mirrored())
    yield "text-vertical-reading", wmf(hebrew(), rows=2)
    yield "text-vertical-arabic", wmf(arabic(), rows=2)
    yield "text-vertical-ruled", wmf(ruled_scripts())
    yield "text-vertical-charsets", wmf(charsets())
    yield "text-upside-down-spaced", wmf((*spaced(outline, (OVER,)), *celled(outline, (OVER,))))
    yield "vector-vertical-spaced", wmf(spaced(vector))
    yield "vector-vertical-cells", wmf(celled(vector))
    yield "vector-upside-down", wmf((*spaced(vector, (OVER,)), *celled(vector, (OVER,))))
    yield "raster-vertical-spaced", wmf(spaced(raster))
    yield "raster-vertical-cells", wmf(celled(raster))
    yield "vector-vertical-bidi", wmf(stroked_hebrew(), rows=2)
    yield "vector-vertical-apart-bidi", wmf(apart(), rows=2)
    yield "text-slanted-spaced", wmf(spaced(outline, SLANTS))
    yield "vector-slanted-spaced", wmf(spaced(vector, SLANTS))


def emf_cases():
    """An outline and a vector font in either graphics mode, each in a row, up the page and down."""
    bases = (Run(mode=1), Run(mode=2), Run(family=VECTOR, size=7), Run(family=VECTOR, size=7, mode=2))
    runs = [
        run
        for row, base in enumerate(bases)
        for half, turn in enumerate(TURNS)
        for run in _aligned(replace(base, window=WINDOWS[(row + half) % 2], turn=turn))
    ]
    yield "emf-text-vertical", emf(runs)
    yield "emf-text-upside-down", emf(upside_down())
    yield "emf-text-world-upside-down", emf(upside_down((-1, 0, 0, -1)))
    yield "emf-text-rules", emf(ruled())
