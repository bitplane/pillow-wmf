"""What a face's weight costs in GDI's mapper, and when GDI emboldens one."""


def simulates_bold(weight, requested, *, outline=True, bold=700) -> bool:
    """Whether GDI emboldens a face of this weight for a request. It leaves an outline face alone that is ``bold``."""
    return requested - weight > 150 and not (outline and weight >= bold)


def weight_cost(weight, requested, *, outline=True) -> int:
    """How far GDI's mapper takes a face to be from a requested weight. Simulated bold makes up for 120."""
    return abs(requested - weight) - 120 * simulates_bold(weight, requested, outline=outline)


def mapper_weight_cost(weight, requested, *, outline=True) -> int:
    """The mapper's penalty for a face's weight: 73/256 of ``weight_cost``, rounded down."""
    return weight_cost(weight, requested, outline=outline) * 73 >> 8
