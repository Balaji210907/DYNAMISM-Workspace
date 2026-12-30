#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
for py in python3.12 python3 python; do
  if "$py" -c 'import sys;sys.exit(sys.version_info[:2] != (3,12))' 2>/dev/null; then
    exec "$py" scripts/native.py "$@"
  fi
done
echo 'Install 64-bit Python 3.12 including venv and pip on PATH.' >&2
exit 1
