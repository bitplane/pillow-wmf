#!/usr/bin/env bash

# Check the built archives, and the wheel in a venv of its own.
set -euo pipefail
source .venv/bin/activate

python -m twine check dist/*

venv=$(mktemp -d)
trap 'rm -rf "$venv"' EXIT
python -m venv "$venv"
"$venv/bin/python" -m pip install dist/*.whl
"$venv/bin/python" scripts/check-installed-package.py
