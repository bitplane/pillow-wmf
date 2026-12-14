#!/usr/bin/env python3
"""Survey which EMF+ features real files use, and which issues they wait for.

    python -I scripts/survey-emfplus.py CORPUS... [--done 47,48,49] [--files] [--json REPORT]

Reads every EMF under the given paths, also those inside WMFs and Office
documents, and follows its EMF+ records as GDI+ does: object table, graphics
state, and the checks of ``emfplus.validation``. A feature therefore counts
where something is drawn with it, not where a file merely mentions it. See
docs/emfplus-corpus.md.
"""

import argparse
import io
import json
import os
import sys
import warnings
from collections import Counter, defaultdict
from collections.abc import Iterator
from copy import replace
from dataclasses import dataclass, field, fields, is_dataclass
from enum import IntEnum, IntFlag
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

from embedded_metafiles import LIMITS, find, has_emf_plus, parse  # noqa: E402
from PIL import Image  # noqa: E402

from pillow_wmf import emf  # noqa: E402
from pillow_wmf.binary import FormatError  # noqa: E402
from pillow_wmf.emfplus import (  # noqa: E402
    ObjectAssembler,
    Payload,
    UnknownObject,
    UnknownRecord,
    brushes,
    drawing,
    fixed,
    objects,
    paths,
    pens,
    regions,
    system,
    validation,
)
from pillow_wmf.emfplus import constants as c  # noqa: E402
from pillow_wmf.emfplus.images import Bitmap, MetafileImage  # noqa: E402

# What the issues of the epic cover. Each needs the first two.
ISSUES = {
    47: "playback modes, dual files, GetDC",
    48: "coordinate pipeline",
    49: "aliased fills and strokes",
    50: "clipping and regions",
    51: "anti-aliased rasteriser",
    52: "hatch, texture and gradient brushes",
    53: "images and interpolation",
    54: "compositing and alpha",
    55: "text",
    56: "custom caps, effects, rare records",
}
MAX_NESTING = 4
MAX_PIXELS = 16_777_216  # Of an image decoded to look for transparency.
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
SMOOTH = (c.SmoothingMode.HIGH_QUALITY, c.SmoothingMode.ANTI_ALIAS_8X4, c.SmoothingMode.ANTI_ALIAS_8X8)
CODECS = {b"\x89PNG": "PNG", b"\xff\xd8\xff": "JPEG", b"GIF8": "GIF", b"II*\0": "TIFF", b"MM\0*": "TIFF", b"BM": "BMP"}

# The EMF records that draw, for GetDC regions.
E = emf.constants.RecordType
GDI_DRAWING = frozenset(
    kind
    for kind in E
    if kind.name.startswith(("POLY", "FILL", "FRAME", "PAINT", "STROKE", "EXTTEXT", "SMALLTEXT", "INVERT", "GRADIENT"))
    or kind.name.endswith(("BLT", "BLEND", "DIBITS", "LINETO", "FLOODFILL", "TODEVICE"))
    or kind.name in ("ELLIPSE", "RECTANGLE", "ROUNDRECT", "ARC", "ARCTO", "ANGLEARC", "CHORD", "PIE", "SETPIXELV")
)


def name_of(enum: type[IntEnum], value: int) -> str:
    try:
        return enum(value).name
    except ValueError:
        return f"{value:#x}"


def flag_names(enum: type[IntFlag], value: int) -> list[str]:
    known = [flag.name for flag in enum if value & flag]
    rest = value & ~sum(enum)
    return known + ([f"{rest:#x}"] if rest else [])


def multiply(a, b):
    """The matrix that applies ``a`` and then ``b``."""
    return (
        a[0] * b[0] + a[1] * b[2],
        a[0] * b[1] + a[1] * b[3],
        a[2] * b[0] + a[3] * b[2],
        a[2] * b[1] + a[3] * b[3],
        a[4] * b[0] + a[5] * b[2] + b[4],
        a[4] * b[1] + a[5] * b[3] + b[5],
    )


def surplus(value) -> bool:
    """Whether an object, or one within it, has bytes after the fields the record layer knows."""
    if isinstance(value, tuple):
        return any(map(surplus, value))
    if not is_dataclass(value):
        return False
    if getattr(value, "trailing", b"") and not isinstance(value, Bitmap):
        return True
    return any(surplus(getattr(value, item.name)) for item in fields(value))


def transparent(image: Bitmap, codec: str) -> bool:
    """Whether a bitmap has a pixel, or a colour in its palette, that is not opaque."""
    if not image.compressed:
        if image.pixel_format in (c.PixelFormat.ARGB_32BPP, c.PixelFormat.PARGB_32BPP):
            return set(image.data[3 : image.row_size * image.height : 4]) != {0xFF}
        return image.palette is not None and any(color >> 24 != 0xFF for color in image.palette.colors)
    if codec not in CODECS.values():
        return False
    try:
        with Image.open(io.BytesIO(image.data), formats=[codec]) as picture:
            if picture.width * picture.height > MAX_PIXELS:
                return picture.has_transparency_data
            return picture.convert("RGBA").getchannel("A").getextrema()[0] < 0xFF
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False


@dataclass(frozen=True)
class State:
    """What GDI+ saves and restores, as far as it selects features."""

    smoothing: int = c.SmoothingMode.DEFAULT
    hint: int = c.TextRenderingHint.SYSTEM_DEFAULT
    interpolation: int = c.InterpolationMode.DEFAULT
    offset: int = c.PixelOffsetMode.DEFAULT
    compositing: int = c.CompositingMode.SOURCE_OVER
    quality: int = c.CompositingQuality.DEFAULT
    unit: int = c.UnitType.DISPLAY
    scale: float = 1.0
    world: tuple = IDENTITY
    clip: frozenset[str] = frozenset()


@dataclass
class Survey:
    """The features and needs of one metafile."""

    features: Counter = field(default_factory=Counter)
    needs: dict[int, Counter] = field(default_factory=lambda: defaultdict(Counter))
    notes: list[str] = field(default_factory=list)
    exact: bool = True

    def count(self, group: str, name: str):
        self.features[group, name] += 1

    def need(self, issue: int, reason: str):
        self.needs[issue][reason] += 1

    def note(self, text: str, exact: bool = True):
        if text not in self.notes:
            self.notes.append(text)
        self.exact &= exact


class Player:
    """Follows the EMF+ records of one metafile and reports what it draws."""

    def __init__(self, survey: Survey, nesting: int = 0):
        self.survey = survey
        self.nesting = nesting
        self.assembler = ObjectAssembler(LIMITS)
        self.state = State()
        self.saved: list[tuple[int, bool, State]] = []
        self.objects: dict[int, object] = {}
        self.effect: str | None = None
        self.headers = 0
        self.gdi = False

    def play(self, metafile: emf.Metafile):
        survey = self.survey
        group = "Nested metafile" if self.nesting else "File"
        header = validation.file_header(metafile)
        if header is None:
            carried = any(getattr(record, "emf_plus", False) for record in metafile.records)
            kind = "EMF whose EMF+ lacks a valid header in front" if carried else "EMF without EMF+"
            survey.count(group, kind)
        else:
            kind = "dual" if header.dual else "EMF+ only"
            survey.count(group, kind)
            survey.count(group, f"version {header.version & 0xFFF}")
            survey.count(group, "display reference" if header.device_flags & 1 else "printer reference")
            survey.count(group, f"{header.dpi_x} x {header.dpi_y} DPI")
        survey.need(47, f"{group.lower()}: {kind}")
        for record in metafile.records:
            if getattr(record, "emf_plus", False):
                if not self.comment(record.data, live=header is not None):
                    return
            elif header is not None and emf.records.record_type(record) in GDI_DRAWING:
                if self.gdi:
                    kind = E(emf.records.record_type(record)).name
                    survey.count("GDI drawing after GetDC", kind)
                    survey.need(47, "GDI drawing after GetDC")
                elif not header.dual:
                    survey.count(group, "EMF+ only, with GDI drawing outside GetDC")
        if self.headers > 1:
            survey.count(group, "more than one EMF+ header")
        if self.assembler.pending:
            survey.note("a split object never gets its last part")

    def comment(self, data: bytes, live: bool) -> bool:
        """Follow one EMF+ comment; False where GDI+ ends the playback."""
        survey = self.survey
        try:
            payload = Payload.from_bytes(data, limits=LIMITS)
        except FormatError as error:
            survey.note(f"comment not decoded: {error}", exact=False)
            return False
        if payload.to_bytes() != data:
            survey.note("comment bytes differ after a round trip", exact=False)
        if not payload.valid:
            survey.note("a record's sizes are wrong, which ends GDI+'s playback")
        elif payload.trailing:
            survey.note("less than a record after the last one of a comment")
        for part in payload.records:
            self.inspect(part)
            record = self.assembler.add(part)
            if record is not None and live:
                # GDI records play from a GetDC record up to the next EMF+ record.
                self.gdi = False
                self.record(record)
        return payload.valid

    def inspect(self, record):
        """Count a record as stored, whether or not it takes effect."""
        survey = self.survey
        if isinstance(record, UnknownRecord):
            kind = name_of(c.RecordType, record.type)
            survey.count("Records", kind)
            why = "unknown type" if record.type not in set(c.RecordType) else "data does not fit the fields"
            survey.note(f"opaque record {kind}: {why}")
            return
        survey.count("Records", record.kind.name)
        self.headers += record.kind == c.RecordType.HEADER
        if record.reserved_flags:
            survey.count("Flags without a known meaning", f"{record.kind.name} {record.reserved_flags:#06x}")
        if record.trailing:
            survey.count("Bytes after the known fields", record.kind.name)
        if isinstance(record, drawing.PointsRecord):
            survey.count("Coordinates", f"points {record.points.encoding.name.lower()}")
        elif "compressed" in record.flag_fields:
            survey.count("Coordinates", "rectangles integer" if record.compressed else "rectangles float")

    def record(self, record):
        kind = None if isinstance(record, UnknownRecord) else record.kind
        if kind == c.RecordType.OBJECT:
            self.define(record)
        elif not validation.accepted(record):
            if kind is not None:
                self.survey.count("Records without effect", kind.name)
        elif (handler := getattr(self, f"on_{kind.name.lower()}", None)) is not None:
            handler(record)
        elif isinstance(record, SHAPES):
            self.shape(record)

    # Objects

    def define(self, record: system.Object):
        survey = self.survey
        value = record.decode(LIMITS)
        if value.to_bytes() != record.data:
            survey.note(f"object bytes differ after a round trip: {record.type_name}", exact=False)
        if isinstance(value, UnknownObject):
            survey.note(f"opaque object {record.type_name}: data does not fit the fields")
            value = record.interpret(LIMITS)
        survey.count("Objects", type(value).__name__ if value is not None else f"opaque {record.type_name}")
        if surplus(value):
            survey.count("Bytes after the known fields", type(value).__name__)
        if not validation.accepted(record):
            survey.count("Records without effect", "OBJECT")
            return
        accepted = validation.object_accepted(value)
        if not accepted:
            survey.count("Objects GDI+ refuses", record.type_name)
        self.objects[record.object_id] = value if accepted else None
        if isinstance(value, paths.Path):
            survey.count("Coordinates", f"path {value.points.encoding.name.lower()}")
            if value.types.run_length:
                survey.count("Coordinates", "path types run-length")

    def lookup(self, index: int, kind: type):
        if index == validation.NO_OBJECT:
            return None
        value = self.objects.get(index)
        if index >= validation.OBJECT_SLOTS or not isinstance(value, kind):
            value = self.objects.get(validation.DEFAULT_OBJECT)
        return value if isinstance(value, kind) else None

    # State

    def change(self, **values):
        self.state = replace(self.state, **values)

    def on_setantialiasmode(self, record):
        mode = record.mode
        if not mode and record.anti_alias:
            mode = c.SmoothingMode.ANTI_ALIAS_8X4  # Version 1.0 writes the bit alone.
        self.change(smoothing=mode)

    def on_settextrenderinghint(self, record):
        self.change(hint=record.hint)

    def on_setinterpolationmode(self, record):
        self.change(interpolation=record.mode)

    def on_setpixeloffsetmode(self, record):
        self.change(offset=record.mode)

    def on_setcompositingmode(self, record):
        self.change(compositing=record.mode)

    def on_setcompositingquality(self, record):
        self.change(quality=record.quality)

    def on_setpagetransform(self, record):
        self.change(unit=record.unit, scale=record.scale)

    def on_setworldtransform(self, record):
        self.change(world=record.matrix)

    def on_resetworldtransform(self, record):
        self.change(world=IDENTITY)

    def transform(self, matrix, append):
        world = self.state.world
        self.change(world=multiply(world, matrix) if append else multiply(matrix, world))

    def on_multiplyworldtransform(self, record):
        self.transform(record.matrix, record.append)

    def on_translateworldtransform(self, record):
        self.transform((1.0, 0.0, 0.0, 1.0, record.dx, record.dy), record.append)

    def on_scaleworldtransform(self, record):
        self.transform((record.sx, 0.0, 0.0, record.sy, 0.0, 0.0), record.append)

    def on_rotateworldtransform(self, record):
        # Only whether the axes turn matters here, so any odd angle will do.
        turned = (0.6, 0.8, -0.8, 0.6, 0.0, 0.0) if record.angle % 90 else IDENTITY
        self.transform(turned, record.append)

    def save(self, index, container):
        self.saved.append((index, container, self.state))

    def restore(self, index, container):
        for position in reversed(range(len(self.saved))):
            if self.saved[position][:2] == (index, container):
                self.state = self.saved[position][2]
                del self.saved[position:]
                return

    def on_save(self, record):
        self.save(record.stack_index, False)

    def on_restore(self, record):
        self.restore(record.stack_index, False)

    def on_begincontainernoparams(self, record):
        self.save(record.stack_index, True)
        # A container starts with default modes under the transform and clip so far.
        self.state = State(world=self.state.world, clip=self.state.clip | {"container"})

    on_begincontainer = on_begincontainernoparams

    def on_endcontainer(self, record):
        self.restore(record.stack_index, True)

    def on_resetclip(self, record):
        self.change(clip=self.state.clip & {"container"})

    def clip(self, kind, combine):
        mode = name_of(c.CombineMode, combine).lower()
        if combine == c.CombineMode.REPLACE:
            self.change(clip=self.state.clip & {"container"} | {f"clip: {kind}"})
        else:
            self.change(clip=self.state.clip | {f"clip: {kind}", f"clip: combined by {mode}"})

    def on_setcliprect(self, record):
        self.clip("rectangle", record.combine)

    def on_setclippath(self, record):
        if self.lookup(record.path, paths.Path) is not None:
            self.clip("path", record.combine)

    def on_setclipregion(self, record):
        region = self.lookup(record.region, regions.Region)
        if region is None:
            return
        kinds = {node.type for node in region.nodes}
        if kinds == {c.RegionNodeType.INFINITE} and record.combine == c.CombineMode.REPLACE:
            self.on_resetclip(record)
            return
        self.clip("region of " + region_contents(region), record.combine)

    # Drawing

    def on_getdc(self, record):
        self.gdi = True

    def on_serializableobject(self, record):
        effect = record.effect(LIMITS)
        self.effect = type(effect).__name__ if effect is not None else str(record.guid)

    def on_multiformatstart(self, record):
        self.survey.need(56, "multi-format section")

    def on_settsgraphics(self, record):
        self.survey.need(56, "terminal-server record")

    on_settsclip = on_settsgraphics

    def draw(self, what: str):
        """Needs that any drawing has, from the state alone."""
        survey, state = self.survey, self.state
        survey.count("Drawing", what)
        survey.need(48, "any drawing")
        if state.unit not in (c.UnitType.DISPLAY, c.UnitType.PIXEL, c.UnitType.WORLD) or state.scale != 1:
            survey.need(48, "page unit or scale")
        survey.count("Page unit", f"{name_of(c.UnitType, state.unit)} x {state.scale:g}")
        a, b, e, d, *_ = state.world
        if b or e:
            turn = "rotated or skewed"
        elif a == d == 1:
            turn = "unscaled"
        else:
            turn = "mirrored" if a < 0 or d < 0 else "scaled"
        survey.count("World transform", turn)
        if turn != "unscaled":
            survey.need(48, f"world transform: {turn}")
        if "container" in state.clip:
            survey.need(48, "container")
        survey.count("Pixel offset mode", name_of(c.PixelOffsetMode, state.offset))
        if state.offset in (c.PixelOffsetMode.HIGH_QUALITY, c.PixelOffsetMode.HALF):
            survey.need(48, "half-pixel offset")
        for kind in state.clip - {"container"}:
            survey.need(50, kind)
            survey.count("Clip", kind.removeprefix("clip: "))
        if not state.clip - {"container"}:
            survey.count("Clip", "none")
        survey.count("Compositing mode", name_of(c.CompositingMode, state.compositing))
        survey.count("Compositing quality", name_of(c.CompositingQuality, state.quality))
        if state.compositing == c.CompositingMode.SOURCE_COPY:
            survey.need(54, "source copy")
        if state.quality in (c.CompositingQuality.HIGH_QUALITY, c.CompositingQuality.GAMMA_CORRECTED):
            survey.need(54, "gamma correction")

    def colors(self, *values: int):
        alphas = {value >> 24 for value in values}
        if alphas == {0xFF}:
            name = "opaque"
        elif alphas == {0}:
            name = "invisible"
        else:
            name = "translucent"
            self.survey.need(54, "translucent brush or pen")
        self.survey.count("Colour alpha", name)

    def brush(self, brush: brushes.Brush, use: str):
        survey = self.survey
        survey.count("Brush", f"{use}: {type(brush).__name__}")
        if isinstance(brush, brushes.SolidBrush):
            self.colors(brush.color)
            return
        reason = {
            brushes.HatchBrush: "hatch",
            brushes.TextureBrush: "texture",
            brushes.LinearGradientBrush: "linear gradient",
            brushes.PathGradientBrush: "path gradient",
        }[type(brush)]
        survey.need(52, reason)
        if isinstance(brush, brushes.HatchBrush):
            survey.count("Brush option", "hatch " + name_of(c.HatchStyle, brush.style))
            self.colors(brush.foreground, brush.background)
            return
        survey.count("Brush option", f"{reason}: wrap {name_of(c.WrapMode, brush.wrap_mode)}")
        for option in ("transform", "preset_colors", "horizontal_blend", "vertical_blend", "blend", "focus_scales"):
            if getattr(brush, option, None) is not None:
                survey.count("Brush option", f"{reason}: {option.replace('_', ' ')}")
        if brush.gamma_corrected:
            survey.count("Brush option", f"{reason}: gamma corrected")
        if isinstance(brush, brushes.TextureBrush):
            survey.need(53, "texture image")
            self.bitmap(brush.image, "texture")
            return
        if isinstance(brush, brushes.LinearGradientBrush):
            ends = brush.colors[:2]
        else:
            ends = (brush.center_color, *brush.surround_colors)
            survey.count("Brush option", f"{reason}: boundary {type(brush.boundary).__name__.lower()}")
        self.colors(*(brush.preset_colors.colors if brush.preset_colors else ends))

    def fill(self, record) -> bool:
        """The brush of a fill or text record; False if GDI+ finds none and draws nothing."""
        if record.color_brush:
            self.survey.count("Brush", "fill: colour in the record")
            self.colors(record.brush)
            return True
        if (brush := self.lookup(record.brush, brushes.Brush)) is None:
            return False
        self.brush(brush, "fill")
        return True

    def pen(self, pen: pens.Pen):
        survey = self.survey
        self.brush(pen.brush, "pen")
        unit = name_of(c.UnitType, pen.unit)
        survey.count("Pen", f"width {'0' if pen.width == 0 else 'set'}, unit {unit}")
        for option, enum, plain in (
            ("start_cap", c.LineCap, c.LineCap.FLAT),
            ("end_cap", c.LineCap, c.LineCap.FLAT),
            ("dash_cap", c.DashCap, c.DashCap.FLAT),
            ("join", c.LineJoin, c.LineJoin.MITER),
            ("line_style", c.LineStyle, c.LineStyle.SOLID),
            ("alignment", c.PenAlignment, c.PenAlignment.CENTER),
        ):
            value = getattr(pen, option)
            if value is not None and value != plain:
                survey.count("Pen", f"{option.replace('_', ' ')} {name_of(enum, value)}")
        if pen.transform is not None and pen.transform != IDENTITY:
            survey.count("Pen", "transform")
        if pen.dash_offset:
            survey.count("Pen", "dash offset")
        if validation.compound_used(pen) and pen.compound != (0.0, 1.0):
            survey.count("Pen", "compound")
        for cap, value in (pen.custom_start_cap, pen.start_cap), (pen.custom_end_cap, pen.end_cap):
            if cap is not None and value == c.LineCap.CUSTOM:
                name = "arrow cap" if isinstance(cap, paths.AdjustableArrowCap) else "custom line cap"
                survey.count("Pen", name)
                survey.need(56, name)

    def shape(self, record):
        kind = record.kind.name
        needs_path = "path" in record.flag_fields
        path = self.lookup(record.path, paths.Path) if needs_path else None
        if needs_path and path is None:
            self.survey.count("Records without effect", kind)
            return
        if "pen" in record.flag_fields or hasattr(record, "pen"):
            pen = self.lookup(record.pen, pens.Pen)
            drawn = pen is not None
            if drawn:
                self.pen(pen)
        else:
            drawn = self.fill(record)
        if not drawn:
            self.survey.count("Records without effect", kind)
            return
        self.draw(kind)
        self.smooth(kind)
        self.survey.need(49, "fill" if kind.startswith("FILL") else "stroke")

    def smooth(self, kind):
        self.survey.count("Smoothing mode", name_of(c.SmoothingMode, self.state.smoothing))
        if self.state.smoothing in SMOOTH:
            self.survey.need(51, "anti-aliased " + ("fill" if kind.startswith("FILL") else "stroke"))

    def on_clear(self, record):
        self.draw("CLEAR")
        self.survey.need(49, "clear")
        self.colors(record.color)

    def on_fillregion(self, record):
        region = self.lookup(record.region, regions.Region)
        if region is None or not self.fill(record):
            self.survey.count("Records without effect", "FILLREGION")
            return
        self.draw("FILLREGION")
        self.smooth("FILLREGION")
        self.survey.need(50, "region fill")

    def bitmap(self, image: Bitmap, use: str):
        survey = self.survey
        if image.compressed:
            name = next((name for magic, name in CODECS.items() if image.data.startswith(magic)), "unknown file")
        else:
            name = name_of(c.PixelFormat, image.pixel_format)
        alpha = transparent(image, name)
        survey.count("Image", f"{use}: {name}{' with transparency' if alpha else ''}")
        survey.need(53, "image file decoder" if image.compressed else "pixels")
        if alpha:
            survey.need(54, "transparent image")

    def image(self, record):
        kind = record.kind.name
        survey = self.survey
        image = self.lookup(record.image, (Bitmap, MetafileImage))
        effect, self.effect = (self.effect, None) if getattr(record, "effect", False) else (None, self.effect)
        if image is None:
            survey.count("Records without effect", kind)
            return
        self.draw(kind)
        survey.need(53, "image")
        survey.count("Interpolation mode", name_of(c.InterpolationMode, self.state.interpolation))
        if effect is not None:
            survey.count("Effect", effect)
            survey.need(56, "effect")
        attributes = self.lookup(record.attributes, objects.ImageAttributes)
        if attributes is not None:
            survey.count("Image", f"attributes: wrap {name_of(c.WrapMode, attributes.wrap_mode)}")
        if isinstance(image, Bitmap):
            self.bitmap(image, "drawn")
            return
        survey.count("Image", f"drawn: {name_of(c.MetafileType, image.metafile_type)} metafile")
        survey.need(53, "nested metafile")
        if self.nesting >= MAX_NESTING:
            survey.note("metafiles nested too deeply to follow")
            return
        placeable = image.metafile_type == c.MetafileType.WMF_PLACEABLE
        try:
            nested = image.metafile(LIMITS) if placeable else parse(image.data)
        except FormatError as error:
            survey.note(f"nested metafile not decoded: {error}")
            return
        if placeable:
            survey.count("Nested metafile", "WMF")
            survey.need(47, "nested metafile: WMF")
            return
        Player(survey, self.nesting + 1).play(nested)

    on_drawimage = on_drawimagepoints = image

    def text(self, record):
        survey = self.survey
        font = self.lookup(record.font, objects.Font)
        if font is None or not self.fill(record):
            survey.count("Records without effect", record.kind.name)
            return False
        self.draw(record.kind.name)
        survey.need(55, record.kind.name)
        survey.count("Text rendering hint", name_of(c.TextRenderingHint, self.state.hint))
        style = " ".join(flag_names(c.FontStyle, font.style)).lower() or "regular"
        survey.count("Font", f"{font.family} {style}")
        survey.count("Font unit", name_of(c.UnitType, font.unit))
        return True

    def on_drawstring(self, record):
        if not self.text(record):
            return
        survey = self.survey
        format = self.lookup(record.format, objects.StringFormat)
        if format is None:
            survey.count("String format", "none")
            return
        for flag in flag_names(c.StringFormatFlag, format.flags):
            survey.count("String format", f"flag {flag}")
        survey.count("String format", f"alignment {name_of(c.StringAlignment, format.alignment)}")
        survey.count("String format", f"line alignment {name_of(c.StringAlignment, format.line_alignment)}")
        survey.count("String format", f"trimming {name_of(c.StringTrimming, format.trimming)}")
        if format.hotkey_prefix:
            survey.count("String format", f"hotkey prefix {name_of(c.HotkeyPrefix, format.hotkey_prefix)}")
        if format.tab_stops:
            survey.count("String format", "tab stops")

    def on_drawdriverstring(self, record):
        if not self.text(record):
            return
        for option in flag_names(c.DriverStringOption, record.options) or ["none"]:
            self.survey.count("Driver string", f"option {option}")
        if record.matrix is not None and record.matrix != IDENTITY:
            self.survey.count("Driver string", "matrix")


SHAPES = (
    drawing.RectRecord,
    drawing.RectsRecord,
    drawing.PointsRecord,
    fixed.FillPath,
    fixed.DrawPath,
    fixed.StrokeFillPath,
)


def region_contents(region: regions.Region) -> str:
    kinds = {node.type for node in region.nodes}
    names = sorted(name_of(c.RegionNodeType, kind).lower() for kind in kinds if kind & c.REGION_LEAF)
    return " and ".join(names) + (", combined" if len(region.nodes) > 1 else "")


def survey_emf(data: bytes) -> Survey | None:
    """The survey of one EMF, or None if it has no EMF+ comment."""
    if not has_emf_plus(data):
        return None
    result = Survey()
    Player(result).play(parse(data))
    return result


# Corpus


@dataclass
class Corpus:
    """Surveys by the hash of their metafile, so that a copy counts once."""

    surveys: dict[str, Survey] = field(default_factory=dict)
    places: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    documents: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    scanned: int = 0
    plain: set[str] = field(default_factory=set)

    def add(self, document: str, data: bytes):
        self.scanned += 1
        for location, metafile in find(data):
            key = sha256(metafile).hexdigest()
            if key not in self.surveys and key not in self.plain:
                survey = survey_emf(metafile)
                if survey is None:
                    self.plain.add(key)
                else:
                    self.surveys[key] = survey
            if key in self.surveys:
                self.places[key].append(f"{document}!{location}" if location else document)
                self.documents[document].add(key)


def files_below(roots: list[Path]) -> Iterator[tuple[str, Path]]:
    for root in roots:
        if root.is_file():
            yield root.name, root
        for directory, names, files in os.walk(root):
            names[:] = sorted(name for name in names if name != ".git")
            for name in sorted(files):
                path = Path(directory, name)
                if path.is_file() and not path.is_symlink():
                    yield path.relative_to(root).as_posix(), path


def complete(corpus: Corpus, done: frozenset[int]) -> tuple[int, int]:
    """How many metafiles, and how many documents with all of theirs, need nothing beyond ``done``."""
    whole = {key for key, survey in corpus.surveys.items() if survey.needs.keys() <= done}
    return len(whole), sum(keys <= whole for keys in corpus.documents.values())


def best_order(corpus: Corpus) -> list[int]:
    """The order of the issues that completes the most documents soonest.

    It maximises the completed documents summed over every step, then the
    metafiles. Issues that no file needs come last.
    """
    issues = sorted({issue for survey in corpus.surveys.values() for issue in survey.needs})
    best: dict[frozenset[int], tuple[tuple[int, int], list[int]]] = {frozenset(): ((0, 0), [])}
    for _ in issues:
        following = {}
        for done, (score, order) in best.items():
            for issue in issues:
                if issue in done:
                    continue
                step = done | {issue}
                if step not in following:
                    following[step] = []
                following[step].append((score, order + [issue]))
        best = {}
        for step, candidates in following.items():
            metafiles, documents = complete(corpus, step)
            score, order = max(candidates, key=lambda item: (item[0], [-issue for issue in item[1]]))
            best[step] = ((score[0] + documents, score[1] + metafiles), order)
    order = next(iter(best.values()))[1]
    return order + [issue for issue in ISSUES if issue not in order]


def tally(corpus: Corpus, counters) -> list[dict]:
    """Rows of a name with its documents, metafiles and uses, most widespread first."""
    rows = defaultdict(lambda: [set(), 0])
    for key, counter in counters:
        for name, uses in counter.items():
            rows[name][0].add(key)
            rows[name][1] += uses
    result = [
        {
            "name": name,
            "documents": sum(bool(keys & held) for held in corpus.documents.values()),
            "metafiles": len(keys),
            "uses": uses,
        }
        for name, (keys, uses) in rows.items()
    ]
    return sorted(result, key=lambda row: (-row["documents"], -row["metafiles"], -row["uses"], row["name"]))


def steps(corpus: Corpus, order: list[int]) -> list[dict]:
    """What is complete after each issue of ``order``."""
    result = []
    for position, issue in enumerate(order, 1):
        metafiles, documents = complete(corpus, frozenset(order[:position]))
        result.append({"issue": issue, "documents": documents, "metafiles": metafiles})
    return result


def report(corpus: Corpus, done: list[int]) -> dict:
    surveys = corpus.surveys
    groups = defaultdict(list)
    for key, survey in surveys.items():
        grouped = defaultdict(dict)
        for (group, name), uses in survey.features.items():
            grouped[group][name] = uses
        for group, counter in grouped.items():
            groups[group].append((key, counter))

    issues = []
    for issue in ISSUES:
        needing = [(key, survey.needs[issue]) for key, survey in surveys.items() if issue in survey.needs]
        keys = {key for key, _ in needing}
        issues.append(
            {
                "issue": issue,
                "documents": sum(bool(keys & held) for held in corpus.documents.values()),
                "metafiles": len(keys),
                "reasons": tally(corpus, needing),
            }
        )
    sets = Counter(tuple(sorted(survey.needs)) for survey in surveys.values())
    blocked = Counter(issue for survey in surveys.values() for issue in survey.needs.keys() - set(done))
    return {
        "files_scanned": corpus.scanned,
        "documents": len(corpus.documents),
        "metafiles": len(surveys),
        "plain_metafiles": len(corpus.plain),
        "round_trip": {
            "exact": sum(survey.exact for survey in surveys.values()),
            "notes": [
                {"file": corpus.places[key][0], "exact": survey.exact, "notes": survey.notes}
                for key, survey in sorted(surveys.items(), key=lambda item: corpus.places[item[0]][0])
                if survey.notes
            ],
        },
        "issues": issues,
        "order": steps(corpus, best_order(corpus)),
        "combinations": [
            {"issues": list(needs), "metafiles": number}
            for needs, number in sorted(sets.items(), key=lambda item: (-item[1], item[0]))
        ],
        "done": {
            "order": steps(corpus, done),
            "still_needed": [
                {"issue": issue, "metafiles": number}
                for issue, number in sorted(blocked.items(), key=lambda item: (-item[1], item[0]))
            ],
        },
        "features": {group: tally(corpus, counters) for group, counters in sorted(groups.items())},
    }


def print_rows(rows: list[dict], indent: str = "  "):
    for row in rows:
        print(f"{indent}{row['documents']:6} {row['metafiles']:6} {row['uses']:9}  {row['name']}")


def print_steps(order: list[dict]):
    for step in order:
        print(f"  {step['documents']:6} {step['metafiles']:6}  #{step['issue']} {ISSUES[step['issue']]}")


def print_report(result: dict):
    total = result["documents"], result["metafiles"]
    print(f"{result['files_scanned']} files read. {total[0]} documents hold {total[1]} distinct EMFs with EMF+,")
    print(f"and there are {result['plain_metafiles']} distinct EMFs without.")

    trip = result["round_trip"]
    print(f"\nRound trip: {trip['exact']} of {total[1]} exact")
    for item in trip["notes"]:
        for note in item["notes"]:
            print(f"  {'' if item['exact'] else 'FAILED '}{item['file']}: {note}")

    print("\nNeeds by issue: documents, metafiles, uses")
    for item in result["issues"]:
        issue = item["issue"]
        numbers = f"{item['documents']:6} {item['metafiles']:6}"
        print(f"  {numbers}  #{issue} {ISSUES[issue]}")
        print_rows(item["reasons"], "      ")

    print("\nBest order, with what is complete after each step: documents, metafiles")
    print_steps(result["order"])
    if result["done"]["order"]:
        print("\nThe given order, with what is complete after each step: documents, metafiles")
        print_steps(result["done"]["order"])
        if result["done"]["still_needed"]:
            print("  The other metafiles still need:")
        for need in result["done"]["still_needed"]:
            print(f"  {need['metafiles']:6}  #{need['issue']} {ISSUES[need['issue']]}")

    print("\nCombinations of needs: metafiles")
    for item in result["combinations"]:
        print(f"  {item['metafiles']:6}  " + " ".join(f"#{issue}" for issue in item["issues"]))

    print("\nFeatures: documents, metafiles, uses")
    for group, rows in result["features"].items():
        print(f"\n{group}")
        print_rows(rows)


def print_files(corpus: Corpus):
    print("\nFiles: needs")
    for key in sorted(corpus.surveys, key=lambda key: corpus.places[key][0]):
        survey = corpus.surveys[key]
        print(f"  {corpus.places[key][0]}: " + " ".join(f"#{issue}" for issue in sorted(survey.needs)))


def issue_list(text: str) -> list[int]:
    try:
        chosen = list(dict.fromkeys(int(item.strip().lstrip("#")) for item in text.split(",") if item.strip()))
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected issue numbers, not {text}") from None
    if unknown := set(chosen) - ISSUES.keys():
        raise argparse.ArgumentTypeError(f"unknown issues {sorted(unknown)}")
    return chosen


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("roots", type=Path, nargs="+", metavar="CORPUS", help="files or directories to read")
    parser.add_argument(
        "--done",
        type=issue_list,
        default=[],
        metavar="ISSUES",
        help="show what is complete after each of these issues in turn, for example 47,48,49",
    )
    parser.add_argument("--files", action="store_true", help="also list the needs of every metafile")
    parser.add_argument("--json", type=Path, metavar="FILE", help="also write the report as JSON")
    args = parser.parse_args(argv)
    # The zip module warns about damaged archives.
    warnings.simplefilter("ignore")
    corpus = Corpus()
    for document, path in files_below(args.roots):
        corpus.add(document, path.read_bytes())
    result = report(corpus, args.done)
    print_report(result)
    if args.files:
        print_files(corpus)
    if args.json:
        args.json.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    return 0 if result["round_trip"]["exact"] == result["metafiles"] else 1


if __name__ == "__main__":
    sys.exit(main())
