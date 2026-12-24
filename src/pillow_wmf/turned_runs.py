"""Runs laid out upright, then turned by quarters or reflected about their reference point."""

from __future__ import annotations

from dataclasses import replace
from fractions import Fraction

from PIL import Image

from .constants import TA_BASELINE, TA_BOTTOM, TA_CENTER, TA_RIGHT
from .text_layout import TextLayout


def quarter_turns(m11, m12, m21, m22):
    """The quarter turns a GM_ADVANCED world-to-device transform rotates raster text by.

    ``None`` means GDI realizes an outline substitute instead: under a
    reflection, a shear or any other angle.
    """
    if m11 * m22 - m12 * m21 <= 0:
        return None
    if not (m12 or m21):
        turns = 0 if m11 > 0 else 2
    elif not (m11 or m22):
        turns = 1 if m21 > 0 else 3
    else:
        return None
    return turns


def _turn(turns, dx, dy):
    """A device offset rotated by quarter turns, counterclockwise on the screen."""
    for _ in range(turns):
        dx, dy = dy, -dx
    return dx, dy


def _turned_box(points, turns, x, y):
    """The bounds of points turned about the device point (x, y)."""
    turned = [_turn(turns, px - x, py - y) for px, py in points]
    xs, ys = [x + dx for dx, _ in turned], [y + dy for _, dy in turned]
    return [min(xs), min(ys), max(xs), max(ys)]


def _box(left, top, right, bottom):
    return ((left, top), (right, top), (right, bottom), (left, bottom))


def _turned_pixels(glyph, turns):
    """A glyph's mask rotated by quarter turns. A half turn puts a pixel's ClearType samples in reverse too."""
    if turns % 2 == 0 or not glyph.pixels:
        return glyph.pixels[::-1] if turns else glyph.pixels
    mask = Image.frombytes("L" if glyph.channels == 1 else "RGB", glyph.size, glyph.pixels)
    return mask.transpose(Image.Transpose.ROTATE_90 if turns == 1 else Image.Transpose.ROTATE_270).tobytes()


def transformed_run(layout, bold, turns, x, y):
    """Turn an upright raster run about its device reference point (x, y).

    Glyph pixels turn as unit squares. The opaque cell spans the advances and
    the italic overhang, not bold's extra pixel, and takes one more pixel at
    the device end of the run axis. A rule turned upside down along the
    cross axis moves by its thickness along it. With no turn this is a reflected
    page mapping, which draws the run upright.
    """
    glyphs = []
    for left, top, glyph in layout.glyphs:
        if glyph.outline is not None and not turns:
            # A vector glyph too large for a mask of its own keeps its strokes.
            glyphs.append((left, top, glyph))
            continue
        width, height = glyph.size
        box = _turned_box(((left, top), (left + width, top + height)), turns, x, y)
        size = (width, height) if turns % 2 == 0 else (height, width)
        pixels = _turned_pixels(glyph, turns)
        glyphs.append((box[0], box[1], replace(glyph, size=size, pixels=pixels)))
    background = None
    if layout.background is not None:
        left, top = layout.background[0]
        right, bottom = layout.background[2]
        box = _turned_box(((left, top), (right - int(bold), bottom)), turns, x, y)
        box[2 if turns % 2 == 0 else 3] += 1
        background = _box(*box)
    down = _turn(turns, 0, 1)
    decorations = []
    for contour in layout.decorations:
        box = _turned_box(contour, turns, x, y)
        if down[0] < 0:
            box[0], box[2] = box[2], 2 * box[2] - box[0]
        if down[1] < 0:
            box[1], box[3] = box[3], 2 * box[3] - box[1]
        decorations.append(_box(*box))
    position = layout.position
    if position is not None:
        position = tuple(
            start + offset for start, offset in zip((x, y), _turn(turns, position[0] - x, position[1] - y), strict=True)
        )
    return replace(
        layout, glyphs=tuple(glyphs), background=background, decorations=tuple(decorations), position=position
    )


def reflected_run(layout, reflection, x, y):
    """Reflect a run that a reflected page draws through GDI's general placement about its reference point (x, y).

    ``reflection`` holds the signs (x, y) of the glyphs' transform; their
    strokes are already reflected. Each glyph origin reflects about the
    reference pixel. The box reflects along the run about the reference
    pixel's centre, for it takes the reference pixel and one past the run's
    device end, and across it about the reference point, from the descent
    to the ascent; the rules and the current position move with it.
    """
    rx, ry = reflection

    def across(left, right):
        return (2 * x + 1 - right, 2 * x + 1 - left) if rx < 0 else (left, right)

    def down(top, bottom):
        return (2 * y - bottom, 2 * y - top) if ry < 0 else (top, bottom)

    def box(corners):
        (left, top), (right, bottom) = corners[0], corners[2]
        (left, right), (top, bottom) = across(left, right), down(top, bottom)
        return _box(left, top, right, bottom)

    glyphs = []
    for left, top, glyph in layout.glyphs:
        pen = left - glyph.bearing[0], top - glyph.bearing[1]
        pen = (2 * x - pen[0] if rx < 0 else pen[0]), (2 * y - pen[1] if ry < 0 else pen[1])
        glyphs.append((pen[0] + glyph.bearing[0], pen[1] + glyph.bearing[1], glyph))
    background = None if layout.background is None else box(layout.background)
    decorations = tuple(box(contour) for contour in layout.decorations)
    position = layout.position
    if position is not None:
        position = (2 * x - position[0] if rx < 0 else position[0]), position[1]
    return replace(layout, glyphs=tuple(glyphs), background=background, decorations=decorations, position=position)


def paired_turn(strike, glyphs, pens, turns, start, alignment, opaque):
    """Place a raster run with paired advances turned by quarters.

    ``pens`` are the 28.4 device lengths of the run before each glyph and
    after the last, along the run and down across it, and ``start`` the
    reference point's 28.4 position. Glyphs lie at their turned pens, rounded
    half up to a pixel; TA_RIGHT moves the run back by its whole end vector
    and TA_CENTER by half of it, rounded toward zero. The box bounds the glyph
    cells about the start's nearest pixel, a quarter pixel wider at each end
    of the run, filling whole pixels and one more at the run's far end. Each glyph carries its own rules.
    """
    end = _turn(turns, *pens[-1])
    if alignment.horizontal == TA_RIGHT:
        start = start[0] - end[0], start[1] - end[1]
    elif alignment.horizontal == TA_CENTER:
        start = start[0] - int(Fraction(end[0], 2)), start[1] - int(Fraction(end[1], 2))
    baseline = {0: strike.ascent, TA_BOTTOM: -strike.descent, TA_BASELINE: 0}[alignment.vertical]
    slant = strike.italic_overhang
    placed, decorations = [], []
    for glyph, pen in zip(glyphs, pens, strict=False):
        dx, dy = _turn(turns, *pen)
        x, y = (start[0] + dx + 8) >> 4, (start[1] + dy + 8) >> 4
        rules = [
            _box(x + shift, y + baseline - above, x + shift + glyph.advance + slant, y + baseline - above + thickness)
            for above, thickness, shift in ((*decoration, 0)[:3] for decoration in strike.decorations)
        ]
        upright = TextLayout(((x, y + baseline + glyph.bearing[1], glyph),), decorations=tuple(rules))
        turned = transformed_run(upright, False, turns, x, y)
        placed += turned.glyphs
        decorations += turned.decorations
    background = None
    if opaque and glyphs:
        left = min(u for u, _ in pens[:-1]) - 4
        right = max(u + (glyph.advance + slant) * 16 for glyph, (u, _) in zip(glyphs, pens, strict=False)) + 4
        top = min(v for _, v in pens[:-1]) + (baseline - strike.ascent) * 16
        bottom = max(v for _, v in pens[:-1]) + (baseline + strike.descent) * 16
        box = _turned_box(((left, top), (right, bottom)), turns, 0, 0)
        x, y = (start[0] + 8) >> 4, (start[1] + 8) >> 4
        box = [x + box[0] // 16, y + box[1] // 16, x - (-box[2] // 16), y - (-box[3] // 16)]
        box[2 if turns % 2 == 0 else 3] += 1
        background = _box(*box)
    return TextLayout(tuple(placed), background, decorations=tuple(decorations)), end
