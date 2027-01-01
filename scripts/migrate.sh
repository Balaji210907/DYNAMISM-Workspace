#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
py=.venv/bin/python
if [[ -x .venv/Scripts/python.exe ]]; then py=.venv/Scripts/python.exe; fi
[[ -x "$py" ]] || { echo 'Run bash scripts/setup.sh first.' >&2; exit 1; }
exec "$py" scripts/operate.py migrate "$@"
