"""The size that GDI gives the letters it takes from a font linked to an outline one."""

from dataclasses import replace
from fractions import Fraction

from .mapping import rounded


def linked_height(cell, em):
    """The height asked of a linked font, which is that of its cell, for a font of a realized cell and em.

    All are in logical units. GDI takes the leading off the cell, whichever of the two is higher, and avoids two
    heights at which the letters of old raster fonts were cramped.
    """
    cell = rounded(cell)
    height = cell - abs(cell - rounded(em))
    if height == 11 and cell > 11:
        return 12
    if height == 13 and cell > 14:
        return 15
    return height


def link_request(request, face, link, cell, em):
    """The request that realizes ``link`` for text in ``face``, whose cell and em are so high in logical units."""
    height, width = linked_height(cell, em), 0
    if not link.outline:
        return replace(request, height=height, width=0)
    if link.average_width > 0 and face.average_width > 0:
        if face.pitch_and_family & 3 == 1:
            # The average character is to be as wide as those of the monospaced font.
            across = abs(request.width) or Fraction(em) * face.average_width / face.units_per_em
            width = rounded(across)
        elif request.width:
            # The link is stretched as much as the font is by its width.
            natural = Fraction(abs(face.em_height(request.height) or em)) * face.average_width / face.units_per_em
            design = Fraction(abs(link.em_height(height) or em)) * link.average_width / link.units_per_em
            width = design * abs(request.width) / natural
    bold = (face.bold or face.emboldened(request.weight)) and link.weight < (request.weight or 400)
    return replace(request, height=height, width=width, weight=1000 if bold else 0)


def tops_aligned(glyphs, letters, font):
    """The placed ``glyphs``, those of links moved to where the cell of ``font`` begins, as GDI draws them.

    It moves them by whole pixels, and only where the link's cell is just as high; else they keep to the baseline.
    """
    frame, moves, placed = font.frame(), {}, []
    for (x, y, glyph), (drawn, _) in zip(glyphs, letters, strict=True):
        if drawn is not font:
            if id(drawn) not in moves:
                own = drawn.frame()
                same = own.ascent + own.descent == frame.ascent + frame.descent
                (left, up), (link_left, link_up) = frame.ascent_vector, own.ascent_vector
                moves[id(drawn)] = ((left - link_left) // 16, (up - link_up) // 16) if same else (0, 0)
            across, down = moves[id(drawn)]
            x, y = x + across, y + down
        placed.append((x, y, glyph))
    return tuple(placed)
