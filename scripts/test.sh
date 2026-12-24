#!/usr/bin/env bash
# Run the tests and linter. Needs a Python environment with pytest-homeassistant-custom-component and ruff.
set -e
cd "$(dirname "$0")/.."
BIN="${VENV:-$HOME/.venvs/hapump}/bin"
"$BIN/ruff" check .
"$BIN/python" -m pytest -q -p no:cacheprovider "$@"
