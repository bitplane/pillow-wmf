"""What a face costs in GDI's mapper, and when GDI emboldens one."""

from math import inf

BOLD = 0x20  # The flag in OS/2 fsSelection.
FF_SWISS = 0x20


def simulates_bold(weight, requested, *, bold_from=inf) -> bool:
    """Whether GDI emboldens a face of this weight for a request. See ``FontFace`` for ``bold_from``."""
    return requested - weight > 150 and weight < bold_from


def font_bold_from(font) -> float:
    """The weight from which GDI does not embolden a font of one design, given its tables: none if it says it is bold."""
    return 0 if font["OS/2"].fsSelection & BOLD else inf


def weight_cost(weight, requested, *, bold_from=inf) -> int:
    """How far GDI's mapper takes a face to be from a requested weight. Simulated bold makes up for 120."""
    return abs(requested - weight) - 120 * simulates_bold(weight, requested, bold_from=bold_from)


def mapper_weight_cost(weight, requested, *, bold_from=inf) -> int:
    """The mapper's penalty for a face's weight: 73/256 of ``weight_cost``, rounded down."""
    return weight_cost(weight, requested, bold_from=bold_from) * 73 >> 8


def mapper_slant_cost(italic, requested) -> int:
    """The mapper's penalty for a face's slant: little, so that an upright face of the right weight is slanted instead."""
    return 0 if italic == requested else 1 if requested else 4


def mapper_class_cost(declared, requested) -> int:
    """The mapper's penalty for a face's pitch and family against a request's lfPitchAndFamily.

    An unspecified pitch barely prefers a variable one and FIXED_PITCH all but requires a fixed one; an unspecified
    family means FF_SWISS unless the face declares none.
    """
    fixed, pitch = declared & 3 == 1, requested & 3
    family, wanted = declared & 0x70, requested & 0x70
    cost = int(fixed) if not pitch else 15000 * (not fixed) if pitch == 1 else 350 * fixed
    if not wanted and family:
        wanted = FF_SWISS
    if wanted != family:
        cost += 8000 if not family else 9000 + 50 * ((wanted > 0x30) != (family > 0x30))
    return cost


def usual_place(face) -> int:
    """The place of a face among the four usual ones of a family, as Windows lists its own: Regular, Bold, Bold Italic
    and Italic. Of faces that cost the mapper the same it takes the one listed first, which was installed first."""
    bold = face.bold_from == 0
    return 3 - bold if face.italic else int(bold)
