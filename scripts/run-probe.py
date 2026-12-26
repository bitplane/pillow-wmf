#!/usr/bin/env python3
"""Run one named native Windows probe for the reference-image workflow.

    python scripts/run-probe.py describe NAME   # set GitHub step outputs
    python scripts/run-probe.py run NAME        # run the probe

Probes that write an output directory are uploaded as an artifact of the same
name. ``tee`` probes also copy their standard output to observations.txt in
that directory. Upload normally happens even when the probe fails, so partial
observations survive; ``text`` uploads only after success.
"""

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# The beginnings of the names in wmf_conversion_edge_cases.py.
EDGES = (
    "frame/", "postscript/", "smoothed/", "centred/", "italic/", "justified/", "updating/", "spaced/", "whole/",
    "picture/", "damaged/",
)  # fmt: skip


@dataclass(frozen=True)
class Probe:
    script: str
    args: tuple[str, ...] = ()
    output: str | None = None
    tee: bool = True
    upload_on_failure: bool = True

    def command(self):
        return ("scripts/" + self.script, *self.args)


def _family(script, output, flags):
    return {name: Probe(script, ("--output", output, *extra), output) for name, extra in flags.items()}


def _printed(script):
    """A probe that reports only to the job log."""
    return Probe(script, tee=False)


# One entry per workflow_dispatch probe choice (other than "none").
PROBES = {
    **_family(
        "probe-windows-record-rejection.py",
        "record-rejection",
        {
            "record-rejection": (),
            "corpus-rejection": ("--corpus",),
            "corpus-headers": ("--headers",),
            "corpus-palettes": ("--palettes",),
        },
    ),
    **_family("probe-windows-colorrefs.py", "colorref-probe", {"colorrefs": ()}),
    "mapping": _printed("probe-windows-mapping.py"),
    "precision": _printed("probe-windows-precision.py"),
    "text": Probe("probe-windows-text.py", ("--output", "text-probe"), "text-probe", False, False),
    **_family("probe-windows-symbol.py", "symbol-probe", {"symbol": ()}),
    **_family("probe-windows-mtextra.py", "mtextra-probe", {"mt-extra": ()}),
    **_family(
        "probe-windows-dbcs.py",
        "dbcs-probe",
        {"dbcs": (), "dbcs-extended": ("--extended",), "dbcs-spacing": ("--extended", "--spacing")},
    ),
    **_family("probe-windows-codepages.py", "codepages-probe", {"codepages": ()}),
    **_family("probe-windows-environments.py", "environments-probe", {"text-environments": ()}),
    **_family("probe-windows-utf8-mac.py", "utf8-mac-probe", {"utf8-mac": (), "utf8-font": ("--font-only",)}),
    **_family(
        "probe-windows-real-text.py",
        "real-text-probe",
        {
            "real-text": (),
            "text-layout": ("--layout",),
            "text-styles": ("--styles",),
            "text-quality": ("--quality",),
        },
    ),
    **_family("probe-windows-text-decorations.py", "text-decorations", {"text-decorations": ()}),
    **_family(
        "probe-windows-raster-fonts.py",
        "raster-fonts",
        {"raster-fonts": (), "raster-default": ("--default-only",), "raster-recorded": ("--recorded",)},
    ),
    **_family("probe-windows-stock-fonts.py", "stock-fonts", {"stock-fonts": (), "fixed-pitch": ("--fixed-pitch",)}),
    **_family(
        "probe-windows-default-fallback.py",
        "default-fallback",
        {"default-fallback": (), "letter-fallback": ("--letters",)},
    ),
    **_family(
        "probe-windows-missing-accents.py",
        "missing-accents",
        {
            "missing-accents": (),
            "missing-kana": ("--kana",),
            "missing-controls": ("--controls",),
            "missing-hangul": ("--hangul",),
        },
    ),
    **_family("probe-windows-helper-fonts.py", "helper-fonts", {"helper-fonts": ()}),
    **_family("probe-windows-letter-sizes.py", "letter-sizes", {"letter-sizes": (), "letter-pages": ("--pages",)}),
    **_family("probe-windows-vector-fonts.py", "vector-fonts", {"vector-fonts": ()}),
    **_family(
        "probe-windows-wingdings.py",
        "wingdings-probe",
        {"wingdings": (), "wingdings-visual": ("--visual",), "wingdings-metrics": ("--metadata-only",)},
    ),
    **_family(
        "probe-windows-encoding.py",
        "text-encoding-probe",
        {
            "text-encoding": (),
            "text-encoding-extended": ("--extended-only",),
            "text-missing": ("--missing-only",),
        },
    ),
    **_family(
        "probe-windows-text-options.py",
        "text-options",
        {"text-options": (), "text-placement": ("--placement",), "text-rtl": ("--rtl",)},
    ),
    **_family("probe-windows-escapes.py", "escapes", {"escapes": ()}),
    "text-fallback-sizing": Probe(
        "probe-windows-encoding.py", ("--sizing-only", "--output", "text-fallback-sizing"), "text-fallback-sizing"
    ),
    "layout": _printed("probe-windows-layout.py"),
    "patblt": _printed("probe-windows-patblt.py"),
    "dib-brush": _printed("probe-windows-dib-brush.py"),
    **_family("probe-windows-dib-boundaries.py", "dib-boundaries", {"dib-boundaries": ()}),
    "paths": _printed("probe-windows-paths.py"),
    "strokes": _printed("probe-windows-strokes.py"),
    "pen-support": _printed("probe-windows-pen-support.py"),
    "ellipse-support": _printed("probe-windows-ellipse-support.py"),
    "polygon-support": _printed("probe-windows-polygon-support.py"),
    "arcs": _printed("probe-windows-arcs.py"),
    "edge-cases": _printed("probe-windows-edge-cases.py"),
    "regions": _printed("probe-windows-regions.py"),
    "region-paint": _printed("probe-windows-region-paint.py"),
    "insideframe": _printed("probe-windows-insideframe.py"),
    "insideframe-inset": _printed("probe-windows-insideframe-inset.py"),
    "roundrects": _printed("probe-windows-roundrects.py"),
    "pies": _printed("probe-windows-pies.py"),
    "chords": _printed("probe-windows-chords.py"),
    "emf-frame": Probe("probe-windows-emf-frame.py", output="emf-frame"),
    "emf-transforms": Probe("probe-windows-emf-transforms.py", output="emf-transforms"),
    "advanced-paths": Probe("probe-windows-advanced-paths.py", output="advanced-paths"),
    "emf-record": Probe("probe-windows-emf-record.py", output="emf-record"),
    "pen-widen": Probe("probe-windows-pen-widen.py", output="pen-widen"),
    "gradient": Probe("probe-windows-gradient.py", output="gradient"),
    "rotated-paths": Probe("probe-windows-rotated-paths.py", output="rotated-paths"),
    "rotated-pens": Probe("probe-windows-rotated-pens.py", output="rotated-pens"),
    "rotated-strokes": Probe("probe-windows-rotated-strokes.py", output="rotated-strokes"),
    "emf-layout": Probe("probe-windows-emf-layout.py", output="emf-layout"),
    "color-adjustment": Probe("probe-windows-color-adjustment.py", output="color-adjustment"),
    "color-match": Probe("probe-windows-color-match.py", output="color-match"),
    "emf-recording": Probe("probe-windows-emf-recording.py", output="emf-recording"),
    "rotated-regions": Probe("probe-windows-rotated-regions.py", output="rotated-regions"),
    "rotated-transfers": Probe("probe-windows-rotated-transfers.py", output="rotated-transfers"),
    "rotated-blends": Probe("probe-windows-rotated-blends.py", output="rotated-blends"),
    "rotated-wide-pens": Probe("probe-windows-rotated-wide-pens.py", output="rotated-wide-pens"),
    "rotated-pen-styles": Probe("probe-windows-rotated-pen-styles.py", output="rotated-pen-styles"),
    "pen-style-ends": Probe("probe-windows-pen-style-ends.py", output="pen-style-ends"),
    "angle-arc-turns": Probe("probe-windows-angle-arc-turns.py", output="angle-arc-turns"),
    "cosmetic-widen": Probe("probe-windows-cosmetic-widen.py", output="cosmetic-widen"),
    "color-engine": Probe("probe-windows-color-engine.py", output="color-engine"),
    "module-ids": Probe("probe-windows-module-ids.py", output="module-ids"),
    "color-engine-phase": Probe("probe-windows-color-engine-phase.py", output="color-engine-phase"),
    "coordinate-limits": Probe("probe-windows-coordinate-limits.py", output="coordinate-limits"),
    "glyph-transforms": Probe("probe-windows-glyph-transforms.py", output="glyph-transforms"),
    "compatible-arcs": Probe("probe-windows-compatible-arcs.py", output="compatible-arcs"),
    "charset-mapping": Probe("probe-windows-charset-mapping.py", output="charset-mapping"),
    "font-substitution": Probe("probe-windows-font-substitution.py", output="font-substitution"),
    "raster-charset": Probe("probe-windows-raster-charset.py", output="raster-charset"),
    **_family("probe-windows-text-samples.py", "text-samples", {"text-samples": ()}),
    **_family("probe-windows-corpus-placement.py", "corpus-placement", {"corpus-placement": ()}),
    **_family("probe-windows-face-placement.py", "face-placement", {"face-placement": ()}),
    "degenerate-shapes": Probe("probe-windows-degenerate-shapes.py", output="degenerate-shapes"),
    "current-position": Probe("probe-windows-current-position.py", output="current-position"),
    "corpus-boundaries": Probe("probe-windows-corpus-boundaries.py", output="corpus-boundaries"),
    "emfplus-reference": Probe("probe-windows-emfplus-reference.py", output="emfplus-reference"),
    "embedded-emf": Probe("probe-windows-embedded-emf.py", output="embedded-emf"),
    "rare-forms": Probe("probe-windows-rare-forms.py", output="rare-forms"),
    "blank-wmf": Probe("probe-windows-rare-forms.py", ("--blank",), "blank-wmf"),
    "raster-reading": Probe("probe-windows-raster-reading.py", ("--output", "raster-reading"), "raster-reading"),
    **_family(
        "probe-windows-font-edges.py",
        "font-edges",
        {"font-edges": (), "font-links": ("--links",), "font-links-large": ("--large-links",)},
    ),
    **_family("probe-windows-font-axes.py", "font-axes", {"font-axes": (), "font-styles": ("--styles",)}),
    "emf-fonts": Probe("probe-windows-emf-fonts.py", output="emf-fonts"),
    "clip-box": Probe("probe-windows-clip-box.py", output="clip-box"),
    "recorded-clips": Probe("probe-windows-recorded-clips.py", output="recorded-clips"),
    "tall-clips": Probe("probe-windows-tall-clips.py", output="tall-clips"),
    "far-clips": Probe("probe-windows-tall-clips.py", ("--far",), "far-clips"),
    "arabic": Probe("probe-windows-arabic.py", ("--output", "arabic"), "arabic"),
    **_family(
        "probe-windows-arabic-layout.py",
        "arabic-layout",
        {"arabic-layout": (), "arabic-unrealized": ("--unrealized",)},
    ),
    "bidi": Probe("probe-windows-bidi.py", output="bidi"),
    "indic": Probe("probe-windows-indic.py", ("--output", "indic"), "indic"),
    "syllables": Probe("probe-windows-syllables.py", ("--output", "syllables"), "syllables"),
    "universal": Probe("probe-windows-universal.py", ("--output", "universal"), "universal"),
    "universal-more": Probe("probe-windows-universal-more.py", ("--output", "universal-more"), "universal-more"),
    "western": Probe("probe-windows-western.py", ("--output", "western"), "western"),
    "installed-fonts": Probe("probe-windows-installed-fonts.py", ("--output", "installed-fonts"), "installed-fonts"),
    **_family(
        "probe-windows-shaped-text.py",
        "shaped-text",
        {
            "shaped-text": (),
            "script-layouts": ("--only", "layouts", "needs"),
            "script-rules": ("--only", "rules", "least"),
            "script-nested": ("--only", "joiners", "squeezed", "nested"),
            "script-called": ("--only", "called"),
            "script-clusters": ("--only", "marked", "several", "pointed", "stacked", "first", "spaced"),
        },
    ),
    "vertical-faces": Probe("probe-windows-vertical-faces.py", ("--output", "vertical-faces"), "vertical-faces"),
    "vertical-places": Probe("probe-windows-vertical-places.py", ("--output", "vertical-places"), "vertical-places"),
    "vertical-boxes": Probe("probe-windows-vertical-boxes.py", ("--output", "vertical-boxes"), "vertical-boxes"),
    "vertical-sizes": Probe("probe-windows-vertical-sizes.py", ("--output", "vertical-sizes"), "vertical-sizes"),
    "postscript-text": Probe("probe-windows-postscript-text.py", ("--output", "postscript-text"), "postscript-text"),
    "postscript-stems": Probe(
        "probe-windows-postscript-stems.py", ("--output", "postscript-stems"), "postscript-stems"
    ),
    "postscript-faces": Probe(
        "probe-windows-postscript-faces.py", ("--output", "postscript-faces"), "postscript-faces"
    ),
    "emfplus-recording": Probe("probe-windows-emfplus-recording.py", output="emfplus-recording"),
    "emfplus-dual": Probe("probe-windows-emfplus-dual.py", output="emfplus-dual"),
    "emfplus-text": Probe("probe-windows-emfplus-text.py", output="emfplus-text"),
    "emfplus-codecs": Probe("probe-windows-emfplus-codecs.py", output="emfplus-codecs"),
    "emfplus-dc-target": Probe("probe-windows-emfplus-dc-target.py", output="emfplus-dc-target"),
    "emfplus-indic": Probe("probe-windows-emfplus-indic.py", ("--output", "emfplus-indic"), "emfplus-indic"),
    "damaged-recording": Probe(
        "probe-windows-damaged-recording.py", ("--output", "damaged-recording"), "damaged-recording"
    ),
    "emf-system": Probe("probe-windows-emf-system.py", ("--output", "emf-system"), "emf-system"),
    "opengl": Probe("probe-windows-opengl.py", ("--output", "opengl"), "opengl"),
    "face-metrics": Probe("probe-windows-face-metrics.py", output="face-metrics"),
    **_family("probe-windows-wmf-conversion.py", "wmf-conversion", {"wmf-conversion": ()}),
    "wmf-conversion-limits": Probe(
        "probe-windows-wmf-conversion.py",
        ("--output", "wmf-conversion-limits", "--limits"),
        "wmf-conversion-limits",
    ),
    "wmf-to-emf": Probe("probe-windows-wmf-to-emf.py", output="wmf-to-emf"),
    "wmf-to-emf-edges": Probe(
        "probe-windows-wmf-to-emf.py",
        ("--output", "wmf-to-emf-edges", "--only", *EDGES),
        "wmf-to-emf-edges",
    ),
    "missing-styles": Probe("probe-windows-missing-styles.py", ("--output", "missing-styles"), "missing-styles"),
}


def describe(probe):
    return {
        "artifact": probe.output or "",
        "upload-on-failure": "true" if probe.upload_on_failure else "false",
    }


def run(probe):
    command = (sys.executable, *probe.command())
    if not probe.tee:
        return subprocess.run(command, check=False).returncode
    Path(probe.output).mkdir(parents=True, exist_ok=True)
    with (
        open(Path(probe.output) / "observations.txt", "wb") as observations,
        subprocess.Popen(command, stdout=subprocess.PIPE) as process,
    ):
        for line in process.stdout:
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()
            observations.write(line)
    return process.returncode


def main(argv):
    if len(argv) != 2 or argv[0] not in ("describe", "run") or argv[1] not in PROBES:
        print(f"usage: run-probe.py describe|run {{{','.join(PROBES)}}}", file=sys.stderr)
        return 2
    action, name = argv
    probe = PROBES[name]
    if action == "describe":
        lines = "".join(f"{key}={value}\n" for key, value in describe(probe).items())
        print(lines, end="")
        if path := os.environ.get("GITHUB_OUTPUT"):
            # Write LF endings directly; redirected text stdout is CRLF on Windows.
            with open(path, "a", encoding="utf-8", newline="\n") as outputs:
                outputs.write(lines)
        return 0
    return run(probe)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
