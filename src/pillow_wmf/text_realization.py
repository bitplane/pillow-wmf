"""The font GDI realizes for a text call: the face, how the mapping turns and scales it, and whether it can."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from fractions import Fraction

from .bitmap_font import is_control
from .budget import recall
from .constants import (
    ASPECT_FILTERING,
    GM_ADVANCED,
)
from .face_metrics import character_glyph
from .font_scaler import default_em_height, fix
from .freetype_face import UnrealizedFont
from .gdi_math import sincos_degrees
from .mapping import CONVERSION_LIMIT, rounded
from .numeric import float32
from .raster_state import DrawingState
from .text import DEFAULT_FONT, FontCollection, StockFont
from .text_encoding import private_use
from .text_math import glyph_rotation
from .transformed_font import (
    font_transform,
    realizes,
    realizes_bitmap,
)
from .turned_runs import quarter_turns


@dataclass(frozen=True)
class TextRealization:
    """The current DC's font and mapping, valid during one text call.

    ``state`` is read, never changed: a part of the run laid out under other
    settings has a call of its own, with those in its state.
    """

    state: DrawingState
    fonts: FontCollection
    max_bitmap_pixels: int
    # A metafile text record's font transform.
    font_xform: tuple[float, float] | None = None
    # Whether a recording DC measures the text.
    measuring: bool = False
    # Whether to find the fonts that the language pack makes for the text too, as Windows records them.
    borrowing: bool = False
    # The face of a part of a run the language pack has laid out.
    plain_face: object = None

    @property
    def mapping(self):
        return self.state.mapping

    def font_aspect(self, request, face):
        """A metafile text record's font transform stretches the width by its y over x scale.

        GDI multiplies a design unit's size by the one and divides by the other in single precision. Scales
        below its normal range, as of writers that store whole numbers here, lose digits by it, down to a
        width of 0. One past the range is 0 here too: neither draws text.
        """
        if self.font_xform is None or not face.outline:
            return 1
        x_scale, y_scale = map(abs, self.font_xform)
        if not x_scale or not y_scale:
            return 1
        unit = self._unit_height(request, face)
        stretched = float32(float32(unit * y_scale) / x_scale)
        return Fraction(stretched) / Fraction(unit) if math.isfinite(stretched) else 0

    def _unit_height(self, request, face) -> float:
        """The height of an outline font's design unit in logical units."""
        if request.height > 0:
            return request.height / (face.ascent + face.descent)
        if request.height < 0:
            return -request.height / face.units_per_em
        _, _, m21, m22 = self._linear_transform()
        return float(default_em_height(m21, m22)) / face.units_per_em

    def _font_signs(self):
        """The signs of a metafile text record's font transform, which reflect its glyphs."""
        if self.font_xform is None or not all(self.font_xform):
            return 1, 1
        return tuple(-1 if scale < 0 else 1 for scale in self.font_xform)

    def _linear_transform(self):
        """The world-to-device linear part (m11, m12, m21, m22), page scaling included.

        GM_ADVANCED keeps letters upright on the pages in metric units, which run upward.
        """
        if self.mapping.rotated:
            m11, m12, m21, m22 = self.mapping.device_world[:4]
        else:
            (m11, _), (m22, _) = self.mapping._transform
            m12 = m21 = 0.0
        if self._upward_page():
            m21, m22 = -m21, -m22
        return m11, m12, m21, m22

    def _upward_page(self):
        return not self._compatible_text() and self.mapping.upward

    def _world_identity(self):
        return tuple(self.mapping.world[:4]) == (1, 0, 0, 1)

    def _compatible_text(self):
        """Whether text lays out as in GM_COMPATIBLE: in that mode, or from a compatible metafile record."""
        return self.mapping.graphics_mode != GM_ADVANCED or self.font_xform is not None

    def vector_transform(self):
        """The transform a vector run is laid out through, if any, and whether it keeps GM_COMPATIBLE's aspect.

        GM_ADVANCED lays the run out in logical units through the world
        transform. GM_COMPATIBLE does too when the page turns or shears,
        keeping the font's aspect; otherwise it lays out at the device scale.
        """
        if not self._compatible_text():
            return self._linear_transform(), False
        if self.mapping.rotated:
            return self._linear_transform(), True
        return None, False

    def general_text(self, request):
        """GM_ADVANCED text whose transform is not a positive scale, page included, takes general placement.

        So does GM_COMPATIBLE text under a world transform left from
        GM_ADVANCED, which the mode switch keeps, and every escaped part of a
        run the language pack has laid out.
        """
        if self.mapping.graphics_mode != GM_ADVANCED and self._world_identity():
            return bool(request.escapement % 3600 and self.plain_face is not None)
        m11, m12, m21, m22 = self._linear_transform()
        turned = request.escapement % 3600 or request.orientation % 3600
        return bool(m12 or m21 or m11 < 0 or m22 < 0 or turned or self._upward_page())

    def baseline_scales(self, request):
        """The page's scales along the baseline of a run and across it, which a quarter turn swaps."""
        scales = tuple(abs(Fraction(scale)) for scale in self.mapping.linear_scale)
        return scales[::-1] if request.escapement % 1800 == 900 else scales

    def pixel_units(self, request):
        """The logical units to a device pixel by which GDI converts the ABC widths of an outline font, in float32.

        On a page stretched unevenly, GM_ADVANCED and quarter turned fonts
        take the inverse of the whole matrix (see
        ``Mapping.fixed_logical_point``), which can lie just below.
        """
        across, down = (float32(float(abs(scale))) for scale in self.mapping.linear_scale)
        whole = self.mapping.graphics_mode == GM_ADVANCED or request.orientation % 1800 == 900
        product = float32(across * down)
        if whole and across != down and product:
            return float32(down / product)
        return float32(1 / across) if across else 0.0

    def _current_font(self):
        """The selected font; a collection's configured default, or System, stands in for none."""
        return self.fonts.realized_request(self.state.text_state.font or self.fonts.default_font or DEFAULT_FONT)

    def _named(self, request, face):
        """Whether ``face`` is of the family a request names, rather than one that stands in for it."""
        return face.family.casefold() == self.fonts.face_name(request).casefold()

    def _logical_font(self, request, face):
        """A stock font as an ordinary font of the logical size that the page makes what Windows draws; any other
        request as it is.

        Windows' own raster faces stand behind ``StockFont``, so an outline ``face`` in the place of one takes the
        size of its strike. It scales as any font does where Windows draws an outline face too: on pages that a
        raster one cannot follow, and where a face of the stock font's own name is installed.
        """
        if not isinstance(request, StockFont):
            return request
        family = self.fonts.face_name(request).casefold()
        if not face.raster and self._named(request, face):
            return request.ordinary()
        scale = across, down = tuple(abs(Fraction(scale)) for scale in self.mapping.linear_scale)
        advanced = self.mapping.graphics_mode == GM_ADVANCED
        if advanced and quarter_turns(*self._linear_transform()) is None:
            return request.ordinary()
        # The mapper chooses among an installed face's own strikes, but keeps System at any scale.
        if face.raster and (not advanced or family == "system"):
            size = request.height, request.width
        else:
            size = None if face.raster else request.strike(scale if advanced else (1, 1))
        return request.ordinary(size[0] / down, size[1] / across) if size else request.ordinary()

    def _resolve_font(self, request):
        """The face drawing ``request`` at the current mapping's scale."""
        sx, sy = self.mapping.linear_scale
        return self.fonts.resolve(request, scale=(abs(sx), abs(sy)))

    def _selected(self):
        """The font request as the run is laid out in it, the face that draws it, and the quarter turns of a raster
        run: 0 for one that a reflected page draws upright, None for a run drawn as mapped."""
        sx, sy = self.mapping.linear_scale
        request = self._current_font()
        face = self.plain_face or self.fonts.resolve(request, scale=(abs(sx), abs(sy)))
        # Not even the opaque rectangle is drawn, nor any other part of the run, where GDI cannot realize
        # the font. Realizing any font takes the device-to-world matrix unless world-to-device is the identity.
        if not (self.mapping.identity or self.mapping.inverts):
            raise UnrealizedFont("GDI cannot realize the font")
        request = self._logical_font(request, face)
        if self._ignores_width(request, face):
            request = replace(request, width=0)
        if self._upward_page():
            # The letters stay upright, but angles run the way the page does.
            request = replace(request, escapement=-request.escapement, orientation=-request.orientation)
        if not self._font_realizes(request, face):
            raise UnrealizedFont("GDI cannot realize the font")
        if face.vector:
            request, turns = self._reflected_request(request)
            return request, face, turns
        turns = None
        if face.raster:
            face, turns = self._raster_face(request, face)
            if face.raster and not turns:
                # Upright raster text has no escapement or orientation.
                request = replace(request, escapement=0, orientation=0)
            elif not self._font_realizes(request, face):
                raise UnrealizedFont("GDI cannot realize the outline face standing in for a raster one")
        elif self._stands_upright(face):
            turns = 0
        if sx * sy < 0 and self._compatible_text():
            # GM_ADVANCED angles follow the page through its transform instead.
            request = replace(request, escapement=-request.escapement)
        return request, face, turns

    def _stands_upright(self, face):
        """Whether an outline face stands in for a stock raster font where a world transform turns or shears the page,
        which GM_COMPATIBLE leaves upright."""
        stock = self._current_font()
        if not self.mapping.rotated or not self._compatible_text() or not isinstance(stock, StockFont):
            return False
        if self._named(stock, face):
            return False
        return self.mapping.graphics_mode != GM_ADVANCED or bool(quarter_turns(*self._linear_transform()))

    def _reflected_request(self, request):
        """A vector font's request as a page that reflects its text turns it, and 0 for a run that then lies level."""
        sx, sy = self.mapping.linear_scale
        if self.vector_transform() != (None, False):
            return request, None
        escapement, orientation = request.escapement, request.orientation
        oriented = (escapement - orientation) % 3600
        if oriented and sx < 0:
            # The glyphs stay upright on the device, but the run advances
            # along the escapement as the page maps it: reflected across,
            # or turned half round where both axes reflect.
            if sy < 0:
                request = replace(request, escapement=(1800 + escapement) % 3600)
            else:
                request = replace(request, escapement=(1800 - escapement) % 3600, orientation=-orientation % 3600)
            if oriented == 1800:
                # Against its glyphs a run stays, however the page maps them.
                request = replace(request, escapement=(request.orientation + 1800) % 3600)
        elif sx * sy < 0:
            # A reflected page draws the run unreflected, turned the other way.
            request = replace(request, escapement=-escapement, orientation=-orientation)
        return request, 0 if (sx < 0 or sy < 0) and not request.escapement % 3600 else None

    def _raster_face(self, request, face):
        """The raster face that GDI draws a request for one with, or an outline face where none can follow, and the
        quarter turns of the run; see ``_selected``."""
        scale, turns = tuple(map(abs, self.mapping.linear_scale)), None
        if self.mapping.graphics_mode == GM_ADVANCED:
            m11, m12, m21, m22 = self._linear_transform()
            turned = quarter_turns(m11, m12, m21, m22)
            # The run turns by its escapement too, except a GM_COMPATIBLE record's, which nothing turns.
            compatible = self._compatible_text()
            angle, rest = (0, 0) if compatible else divmod(request.escapement % 3600, 900)
            if turned is None or rest:
                # GDI realizes an outline face where a raster one cannot follow.
                face = self.fonts.resolve(request, outline=True)
                if not face.raster:
                    return face, None
            else:
                # Four are a run that its escapement turns back upright, and none on an upward page is one that it reflects.
                turns = turned + angle or (0 if self._upward_page() else None)
                if turned:
                    scale = abs(m11 or m12), abs(m21 or m22)
                    turns = 0 if compatible else turns
        elif self.mapping.rotated or min(self.mapping.linear_scale) < 0:
            turns = 0
        square = bool(self.state.text_state.mapper_flags & ASPECT_FILTERING)
        strikes = self.fonts.nearest_strikes(request, face, scale, square=square)
        # A metafile record's font transform keeps the orientation where the world scales.
        turned = self.font_xform is not None and request.orientation % 900 and not self._world_identity()
        if strikes is None or turned:
            # Nor does GDI's mapper keep a face with no strike near the request.
            return self.fonts.resolve(request, outline=True), None
        return strikes, turns

    def _ignores_width(self, request, face) -> bool:
        """Whether text in an outline font drops its requested width; see ``FontFace.ignores_width``."""
        if not request.width or not face.outline:
            return False
        if face.average_width < 0:
            return True  # In either graphics mode; see ``FontFace``.
        if not self._compatible_text():
            return False  # An average width of 0 then draws no text; see ``_font_realizes``.
        scales = self.font_xform if self.font_xform and all(self.font_xform) else self.mapping.linear_scale
        return all(map(math.isfinite, scales)) and face.ignores_width(request, scales)

    def _font_realizes(self, request, face) -> bool:
        """Whether GDI can realize the font, here and through the current transform; see ``realizes``."""
        key = "realizes", request, face, self.font_xform, *self.mapping.turn_and_scale
        return recall(key, lambda: self._judged(request, face), lambda realized: 1)

    def _judged(self, request, face) -> bool:
        """``_font_realizes``, worked out.

        A raster font only needs a transform that is finite, and a vector
        font one that its design grid can scale by in 16.16.
        """
        scales = (*self._linear_transform(), *(self.font_xform or ()))
        if not all(map(math.isfinite, scales)):
            return False
        m11, m12, m21, m22 = scales[:4]
        if face.raster:
            return True
        if face.vector:
            font = face.font_for(request.pitch_and_family)
            height = abs(request.height) / font.pixel_height
            width = abs(request.width) / max(1, font.average_width) or height
            return max(abs(m11) * width, abs(m12) * width, abs(m21) * height, abs(m22) * height) < 2**15
        if not face.draws_text or request.width and not face.average_width:
            return False  # See ``FontFace``.
        height = self._unit_height(request, face)
        if request.width and face.average_width > 0:
            width = abs(request.width) / face.average_width
        else:
            aspect = self.font_aspect(request, face)
            if not aspect:
                return False
            width = float(min(aspect, CONVERSION_LIMIT)) * height
        matrix = (m11 * width, m21 * height, m12 * width, m22 * height)
        if not realizes(face.bounds, matrix):
            return False
        # The rasterizer keeps the em in whole pixels as the size of a signed
        # 16-bit number, and realizes none that wraps to 0 or -32768. The
        # driver enlarges a shorter em than 2 pixels before it gets there.
        em = math.floor(math.hypot(matrix[1], matrix[3]) * face.units_per_em + 0.5)
        if em >= 32768 and not em % 32768:
            return False
        return self._glyphs_realize(request, face)

    def _glyphs_realize(self, request, face) -> bool:
        """Whether the TrueType driver realizes an outline font as turned by its orientation (escapement in
        GM_COMPATIBLE).

        The matrix is judged as ``realizes`` and ``realizes_bitmap`` do. GDI
        refuses a stretched font, too, whose unstretched counterpart (the
        same font with no requested width) the driver would refuse by its
        bitmap; such text draws nothing either.
        """
        compatible = self._compatible_text()
        request, _, em_width, notional_matrix = self._glyph_frame(request, face)
        angle = request.escapement if compatible else request.orientation
        oblique = bool(request.italic) and not face.italic

        def driven(em_width):
            # An entry that vanishes in the font driver's 16.16 is none, so
            # that a quarter turn not quite exact still lies along the axes.
            return tuple(value if fix(value) else 0 for value in notional_matrix(angle, em_width=em_width))

        matrix = driven(em_width)
        if not realizes(face.bounds, matrix) or not realizes_bitmap(face, matrix, oblique=oblique):
            return False
        if request.width and not self._ignores_width(request, face):
            _, plain_width = self._logical_em(replace(request, width=0), face)
            plain = driven(plain_width * self._font_signs()[0])
            if realizes(face.bounds, plain) and not realizes_bitmap(face, plain, oblique=oblique):
                return False
        return True

    def _logical_em(self, request, face):
        """The height and width of an outline font's em in logical units, under a transform."""
        m11, m12, m21, m22 = (Fraction(value) for value in self._linear_transform())
        if request.height:
            em_height = Fraction(face.em_height(request.height))
        else:
            # The default height is a 16 pixel em on the device's y axis,
            # rounded to whole logical units.
            em_height = default_em_height(m21, m22)
        if request.width and not self._ignores_width(request, face):
            em_width = Fraction(abs(request.width) * face.units_per_em, face.average_width)
        else:
            em_width = em_height * self.font_aspect(request, face)
            if self.mapping.graphics_mode != GM_ADVANCED and self._world_identity():
                # A compatible-mode font without a width is as wide as it is
                # tall on the device, whatever the page's aspect.
                em_width *= abs(m22 / m11)
        if request.height > 0 and m22 > 0 and not (m12 or m21 or request.escapement % 3600) and face.rounds_scales:
            # As for ``FontFace.realize``, whether or not the cell is mirrored from left to right.
            whole, _ = face.em_for_cell(max(1, rounded(request.height * m22)))
            em_width *= whole / m22 / em_height
            em_height = whole / m22
        return em_height, em_width

    def _glyph_frame(self, request, face):
        """The request as an outline run lays it out, the linear transform it is laid out through, the em's logical
        width and ``notional_matrix(angle, rotation=glyph_rotation, em_width=...)``, notional units to device pixels
        with the em turned by an angle.
        """
        compatible = self._compatible_text()
        upem = face.units_per_em
        m11, m12, m21, m22 = (Fraction(value) for value in self._linear_transform())
        if self.mapping.graphics_mode != GM_ADVANCED:
            # A reflected page or a mirrored DC turns a GM_COMPATIBLE run the
            # other way, which its escapement already allows for, but does not
            # mirror it. A world transform left from GM_ADVANCED does.
            across, down = self.mapping.page_scale
            if across < 0:
                m11, m12 = -m11, -m12
            if down < 0:
                m21, m22 = -m21, -m22
        em_height, em_width = self._logical_em(request, face)
        signs = self._font_signs()
        em_width, em_height = em_width * signs[0], em_height * signs[1]
        if signs[0] != signs[1]:
            # GDI takes a record's text as mirrored by its font transform, not
            # by the world transform, and turns mirrored text the other way.
            request = replace(request, escapement=-request.escapement)

        def notional_matrix(angle, rotation=glyph_rotation, em_width=em_width):
            if compatible:
                # A compatible-mode font rotates by its escapement in device
                # space, after the world transform scales it.
                # The device angle is the requested one, mirrored or not.
                mirrored = m11 * m22 - m12 * m21 < 0
                sine, cosine = (Fraction(value) for value in rotation(-angle if mirrored else angle))
                t11, t12 = m11 * em_width / upem, -m21 * em_height / upem
                t21, t22 = m12 * em_width / upem, -m22 * em_height / upem
                return (
                    cosine * t11 + sine * t21,
                    cosine * t12 + sine * t22,
                    cosine * t21 - sine * t11,
                    cosine * t22 - sine * t12,
                )
            # Notional (u, v), y up, to logical (x, y), y down, rotated by the angle.
            sine, cosine = rotation(angle)
            l11, l12 = em_width / upem * Fraction(cosine), -em_height / upem * Fraction(sine)
            l21, l22 = -em_width / upem * Fraction(sine), -em_height / upem * Fraction(cosine)
            return (
                m11 * l11 + m21 * l21,
                m11 * l12 + m21 * l22,
                m12 * l11 + m22 * l21,
                m12 * l12 + m22 * l22,
            )

        # GM_ADVANCED rotates glyphs by the orientation and lays the baseline
        # along the escapement; compatible records use the escapement for both.
        return request, (m11, m12, m21, m22), em_width, notional_matrix

    def link_request(self, request, face):
        """The request for a font linked to an outline ``face``: it has the em of that in whole pixels, not its cell."""
        if request.height <= 0:
            return request
        em = self._logical_em(request, face)[0]
        m11, m12, m21, m22 = self._linear_transform()
        if request.orientation % 900 or ((m11 or m22) and (m12 or m21)):
            # Off the axes GDI takes the cell's leading off it a second time.
            em = em * face.units_per_em / (face.ascent + face.descent)
        scale = Fraction(math.hypot(m21, m22)) or 1
        return replace(request, height=-Fraction(max(1, rounded(em * scale))) / scale)

    def device_em(self):
        """The selected font's request and face, and in device pixels an em across, an em up and a logical unit along
        the baseline: None for a font that is no outline one."""
        request, face, _ = self._selected()
        if not face.outline:
            return request, face, None
        request, (m11, m12, m21, m22), _, notional_matrix = self._glyph_frame(request, face)
        angle = request.escapement if self._compatible_text() else request.orientation
        rows = notional_matrix(angle)
        across, up = ([float(row) * face.units_per_em for row in rows[at::2]] for at in (0, 1))
        sine, cosine = sincos_degrees(request.escapement % 3600 / 10)
        along = float(m11) * cosine - float(m21) * sine, float(m12) * cosine - float(m22) * sine
        return request, face, (across, up, along)

    def stands_upright(self):
        """Whether the selected font's text stays level though the page is turned."""
        return self.mapping.rotated and self._selected()[2] == 0

    def em_height(self):
        """The height of an em of the selected font in logical units."""
        request, face, _ = self._selected()
        return self._logical_em(request, face)[0]

    def _stand_ins(self, request, face, characters):
        """The face drawing each character that an outline ``face`` lacks under a transform, and its font request.

        They are the ones upright text takes; see ``FontRun``. A character is
        left out where none has it, as are control characters, for ``face``
        to draw its missing glyph. No vector face stands in, as its strokes
        have no ``TransformedFont``.
        """
        missing = {c for c in characters if not is_control(c) and not character_glyph(face, c, None)}
        found = {}
        fallbacks = self.fonts.fallback_faces(request, face, missing) if missing else ()
        if not self.fonts.named_links:
            missing = {c for c in missing if not private_use(ord(c))}
        same = self.link_request(request, face) if fallbacks else request
        for fallback in fallbacks:
            asked = same
            if not fallback.outline:
                continue
            if fallback.symbol:
                # A linked symbol face's cell is as high as the run's em.
                asked = replace(request, height=self._logical_em(request, face)[0], width=0)
            elif not fallback.average_width:
                asked = replace(same, width=0)
            if not self._font_realizes(asked, fallback):
                continue
            for character in tuple(missing):
                index = fallback.cmap.get(ord(character))
                # GDI links no glyph without an advance.
                if index and fallback.design_advances.get(index):
                    found[character] = fallback, asked
                    missing.remove(character)
        return found

    def _driver_transform(self, request, face, orientation):
        """The float32 notional-to-device matrix GDI hands the font driver; see ``font_transform``.

        GDI leaves the world-to-device matrix out where the world transform
        and the page are both the identity.
        """
        world_to_device = None if self.mapping.identity else self._linear_transform()
        return font_transform(
            request.height,
            request.width,
            orientation,
            face.units_per_em,
            face.ascent + face.descent,
            face.average_width,
            world_to_device,
        )
