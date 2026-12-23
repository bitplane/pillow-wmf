"""GDI command interface used by recorders, trace sinks and future raster devices.

The interface retains primitive identity and logical coordinates. It does not
claim to implement rasterization or the complete Windows device-context state.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ._values import freeze
from .constants import ETO_GLYPH_INDEX, ETO_PDY
from .limits import DEFAULT_LIMITS, Limits
from .objects import EncodedText, GlyphIndices, UnicodeText

if TYPE_CHECKING:
    from .objects import (
        BitmapData,
        FontRequest,
        FormatFont,
        PaletteEntries,
        PaletteUpdate,
        RegionGeometry,
        RegionOutline,
    )


class UnsupportedOperation(NotImplementedError):
    """A backend does not implement this operation."""


class InvalidOperation(ValueError):
    """Invalid call data rejected before the backend changes drawing state."""


@dataclass(frozen=True)
class Handle:
    serial: int
    kind: str
    owner: object = field(repr=False, compare=False)


@dataclass(frozen=True)
class Call:
    name: str
    arguments: tuple[tuple[str, object], ...] = ()

    @classmethod
    def make(cls, name: str, **arguments: object) -> Call:
        # Legacy wire objects adapt themselves; backends only see GDI values.
        arguments = {key: value.to_gdi(name) if hasattr(value, "to_gdi") else value for key, value in arguments.items()}
        if name in ("text_out", "ext_text_out"):
            text = arguments["text"]
            if isinstance(text, (bytes, bytearray, memoryview)):
                text = bytes(text)
                if arguments.get("options", 0) & ETO_GLYPH_INDEX:
                    # Compatibility with the original byte-oriented API.
                    text = GlyphIndices(
                        tuple(int.from_bytes(text[i : i + 2], "little") for i in range(0, len(text) - 1, 2))
                    )
                    stride = 2 if arguments.get("options", 0) & ETO_PDY else 1
                    arguments["advances"] = arguments.get("advances", ())[: len(text.indices) * stride]
                else:
                    text = EncodedText(text)
                arguments["text"] = text
            elif isinstance(text, str):
                text = arguments["text"] = UnicodeText(text)
            if isinstance(text, GlyphIndices):
                if name != "ext_text_out":
                    raise InvalidOperation("Glyph indices require ext_text_out")
                arguments["options"] = arguments.get("options", 0) | ETO_GLYPH_INDEX
            elif not isinstance(text, (EncodedText, UnicodeText)):
                raise TypeError("Text must be EncodedText, UnicodeText or GlyphIndices")
            elif arguments.get("options", 0) & ETO_GLYPH_INDEX:
                raise InvalidOperation("Character text cannot be used with ETO_GLYPH_INDEX; use GlyphIndices")
        call = cls(name, tuple(sorted((name, freeze(value)) for name, value in arguments.items())))
        # Made calls hold only GDI values, frozen, so adding immutable defaults needs no second pass.
        object.__setattr__(call, "_made", True)
        return call

    def with_defaults(self, arguments):
        """The call with every argument of ``arguments``: its own, and the operation's defaults."""
        if not self.__dict__.get("_made"):
            return Call.make(self.name, **arguments)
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

    def is_null_object(self, handle: Handle) -> bool:
        """Whether a creation produced a native null object rather than a resource.

        Logical handles still represent failed creations for subsequent calls;
        emulating backends may share a typed null handle across failures.
        WMF playback uses this result to preserve native file-slot allocation.
        Non-emulating backends may retain the default successful-creation model.
        """
        return False

    def invoke(self, call: Call) -> Handle | int | None:
        raise UnsupportedOperation(call.name)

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

    def angle_arc(self, x: int, y: int, radius: int, start: float, sweep: float) -> None:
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

    def gradient_fill(self, mode: int, vertices: Iterable[Iterable[int]], meshes: Iterable[Iterable[int]]) -> None:
        """GradientFill: TRIVERTEX ``(x, y, red, green, blue, alpha)`` tuples with
        16-bit channels, and index pairs (rectangle modes 0 and 1) or triples
        (triangle mode 2)."""
        return self.invoke(
            Call.make(
                "gradient_fill",
                mode=mode,
                vertices=tuple(tuple(vertex) for vertex in vertices),
                meshes=tuple(tuple(mesh) for mesh in meshes),
            )
        )

    def set_color_adjustment(
        self,
        flags: int = 0,
        illuminant: int = 0,
        red_gamma: int = 10000,
        green_gamma: int = 10000,
        blue_gamma: int = 10000,
        black: int = 0,
        white: int = 10000,
        contrast: int = 0,
        brightness: int = 0,
        colorfulness: int = 0,
        tint: int = 0,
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

    def resize_palette(self, count: int) -> None:
        return self.invoke(Call.make("resize_palette", count=count))

    def delete_object(self, handle: Handle) -> None:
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

    def set_text_alignment(self, alignment: int) -> None:
        return self.invoke(Call.make("set_text_alignment", alignment=alignment))

    def set_background_color(self, color: int) -> None:
        return self.invoke(Call.make("set_background_color", color=color))

    def set_text_color(self, color: int) -> None:
        return self.invoke(Call.make("set_text_color", color=color))

    def set_mapper_flags(self, flags: int) -> None:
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

    def set_pixel(self, x: int, y: int, color: int) -> None:
        return self.invoke(Call.make("set_pixel", x=x, y=y, color=color))

    def flood_fill(self, x: int, y: int, color: int) -> None:
        return self.invoke(Call.make("flood_fill", x=x, y=y, color=color))

    def ext_flood_fill(self, x: int, y: int, color: int, mode: int) -> None:
        return self.invoke(Call.make("ext_flood_fill", x=x, y=y, mode=mode, color=color))

    def pat_blt(self, x: int, y: int, width: int, height: int, rop: int) -> None:
        return self.invoke(Call.make("pat_blt", x=x, y=y, rop=rop, height=height, width=width))

    def fill_region(self, region: Handle, brush: Handle) -> None:
        return self.invoke(Call.make("fill_region", region=region, brush=brush))

    def frame_region(self, region: Handle, brush: Handle, width: int, height: int) -> None:
        return self.invoke(Call.make("frame_region", region=region, brush=brush, height=height, width=width))

    def set_text_justification(self, break_count: int, break_extra: int) -> None:
        return self.invoke(Call.make("set_text_justification", break_count=break_count, break_extra=break_extra))

    def set_layout(self, layout: int) -> None:
        return self.invoke(Call.make("set_layout", layout=layout))

    def get_stock_object(self, index: int) -> Handle:
        """A stock brush, pen, font or palette (GetStockObject index, 0-19)."""
        return self.invoke(Call.make("get_stock_object", index=index))

    def create_pen(self, style: int, width: int, color: int) -> Handle:
        return self.invoke(Call.make("create_pen", style=style, width=width, color=color))

    def ext_create_pen(
        self,
        style: int,
        width: int,
        color: int,
        brush_style: int = 0,
        hatch: int = 0,
        entries: tuple[int, ...] = (),
        bitmap: BitmapData | None = None,
    ) -> Handle:
        """ExtCreatePen: type, style, end cap and join bits, with its LOGBRUSH and user style.

        A DIB pattern pen carries its packed DIB; ``color`` is then its colour usage.
        """
        return self.invoke(
            Call.make(
                "ext_create_pen",
                style=style,
                width=width,
                color=color,
                brush_style=brush_style,
                hatch=hatch,
                entries=tuple(entries),
                bitmap=bitmap,
            )
        )

    def create_brush(self, style: int, color: int, hatch: int) -> Handle:
        return self.invoke(Call.make("create_brush", style=style, color=color, hatch=hatch))

    def polyline(self, points: tuple[tuple[int, int], ...]) -> None:
        return self.invoke(Call.make("polyline", points=points))

    def polygon(self, points: tuple[tuple[int, int], ...]) -> None:
        return self.invoke(Call.make("polygon", points=points))

    def poly_bezier(self, points: tuple[tuple[int, int], ...]) -> None:
        """A start point and three points (two controls and an end) per cubic."""
        return self.invoke(Call.make("poly_bezier", points=points))

    def poly_bezier_to(self, points: tuple[tuple[int, int], ...]) -> None:
        """Cubics from the current position, which moves to the last point."""
        return self.invoke(Call.make("poly_bezier_to", points=points))

    def polyline_to(self, points: tuple[tuple[int, int], ...]) -> None:
        return self.invoke(Call.make("polyline_to", points=points))

    def poly_polyline(self, polylines: tuple[tuple[tuple[int, int], ...], ...]) -> None:
        return self.invoke(Call.make("poly_polyline", polylines=polylines))

    def poly_draw(self, points: tuple[tuple[int, int], ...], types: bytes) -> None:
        """Lines and cubics with one PT_* type per point, from the current position."""
        return self.invoke(Call.make("poly_draw", points=points, types=types))

    def poly_polygon(self, polygons: tuple[tuple[tuple[int, int], ...], ...]) -> None:
        return self.invoke(Call.make("poly_polygon", polygons=polygons))

    def text_out(self, x: int, y: int, text: EncodedText | UnicodeText | str | bytes) -> None:
        return self.invoke(Call.make("text_out", x=x, y=y, text=text))

    def ext_text_out(
        self,
        x: int,
        y: int,
        text: EncodedText | UnicodeText | GlyphIndices | str | bytes,
        options: int = 0,
        rectangle: tuple[int, int, int, int] | None = None,
        advances: tuple[int, ...] = (),
    ) -> None:
        return self.invoke(
            Call.make("ext_text_out", x=x, y=y, text=text, options=options, rectangle=rectangle, advances=advances)
        )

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

    def create_dib_pattern_brush(self, style: int, color_usage: int, bitmap: BitmapData) -> Handle:
        return self.invoke(Call.make("create_dib_pattern_brush", style=style, color_usage=color_usage, bitmap=bitmap))

    def escape(self, escape_function: int, data: bytes = b"") -> None:
        return self.invoke(Call.make("escape", escape_function=escape_function, data=data))

    def gdi_comment(self, data: bytes) -> None:
        """A metafile comment (GdiComment); it draws nothing."""
        return self.invoke(Call.make("gdi_comment", data=data))

    def bit_blt(
        self,
        x: int,
        y: int,
        width: int,
        height: int,
        src_x: int,
        src_y: int,
        rop: int,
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
        rop: int,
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
        rop: int,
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
        rop: int,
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
        start_scan: int,
        scan_count: int,
        color_usage: int,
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
        transparent: int,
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
        blend: int,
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
        mask_usage: int = 0,
    ) -> None:
        """PlgBlt: map the source rectangle onto the parallelogram whose upper-left,
        upper-right and lower-left corners are ``points``. Where a 1-bpp ``mask`` is
        given, only pixels whose mask bit is 1 are copied."""
        return self.invoke(
            Call.make(
                "plg_blt",
                points=tuple(tuple(point) for point in points),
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
        rop: int,
        source: BitmapData | None,
        mask: BitmapData | None = None,
        mask_x: int = 0,
        mask_y: int = 0,
        mask_usage: int = 0,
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
        rop: int,
        color_usage: int,
        source: BitmapData,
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
    and name not in {"invoke", "is_null_object", "prepare", "apply", "get_clip_box", "extend_limits", "charge_work"}
)
