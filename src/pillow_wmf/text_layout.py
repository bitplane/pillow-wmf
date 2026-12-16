"""GDI text placement, spacing, background cells and decorations."""

from dataclasses import dataclass, replace
from fractions import Fraction
from math import ceil, floor

from .dbcs import collapse_advances
from .font import Glyph
from .gdi import InvalidOperation
from .mapping import fixed, rounded
from .numeric import float32
from .text_encoding import decode_single_byte
from .text_math import text_rotation


@dataclass(frozen=True)
class TextLayout:
    glyphs: tuple[tuple[int, int, Glyph], ...] = ()
    background: tuple[tuple[int | Fraction, int | Fraction], ...] | None = None
    position: tuple[int | Fraction | float, int | Fraction | float] | None = None
    decorations: tuple[tuple[tuple[int, int], ...], ...] = ()
    # The 28.4 device current position a TA_UPDATECP run leaves.
    fixed_position: tuple[int, int] | None = None
    # Logical partial extents of the run, as GetTextExtentExPoint reports
    # them; empty when explicit advances place the glyphs.
    extents: tuple[int, ...] = ()
    # The run's logical size as GetTextExtentExPoint reports it, where it
    # differs from the last partial extent.
    size: tuple[int, int] | None = None
    # Each glyph's exact logical advance, where a general transform draws the run.
    widths: tuple[Fraction, ...] = ()
    # The exact logical ascent and descent of the font's cell there.
    cell: tuple[Fraction, Fraction] | None = None


def shown_within(glyphs, covered, cell, baseline):
    """The glyphs, cut off at the box GDI gives the text call: the bounds of the run's cell.

    ``cell`` holds the corners of the run's cell. Along ``baseline``, the
    device axis the run follows, the box also takes in the ``covered``
    glyphs. With None the run follows neither axis: the cell holds the
    glyphs' nominal ink, and the box is two pixels larger all round.
    """
    edges = list(zip(*cell, strict=True))
    margin = 2 if baseline is None else 0
    low, high = [floor(min(edge)) - margin for edge in edges], [ceil(max(edge)) + margin for edge in edges]
    if baseline is not None:
        low[baseline] = min([low[baseline], *(entry[baseline] for entry in covered)])
        high[baseline] = max([high[baseline], *(entry[baseline] + entry[2].size[baseline] for entry in covered)])
    box, cut = (*low, *high), {}
    # The copies of one glyph stay one object, which is drawn once in a place.
    return tuple((left, top, cut.setdefault(id(glyph), replace(glyph, clip=box))) for left, top, glyph in glyphs)


def _horizontal_script_offsets(characters, glyphs, offsets):
    """Keep terminal Hangul glyphs at their natural width when squeezing.

    For precomposed Hangul, ScriptShape marks the last glyph of the run with
    SCRIPT_JUSTIFY_NONE; preceding glyphs use SCRIPT_JUSTIFY_CHARACTER.
    ScriptApplyLogicalWidth leaves a non-adjustable glyph's natural width
    intact and applies only positive residual width at the run end. This
    affects subsequent ink placement, not the caller's logical advance sum.
    PDY and direct glyph-index output bypass this horizontal shaping step.
    """
    hangul = [0xAC00 <= ord(c) <= 0xD7A3 for c in characters]
    placed = []
    residual = 0
    for i, glyph in enumerate(glyphs):
        placed.append(rounded(offsets[i] + residual))
        if hangul[i] and (i + 1 == len(hangul) or not hangul[i + 1]):
            requested = offsets[i + 1] - offsets[i]
            residual += max(0, glyph.advance - requested)
    placed.append(rounded(offsets[-1] + residual))
    return placed


def layout_text(
    font,
    text,
    x,
    y,
    alignment,
    advances,
    *,
    opaque,
    max_pixels,
    scale=1,
    extra=0,
    justification=(0, 0),
    characters=None,
    escapement=0,
    glyph_indices=None,
    vertical_advances=(),
    vertical_scale=1,
    language_pack=True,
    mirrored_layout=False,
    extra_pixel_after=False,
    precise_origin=None,
    reference=None,
    byte_lengths=(),
    byte_indexed_advances=True,
    device_run=False,
    measured=False,
    reflected=False,
    ansi_run=False,
    whole_advances=False,
):
    """Place independently realized glyphs; explicit advances replace metrics."""
    if characters is None and glyph_indices is None:
        characters = decode_single_byte(text, 1252)
    if glyph_indices is None:
        byte_lengths = byte_lengths or (1,) * len(characters)
        if len(byte_lengths) != len(characters) or sum(byte_lengths) != len(text):
            raise InvalidOperation("Decoded character spans must cover the text bytes")
        advances = collapse_advances(advances, byte_lengths, byte_indexed=byte_indexed_advances)
        vertical_advances = collapse_advances(vertical_advances, byte_lengths, byte_indexed=byte_indexed_advances)
    sine, cosine = text_rotation(escapement)
    # A GM_ADVANCED vector run is laid out in logical units and placed
    # through its world-to-device matrix.
    placement = getattr(font, "placement", None)
    # A transformed run's reference point keeps its 28.4 device position.
    reference = reference or (x, y)
    transform = getattr(font, "transform", None)

    def project(px, py, *, snap=True):
        if placement is not None:
            m11, m12, m21, m22 = placement
            dx, dy = float(px - x), float(py - y)
            start = aligned_start
            if start is not None:
                # From the aligned run's start, which lies the device move back from the reference point.
                dx = float(px - start[0])
            if escapement % 900:
                # Turned in logical units and truncated to 28.4, then transformed.
                dx, dy = (
                    int(float32(float32(dx * cosine) + float32(dy * sine)) * 16) / 16,
                    int(float32(float32(dy * cosine) - float32(dx * sine)) * 16) / 16,
                )
                m11, m12, m21, m22 = transform
            dx, dy = dx * m11 + dy * m21, dx * m12 + dy * m22
            if start is not None:
                dx, dy = dx + start[1][0], dy + start[1][1]
            if snap:
                return rounded(reference[0] + dx), rounded(reference[1] + dy)
            return reference[0] + dx, reference[1] + dy
        if not escapement % 3600:
            return px, py
        dx, dy = float32(px - x), float32(py - y)
        dx, dy = (
            float32(float32(dx * cosine) + float32(dy * sine)),
            float32(float32(dy * cosine) - float32(dx * sine)),
        )
        return (x + rounded(dx), y + rounded(dy)) if snap else (x + dx, y + dy)

    aligned_start = None

    # GDI reads TA_CENTER, then TA_RIGHT; TA_BASELINE, then TA_BOTTOM; other bits are ignored.
    horizontal = 6 if alignment & 6 == 6 else alignment & 2
    vertical = 24 if alignment & 24 == 24 else alignment & 8
    count = len(characters) if glyph_indices is None else len(glyph_indices)
    if advances and len(advances) != count:
        raise InvalidOperation("Text advance count must match the byte count")
    if vertical_advances and len(vertical_advances) != count:
        raise InvalidOperation("Vertical advance count must match the glyph count")
    raw = bool(vertical_advances) or not language_pack
    glyphs = (
        font.shape(characters, max_pixels, raw=raw)
        if glyph_indices is None
        else tuple(font.glyph_index(index, max_pixels) for index in glyph_indices)
    )
    offsets = [0]
    vertical_offsets = [0]
    mapped_offsets = [0]
    device_offsets = [0]
    total = 0
    # Raster fonts advance by whole device pixels, not rounded through
    # logical units, and pad an opaque run by a fixed overhang.
    overhang = getattr(font, "background_overhang", None)
    raster = overhang is not None
    break_count, break_extra = justification
    # Spacing accumulates before pixel placement. Preserve fractional remainders
    # instead of distributing rounded per-character additions.
    break_step = int(Fraction(break_extra * scale * 65536, break_count)) if break_count > 0 else 0
    for index, glyph in enumerate(glyphs):
        vertical_offsets.append(
            vertical_offsets[-1] - (vertical_advances[index] * vertical_scale if vertical_advances else 0)
        )
        if advances:
            total += advances[index] + extra
            mapped_offsets.append(total * scale)
        else:
            spacing = int(extra * scale * 65536)
            if raster and glyph.advance * 65536 + spacing <= 0:
                # Character extra never takes a raster advance to zero or below.
                spacing = 0
            total += glyph.advance * 65536 + spacing
            if glyph_indices is None and ord(characters[index]) == font.break_character:
                total += break_step
            if getattr(font, "fractional_advances", False):
                # A turned vector run places glyphs at their 28.4 pen positions.
                mapped_offsets.append(Fraction(total, 65536))
            elif raster:
                # A raster run places glyphs at the spaced position rounded half up.
                mapped_offsets.append((total + 32768) >> 16)
            else:
                # The accumulated device advance uses nearest-even ties before
                # conversion to logical coordinates, whose rounding is distinct.
                device_offset = round(Fraction(total, 65536))
                device_offsets.append(device_offset)
                mapped_offsets.append(rounded(float32(device_offset * float32(1 / float32(float(scale))))) * scale)
        offsets.append(
            mapped_offsets[-1] if getattr(font, "fractional_advances", False) else rounded(mapped_offsets[-1])
        )
    if advances and not vertical_advances and glyph_indices is None:
        offsets = _horizontal_script_offsets(characters, glyphs, mapped_offsets)
    run_width = (
        total * scale
        if advances
        else -(-total // 65536)
        if raster
        # The logical extent: the device advance through the float32 inverse scale, rounded.
        else rounded(float32((total // 65536) * float32(1 / float32(float(scale))))) * scale
    )
    if escapement % 900 and not advances:
        run_width = Fraction(total, 65536)
    if device_run and not advances and horizontal == 6:
        # A non-uniform GM_ADVANCED scale centres by the device advance,
        # without logical rounding.
        run_width = Fraction(total // 65536)
    width = rounded(run_width)
    # Monochrome GDI places cached glyphs at integer origins. Centering an
    # odd-width run puts the extra pixel before the reference point, not a
    # fractional mask phase, unless the layout runs right to left or
    # ``extra_pixel_after`` says the device puts it after.
    center_offset = width // 2 if mirrored_layout or extra_pixel_after else floor(run_width / 2 + Fraction(1, 2))
    origin_x = x - (width if horizontal == 2 else center_offset if horizontal == 6 else 0)
    # Without advances, each glyph rounds from the precise reference point: by
    # its whole device advances in a face that GDI finds maps a few test
    # characters (``FontFace.whole_advances``), otherwise by the logical units
    # they round to.
    precise_steps = not advances and precise_origin is not None and not escapement % 3600
    device_steps = precise_steps and whole_advances and len(device_offsets) == len(offsets)
    if horizontal == 2 and precise_origin is not None and advances:
        # Explicit advances: subtract them before rounding the aligned reference
        # point. Without, the rounded point moves back by whole pixels.
        origin_x = rounded(precise_origin[0] - run_width)
    elif horizontal == 6 and precise_origin is not None and device_run:
        # Half the 28.4 advance, toward zero, before rounding the reference point.
        origin_x = rounded(precise_origin[0] - Fraction(int(run_width * 16) // 2, 16))
    ascent, descent = getattr(font, "alignment_cell", None) or (font.ascent, font.descent)
    baseline = y + (ascent if vertical == 0 else -descent if vertical == 8 else 0)
    if placement is not None and escapement % 900 and horizontal == 6:
        # A turned run under a transform moves back along its device baseline
        # by the mapped run length (or half of it), truncated to 28.4.
        back_x, back_y = project(origin_x, y, snap=False)
        back = (int((back_x - reference[0]) * 16) / 16, int((back_y - reference[1]) * 16) / 16)
        aligned_start = (origin_x, back)
    run_height = vertical_offsets[-1]
    if mirrored_layout:
        # Mirroring the run's reference edge translates both components of
        # paired spacing, while glyph order and individual offsets stay LTR.
        baseline -= rounded(run_height) if horizontal == 2 else rounded(run_height) // 2 if horizontal == 6 else 0
    position = (
        (
            x + (run_width if horizontal == 0 else -run_width),
            y + (-run_height if mirrored_layout and horizontal == 2 else run_height),
        )
        if alignment & 1 and horizontal != 6
        else None
    )
    if position is not None:
        position = project(*position, snap=False)
    if advances and precise_origin is not None and not escapement % 3600:
        # Explicit advances: each glyph's pixel comes of the precise reference
        # point and its 28.4 offset. Alignment moves the run back by its 28.4
        # width (half of it toward zero for TA_CENTER): before the pixel is taken
        # through a transform that reflects an axis, otherwise by that width in whole pixels.
        steps = [int(abs(step) * 16 + Fraction(1, 2)) * (-1 if step < 0 else 1) for step in mapped_offsets]
        back = steps[-1] if horizontal == 2 else int(steps[-1] / 2) if horizontal == 6 else 0
        start = floor(precise_origin[0] * 16) + 8
        if reflected:
            start, back = start - back, 0
        origin_x = (start >> 4) - ((back + 8) >> 4)
        kept = [offset - rounded(mapped) for offset, mapped in zip(offsets, mapped_offsets, strict=True)]
        offsets = [((start + step) >> 4) - (start >> 4) + extra for step, extra in zip(steps, kept, strict=True)]
        if vertical_advances:
            # Each rise likewise comes of the precise reference point.
            start = floor(precise_origin[1] * 16) + 8
            steps = [int(abs(step) * 16 + Fraction(1, 2)) * (-1 if step < 0 else 1) for step in vertical_offsets]
            vertical_offsets = [((start + step) >> 4) - (start >> 4) for step in steps]
    if device_steps:
        offsets = list(device_offsets)
    elif precise_steps:
        start = precise_origin[0]
        offsets = [rounded(start + mapped) - rounded(start) for mapped in mapped_offsets]
    positioned = []
    driver_steps = None
    strike = getattr(font, "primary", None)
    # Under a transform that turns or shears the run, or slants it off a
    # uniform scale, GDI lays a vector run out by its font driver's units.
    driver_run = (
        placement is not None
        and transform is not None
        and (transform[1] or transform[2] or (escapement % 900 and not (transform[0] == transform[3] > 0)))
        and hasattr(strike, "baseline_unit")
        and getattr(strike, "oriented", None) is None
    )
    if (
        placement is not None
        and (escapement % 900 or (transform is not None and (transform[1] or transform[2])))
        and not advances
        and not vertical_advances
        and getattr(strike, "matrix", None) is not None
        and strike.matrix[0]
        and strike.matrix[1]
        and getattr(strike, "oriented", None) is None
        and hasattr(strike, "driver_advance")
    ):
        # Off the axes, without explicit advances, GDI places each glyph in 28.4 from the
        # reference point, less the font's ascent or descent vector, by the
        # sum of the font driver's 32.32 advance vectors rounded half up;
        # alignment moves every glyph back by the rounded sum (half of it
        # toward zero for TA_CENTER), and each position rounds to a pixel.
        driver_widths = strike.design_widths(characters, glyph_indices, raw=raw)
        breaks = (
            [ord(character) == font.break_character for character in characters]
            if glyph_indices is None
            else [False] * len(driver_widths)
        )
        driver_spacing = strike.driver_spacing(driver_widths, breaks, extra, justification, transform)
        driver_steps = [
            (dx + space[1][0], dy + space[1][1])
            for (dx, dy), space in zip(
                (strike.driver_advance(width) for width in driver_widths), driver_spacing, strict=True
            )
        ]
        drop = strike.driver_drop(vertical)
        driver_start = [int(reference[0] * 16) - drop[0], int(reference[1] * 16) - drop[1]]
        driver_total = [floor(sum(step[axis] for step in driver_steps) + 0.5) for axis in (0, 1)]
        if horizontal:
            for axis in (0, 1):
                driver_start[axis] -= driver_total[axis] if horizontal == 2 else int(driver_total[axis] / 2)
        sum_x = sum_y = 0.0
    placed_box = placed_origins = None
    if driver_run and advances and not vertical_advances:
        # With explicit advances GDI places each glyph by the logical sum of
        # those before it along the device baseline: see ``placed_layout``.
        drop = strike.driver_drop(vertical)
        placed_start = int(reference[0] * 16), int(reference[1] * 16)
        unit = strike.baseline_unit(transform)
        placed_origins, placed_box = strike.placed_layout(
            strike.design_widths(characters, glyph_indices, raw=raw),
            ([advance + extra for advance in advances], unit),
            alignment,
            escapement,
            (-drop[0], -drop[1]),
        )
    for index, (glyph, offset, dy) in enumerate(zip(glyphs, offsets[:-1], vertical_offsets[:-1], strict=True)):
        if placed_origins is not None:
            gx = (placed_start[0] + placed_origins[index][0] + 8) >> 4
            gy = (placed_start[1] + placed_origins[index][1] + 8) >> 4
        elif driver_steps is None:
            gx, gy = project(origin_x + offset, baseline + rounded(dy))
        else:
            gx = (driver_start[0] + floor(sum_x + 0.5) + 8) >> 4
            gy = (driver_start[1] + floor(sum_y + 0.5) + 8) >> 4
            sum_x += driver_steps[index][0]
            sum_y += driver_steps[index][1]
        positioned.append((gx + glyph.bearing[0], gy + glyph.bearing[1], glyph))
    strike = getattr(font, "primary", None)
    slanted = escapement % 900 and hasattr(strike, "slanted_layout") and getattr(strike, "oriented", None) is None
    slanted_box = None
    spacing = steps = None
    pixels = []
    # Under GM_ADVANCED a transform that only scales keeps the same layout,
    # in logical units mapped to the device by that scale.
    scaled = (
        bool(placement)
        and bool(transform)
        and not transform[1]
        and not transform[2]
        and transform[0] == transform[3] > 0
    )
    # Under GM_ADVANCED a transform may slant the baseline on the device.
    turned_baseline = (
        placement is not None
        and transform is not None
        and not vertical_advances
        and hasattr(strike, "slanted_rules")
        and getattr(strike, "oriented", None) is None
        and all(cosine * transform[index] - sine * transform[index + 2] for index in (0, 1))
    )
    laid_out = slanted and (placement is None or scaled)
    if laid_out or (turned_baseline and strike.rules):
        device = Fraction(transform[0]) if scaled else 1
        # The pen's 28.4 steps: explicit advances, or extra after each width.
        if advances:
            steps = [float((advance + extra) * scale * device * 16) for advance in advances]
        elif extra or break_step:
            breaks = (
                [ord(character) == font.break_character for character in characters]
                if glyph_indices is None
                else [False] * len(glyphs)
            )
            spacing = [
                float((int(extra * scale * 65536) + break_step * is_break) * device) / 4096 for is_break in breaks
            ]

    def measured_extents():
        if driver_run and not vertical_advances:
            # Under a turning or shearing transform the driver's sums
            # convert by a logical unit's length along the device baseline.
            widths = strike.design_widths(characters, glyph_indices, raw=raw)
            breaks = (
                [ord(character) == font.break_character for character in characters]
                if glyph_indices is None
                else [False] * len(widths)
            )
            spaces = strike.driver_spacing(widths, breaks, extra, justification, transform)
            return strike.driver_extents(
                widths, escapement, spacing=[space[0] for space in spaces], unit=strike.baseline_unit(transform)
            )
        if laid_out and not vertical_advances:
            # A slanted run reports the driver's summed advances.
            least = Fraction(scale) / Fraction(strike.slant[0]) if strike.slant is not None else Fraction(scale)
            return strike.driver_extents(
                strike.design_widths(characters, glyph_indices, raw=raw), escapement, least * device, spacing
            )
        return tuple(rounded(offset / scale) for offset in mapped_offsets[1:])

    if laid_out:
        # Each glyph lies at its 28.4 origin rounded half up to a whole pixel.
        widths = strike.design_widths(characters, glyph_indices, raw=raw)
        centres = None
        if vertical_advances:
            # GDI places paired advances as it places glyphs turned apart
            # from the run, laid out at the smaller axis's scale and mapped
            # through the page stretch: the steps are at the x axis's.
            least = float(strike.slant[0]) if strike.slant is not None else 1
            frame = []
            origins, paired_end = strike.paired_origins(
                widths,
                escapement,
                alignment,
                steps=[step / least for step in steps],
                rises=[float(value * scale * device * 16) / least for value in vertical_advances],
                frame=frame,
            )
            (drop_x, drop_y), centres, _, _ = frame
        else:
            placed = None
            if advances:
                # GDI places explicit advances by their logical sums.
                least = Fraction(scale) / Fraction(strike.slant[0]) if strike.slant is not None else Fraction(scale)
                unit = float32(float32(strike._driver_frame(escapement)[7] * 16) * float(least * device))
                placed = ([advance + extra for advance in advances], unit)
            origins, slanted_box = strike.slanted_layout(
                widths, escapement, alignment, device, spacing=spacing, steps=steps, placed=placed
            )
        # Both are offsets from the reference point's 28.4 device position.
        start_x, start_y = reference if scaled else precise_origin or (x, y)
        pixels = [(floor(start_x + Fraction(dx + 8, 16)), floor(start_y + Fraction(dy + 8, 16))) for dx, dy in origins]
        positioned = [
            (px + glyph.bearing[0], py + glyph.bearing[1], glyph)
            for glyph, (px, py) in zip(glyphs, pixels, strict=True)
        ]
        if centres is None:
            slanted_box = tuple((start_x + Fraction(dx, 16), start_y + Fraction(dy, 16)) for dx, dy in slanted_box)
        else:
            # The box bounds the glyphs' cells, each lifted by its rise.
            slanted_box = strike.oriented_box(
                widths, centres, (start_x * 16 + drop_x, start_y * 16 + drop_y), escapement
            )
            if position is not None:
                # The current position moves by the run's end, or back to its start.
                position = x + Fraction(paired_end[0], 16), y + Fraction(paired_end[1], 16)
    if advances:
        background_width = ceil(total * scale)
    elif raster:
        # Spacing a raster run in 16.16 fixed point leaves a fraction that the
        # opaque cell rounds up.
        background_width = -(-total // 65536)
    elif measured and not device_run:
        # A recording DC bounds the run by its rounded logical extent.
        background_width = ceil(rounded(Fraction(total, 65536) / scale) * scale)
    elif device_run or ansi_run:
        # The cell takes the rounded logical extent, in 28.4: under a
        # non-uniform GM_ADVANCED scale, or for a run of characters that the
        # ANSI code page holds.
        background_width = ceil(Fraction(rounded(rounded(Fraction(total, 65536) / scale) * scale * 16), 16))
    else:
        # Other runs floor it.
        background_width = ceil((Fraction(total, 65536) // scale) * scale)
    # An opaque run must also cover protruding ink on either side, even with
    # negative spacing or a final explicit advance smaller than the black box.
    # A raster font's run instead reaches past its end, and past each advance
    # cell, by the font's fixed overhangs.
    covers_ink = not raster
    # ClearType's filter adds a column on either side of a glyph, which does not
    # count here. Instead the whole cell is a pixel wider on the device, on both
    # sides and whichever way the run goes.
    filtered = not measured and any(glyph.channels == 3 for glyph in glyphs)
    cell_overhang, run_overhang = overhang if raster else (0, 0)
    right = (
        max(
            [origin_x + background_width]
            + [
                (
                    # ClearType ink counts from the glyph's logical offset in 28.4.
                    ceil(origin_x + Fraction(rounded(offset * 16), 16) + glyph.last_column)
                    if filtered
                    else ceil(origin_x + offset + glyph.bearing[0] + glyph.size[0])
                )
                if covers_ink
                else ceil(origin_x + offset + max(glyph.advance, (glyph.background_ink_span or (0, 0))[1]))
                + cell_overhang
                for glyph, offset in zip(glyphs, mapped_offsets[:-1], strict=True)
                if glyph.covered
            ]
        )
        + run_overhang
    )
    if getattr(font, "bold_overflow", False):
        # A simulated bold vector run reaches past its end by as much as any
        # of its glyphs reaches past that glyph's advance.
        overflow = max(
            (
                glyph.bearing[0] + glyph.size[0] - glyph.advance if glyph.overflow is None else glyph.overflow
                for glyph in glyphs
                if glyph.size[0]
            ),
            default=0,
        )
        right = max(right, origin_x + background_width + overflow)
    # The cell also widens left over protruding ink, to the glyph bitmap's
    # first column. A recording DC bounds only a run with explicit advances
    # so, and a run whose extent is floored is not.
    widens = advances or not measured and (device_run or ansi_run)
    left = min(
        [origin_x]
        + [
            origin_x + rounded(offset) + glyph.first_column
            for glyph, offset in zip(glyphs, mapped_offsets[:-1], strict=True)
            if glyph.size[0] and covers_ink and widens and glyph.covered
        ]
    )
    cell = getattr(font, "opaque_cell", None)
    top, bottom = (
        (baseline - font.ascent, baseline + font.descent) if cell is None else (baseline - cell[0], baseline + cell[1])
    )
    if filtered and not escapement % 1800:
        left, right = left - 1, right + 1
    elif filtered and not escapement % 900:
        top, bottom = top - 1, bottom + 1
    if vertical_advances:
        # PDY uses the positioned glyph bounds rather than one horizontal
        # cell strip. Horizontal bounds include the run origin and final
        # advance, plus protruding ink; GDI includes the rightmost column.
        left = min([left] + [origin_x + dx + glyph.bearing[0] for glyph, dx in zip(glyphs, offsets[:-1], strict=True)])
        # A raster run's cells already hold bold's pixel.
        right += 1 - run_overhang
        top += min(map(rounded, vertical_offsets[:-1]), default=0)
        bottom += max(map(rounded, vertical_offsets[:-1]), default=0)
    elif covers_ink and cell is None and reflected and not escapement % 900:
        # Through a transform that reflects an axis the opaque cell covers its far edge.
        right += 1
    # A turned or transformed vector run's opaque box keeps 28.4 corners.
    precise_box = cell is not None and (bool(escapement % 900) or placement is not None)

    def corner(px, py):
        if not precise_box:
            return project(px, py)
        if escapement % 900:
            return _escaped_corner(px, py, x, y, baseline, escapement, transform, reference)
        return _fixed_corner(px, py, x, y, placement, reference)

    background = (
        tuple(
            corner(px, py)
            for px, py in (
                (left, top),
                (right, top),
                (right, bottom),
                (left, bottom),
            )
        )
        if opaque
        else None
    )
    if background and slanted_box is not None:
        background = slanted_box
    if background and placed_box is not None:
        background = tuple(
            (Fraction(placed_start[0] + dx, 16), Fraction(placed_start[1] + dy, 16)) for dx, dy in placed_box
        )
    run_axis = _vector_run_axis(escapement, placement) if background and cell is not None else None
    if run_axis is not None:
        # A vector run turned or reflected by right angles also covers the
        # far edge of its box along the run: its bottom, or its right edge
        # reading leftward.
        xs, ys = [px for px, _ in background], [py for _, py in background]
        left, top, right, bottom = min(xs), min(ys), max(xs) + (run_axis == 0), max(ys) + (run_axis == 1)
        background = ((left, top), (right, top), (right, bottom), (left, bottom))
    if background and driver_steps is not None:
        # A 28.4 parallelogram from the run's start: along the baseline to
        # its rounded length plus the overhang, across from the ascent to
        # the descent.
        background = tuple(
            (Fraction(driver_start[0] + dx, 16), Fraction(driver_start[1] + dy, 16))
            for dx, dy in strike.driver_box(driver_widths, driver_total, [space[0] for space in driver_spacing])
        )
    if opaque and vertical_advances and escapement % 3600 and not laid_out:
        background = paired_background(
            glyphs,
            mapped_offsets[:-1],
            vertical_offsets[:-1],
            origin_x,
            baseline,
            font.background_cell,
            x,
            y,
            escapement,
        )
    decoration_spans = (
        tuple(
            (
                origin_x + dx + glyph.ink_span[0],
                baseline + rounded(dy),
                glyph.ink_span[1] - glyph.ink_span[0] + cell_overhang,
            )
            for glyph, dx, dy in zip(glyphs, offsets[:-1], vertical_offsets[:-1], strict=True)
        )
        if vertical_advances
        else ((origin_x, baseline, width),)
    )
    if driver_steps is not None and strike.rules:
        # One parallelogram per rule from the run's start rounded to a pixel,
        # offset by the driver's whole-pixel rule vector, along the rounded
        # sum of the advances and across its thickness vector.
        corner = [(value + 8) & ~15 for value in driver_start]
        rules = []
        for (ox, oy), (tx, ty) in strike.driver_rules():
            px, py = corner[0] + ox, corner[1] + oy
            ax, ay = driver_total
            corners = ((px, py), (px + ax, py + ay), (px + ax + tx, py + ay + ty), (px + tx, py + ty))
            rules.append(tuple((Fraction(cx, 16), Fraction(cy, 16)) for cx, cy in corners))
        extents = () if advances else measured_extents()
        return TextLayout(tuple(positioned), background, position, tuple(rules), extents=extents)
    if laid_out and vertical_advances and strike.rules:
        # Paired advances draw each glyph's rules from its pixel origin.
        rules = []
        widths = strike.design_widths(characters, glyph_indices, raw=raw)
        for (px, py), glyph_rules in zip(pixels, strike.oriented_rules(widths), strict=True):
            for (ox, oy), (ax, ay), (tx, ty) in glyph_rules:
                cx, cy = px * 16 + ox, py * 16 + oy
                corners = ((cx, cy), (cx + ax, cy + ay), (cx + ax + tx, cy + ay + ty), (cx + tx, cy + ty))
                rules.append(tuple((Fraction(x, 16), Fraction(y, 16)) for x, y in corners))
        return TextLayout(tuple(positioned), background, position, tuple(rules))
    if (slanted or turned_baseline) and strike.rules:
        # Each rule starts from the first glyph's pixel origin on the baseline,
        # built in device pixels through the logical-to-device matrix.
        first_x, first_y = pixels[0] if pixels else project(origin_x, baseline)
        device, matrix = 1, None
        if placement is not None:
            device, matrix = (transform[0], None) if scaled else (1, transform)
        rules = []
        for (sx, sy), (ax, ay), (tx, ty) in strike.slanted_rules(
            strike.design_widths(characters, glyph_indices, raw=raw),
            escapement,
            device,
            matrix,
            spacing=spacing,
            steps=steps,
        ):
            px, py = first_x * 16 + sx, first_y * 16 + sy
            corners = ((px, py), (px + ax, py + ay), (px + ax + tx, py + ay + ty), (px + tx, py + ty))
            rules.append(tuple((Fraction(cx, 16), Fraction(cy, 16)) for cx, cy in corners))
        extents = () if advances else measured_extents()
        return TextLayout(tuple(positioned), background, position, tuple(rules), extents=extents)
    # A decoration is (offset above the baseline, thickness), optionally
    # followed by a shift right and a trim from the right end of each span.
    decorations = tuple(
        tuple(
            project(px, py)
            for px, py in (
                (span_x + shift, span_y - offset),
                (span_x + shift + span_width - trim, span_y - offset),
                (span_x + shift + span_width - trim, span_y - offset + thickness),
                (span_x + shift, span_y - offset + thickness),
            )
        )
        for offset, thickness, shift, trim in ((*decoration, 0, 0)[:4] for decoration in font.decorations)
        for span_x, span_y, span_width in decoration_spans
    )
    extents = () if advances else measured_extents()
    return TextLayout(tuple(positioned), background, position, decorations, extents=extents)


def _fixed_corner(px, py, x, y, placement, reference=None):
    """A point placed about the reference point through ``placement``, each term rounded to 28.4."""
    m11, m12, m21, m22 = placement
    rx, ry = reference or (x, y)

    def contribution(distance, coefficient):
        return fixed(float32(float32(distance) * coefficient))

    return (
        Fraction(rx * 16 + contribution(px - x, m11) + contribution(py - y, m21), 16),
        Fraction(ry * 16 + contribution(px - x, m12) + contribution(py - y, m22), 16),
    )


def _escaped_corner(px, py, x, y, baseline, escapement, transform=None, reference=None):
    """A corner of a turned vector run's box.

    The baseline's offset from the reference point, the corner's offset
    across the baseline and its offset along it each turn in logical units
    and truncate toward zero in 28.4. A GM_ADVANCED run maps their sum
    through its world-to-device transform and floors it to 28.4.
    """
    sine, cosine = text_rotation(escapement)
    rx, ry = reference or (x, y)
    m11, m12, m21, m22 = transform or (1, 0, 0, 1)

    def turned(dx, dy):
        dx, dy = float(dx), float(dy)
        return int((dx * cosine + dy * sine) * 16), int((dy * cosine - dx * sine) * 16)

    offsets = (turned(0, baseline - y), turned(0, py - baseline), turned(px - x, 0))
    u = sum(dx for dx, _ in offsets)
    v = sum(dy for _, dy in offsets)
    return (
        Fraction(rx * 16 + floor(u * m11 + v * m21), 16),
        Fraction(ry * 16 + floor(u * m12 + v * m22), 16),
    )


def _vector_run_axis(escapement, placement):
    """The device axis (0 for x, 1 for y) a right-angled vector run's box widens along, or None."""
    if placement is None:
        if not escapement % 3600 or escapement % 900:
            return None
        return 1 if escapement % 1800 else 0
    m11, m12, m21, m22 = placement
    if m11 > 0 and not m12:
        return None
    if not m12 and not m21:
        return 0
    if not m11 and not m22:
        return 1
    return None


def paired_background(glyphs, offsets, vertical_offsets, origin_x, baseline, cell, x, y, escapement):
    """Bound positioned glyph cells in font space, then realize their corners."""
    left = min(
        origin_x + dx + glyph.background_ink_span[0] - Fraction(1, 4) for glyph, dx in zip(glyphs, offsets, strict=True)
    )
    right = max(
        origin_x + dx + glyph.background_ink_span[1] + Fraction(1, 4) for glyph, dx in zip(glyphs, offsets, strict=True)
    )
    top = baseline + min(vertical_offsets) - cell[0]
    bottom = baseline + max(vertical_offsets) + cell[1]
    sine, cosine = text_rotation(escapement)

    def contribution(distance, coefficient):
        return fixed(float32(float32(distance) * coefficient))

    corners = tuple(
        (
            Fraction(x * 16 + contribution(px - x, cosine) + contribution(py - y, sine), 16),
            Fraction(y * 16 + contribution(py - y, cosine) - contribution(px - x, sine), 16),
        )
        for px, py in ((left, top), (right, top), (right, bottom), (left, bottom))
    )
    if escapement % 900 == 0:
        left, top = (min(p[i] for p in corners) // 1 for i in range(2))
        right, bottom = (ceil(max(p[i] for p in corners)) for i in range(2))
        if escapement % 1800:
            bottom += 1
        else:
            right += 1
        return ((left, top), (right, top), (right, bottom), (left, bottom))
    return corners
