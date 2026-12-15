"""Requests in families that are missing, at each weight and slant, for probe-windows-missing-styles.py.

``requests`` are GDI fonts in missing families, some named like a bold face,
and one family that is installed with a style word added to its name. The
probe reports the face and style each realizes, and which explicit request
in the realized family draws the same pixels.

``metafiles`` draw one request as an EMF that GDI and GDI+ play, and
``emfplus`` EMF+ strings in a missing family and in the generic one.
``face_bytes`` builds faces of boxes for tests, under the names of the faces
Windows realized.

``mapper_grid`` and ``weight_sweep`` ask only which face and strike the
mapper realizes for a missing family, over heights, weights, hints,
precisions and qualities, and draw nothing. ``width_grid``, ``charset_grid``,
``ps_only_grid`` and ``small_grid`` ask the same of requests with a width, in
every charset, in named faces under OUT_PS_ONLY_PRECIS, and with controlled
strikes a few pixels high under the raster defaults' names.
"""

from io import BytesIO
from pathlib import Path

ABSENT = "Pillow WMF Absent"
# A family named like a bold face, as in a real file.
BOLD_NAMED = "BlackBerryLove Bold"
INSTALLED = "Pillow WMF Test"  # layout.ttf, which the probe installs
NAMES = (ABSENT, f"{ABSENT} Bold", BOLD_NAMED, f"{INSTALLED} Bold")
HINTS = (0x00, 0x01, 0x02, 0x12, 0x22, 0x31, 0x32, 0x42, 0x52)
TEXT = "UE Hamburg"
OUT_TT_PRECIS, ANTIALIASED = 4, 4


def request(face, weight, italic=0, *, hint=0x22, charset=0):
    """LOGFONT fields."""
    return {
        "height": -32,
        "weight": weight,
        "italic": italic,
        "charset": charset,
        "out_precision": OUT_TT_PRECIS,
        "quality": ANTIALIASED,
        "pitch_and_family": hint,
        "face": face,
    }


def requests():
    """Name -> LOGFONT fields of each request in a family that is missing."""
    result = {}
    for face in NAMES:
        weights = (0, 400, 550, 551, 600, 700, 900) if face == ABSENT else (400, 700)
        for weight in weights:
            for italic in (0, 1):
                for hint in HINTS:
                    for charset in (0, 1):
                        name = f"{face}|{weight}|{italic}|{hint:#04x}|{charset}"
                        result[name] = request(face, weight, italic, hint=hint, charset=charset)
    return result


# The mapper's choice for a missing family at every height, weight, slant,
# hint, precision and quality: the raster faces it weighs against the
# default TrueType face have strikes of a few heights only.
MAPPER_HEIGHTS = (0, *range(1, 81), *range(-1, -81, -1), 100, -100)
MAPPER_WEIGHTS = (0, 100, 300, 400, 500, 550, 600, 700, 900)
MAPPER_HINTS = (0x00, 0x01, 0x02, 0x10, 0x12, 0x22, 0x30, 0x31, 0x32, 0x42, 0x52)
# OUT_DEFAULT, TT, RASTER, TT_ONLY and OUTLINE; DEFAULT, DRAFT, PROOF,
# ANTIALIASED and CLEARTYPE quality; the other precisions and qualities each
# with ANTIALIASED or OUT_TT_PRECIS.
PRECISIONS, QUALITIES = (0, 4, 6, 7, 8), (0, 1, 2, 4, 5)
MAPPER_SETTINGS = (
    *((precision, quality, 0) for precision in PRECISIONS for quality in QUALITIES),
    *((precision, 4, 0) for precision in (1, 2, 3, 5, 9, 10)),
    *((4, quality, 0) for quality in (3, 6)),
    (0, 3, 0),
    (0, 0, 1),
    (4, 4, 1),
)
# Every weight, at heights about the raster strikes'.
SWEEP_WEIGHTS = tuple(range(1001))
SWEEP_HEIGHTS = (-32, -33, -31, 37, 38, 36, 13, 14, 12, -11, -13, -16, 16, 8, 10, 15)
SWEEP_HINTS = (0x00, 0x12, 0x22, 0x31)
SWEEP_SETTINGS = ((4, 4, 0), (0, 0, 0))


def mapper_request(height, weight, italic, hint, precision, quality, charset, *, face=ABSENT, width=0):
    """LOGFONT fields of a request, in the missing family unless ``face`` names another."""
    return {
        "height": height,
        "width": width,
        "weight": weight,
        "italic": italic,
        "charset": charset,
        "out_precision": precision,
        "quality": quality,
        "pitch_and_family": hint,
        "face": face,
    }


def mapper_grid():
    """Key -> (the heights' requests): "precision|quality|charset|hint|italic|weight"."""
    for precision, quality, charset in MAPPER_SETTINGS:
        for hint in MAPPER_HINTS:
            for italic in (0, 1):
                for weight in MAPPER_WEIGHTS:
                    key = f"{precision}|{quality}|{charset}|{hint:#04x}|{italic}|{weight}"
                    settings = italic, hint, precision, quality, charset
                    yield key, [mapper_request(height, weight, *settings) for height in MAPPER_HEIGHTS]


def weight_sweep():
    """Key -> (the weights' requests): "precision|quality|charset|hint|italic|height"."""
    for precision, quality, charset in SWEEP_SETTINGS:
        for hint in SWEEP_HINTS:
            for italic in (0, 1):
                for height in SWEEP_HEIGHTS:
                    key = f"{precision}|{quality}|{charset}|{hint:#04x}|{italic}|{height}"
                    settings = italic, hint, precision, quality, charset
                    yield key, [mapper_request(height, weight, *settings) for weight in SWEEP_WEIGHTS]


# What ``mapper_grid`` left open (``follow_ups``): requests with a width, in
# every charset, and in named faces under OUT_PS_ONLY_PRECIS, and the
# mapper's raster defaults with controlled strikes a few pixels high.
WIDTH_ROWS = (
    (0x22, (2, 3, -3, 5, 8, 10, -10, 12, 13, -11, 14, 16, 37)),
    (0x12, (10, -8, 13, 16, 35)),
    (0x31, (13, 15, -12, 16, 25)),
)
WIDTHS = tuple(range(-24, 97))
WIDTH_WEIGHTS = (0, 400, 600)


def width_grid():
    """Key -> (the widths' requests): "hint|weight|height", at OUT_TT_PRECIS and ANTIALIASED quality."""
    for hint, heights in WIDTH_ROWS:
        for weight in WIDTH_WEIGHTS:
            for height in heights:
                yield (
                    f"{hint:#04x}|{weight}|{height}",
                    [mapper_request(height, weight, 0, hint, 4, 4, 0, width=width) for width in WIDTHS],
                )


CHARSETS = tuple(range(256))
CHARSET_HINTS = (0x00, 0x01, 0x12, 0x22, 0x31)
CHARSET_HEIGHTS = (0, 2, 3, 8, -8, 10, 13, -11, 14, 15, -12, 16, 25, -32, 37)
CHARSET_WEIGHTS = (0, 400, 600)


def charset_grid():
    """Key -> (the heights' requests): "charset|hint|weight", at OUT_TT_PRECIS and ANTIALIASED quality."""
    for charset in CHARSETS:
        for hint in CHARSET_HINTS:
            for weight in CHARSET_WEIGHTS:
                yield (
                    f"{charset}|{hint:#04x}|{weight}",
                    [mapper_request(height, weight, 0, hint, 4, 4, charset) for height in CHARSET_HEIGHTS],
                )


# Named faces under OUT_PS_ONLY_PRECIS, and under OUT_TT_PRECIS beside them:
# the system's alone, then with the controlled TrueType, raster and vector
# faces installed, then with the controlled CFF face too.
CFF_FAMILY, RASTER_FAMILY, VECTOR_FAMILY = "Pillow WMF CFF", "Pillow WMF Raster", "Pillow WMF Vector"
PS_ONLY_PHASES = {
    "system": (),
    "controlled": ("layout.ttf", "raster.fon", "vector.fon"),
    "cff": ("layout.ttf", "raster.fon", "vector.fon", "cff.otf"),
}
# The controlled faces' files.
CONTROLLED_FILES = {INSTALLED: "layout.ttf", RASTER_FAMILY: "raster.fon", VECTOR_FAMILY: "vector.fon"}
CONTROLLED_FILES[CFF_FAMILY] = "cff.otf"
PS_ONLY_FACES = (ABSENT, "Arial", "Times New Roman", "Courier New", "MS Sans Serif", "Small Fonts", "Fixedsys")
PS_ONLY_FACES += ("System", INSTALLED, RASTER_FAMILY, VECTOR_FAMILY, CFF_FAMILY)
PS_ONLY_HEIGHTS = (0, 2, 3, 13, -11, 16, -32, 37, 100)
PS_ONLY_WEIGHTS = (0, 400, 550, 700)
PS_ONLY_HINTS = (0x00, 0x12, 0x22, 0x31)
# Precision, quality and charset.
PS_ONLY_SETTINGS = ((10, 0, 0), (10, 2, 0), (10, 4, 0), (10, 4, 1), (4, 4, 0))


def ps_only_grid():
    """Key -> (the heights' requests): "precision|quality|charset|face|hint|italic|weight"."""
    for precision, quality, charset in PS_ONLY_SETTINGS:
        for face in PS_ONLY_FACES:
            for hint in PS_ONLY_HINTS:
                for italic in (0, 1):
                    for weight in PS_ONLY_WEIGHTS:
                        key = f"{precision}|{quality}|{charset}|{face}|{hint:#04x}|{italic}|{weight}"
                        settings = italic, hint, precision, quality, charset
                        yield key, [mapper_request(height, weight, *settings, face=face) for height in PS_ONLY_HEIGHTS]


# Each raster default with one controlled strike of a few pixels, a cell
# height and internal leading, installed alone beside the system's faces;
# the hint that names the face.
SMALL_FACES = {"MS Sans Serif": 0x22, "Small Fonts": 0x22, "MS Serif": 0x12, "Fixedsys": 0x31, "Courier": 0x31}
SMALL_STRIKES = ((1, 0), (2, 0), (3, 0), (4, 0), (5, 0), (6, 0), (2, 1), (3, 1), (4, 1), (5, 1), (6, 1), (4, 2))
SMALL_HEIGHTS = (0, *range(1, 9), *range(-1, -9, -1))
SMALL_WEIGHTS = (0, 400, 600)
SMALL_WIDTHS = tuple(range(25))


# The modules Windows installs each raster default's strikes from, which
# the public pass withdraws while it installs a controlled strike under the
# same name; and the passes: installed beside the system's module, and in
# its place.
SYSTEM_RASTER_FILES = {
    "MS Sans Serif": ("SSERIFE.FON", "SSERIFF.FON"),
    "Small Fonts": ("SMALLE.FON", "SMALLF.FON"),
    "MS Serif": ("SERIFE.FON", "SERIFF.FON"),
    "Fixedsys": ("VGAFIX.FON",),
    "Courier": ("COURE.FON", "COURF.FON"),
}
PUBLIC_PASSES = ("beside", "withdrawn")


def small_modules():
    """(family, cell height, internal leading) -> the module of that one strike, at 96 DPI."""
    return {
        (family, cell, leading): raster_bytes(family, [[cell, leading, 96]])
        for family in SMALL_FACES
        for cell, leading in SMALL_STRIKES
    }


def small_grid(family, cell, leading):
    """Key -> requests, with ``family``'s strike installed: "family|cell|leading|weight" over the
    heights, and "family|cell|leading|width" over the widths at the strike's cell height and weight 0."""
    hint = SMALL_FACES[family]
    prefix = f"{family}|{cell}|{leading}"
    for weight in SMALL_WEIGHTS:
        yield f"{prefix}|{weight}", [mapper_request(height, weight, 0, hint, 4, 4, 0) for height in SMALL_HEIGHTS]
    yield f"{prefix}|width", [mapper_request(cell, 0, 0, hint, 4, 4, 0, width=width) for width in SMALL_WIDTHS]


DEFAULT_FAMILIES = ("Arial", "Times New Roman", "Courier New")
RASTER_FACES = ("MS Sans Serif", "Small Fonts", "MS Serif", "Fixedsys", "Courier")
OUT_TT_ONLY_PRECIS, OUT_PS_ONLY_PRECIS = 7, 10


def compact_mapper(mapper):
    """The findings of ``mapper.json`` that the tests read, checked to be as compact as they claim.

    Every setting but the outline-only precisions realized the same:

    - ``strikes``: cell height, internal leading and resolution of each
      strike of the raster faces the mapper turned to.
    - ``styles``: for each "italic|weight", the style of the default face
      realized ("Bold Italic", "+bold" where emboldened), whatever the hint
      and height.
    - ``raster``: for each "hint|italic", the heights that realized a raster
      face at the weights other than 400 and 700, with the face and its
      strike's height. It is emboldened above 550.

    OUT_PS_ONLY_PRECIS realized one font for every request, ``ps_only``: its
    face, cell height, weight and slant, those of the System stock font.
    OUT_TT_ONLY_PRECIS realized the default face, except where ``raster`` has
    a raster face. There it realized another installed face where one suited the
    hints better: ``tt_only`` names it for each "hint|italic|weight".

    ``sweep``: for each "hint|italic|height", the weights from which the
    realization changed, and to what: a style, or a raster face, its strike's
    height and weight.
    """
    faces, realized = mapper["faces"], mapper["realized"]

    def described(index):
        face, height, _leading, _width, weight, _italic, _charset, simulations = realized[index]
        name, _full, style = faces[face][:3]
        if name in DEFAULT_FAMILIES:
            return f"{style}{'+bold' if simulations & 1 else ''}"
        return [name, height, weight]

    strikes = {}
    for font in mapper["strikes"]:
        if font["face"] in RASTER_FACES:
            height, _ascent, leading, *_, resolution, _ = font["metrics"]
            entry = [height, leading, resolution]
            if entry not in strikes.setdefault(font["face"], []):
                strikes[font["face"]].append(entry)
    styles, raster, tt_only, ps_only = {}, {}, {}, set()
    for key, indices in sorted(mapper["grid"].items(), key=lambda item: int(item[0].split("|")[0]) == 7):
        precision, _quality, _charset, hint, italic, weight = key.split("|")
        if int(precision) == OUT_PS_ONLY_PRECIS:
            ps_only |= {
                (faces[realized[index][0]][0], *realized[index][1:2], *realized[index][4:6]) for index in indices
            }
            continue
        found = dict(zip(MAPPER_HEIGHTS, map(described, indices), strict=True))
        others = {height: entry for height, entry in found.items() if isinstance(entry, list)}
        style = {entry for entry in found.values() if isinstance(entry, str)}
        if len(style) != 1 or styles.setdefault(f"{italic}|{weight}", *style) not in style:
            raise ValueError(f"{key}: the default face realized another style")
        if int(precision) == OUT_TT_ONLY_PRECIS:
            names = {name for name, *_ in others.values()}
            heights = {str(height) for height in others}
            if others and (len(names) != 1 or heights != set(raster[f"{hint}|{italic}"])):
                raise ValueError(f"{key}: another face where no raster one was realized")
            if others and tt_only.setdefault(f"{hint}|{italic}|{weight}", *names) not in names:
                raise ValueError(f"{key}: another face at another setting")
            continue
        if int(weight) in (400, 700):
            if others:
                raise ValueError(f"{key}: a raster face at {weight}")
            continue
        if any(entry[2] != (700 if int(weight) - 400 > 150 else 400) for entry in others.values()):
            raise ValueError(f"{key}: a raster face emboldened otherwise")
        heights = {str(height): entry[:2] for height, entry in others.items()}
        if raster.setdefault(f"{hint}|{italic}", heights) != heights:
            raise ValueError(f"{key}: raster faces at other heights")
    if len(ps_only) != 1:
        raise ValueError(f"OUT_PS_ONLY_PRECIS realized {ps_only}")
    sweep = {}
    for key, indices in mapper["sweep"].items():
        row = key.split("|", 3)[3]
        changes, last = [], None
        for weight, index in zip(SWEEP_WEIGHTS, indices, strict=True):
            entry = described(index)
            if entry != last:
                changes.append([weight, entry])
                last = entry
        if sweep.setdefault(row, changes) != changes:
            raise ValueError(f"{key} realized otherwise than at the other setting")
    (system,) = ps_only
    ps_only = dict(zip(("face", "height", "weight", "italic"), system, strict=True))
    return {
        "strikes": strikes,
        "styles": styles,
        "raster": raster,
        "tt_only": tt_only,
        "ps_only": ps_only,
        "sweep": sweep,
    }


def charset_ranges(charsets):
    """Charsets as text: "3-76,78"."""
    runs = []
    for charset in sorted(charsets):
        if runs and runs[-1][1] == charset - 1:
            runs[-1][1] = charset
        else:
            runs.append([charset, charset])
    return ",".join(str(first) if first == last else f"{first}-{last}" for first, last in runs)


def compact_follow_ups(follow_ups, mapper):
    """The findings of ``follow-ups.json`` that the tests read, checked to be as compact as they claim.

    - ``widths``: for each "hint|height" of ``WIDTH_ROWS``, the raster faces
      and strike heights realized at some width other than 0. At weights
      other than 400 and 700 a raster default took a request whose width,
      of either sign, was the average width of one of its strikes exactly as
      high as ``raster`` describes; the first of the hint's faces that had
      one. Every other width realized the default face in the style
      ``styles`` gives, as every width did at 400.
    - ``charsets``: for each charset but ANSI and DEFAULT, in groups that
      realized alike, the family each "hint|weight" realized at every height
      of ``CHARSET_HEIGHTS``. None is a raster face, and a default family is
      in the style ``styles`` gives.
    - ``ps_named``: each face of ``PS_ONLY_FACES`` and whether a request for it by
      name under OUT_PS_ONLY_PRECIS realized the ``ps_only`` font ("System")
      or what OUT_TT_PRECIS realizes ("kept"), the same in every phase that
      had it installed.

    The ``small`` faces, controlled strikes under the raster defaults' names
    installed privately, were never realized: the mapper realized what it did
    without them.
    """
    import json  # noqa: PLC0415

    from pillow_wmf.text import DEFAULT_HEIGHT, RASTER_DEFAULTS, hinted_category  # noqa: PLC0415

    faces, realized = follow_ups["faces"], follow_ups["realized"]
    compact = compact_mapper(mapper)
    averages = {}
    for font in mapper["strikes"]:
        if font["face"] in RASTER_FACES:
            height, _ascent, leading, _external, average = font["metrics"][:5]
            averages.setdefault(font["face"], set()).add((height, leading, average))

    def described(index):
        face, height, *_rest, simulations = realized[index]
        name, _full, style, file, _size = faces[face]
        if name in DEFAULT_FAMILIES:
            return f"{style}{'+bold' if simulations & 1 else ''}"
        return [name, height] if not style else name

    def expected(hint, weight, height, width):
        """The raster face and strike the width rule gives, or None."""
        if weight in (400, 700):
            return None
        size, character = abs(height) or DEFAULT_HEIGHT, height < 0
        for family in RASTER_DEFAULTS[hinted_category(hint)]:
            for cell, leading, average in sorted(averages[family]):
                high = cell - leading if character else cell
                if (high == size or size == 2 and high == 3) and width in (0, average):
                    return [family, cell]
        return None

    widths = {}
    for key, indices in follow_ups["widths"].items():
        hint, weight, height = (int(value, 0) for value in key.split("|"))
        found = widths.setdefault(f"{hint:#04x}|{height}", [])
        for width, index in zip(WIDTHS, indices, strict=True):
            entry, want = described(index), expected(hint, weight, height, abs(width))
            if isinstance(entry, list) != (want is not None) or want is not None and entry != want:
                raise ValueError(f"{key}|{width}: {entry}, not {want}")
            if want is None and entry != compact["styles"][f"0|{weight}"]:
                raise ValueError(f"{key}|{width}: the default face in another style")
            if width and want is not None and want not in found:
                found.append(want)
    widths = {key: sorted(found) for key, found in widths.items() if found}
    groups = {}
    for key, indices in follow_ups["charsets"].items():
        charset, hint, weight = key.split("|")
        entries = [described(index) for index in indices]
        if int(charset) in (0, 1):
            continue
        if any(isinstance(entry, list) for entry in entries):
            raise ValueError(f"{key}: a raster face")
        family = {faces[realized[index][0]][0] for index in indices}
        if len(family) != 1:
            raise ValueError(f"{key}: {family} over the heights")
        (family,) = family
        if family in DEFAULT_FAMILIES and set(entries) != {compact["styles"][f"0|{weight}"]}:
            raise ValueError(f"{key}: {family} in another style")
        groups.setdefault(int(charset), {})[f"{hint}|{weight}"] = family
    charsets = {}
    for charset, row in groups.items():
        charsets.setdefault(json.dumps(row, sort_keys=True), []).append(charset)
    charsets = {charset_ranges(members): json.loads(row) for row, members in charsets.items()}
    ps_named = {}
    phases = follow_ups["ps_only"]
    system = compact["ps_only"]
    for phase, found in phases.items():
        for key, indices in found.items():
            precision, quality, charset, face, hint, italic, weight = key.split("|")
            if precision != str(OUT_PS_ONLY_PRECIS):
                continue
            base = found["|".join(("4", "4", "0", face, hint, italic, weight))]
            results = [realized[index] for index in indices]
            if all(faces[entry[0]][0] == system["face"] and entry[1] == system["height"] for entry in results):
                if any(entry[4] != system["weight"] or entry[5] != system["italic"] or entry[7] for entry in results):
                    raise ValueError(f"{phase} {key}: System otherwise")
                outcome = "System"
            elif results == [realized[index] for index in base]:
                outcome = "kept"
            else:
                raise ValueError(f"{phase} {key}: neither System nor what OUT_TT_PRECIS realizes")
            installed = CONTROLLED_FILES.get(face, "") in ("", *PS_ONLY_PHASES[phase])
            if installed and ps_named.setdefault(face, outcome) != outcome:
                raise ValueError(f"{phase} {key}: {outcome}, not {ps_named[face]}")
    for key, indices in follow_ups["small"].items():
        if any(faces[realized[index][0]][3].startswith("small-") for index in indices):
            raise ValueError(f"small {key}: a controlled strike was realized")
    return {"widths": widths, "charsets": charsets, "ps_named": ps_named}


def compact_public(public, mapper):
    """The findings of ``public-small.json`` that the tests read, checked to be as compact as they claim.

    - ``public_remaining``: for each raster default, the strikes of ``strikes`` left
      when its modules were withdrawn.
    - ``public_rows``: for each "pass|family|cell|leading" of ``small_grid``, and
      "withdrawn|family|none|none" with nothing installed, the heights of
      ``SMALL_HEIGHTS`` at which weight 0 realized a raster face, for each
      face: "height:cell/leading", the strike's cell height and internal
      leading, apart by spaces.

    Each controlled strike, installed for the session, was weighed like the
    system's strikes beside it. At every height and width the face realized
    is the first raster default the hints name with a strike as high as the
    request, where a 2-pixel request counts a strike 3 pixels high, and with
    a width, that wide on average. Weight 600 realized the same as 0,
    emboldened, and 400 the default face.
    """
    from pillow_wmf import BitmapFontFace  # noqa: PLC0415
    from pillow_wmf.text import DEFAULT_HEIGHT, RASTER_DEFAULTS, hinted_category  # noqa: PLC0415

    faces, realized = public["faces"], public["realized"]
    system = {}
    for font in mapper["strikes"]:
        if font["face"] in RASTER_FACES:
            height, _ascent, leading, _external, average = font["metrics"][:5]
            resolution = font["metrics"][9]
            file = mapper["faces"][mapper["realized"][font["realized"]][0]][3]
            system.setdefault(font["face"], []).append((height, leading, average, resolution, file))
    # The modules each withdrawal removed.
    withdrawn = {
        family: {name for name in names if public["installed"][f"withdrawn|{name}"]}
        for family, names in SYSTEM_RASTER_FILES.items()
    }
    remaining = {
        family: [
            [cell, leading, resolution]
            for cell, leading, _average, resolution, file in system[family]
            if file not in withdrawn[family]
        ]
        for family in SMALL_FACES
    }
    modules = {
        key: BitmapFontFace.from_bytes(data)[0].strikes[0].average_width for key, data in small_modules().items()
    }

    def candidates(pass_name, family, cell, leading):
        """Each raster face's strikes: cell height, internal leading and average width."""
        found = {}
        for face, strikes in system.items():
            if pass_name == "withdrawn" and face == family:
                strikes = [strike for strike in strikes if strike[4] not in withdrawn[family]]
            found[face] = [strike[:3] for strike in strikes]
        if cell != "none":
            found[family] = [*found[family], (int(cell), int(leading), modules[family, int(cell), int(leading)])]
        return found

    def expected(found, hint, weight, height, width):
        if weight in (400, 700):
            return None
        size, character = abs(height) or DEFAULT_HEIGHT, height < 0
        for face in RASTER_DEFAULTS[hinted_category(hint)]:
            for strike_cell, strike_leading, average in found[face]:
                high = strike_cell - strike_leading if character else strike_cell
                if (high == size or size == 2 and high == 3) and width in (0, average):
                    return face
        return None

    rows = {}
    for key, indices in public["grid"].items():
        pass_name, family, cell, leading, last = key.split("|")
        found, hint = candidates(pass_name, family, cell, leading), SMALL_FACES[family]
        if last == "width":
            points = [(int(cell), 0, width) for width in SMALL_WIDTHS]
        else:
            points = [(height, int(last), 0) for height in SMALL_HEIGHTS]
        entries = {}
        for (height, weight, width), index in zip(points, indices, strict=True):
            face, cell_height, internal, *_rest, simulations = realized[index]
            name, _full, style = faces[face][:3]
            want = expected(found, hint, weight, height, width)
            if (None if style else name) != want or want and bool(simulations & 1) != (weight == 600):
                raise ValueError(f"{key} at {height}/{width}: {name}, not {want}")
            if want and last == "0":
                entries.setdefault(name, []).append(f"{height}:{cell_height}/{internal}")
        if last == "0" and entries:
            rows["|".join((pass_name, family, cell, leading))] = {
                name: " ".join(found) for name, found in entries.items()
            }
    return {"public_remaining": remaining, "public_rows": rows}


def mapper_text(compact):
    """Compacted findings as JSON text, an entry a line:
    ``python missing_style_cases.py mapper.json follow-ups.json public-small.json``."""
    import json  # noqa: PLC0415

    def dumps(value):
        return json.dumps(value, separators=(",", ":"), sort_keys=True)

    sections = []
    for key, entries in sorted(compact.items()):
        lines = ",\n".join(f"{dumps(name)}:{dumps(value)}" for name, value in sorted(entries.items()))
        sections.append(f"{dumps(key)}:{{\n{lines}\n}}")
    return "{\n" + ",\n".join(sections) + "\n}\n"


# Glyph name -> code, advance and box, in a 1000-unit em.
GLYPHS = {
    ".notdef": (None, 500, (50, 0, 450, 700)),
    "space": (0x20, 300, None),
    "A": (0x41, 600, (100, 0, 300, 700)),
}


def face_bytes(family, weight=400, italic=False):
    """A face of boxes in ``family``, of the weight and slant asked: a stand-in for a system face in a test."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    bold = weight >= 700
    style = " ".join(word for word, used in (("Bold", bold), ("Italic", italic)) if used) or "Regular"
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(list(GLYPHS))
    builder.setupCharacterMap({code: name for name, (code, _, _) in GLYPHS.items() if code is not None})
    glyphs, metrics = {}, {}
    for name, (_, advance, box) in GLYPHS.items():
        pen = TTGlyphPen(None)
        if box is not None:
            left, bottom, right, top = box
            pen.moveTo((left, bottom))
            for point in ((left, top), (right, top), (right, bottom)):
                pen.lineTo(point)
            pen.closePath()
        glyphs[name], metrics[name] = pen.glyph(), (advance, box[0] if box else 0)
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=800, descent=-200, lineGap=0)
    postscript = family.replace(" ", "") + "-" + style.replace(" ", "")
    builder.setupNameTable(
        {
            "familyName": family,
            "styleName": style,
            "uniqueFontIdentifier": f"{postscript}-1",
            "fullName": f"{family} {style}",
            "psName": postscript,
            "version": "Version 1.000",
            "licenseDescription": "Original test geometry dedicated to the public domain under CC0 1.0.",
            "licenseInfoURL": "https://creativecommons.org/publicdomain/zero/1.0/",
        }
    )
    builder.setupOS2(
        sTypoAscender=800,
        sTypoDescender=-200,
        sTypoLineGap=0,
        usWinAscent=800,
        usWinDescent=200,
        xAvgCharWidth=500,
        usWeightClass=weight,
        fsType=0,
        fsSelection=(0x20 if bold else 0) | (1 if italic else 0) or 0x40,
        ulUnicodeRange1=1,
        ulCodePageRange1=1,
    )
    builder.setupPost(italicAngle=-12 if italic else 0)
    builder.font["head"].macStyle = bold | italic << 1
    stream = BytesIO()
    builder.font.save(stream)
    return stream.getvalue()


# FNT pitch and family bytes of the raster faces: the low bit marks variable pitch.
RASTER_PITCHES = {"MS Sans Serif": 0x21, "Small Fonts": 0x21, "MS Serif": 0x11, "Fixedsys": 0x30, "Courier": 0x30}
RASTER_PITCHES["System"] = 0x21


def raster_bytes(family, strikes, weight=400, averages=None):
    """A raster module of glyph boxes in ``family``, with strikes of the given cell height, internal leading and
    resolution: a stand-in for a Windows raster face in a test.

    ``averages`` gives each strike that average width in its header, in
    place of its glyphs' own.
    """
    from raster_font import fixed_glyphs, fnt_bytes, fon_bytes, strike_glyphs  # noqa: PLC0415

    pitch = RASTER_PITCHES[family]
    glyphs = strike_glyphs if pitch & 1 else fixed_glyphs
    fonts = []
    for index, (height, leading, resolution) in enumerate(strikes):
        ascent = max(leading + 1, height * 4 // 5)
        font = fnt_bytes(
            glyphs(height, ascent, leading),
            face=family,
            ascent=ascent,
            internal_leading=leading,
            pitch_and_family=pitch,
            resolution=resolution,
            weight=weight,
        )
        if averages is not None:
            # dfAvgWidth and dfMaxWidth, which is no less.
            widest = max(averages[index], int.from_bytes(font[93:95], "little"))
            font = font[:91] + averages[index].to_bytes(2, "little") + widest.to_bytes(2, "little") + font[95:]
        fonts.append(font)
    return fon_bytes(fonts, module=family)


# The request of the real file, and the same in the face Windows substitutes.
METAFILE_FONT = request(BOLD_NAMED, 700, hint=0x22)
METAFILE_SIZE = 640, 240
# The real file's picture was enlarged across less than down.
METAFILE_TARGETS = ((640, 240), (209, 130))


def metafile(font):
    """An EMF of TEXT in ``font`` on a white 640x240 frame, from the top left at (16, 24), as GDI draws it."""
    from pillow_wmf.emf import Metafile, fixed, text, variable
    from pillow_wmf.emf.objects import LogFont
    from pillow_wmf.emf.recorder import FONT_EXTENSION
    from pillow_wmf.mapping import REFERENCE_DEVICE

    (pixels_x, pixels_y), (mm_x, mm_y) = REFERENCE_DEVICE.pixels, REFERENCE_DEVICE.millimetres
    width, height = METAFILE_SIZE
    frame = (0, 0, round(width * mm_x * 100 / pixels_x), round(height * mm_y * 100 / pixels_y))
    fields = dict(font)
    face = fields.pop("face").encode("utf-16-le").ljust(64, b"\0")
    data = TEXT.encode("utf-16-le")
    records = [
        fixed.SetBkMode(1),
        variable.ExtCreateFontIndirectW(1, LogFont(**fields, face_name=face), FONT_EXTENSION),
        fixed.SelectObject(1),
        text.ExtTextOutW((0, 0, -1, -1), 1, 1.0, 1.0, 16, 24, len(data) // 2, 76, 0, (0, 0, -1, -1), 0, data),
    ]
    return Metafile.build(records, frame=frame, bounds=(0, 0, width - 1, height - 1)).to_bytes()


EMFPLUS_STYLES = {"regular": 0, "bold": 1, "italic": 2, "bold-italic": 3}


def emfplus(family, style):
    """An EMF+ picture of TEXT in ``family`` and an EMF+ font style, laid out and at given places."""
    from emfplus_fixtures import picture
    from emfplus_string_fixtures import StringSheet
    from emfplus_text_fixtures import FITTED

    sheet = StringSheet(hint=FITTED)
    sheet.string(TEXT, (4, 4, 0, 0), 20.0, family=family, style=style, corners=False)
    sheet.text(TEXT, (4, 80), 20.0, family=family, style=style, step=(12, 0))
    return picture(sheet).to_bytes()


if __name__ == "__main__":
    import json
    import sys

    mapper, follow_ups, public = (json.loads(Path(path).read_text(encoding="utf-8")) for path in sys.argv[1:4])
    compact = {**compact_mapper(mapper), **compact_follow_ups(follow_ups, mapper), **compact_public(public, mapper)}
    sys.stdout.write(mapper_text(compact))
