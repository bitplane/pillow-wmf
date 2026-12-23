#!/usr/bin/env bash

# Test with the lowest versions that pyproject.toml allows, in a venv of their own: only what
# depends on them most, which is Pillow's plugin interface, saving, and the loading of fonts.
set -euo pipefail

venv=$(mktemp -d)
trap 'rm -rf "$venv"' EXIT
uv venv "$venv"
# pip has no way to ask for the lowest versions. The second command keeps those of the first.
uv pip install --python "$venv" --resolution lowest-direct -e .
uv pip install --python "$venv" pytest pytest-xdist pyyaml

"$venv/bin/python" -m pytest -n auto --maxprocesses=4 \
    test/unit/test_compressed.py \
    test/unit/test_damaged_layout.py \
    test/unit/test_emfplus_fonts.py \
    test/unit/test_font_*.py \
    test/unit/test_formats.py \
    test/unit/test_package.py \
    test/unit/test_plugin.py \
    test/unit/test_postscript_faces.py \
    test/unit/test_saving.py \
    test/unit/test_shaping.py \
    test/unit/test_strikes.py \
    test/unit/test_system_fonts.py \
    test/unit/test_text_font.py \
    test/unit/test_transparency.py \
    test/unit/test_wingdings.py \
    test/unit/test_wrapped.py
