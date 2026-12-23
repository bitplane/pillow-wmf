#!/usr/bin/env bash

set -e
source .venv/bin/activate

suite=${1:-unit}

# A process per core up to four, the cores of a CI runner: each can take 500 MB.
run() {
    pytest -n auto --maxprocesses=4 "$@"
}

case "$suite" in
    unit|compatibility)
        run "test/$suite"
        ;;
    all)
        run test
        ;;
    *)
        echo "Unknown test suite: $suite" >&2
        exit 2
        ;;
esac
