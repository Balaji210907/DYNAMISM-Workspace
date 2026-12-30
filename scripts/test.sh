#!/usr/bin/env bash
# DYNAMISM — run every automated check. Stops at the first failure.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
if [ -x .venv/Scripts/python.exe ]; then py=".venv/Scripts/python.exe"; ruff=".venv/Scripts/ruff.exe"; else py=".venv/bin/python"; ruff=".venv/bin/ruff"; fi
[[ ! -f .run/services.json ]] || { echo "Stop this checkout before running tests."; exit 1; }
export PYTHONPATH=apps/api
export DYNAMISM_DATA_DIR="$root/.run/test-data"
export DYNAMISM_REQUIRE_AUTH=false DYNAMISM_ASSISTANT_PROVIDER=mock
export OMP_NUM_THREADS=4 MKL_NUM_THREADS=4 HF_HUB_OFFLINE=1 NEXT_TELEMETRY_DISABLED=1
export NEXT_PUBLIC_API_BASE_URL="http://127.0.0.1:$("$py" -c 'import os;from dotenv import dotenv_values;print(int(os.getenv("DYNAMISM_API_PORT") or dotenv_values(".env").get("DYNAMISM_API_PORT","8000")))')/api/v1"

echo "== Python lint =="
"$ruff" check apps services tests benchmarks scripts
echo "== Python tests =="
"$py" -m pytest --cov=dynamism --cov-report=term-missing --cov-fail-under=60 -q
echo "== Frontend typecheck =="
(cd apps/web && npm run typecheck)
echo "== Frontend tests =="
(cd apps/web && npm test)
echo "== Frontend build =="
(cd apps/web && npm run build)
echo "All checks passed."
