"""Compare our pictures of the real WMFs with Windows' pictures of them.

    python -I scripts/fetch-wmf-corpus.py CORPUS
    python -I scripts/audit-release.py CORPUS --output REPORT [--previous OLD/results.jsonl]

Fonts are the files wmf-corpus.json lists, found under ``--font-root`` and
checked against their checksums, so two audits on different machines compare
like with like. ``--previous`` writes comparison.json: which files lost or
gained a match, and which differ in more or fewer pixels than before.
"""

import argparse
import json
import logging
import multiprocessing
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path

from PIL import Image, ImageChops
from reference_compare import comparison_status

from pillow_wmf import RasterContext, SystemFontCollection, play
from pillow_wmf.wmf.loader import read
from pillow_wmf.wmf.variable import ExtTextOut, TextOut

MANIFEST = Path(__file__).resolve().parent / "wmf-corpus.json"


def font_paths(fonts, root):
    """The manifest's font files under ``root``, each checked against its checksum."""
    directory, paths, wrong = Path(root) / fonts["directory"], [], []
    for name, expected in sorted(fonts["files"].items()):
        path = directory / name
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != expected:
            wrong.append(name)
        paths.append(path)
    if wrong:
        raise ValueError(f"Install {fonts['package']}: missing or different in {directory}: {', '.join(wrong)}")
    return paths


def compare_audits(previous, current):
    """What changed between two audits' results, by file."""
    before = {r["file"]: r for r in previous}
    changes = {key: [] for key in ("lost_exact", "new_exact", "worse", "better", "new_errors", "fixed_errors")}
    for item in current:
        old = before.get(item["file"])
        if old is None:
            continue
        name, status, was = item["file"], item["status"], old["status"]
        if was == "exact" and status != "exact":
            changes["lost_exact"].append(name)
        elif status == "exact" and was != "exact":
            changes["new_exact"].append(name)
        failed, failing = was in ("blocked", "error"), status in ("blocked", "error")
        if failing and not failed:
            changes["new_errors"].append(name)
        elif failed and not failing:
            changes["fixed_errors"].append(name)
        elif (
            "differing_pixels" in item
            and "differing_pixels" in old
            and item["differing_pixels"] != old["differing_pixels"]
        ):
            changes["worse" if item["differing_pixels"] > old["differing_pixels"] else "better"].append(name)
    text = {r["file"] for r in current if r["has_text"]}
    return {
        "counts": {key: len(names) for key, names in changes.items()},
        "worse_without_text": sorted(set(changes["worse"]) - text),
        "files": {key: sorted(names) for key, names in changes.items()},
    }


def initialize(root, paths):
    global ROOT, FONTS, FONT_PATHS, TASK_COUNT
    ROOT, FONT_PATHS, TASK_COUNT = Path(root), list(paths), 0
    FONTS = SystemFontCollection(paths=FONT_PATHS)
    # The report lists every file's substitutions.
    logging.getLogger("pillow_wmf").setLevel(logging.ERROR)


def compare(relative):
    global FONTS, TASK_COUNT
    # Drop accumulated face/size caches without recycling executor processes.
    if TASK_COUNT and TASK_COUNT % 100 == 0:
        FONTS = SystemFontCollection(paths=FONT_PATHS)
    TASK_COUNT += 1
    item = {"file": relative, "has_text": None}
    try:
        reference = (ROOT / "128x128" / relative).with_suffix(".png")
        if not reference.is_file():
            return item | {"status": "missing-reference"}
        data = (ROOT / relative).read_bytes()
        metafile = read(data)
        item["has_text"] = any(isinstance(r, (TextOut, ExtTextOut)) and r.text for r in metafile.records)
        with Image.open(reference) as image:
            native = image.convert("RGB")
        FONTS.substitutions.clear()
        # As PlayMetaFile drew the reference: the WMF's own records, not an EMF that they carry, and without the
        # placeable bounds that ``render`` goes by.
        canvas = RasterContext(*native.size, fonts=FONTS, trace_calls=False)
        play(metafile, canvas, strict=True)
        difference = ImageChops.difference(native, canvas.image)
        count = sum(pixel != (0, 0, 0) for pixel in difference.get_flattened_data())
        status = comparison_status(count, FONTS.substitutions)
        item.update(status=status, differing_pixels=count, size=native.size)
        if item["has_text"] or FONTS.substitutions:
            item["substitutions"] = [asdict(s) for s in FONTS.substitutions]
    except (ValueError, OSError, RuntimeError) as error:
        item.update(status="blocked", error=str(error), error_type=type(error).__name__)
    except Exception as error:
        item.update(status="error", error=str(error), error_type=type(error).__name__)
    return item


def write_summary(output, results, total):
    summary = {
        "completed": len(results),
        "total": total,
        "statuses": dict(Counter(r["status"] for r in results)),
        "text": dict(Counter(r["status"] for r in results if r["has_text"])),
        "non_text": dict(Counter(r["status"] for r in results if r["has_text"] is False)),
    }
    (output / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--font-root", type=Path, default=Path("/usr/share/fonts"))
    parser.add_argument("--previous", type=Path, help="An earlier audit's results.jsonl to compare with")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    manifest = json.loads(MANIFEST.read_text())
    try:
        fonts = font_paths(manifest["fonts"], args.font_root)
    except ValueError as error:
        parser.error(str(error))
    sources = sorted(str(p.relative_to(args.root)) for p in args.root.rglob("*") if p.suffix.lower() == ".wmf")
    args.output.mkdir(parents=True, exist_ok=True)
    result_path = args.output / "results.jsonl"
    if result_path.exists():
        parser.error("Use a new output directory to preserve earlier audit results")
    results = []
    with (
        result_path.open("a", encoding="utf-8", buffering=1) as stream,
        ProcessPoolExecutor(
            max_workers=args.workers,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=initialize,
            initargs=(args.root, fonts),
        ) as pool,
    ):
        pending = [pool.submit(compare, name) for name in sources]
        for future in as_completed(pending):
            result = future.result()
            results.append(result)
            stream.write(json.dumps(result) + "\n")
            if len(results) % 100 == 0:
                write_summary(args.output, results, len(sources))
                print(f"{len(results)}/{len(sources)} {dict(Counter(r['status'] for r in results))}", flush=True)
    write_summary(args.output, results, len(sources))
    if args.previous:
        previous = [json.loads(line) for line in args.previous.read_text().splitlines()]
        comparison = compare_audits(previous, results)
        (args.output / "comparison.json").write_text(json.dumps(comparison, indent=1), encoding="utf-8")
        print(
            json.dumps(comparison["counts"]), f"{len(comparison['worse_without_text'])} worse without text", flush=True
        )
    print(args.output / "summary.json", flush=True)


if __name__ == "__main__":
    main()
