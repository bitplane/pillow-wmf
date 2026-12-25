"""GDI command interface used by recorders, trace sinks and raster devices.

The interface retains primitive identity and logical coordinates. It does not
claim to implement rasterization or the complete Windows device-context state.
"""

from __future__ import annotations

import inspect
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ._values import freeze
from .arguments import (
    DWORD,
    SHORT,
    WORD,
    Octets,
    group,
    instance,
    integer,
    located,
    number,
    octets,
    optional,
    several,
)
from .constants import ETO_GLYPH_INDEX, ETO_PDY
from .limits import DEFAULT_LIMITS, Limits
from .objects import (
    BitmapData,
    EncodedText,
    FontRequest,
    GlyphIndices,
    PaletteEntries,
    PaletteUpdate,
    PolyText,
    RegionGeometry,
    RegionOutline,
    UnicodeText,
)

if TYPE_CHECKING:
    from .emf.records import Record as EmfRecord
    from .emf.records import UnknownRecord as UnknownEmfRecord
    from .objects import FormatFont


class UnsupportedOperation(NotImplementedError):
    """A backend does not implement this operation."""


class InvalidOperation(ValueError):
    """Invalid call data rejected before the backend changes drawing state."""


@dataclass(frozen=True)
class Handle:
    serial: int
    kind: str
    owner: object = field(repr=False, compare=False)


def _adapted(name: str, arguments: dict[str, object]) -> dict[str, object]:
    """Legacy wire objects adapt themselves; backends only see GDI values."""
    return {key: value.to_gdi(name) if hasattr(value, "to_gdi") else value for key, value in arguments.items()}


def _with_text(name: str, arguments: dict[str, object]) -> dict[str, object]:
    """The arguments of a text call, or of one of the texts of PolyTextOut, with a text that backends take."""
    text = arguments["text"]
    if isinstance(text, (bytes, bytearray, memoryview)):
        text = bytes(text)
        if arguments.get("options", 0) & ETO_GLYPH_INDEX:
            # Compatibility with the original byte-oriented API.
            indices = tuple(int.from_bytes(text[i : i + 2], "little") for i in range(0, len(text) - 1, 2))
            text = GlyphIndices(indices, encoded=True)
            stride = 2 if arguments.get("options", 0) & ETO_PDY else 1
            arguments["advances"] = arguments.get("advances", ())[: len(text.indices) * stride]
        else:
            text = EncodedText(text)
        arguments["text"] = text
    elif isinstance(text, str):
        text = arguments["text"] = UnicodeText(text)
    if isinstance(text, GlyphIndices):
        if name == "text_out":
            raise InvalidOperation("Glyph indices require ext_text_out")
        arguments["options"] = arguments.get("options", 0) | ETO_GLYPH_INDEX
    elif arguments.get("options", 0) & ETO_GLYPH_INDEX:
        raise InvalidOperation("Character text cannot be used with ETO_GLYPH_INDEX; use GlyphIndices")
    return arguments


@dataclass(frozen=True)
class Call:
    name: str
    arguments: tuple[tuple[str, object], ...] = ()

    @classmethod
    def make(cls, name: str, **arguments: object) -> Call:
        """A call from outside: an argument that GDI cannot take is a TypeError or a ValueError here.

        Names that GDI doesn't have are left to the context.
        """
        arguments = _adapted(name, arguments)
        for parameter, check in CHECKS.get(name, {}).items():
            if parameter in arguments:
                try:
                    arguments[parameter] = check(arguments[parameter])
                except (TypeError, ValueError) as error:
                    raise located(error, f"{name}: {parameter}") from None
        return cls.unchecked(name, **arguments)

    @classmethod
    def unchecked(cls, name: str, **arguments: object) -> Call:
        """A call from a file, which may be damaged and must not fail for it, or from the arguments of another call."""
        arguments = _adapted(name, arguments)
        if name in ("text_out", "ext_text_out") and "text" in arguments:
            arguments = _with_text(name, arguments)
        elif name == "poly_text_out" and "texts" in arguments:
            arguments["texts"] = tuple(PolyText(**_with_text(name, dict(vars(text)))) for text in arguments["texts"])
        call = cls(name, tuple(sorted((name, freeze(value)) for name, value in arguments.items())))
        # Made calls hold only GDI values, frozen, so adding immutable defaults needs no second pass.
        object.__setattr__(call, "_made", True)
        return call

    def with_defaults(self, arguments: dict[str, object]) -> Call:
        """The call with every argument of ``arguments``: its own, and the operation's defaults."""
        if not self.__dict__.get("_made"):
            return Call.make(self.name, **arguments)
        if len(arguments) == len(self.arguments):
            return self
        call = Call(self.name, tuple(sorted(arguments.items())))
        object.__setattr__(call, "_made", True)
        return call

    @property
    def kwargs(self) -> dict[str, object]:
        return dict(self.arguments)


@dataclass(frozen=True)
class PreparedCall:
    """Opaque, single-use preparation tied to one context revision.

    Callers must not construct or modify these tokens. Preparation may warm
    caches but does not publish handles, append commands or draw pixels.
    Backends flag predicted null creations, so a recording pair can leave
    them unrecorded in advance.
    """

    owner: object = field(repr=False)
    revision: int
    call: Call
    payload: object = field(default=None, repr=False)
    null_object: bool = False


class GDI:
    """Override invoke to implement a backend. Arguments are immutable values.

    ``limits`` is what a file that is played into it may cost. A backend that
    doesn't draw only has use for how large the file and its bitmaps may be.
    """

    limits: Limits = DEFAULT_LIMITS
    # Whether a player should also make the calls that never draw, such as those of colour management, and
    # report what it has no call for: the recorder of an EMF writes them again.
    keeps_undrawn: bool = False

    def is_null_object(self, handle: Handle) -> bool:
        """Whether a creation produced a native null object rather than a resource.

        Logical handles still represent failed creations for subsequent calls;
        emulating backends may share a typed null handle across failures.
        WMF playback uses this result to preserve native file-slot allocation.
        Non-emulating backends may retain the default successful-creation model.
        """
        return False

    def copy_record(self, record: EmfRecord | UnknownEmfRecord) -> bool:
        """Take a record of an EMF that no call makes, as it is; False from a backend that doesn't."""
        return False

    def invoke(self, call: Call) -> Handle | int | None:
        raise UnsupportedOperation(call.name)

    def fail(self, call: Call) -> None:
        """Take a call that a player knows to fail: for the damaged bitmap in its record, or a RestoreDC without its save.

        It draws nothing, so only a recorder has a use for it: Windows records some of these calls.
        """

    def prepare(self, call: Call) -> PreparedCall:
        """Validate without drawing; backends must opt into staged execution."""
        raise UnsupportedOperation("Staged execution")

    def apply(self, prepared: PreparedCall) -> Handle | int | None:
        """Apply an unchanged preparation; execution failures are fatal."""
        raise UnsupportedOperation("Staged execution")

    def save_dc(self) -> int:
        return self.invoke(Call.make("save_dc"))

    def realize_palette(self) -> None:
        return self.invoke(Call.make("realize_palette"))

    def set_background_mode(self, mode: int) -> None:
        return self.invoke(Call.make("set_background_mode", mode=mode))

    def set_map_mode(self, mode: int) -> None:
        return self.invoke(Call.make("set_map_mode", mode=mode))

    def set_brush_origin(self, x: int, y: int) -> None:
        """Align pattern and hatch brushes to device point (x, y)."""
        return self.invoke(Call.make("set_brush_origin", x=x, y=y))

    def set_arc_direction(self, direction: int) -> None:
        """AD_COUNTERCLOCKWISE (1) or AD_CLOCKWISE (2) for arcs, chords and pies."""
        return self.invoke(Call.make("set_arc_direction", direction=direction))

    def arc_to(
        self, left: int, top: int, right: int, bottom: int, start_x: int, start_y: int, end_x: int, end_y: int
    ) -> None:
        """A line from the current position to the arc's start, then the arc; the position moves to its end."""
        return self.invoke(
            Call.make(
                "arc_to",
                left=left,
                top=top,
                right=right,
                bottom=bottom,
                start_x=start_x,
                start_y=start_y,
                end_x=end_x,
                end_y=end_y,
            )
        )

    def angle_arc(self, x: int, y: int, radius: int | DWORD, start: float, sweep: float) -> None:
        """A line from the current position, then a circular arc by angle in degrees."""
        return self.invoke(Call.make("angle_arc", x=x, y=y, radius=radius, start=start, sweep=sweep))

    def begin_path(self) -> None:
        """Record subsequent drawing into the DC path instead of painting it."""
        return self.invoke(Call.make("begin_path"))

    def end_path(self) -> None:
        return self.invoke(Call.make("end_path"))

    def abort_path(self) -> None:
        return self.invoke(Call.make("abort_path"))

    def close_figure(self) -> None:
        return self.invoke(Call.make("close_figure"))

    def fill_path(self) -> None:
        return self.invoke(Call.make("fill_path"))

    def stroke_path(self) -> None:
        return self.invoke(Call.make("stroke_path"))

    def stroke_and_fill_path(self) -> None:
        return self.invoke(Call.make("stroke_and_fill_path"))

    def flatten_path(self) -> None:
        return self.invoke(Call.make("flatten_path"))

    def widen_path(self) -> None:
        return self.invoke(Call.make("widen_path"))

    def select_clip_path(self, mode: int) -> None:
        """Combine the clip with the path's interior: RGN_AND, OR, XOR, DIFF or COPY (1-5)."""
        return self.invoke(Call.make("select_clip_path", mode=mode))

    def gradient_fill(
        self,
        mode: DWORD,
        vertices: Iterable[tuple[int, int, WORD, WORD, WORD, WORD]],
        meshes: Iterable[Iterable[DWORD]],
    ) -> None:
        """GradientFill: TRIVERTEX ``(x, y, red, green, blue, alpha)`` tuples with
        16-bit channels, and index pairs (rectangle modes 0 and 1) or triples
        (triangle mode 2)."""
        return self.invoke(Call.make("gradient_fill", mode=mode, vertices=vertices, meshes=meshes))

    def set_color_adjustment(
        self,
        flags: WORD = 0,
        illuminant: WORD = 0,
        red_gamma: WORD = 10000,
        green_gamma: WORD = 10000,
        blue_gamma: WORD = 10000,
        black: WORD = 0,
        white: WORD = 10000,
        contrast: SHORT = 0,
        brightness: SHORT = 0,
        colorfulness: SHORT = 0,
        tint: SHORT = 0,
    ) -> None:
        """SetColorAdjustment: the COLORADJUSTMENT fields HALFTONE stretching applies."""
        return self.invoke(
            Call.make(
                "set_color_adjustment",
                flags=flags,
                illuminant=illuminant,
                red_gamma=red_gamma,
                green_gamma=green_gamma,
                blue_gamma=blue_gamma,
                black=black,
                white=white,
                contrast=contrast,
                brightness=brightness,
                colorfulness=colorfulness,
                tint=tint,
            )
        )

    def set_miter_limit(self, limit: float) -> None:
        """Limit miter joins of geometric pens to ``limit`` times the pen width."""
        return self.invoke(Call.make("set_miter_limit", limit=limit))

    def set_graphics_mode(self, mode: int) -> None:
        return self.invoke(Call.make("set_graphics_mode", mode=mode))

    def modify_world_transform(
        self, m11: float, m12: float, m21: float, m22: float, dx: float, dy: float, mode: int
    ) -> None:
        """Combine the GM_ADVANCED world transform with a matrix: MWT_IDENTITY,
        MWT_LEFTMULTIPLY, MWT_RIGHTMULTIPLY or MWT_SET (1-4)."""
        return self.invoke(
            Call.make("modify_world_transform", m11=m11, m12=m12, m21=m21, m22=m22, dx=dx, dy=dy, mode=mode)
        )

    def set_world_transform(self, m11: float, m12: float, m21: float, m22: float, dx: float, dy: float) -> None:
        """Replace the GM_ADVANCED world transform: x' = x*m11 + y*m21 + dx, y' = x*m12 + y*m22 + dy."""
        return self.invoke(Call.make("set_world_transform", m11=m11, m12=m12, m21=m21, m22=m22, dx=dx, dy=dy))

    def set_rop2(self, mode: int) -> None:
        return self.invoke(Call.make("set_rop2", mode=mode))

    def set_polygon_fill_mode(self, mode: int) -> None:
        return self.invoke(Call.make("set_polygon_fill_mode", mode=mode))

    def set_stretch_mode(self, mode: int) -> None:
        return self.invoke(Call.make("set_stretch_mode", mode=mode))

    def set_text_character_extra(self, extra: int) -> None:
        return self.invoke(Call.make("set_text_character_extra", extra=extra))

    def restore_dc(self, saved_dc: int) -> None:
        return self.invoke(Call.make("restore_dc", saved_dc=saved_dc))

    def resize_palette(self, count: DWORD) -> None:
        return self.invoke(Call.make("resize_palette", count=count))

    def delete_object(self, handle: Handle) -> None:
        """Delete an object of any kind, a colour space too: there is no call of its own for that."""
        return self.invoke(Call.make("delete_object", handle=handle))

    def select_object(self, handle: Handle | None) -> None:
        return self.invoke(Call.make("select_object", handle=handle))

    def select_palette(self, handle: Handle | None) -> None:
        return self.invoke(Call.make("select_palette", handle=handle))

    def select_clip_region(self, region: Handle | None) -> None:
        return self.invoke(Call.make("select_clip_region", region=region))

    def ext_select_clip_region(self, region: Handle | None, mode: int) -> None:
        """Combine the clip with a device-space region: RGN_AND, OR, XOR, DIFF or COPY (1-5)."""
        return self.invoke(Call.make("ext_select_clip_region", region=region, mode=mode))

    def get_clip_box(self) -> tuple[int, int, int, int] | None:
        """The clip's bounding box in logical units; None when nothing is visible.

        A query, not a call: backends that cannot answer raise
        UnsupportedOperation.
        """
        raise UnsupportedOperation("get_clip_box")

    def extend_limits(self, size: int) -> None:
        """Allow what playing a file of this many bytes may take; nothing where drawing has no limits."""

    def charge_work(self, units: int) -> None:
        """Count work besides drawing, in units of about 10 nanoseconds, towards the limits; nothing where there are none."""

    def set_meta_region(self) -> None:
        """Make the current clip the meta region and reset the clip."""
        return self.invoke(Call.make("set_meta_region"))

    def paint_region(self, region: Handle) -> None:
        return self.invoke(Call.make("paint_region", region=region))

    def invert_region(self, region: Handle) -> None:
        return self.invoke(Call.make("invert_region", region=region))

    def set_text_alignment(self, alignment: DWORD) -> None:
        return self.invoke(Call.make("set_text_alignment", alignment=alignment))

    def set_background_color(self, color: DWORD) -> None:
        return self.invoke(Call.make("set_background_color", color=color))

    def set_text_color(self, color: DWORD) -> None:
        return self.invoke(Call.make("set_text_color", color=color))

    def set_mapper_flags(self, flags: DWORD) -> None:
        return self.invoke(Call.make("set_mapper_flags", flags=flags))

    def set_font_xform(self, x_scale: float | None, y_scale: float | None) -> None:
        """Mark a GM_COMPATIBLE metafile text record, with the scales it was recorded with.

        EMF playback sets these around such a record and clears them with
        None. While set, text takes compatible-mode orientation, and nonzero
        scales size its font in place of the page scale.
        """
        return self.invoke(Call.make("set_font_xform", x_scale=x_scale, y_scale=y_scale))

    def line_to(self, x: int, y: int) -> None:
        return self.invoke(Call.make("line_to", x=x, y=y))

    def move_to(self, x: int, y: int) -> None:
        return self.invoke(Call.make("move_to", x=x, y=y))

    def set_window_origin(self, x: int, y: int) -> None:
        return self.invoke(Call.make("set_window_origin", x=x, y=y))

    def set_window_extent(self, x: int, y: int) -> None:
        return self.invoke(Call.make("set_window_extent", x=x, y=y))

    def set_viewport_origin(self, x: int, y: int) -> None:
        return self.invoke(Call.make("set_viewport_origin", x=x, y=y))

    def set_viewport_extent(self, x: int, y: int) -> None:
        return self.invoke(Call.make("set_viewport_extent", x=x, y=y))

    def offset_window_origin(self, x: int, y: int) -> None:
        return self.invoke(Call.make("offset_window_origin", x=x, y=y))

    def offset_viewport_origin(self, x: int, y: int) -> None:
        return self.invoke(Call.make("offset_viewport_origin", x=x, y=y))

    def offset_clip_region(self, x: int, y: int) -> None:
        return self.invoke(Call.make("offset_clip_region", x=x, y=y))

    def scale_window_extent(self, x_numerator: int, x_denominator: int, y_numerator: int, y_denominator: int) -> None:
        return self.invoke(
            Call.make(
                "scale_window_extent",
                y_denominator=y_denominator,
                y_numerator=y_numerator,
                x_denominator=x_denominator,
                x_numerator=x_numerator,
            )
        )

    def scale_viewport_extent(self, x_numerator: int, x_denominator: int, y_numerator: int, y_denominator: int) -> None:
        return self.invoke(
            Call.make(
                "scale_viewport_extent",
                y_denominator=y_denominator,
                y_numerator=y_numerator,
                x_denominator=x_denominator,
                x_numerator=x_numerator,
            )
        )

    def exclude_clip_rect(self, left: int, top: int, right: int, bottom: int) -> None:
        return self.invoke(Call.make("exclude_clip_rect", left=left, top=top, right=right, bottom=bottom))

    def intersect_clip_rect(self, left: int, top: int, right: int, bottom: int) -> None:
        return self.invoke(Call.make("intersect_clip_rect", left=left, top=top, right=right, bottom=bottom))

    def rectangle(self, left: int, top: int, right: int, bottom: int) -> None:
        return self.invoke(Call.make("rectangle", left=left, top=top, right=right, bottom=bottom))

    def ellipse(self, left: int, top: int, right: int, bottom: int) -> None:
        return self.invoke(Call.make("ellipse", left=left, top=top, right=right, bottom=bottom))

    def arc(
        self, left: int, top: int, right: int, bottom: int, start_x: int, start_y: int, end_x: int, end_y: int
    ) -> None:
        return self.invoke(
            Call.make(
                "arc",
                left=left,
                top=top,
                right=right,
                bottom=bottom,
                end_y=end_y,
                end_x=end_x,
                start_y=start_y,
                start_x=start_x,
            )
        )

    def chord(
        self, left: int, top: int, right: int, bottom: int, start_x: int, start_y: int, end_x: int, end_y: int
    ) -> None:
        return self.invoke(
            Call.make(
                "chord",
                left=left,
                top=top,
                right=right,
                bottom=bottom,
                end_y=end_y,
                end_x=end_x,
                start_y=start_y,
                start_x=start_x,
            )
        )

    def pie(
        self, left: int, top: int, right: int, bottom: int, start_x: int, start_y: int, end_x: int, end_y: int
    ) -> None:
        return self.invoke(
            Call.make(
                "pie",
                left=left,
                top=top,
                right=right,
                bottom=bottom,
                end_y=end_y,
                end_x=end_x,
                start_y=start_y,
                start_x=start_x,
            )
        )

    def round_rect(self, left: int, top: int, right: int, bottom: int, ellipse_width: int, ellipse_height: int) -> None:
        return self.invoke(
            Call.make(
                "round_rect",
                left=left,
                top=top,
                right=right,
                bottom=bottom,
                ellipse_height=ellipse_height,
                ellipse_width=ellipse_width,
            )
        )

    def set_pixel(self, x: int, y: int, color: DWORD) -> None:
        return self.invoke(Call.make("set_pixel", x=x, y=y, color=color))

    def flood_fill(self, x: int, y: int, color: DWORD) -> None:
        return self.invoke(Call.make("flood_fill", x=x, y=y, color=color))

    def ext_flood_fill(self, x: int, y: int, color: DWORD, mode: DWORD) -> None:
        return self.invoke(Call.make("ext_flood_fill", x=x, y=y, mode=mode, color=color))

    def pat_blt(self, x: int, y: int, width: int, height: int, rop: DWORD) -> None:
        return self.invoke(Call.make("pat_blt", x=x, y=y, rop=rop, height=height, width=width))

    def fill_region(self, region: Handle, brush: Handle) -> None:
        return self.invoke(Call.make("fill_region", region=region, brush=brush))

    def frame_region(self, region: Handle, brush: Handle, width: int, height: int) -> None:
        return self.invoke(Call.make("frame_region", region=region, brush=brush, height=height, width=width))

    def set_text_justification(self, break_count: int, break_extra: int) -> None:
        return self.invoke(Call.make("set_text_justification", break_count=break_count, break_extra=break_extra))

    def set_layout(self, layout: DWORD) -> None:
        return self.invoke(Call.make("set_layout", layout=layout))

    def get_stock_object(self, index: int) -> Handle:
        """A stock brush, pen, font, palette or colour space (GetStockObject index, 0-20)."""
        return self.invoke(Call.make("get_stock_object", index=index))

    def create_pen(self, style: int, width: int, color: DWORD) -> Handle:
        return self.invoke(Call.make("create_pen", style=style, width=width, color=color))

    def ext_create_pen(
        self,
        style: DWORD,
        width: DWORD,
        color: DWORD,
        brush_style: DWORD = 0,
        hatch: DWORD = 0,
        entries: Iterable[int] = (),
        bitmap: BitmapData | None = None,
    ) -> Handle:
        """ExtCreatePen: type, style, end cap and join bits, with its LOGBRUSH and user style.

        A DIB pattern pen carries its packed DIB; ``color`` is then its colour usage.
        A BS_PATTERN pen carries one too, which becomes a monochrome bitmap as that of such a brush does.
        """
        return self.invoke(
            Call.make(
                "ext_create_pen",
                style=style,
                width=width,
                color=color,
                brush_style=brush_style,
                hatch=hatch,
                entries=entries,
                bitmap=bitmap,
            )
        )

    def create_brush(self, style: DWORD, color: DWORD, hatch: DWORD) -> Handle:
        return self.invoke(Call.make("create_brush", style=style, color=color, hatch=hatch))

    def polyline(self, points: Iterable[tuple[int, int]]) -> None:
        return self.invoke(Call.make("polyline", points=points))

    def polygon(self, points: Iterable[tuple[int, int]]) -> None:
        return self.invoke(Call.make("polygon", points=points))

    def poly_bezier(self, points: Iterable[tuple[int, int]]) -> None:
        """A start point and three points (two controls and an end) per cubic."""
        return self.invoke(Call.make("poly_bezier", points=points))

    def poly_bezier_to(self, points: Iterable[tuple[int, int]]) -> None:
        """Cubics from the current position, which moves to the last point."""
        return self.invoke(Call.make("poly_bezier_to", points=points))

    def polyline_to(self, points: Iterable[tuple[int, int]]) -> None:
        return self.invoke(Call.make("polyline_to", points=points))

    def poly_polyline(self, polylines: Iterable[Iterable[tuple[int, int]]]) -> None:
        return self.invoke(Call.make("poly_polyline", polylines=polylines))

    def poly_draw(self, points: Iterable[tuple[int, int]], types: Octets) -> None:
        """Lines and cubics with one PT_* type per point, from the current position."""
        return self.invoke(Call.make("poly_draw", points=points, types=types))

    def poly_polygon(self, polygons: Iterable[Iterable[tuple[int, int]]]) -> None:
        return self.invoke(Call.make("poly_polygon", polygons=polygons))

    def text_out(self, x: int, y: int, text: EncodedText | UnicodeText | str | Octets) -> None:
        return self.invoke(Call.make("text_out", x=x, y=y, text=text))

    def ext_text_out(
        self,
        x: int,
        y: int,
        text: EncodedText | UnicodeText | GlyphIndices | str | Octets,
        options: DWORD = 0,
        rectangle: tuple[int, int, int, int] | None = None,
        advances: Iterable[int] = (),
    ) -> None:
        return self.invoke(
            Call.make("ext_text_out", x=x, y=y, text=text, options=options, rectangle=rectangle, advances=advances)
        )

    def poly_text_out(self, texts: Iterable[PolyText]) -> None:
        """Several texts, in the font and the colours of the DC. The characters of Hebrew and Arabic stay in order."""
        return self.invoke(Call.make("poly_text_out", texts=texts))

    def create_font(self, font: FontRequest | FormatFont) -> Handle:
        return self.invoke(Call.make("create_font", font=font))

    def create_palette(self, palette: PaletteEntries | None) -> Handle:
        return self.invoke(Call.make("create_palette", palette=palette))

    def animate_palette(self, palette: PaletteUpdate) -> None:
        return self.invoke(Call.make("animate_palette", palette=palette))

    def set_palette_entries(self, palette: PaletteUpdate) -> None:
        return self.invoke(Call.make("set_palette_entries", palette=palette))

    def create_region(self, region: RegionGeometry | RegionOutline | None) -> Handle:
        return self.invoke(Call.make("create_region", region=region))

    def create_pattern_brush(self, bitmap: BitmapData) -> Handle:
        return self.invoke(Call.make("create_pattern_brush", bitmap=bitmap))

    def create_dib_pattern_brush(self, style: int, color_usage: DWORD, bitmap: BitmapData) -> Handle:
        return self.invoke(Call.make("create_dib_pattern_brush", style=style, color_usage=color_usage, bitmap=bitmap))

    def escape(self, escape_function: int, data: Octets = b"") -> None:
        return self.invoke(Call.make("escape", escape_function=escape_function, data=data))

    def gdi_comment(self, data: Octets) -> None:
        """A metafile comment (GdiComment); it draws nothing."""
        return self.invoke(Call.make("gdi_comment", data=data))

    # What follows changes no pixel here, and only an EMF holds it.

    def set_icm_mode(self, mode: int) -> None:
        """Turn colour management off or on, or have colours matched outside the DC (SetICMMode; 1, 2 or 4)."""
        return self.invoke(Call.make("set_icm_mode", mode=mode))

    def set_icm_profile(self, profile: str | Octets) -> None:
        """Name the file of the DC's output profile (SetICMProfile): a str for the W function, bytes for the A one."""
        return self.invoke(Call.make("set_icm_profile", profile=profile))

    def create_color_space(self, color_space: Octets) -> Handle:
        """CreateColorSpace of a LOGCOLORSPACEW (588 bytes) or a LOGCOLORSPACEA (328).

        Windows puts the path of its own profile into one of the kinds sRGB and Windows. Here the name is as given.
        """
        return self.invoke(Call.make("create_color_space", color_space=color_space))

    def set_color_space(self, handle: Handle) -> None:
        return self.invoke(Call.make("set_color_space", handle=handle))

    def color_correct_palette(self, palette: Handle, first: DWORD, count: DWORD) -> None:
        """Match ``count`` entries of a palette to the output profile (ColorCorrectPalette)."""
        return self.invoke(Call.make("color_correct_palette", palette=palette, first=first, count=count))

    def set_pixel_format(self, descriptor: Octets) -> None:
        """The format of the pixels that OpenGL draws (SetPixelFormat), as a PIXELFORMATDESCRIPTOR of 40 bytes."""
        return self.invoke(Call.make("set_pixel_format", descriptor=descriptor))

    def add_gls_record(self, data: Octets, bounds: tuple[int, int, int, int] | None = None) -> None:
        """OpenGL commands, as OpenGL itself adds them to an EMF, with the box that they draw in if it is known."""
        return self.invoke(Call.make("add_gls_record", data=data, bounds=bounds))

    def named_escape(self, driver: str, escape_function: int, data: Octets = b"") -> None:
        """An escape for the printer driver of this name (NamedEscape)."""
        return self.invoke(Call.make("named_escape", driver=driver, escape_function=escape_function, data=data))

    def bit_blt(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        src_x: int,
        src_y: int,
        rop: DWORD,
        source: BitmapData | None = None,
    ) -> None:
        return self.invoke(
            Call.make("bit_blt", x=x, y=y, width=width, height=height, src_x=src_x, src_y=src_y, rop=rop, source=source)
        )

    def dib_bit_blt(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        src_x: int,
        src_y: int,
        rop: DWORD,
        source: BitmapData | None = None,
    ) -> None:
        return self.invoke(
            Call.make(
                "dib_bit_blt", x=x, y=y, width=width, height=height, src_x=src_x, src_y=src_y, rop=rop, source=source
            )
        )

    def stretch_blt(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        src_x: int,
        src_y: int,
        src_width: int,
        src_height: int,
        rop: DWORD,
        source: BitmapData | None = None,
    ) -> None:
        return self.invoke(
            Call.make(
                "stretch_blt",
                x=x,
                y=y,
                width=width,
                height=height,
                src_x=src_x,
                src_y=src_y,
                src_width=src_width,
                src_height=src_height,
                rop=rop,
                source=source,
            )
        )

    def dib_stretch_blt(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        src_x: int,
        src_y: int,
        src_width: int,
        src_height: int,
        rop: DWORD,
        source: BitmapData | None = None,
    ) -> None:
        return self.invoke(
            Call.make(
                "dib_stretch_blt",
                x=x,
                y=y,
                width=width,
                height=height,
                src_x=src_x,
                src_y=src_y,
                src_width=src_width,
                src_height=src_height,
                rop=rop,
                source=source,
            )
        )

    def set_dib_to_device(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        src_x: int,
        src_y: int,
        start_scan: DWORD,
        scan_count: DWORD,
        color_usage: DWORD,
        source: BitmapData,
    ) -> None:
        """Transfer a band from a complete packed DIB using logical coordinates."""
        return self.invoke(
            Call.make(
                "set_dib_to_device",
                x=x,
                y=y,
                width=width,
                height=height,
                src_x=src_x,
                src_y=src_y,
                start_scan=start_scan,
                scan_count=scan_count,
                color_usage=color_usage,
                source=source,
            )
        )

    def transparent_blt(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        src_x: int,
        src_y: int,
        src_width: int,
        src_height: int,
        transparent: DWORD,
        source: BitmapData,
    ) -> None:
        """Stretch a packed DIB, leaving pixels of the ``transparent`` COLORREF untouched."""
        return self.invoke(
            Call.make(
                "transparent_blt",
                x=x,
                y=y,
                width=width,
                height=height,
                src_x=src_x,
                src_y=src_y,
                src_width=src_width,
                src_height=src_height,
                transparent=transparent,
                source=source,
            )
        )

    def alpha_blend(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        src_x: int,
        src_y: int,
        src_width: int,
        src_height: int,
        blend: DWORD,
        source: BitmapData,
    ) -> None:
        """AlphaBlend: ``blend`` packs BLENDFUNCTION (op, flags, constant alpha, AC_SRC_ALPHA)."""
        return self.invoke(
            Call.make(
                "alpha_blend",
                x=x,
                y=y,
                width=width,
                height=height,
                src_x=src_x,
                src_y=src_y,
                src_width=src_width,
                src_height=src_height,
                blend=blend,
                source=source,
            )
        )

    def plg_blt(
        self,
        points: tuple[tuple[int, int], tuple[int, int], tuple[int, int]],
        src_x: int,
        src_y: int,
        src_width: int,
        src_height: int,
        source: BitmapData,
        mask: BitmapData | None = None,
        mask_x: int = 0,
        mask_y: int = 0,
        mask_usage: DWORD = 0,
    ) -> None:
        """PlgBlt: map the source rectangle onto the parallelogram whose upper-left,
        upper-right and lower-left corners are ``points``. Where a 1-bpp ``mask`` is
        given, only pixels whose mask bit is 1 are copied."""
        return self.invoke(
            Call.make(
                "plg_blt",
                points=points,
                src_x=src_x,
                src_y=src_y,
                src_width=src_width,
                src_height=src_height,
                source=source,
                mask=mask,
                mask_x=mask_x,
                mask_y=mask_y,
                mask_usage=mask_usage,
            )
        )

    def mask_blt(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        src_x: int,
        src_y: int,
        rop: DWORD,
        source: BitmapData | None,
        mask: BitmapData | None = None,
        mask_x: int = 0,
        mask_y: int = 0,
        mask_usage: DWORD = 0,
        src_size: tuple[int, int] | None = None,
    ) -> None:
        """MaskBlt: ROP4's foreground ROP3 where the 1-bpp mask is 1, background elsewhere.

        ``mask_usage`` 2 (DIB_PAL_INDICES) marks a mask without a colour table.
        ``src_size`` gives a source rectangle other than the destination size,
        as when playback maps it through a scaled source DC; the mask covers
        the source rectangle and stretches with it.
        """
        return self.invoke(
            Call.make(
                "mask_blt",
                x=x,
                y=y,
                width=width,
                height=height,
                src_x=src_x,
                src_y=src_y,
                rop=rop,
                source=source,
                mask=mask,
                mask_x=mask_x,
                mask_y=mask_y,
                mask_usage=mask_usage,
                src_size=src_size,
            )
        )

    def stretch_dib(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        src_x: int,
        src_y: int,
        src_width: int,
        src_height: int,
        rop: DWORD,
        color_usage: DWORD,
        source: BitmapData | None,
    ) -> None:
        return self.invoke(
            Call.make(
                "stretch_dib",
                x=x,
                y=y,
                width=width,
                height=height,
                src_x=src_x,
                src_y=src_y,
                src_width=src_width,
                src_height=src_height,
                rop=rop,
                color_usage=color_usage,
                source=source,
            )
        )


OPERATION_NAMES = frozenset(
    name
    for name, method in vars(GDI).items()
    if callable(method)
    and not name.startswith("_")
    and name
    not in {
        "invoke",
        "fail",
        "is_null_object",
        "prepare",
        "apply",
        "get_clip_box",
        "extend_limits",
        "charge_work",
        "copy_record",
    }
)

_INT, _DWORD, _WORD, _BYTE = integer(32, signed=True), integer(32), integer(16), integer(8)
_POINTS = several(group(_INT, _INT))
_RECTANGLE = group(_INT, _INT, _INT, _INT)
_COLORS = several(group(_BYTE, _BYTE, _BYTE, _BYTE))
_BITMAP = instance({BitmapData: {}})
_HANDLE = instance({Handle: {}})


def _int_or_dword(value):
    """A DWORD, or the same 32 bits with a sign."""
    try:
        return _INT(value)
    except ValueError:
        return _DWORD(value)


_ENCODED = {bytes: {}, bytearray: {}, memoryview: {}}
_TEXTS = {EncodedText: {}, UnicodeText: {}, str: {}, **_ENCODED}
_TEXT = instance(_TEXTS | {GlyphIndices: {"indices": several(_WORD)}})
_INTEGERS = several(_INT)
_POLY_TEXT = {
    "x": _INT,
    "y": _INT,
    "text": _TEXT,
    "options": _DWORD,
    "rectangle": optional(_RECTANGLE),
    "advances": _INTEGERS,
}
_FONT = dict.fromkeys(("height", "width", "escapement", "orientation", "weight"), _INT) | dict.fromkeys(
    ("italic", "underline", "strikeout", "charset", "out_precision", "clip_precision", "quality", "pitch_and_family"),
    _BYTE,
)
# What an argument may be, by the type that the signature of a call declares for it.
KINDS = {
    "int": _INT,
    "DWORD": _DWORD,
    "int | DWORD": _int_or_dword,
    "WORD": _WORD,
    "SHORT": integer(16, signed=True),
    "float": number,
    "float | None": optional(number),
    "Octets": octets,
    "str": instance({str: {}}),
    "str | Octets": instance({str: {}, **_ENCODED}),
    "Iterable[int]": _INTEGERS,
    "tuple[int, int] | None": optional(group(_INT, _INT)),
    "tuple[int, int, int, int] | None": optional(_RECTANGLE),
    "Iterable[tuple[int, int]]": _POINTS,
    "tuple[tuple[int, int], tuple[int, int], tuple[int, int]]": group(*[group(_INT, _INT)] * 3),
    "Iterable[Iterable[tuple[int, int]]]": several(_POINTS),
    "Iterable[tuple[int, int, WORD, WORD, WORD, WORD]]": several(group(_INT, _INT, _WORD, _WORD, _WORD, _WORD)),
    "Iterable[Iterable[DWORD]]": several(several(_DWORD)),
    "Handle": _HANDLE,
    "Handle | None": optional(_HANDLE),
    "BitmapData": _BITMAP,
    "BitmapData | None": optional(_BITMAP),
    "EncodedText | UnicodeText | str | Octets": instance(_TEXTS | {GlyphIndices: {}}),  # Refused with its own words.
    "EncodedText | UnicodeText | GlyphIndices | str | Octets": _TEXT,
    "Iterable[PolyText]": several(instance({PolyText: _POLY_TEXT})),
    "FontRequest | FormatFont": instance({FontRequest: _FONT}),
    "PaletteEntries | None": optional(instance({PaletteEntries: {"entries": _COLORS}})),
    "PaletteUpdate": instance({PaletteUpdate: {"start": _DWORD, "entries": _COLORS}}),
    "RegionGeometry | RegionOutline | None": optional(
        instance({RegionGeometry: {"rectangles": several(_RECTANGLE)}, RegionOutline: {}})
    ),
}
# The check of each parameter: a call that declares none, or one that isn't above, fails here.
CHECKS = {
    name: {
        parameter.name: KINDS[parameter.annotation]
        for parameter in list(inspect.signature(getattr(GDI, name)).parameters.values())[1:]
    }
    for name in OPERATION_NAMES
}
