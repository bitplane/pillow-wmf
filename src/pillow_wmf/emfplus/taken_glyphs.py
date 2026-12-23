"""What GDI+ takes of the glyphs that DirectWrite gives it for a run, and where it looks for what the font lacks."""

from bisect import bisect_left

from ..shaped_glyphs import ShapedRun


def taken(run: ShapedRun) -> ShapedRun:
    """The glyphs as far as the start of the last character's cluster, and those after that start no cluster.

    Where a cluster does not start at its first glyph, the rest of it is left out.
    """
    if not run.clusters:
        return run
    starts = frozenset(run.clusters) if run.starts is None else run.starts
    kept = run.clusters[-1] + 1
    while kept < len(run.glyphs) and kept not in starts:
        kept += 1
    return run if kept == len(run.glyphs) else run.head(len(run.clusters), kept)


def before_missing(run: ShapedRun, start: int) -> ShapedRun | None:
    """The characters from the first one or one of ``restarts`` on up to the first glyph that the font lacks,
    as they are in the rest of the text shaped by itself. None if it lacks none, so that all of them are kept."""
    first = run.restarts.get(start, 0)
    try:
        missing = run.glyphs.index(0, first)
    except ValueError:
        return None
    if not run.restarts:
        count = sum(cluster < missing for cluster in run.clusters)
    else:
        count = bisect_left(run.clusters, missing, start) - start if missing > first else 0
    return taken(run.head(count, missing, start))


def lacks(run: ShapedRun, character: int, start: int) -> bool:
    """Whether the font lacks a character in the rest of the text from ``start`` on."""
    return not run.glyphs[max(run.clusters[character], run.restarts.get(start, 0))]
