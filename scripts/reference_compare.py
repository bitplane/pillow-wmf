"""Read-only, exact whole-metafile comparison shared by tests and diagnostics."""

import argparse
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from pillow_wmf import FontCollection, FontFace, render


@dataclass(frozen=True)
class Comparison:
    pixels: int
    differing_pixels: int
    differing_channels: int
    largest_error: int
    first: tuple | None
    substitutions: tuple = ()


def comparison_status(differing_pixels, substitutions=()):
    """How a comparison counts: text drawn with substituted fonts is never evidence of an exact rendering."""
    if substitutions:
        return "substituted"
    return "different" if differing_pixels else "exact"


def compare_reference(source_path, png_path, *, fonts=None):
    source_path = Path(source_path)
    png_path = Path(png_path)
    with Image.open(png_path) as reference:
        expected = reference.convert("RGB")
    # Without supplied fonts, text is refused rather than drawn with the host's.
    fonts = fonts if fonts is not None else FontCollection()
    actual_image = render(source_path.read_bytes(), expected.size, fonts=fonts)
    differing_pixels = differing_channels = largest = 0
    first = None
    for index, (actual, native) in enumerate(
        zip(actual_image.get_flattened_data(), expected.get_flattened_data(), strict=True)
    ):
        if actual == native:
            continue
        differing_pixels += 1
        errors = tuple(abs(a - n) for a, n in zip(actual, native, strict=True))
        differing_channels += sum(error != 0 for error in errors)
        largest = max(largest, *errors)
        if first is None:
            first = (index % expected.width, index // expected.width, actual, native)
    substitutions = actual_image.info.get("wmf_font_substitutions", ())
    return Comparison(
        expected.width * expected.height, differing_pixels, differing_channels, largest, first, substitutions
    )


def run_comparisons(pairs, *, fonts=None):
    failed = False
    for path, png in pairs:
        try:
            result = compare_reference(path, png, fonts=fonts)
        except (OSError, ValueError, RuntimeError) as error:
            print(f"{png}: {type(error).__name__}: {error}")
            failed = True
            continue
        print(
            f"{png}: {result.differing_pixels}/{result.pixels} pixels differ, "
            f"{result.differing_channels} channels, max error {result.largest_error}"
        )
        if result.first is not None:
            print(f"  first (x, y, actual, Windows): {result.first}")
        for substitution in result.substitutions:
            print(f"  not exact evidence: {substitution.requested!r} drawn with {substitution.selected!r}")
        failed |= comparison_status(result.differing_pixels, result.substitutions) != "exact"
    return int(failed)


def main(argv=None):
    from reference_cases import discover_pairs

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots", nargs="+", type=Path, help="One or more corpus directories")
    parser.add_argument(
        "--font", action="append", type=Path, default=[], help="Explicit TrueType font input; repeatable"
    )
    args = parser.parse_args(argv)
    pairs = []
    for root in args.roots:
        found = discover_pairs(root)
        if not found:
            parser.error(f"No WMFs found in {root}")
        pairs.extend(found)
    return run_comparisons(pairs, fonts=FontCollection(FontFace.from_path(path) for path in args.font))


if __name__ == "__main__":
    raise SystemExit(main())
