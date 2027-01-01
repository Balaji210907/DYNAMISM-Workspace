#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
if [[ -x .venv/bin/python ]]; then py=.venv/bin/python
elif [[ -x .venv/Scripts/python.exe ]]; then py=.venv/Scripts/python.exe
elif python -I -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then py=python
elif python3 -I -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>/dev/null; then py=python3
else echo "Python 3.12 required. Run the project setup first." >&2; exit 1
fi
exec "$py" -I scripts/git_sync.py --bash "$@"
