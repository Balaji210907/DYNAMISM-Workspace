#!/usr/bin/env bash
# Release gate for fresh, disposable GitHub runners only. Never run on a developer's stack.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ ${GITHUB_ACTIONS:-} == true && ${ACCEPTANCE_RUNNER:-} == github-hosted && $PWD == "$GITHUB_WORKSPACE" ]]
export OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NO_CLOUD=1 OLLAMA_KEEP_ALIVE=0 OLLAMA_NUM_PARALLEL=1
export NEXT_TELEMETRY_DISABLED=1 OMP_NUM_THREADS=2 MKL_NUM_THREADS=2 PYTHONUTF8=1
export PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True DYNAMISM_LOCAL_PDF_ONLY=1
export OLLAMA_MODELS="$PWD/.run/ollama-models"
export PATH="$PWD/.run/runtime/bin:$PWD/.run/runtime:$PATH"
mkdir -p .run/runtime "$OLLAMA_MODELS"

start_runtime() {
  ollama serve > .run/ollama.log 2>&1 &
  runtime_pid=$!
  trap stop_runtime EXIT
  for _ in {1..60}; do
    if ! kill -0 "$runtime_pid" 2>/dev/null; then tail -n 8 .run/ollama.log; return 1; fi
    if curl -fs http://127.0.0.1:11434/api/version; then echo; return; fi
    sleep 1
  done
  return 1
}
stop_runtime() {
  kill "$runtime_pid" 2>/dev/null || true
  wait "$runtime_pid" || true
}

if [[ ${1:-} == offline ]]; then
  export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 PIP_NO_INDEX=1 npm_config_offline=true
  python - <<'PY'
import errno, socket
with socket.socket() as sock:
    sock.settimeout(2)
    code = sock.connect_ex(("192.0.2.1", 443))
    if code not in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.EACCES, errno.EPERM):
        raise RuntimeError(f"Expected a network isolation error, got {code}")
    print("Off-host connection rejected by OS", errno.errorcode[code])
PY
  if [[ -e .run/incomplete ]]; then
    # Exercise already verified local speech models even when a later download failed.
    PYTHONPATH="$PWD/apps/api:$PWD" .venv/bin/python scripts/check_media.py
    echo "Speech checks passed. Full release blocked by incomplete provisioning." >&2
    exit 1
  fi
  start_runtime
  trap 'if [[ -f .run/services.json ]]; then bash scripts/stop.sh; fi; stop_runtime' EXIT
  bash scripts/setup.sh --skip-models --skip-ollama
  bash scripts/status.sh
  bash scripts/stop.sh
  bash scripts/start.sh
  bash scripts/doctor.sh
  bash scripts/stop.sh
  echo 'Isolated setup, local inference, restart, integrity and shutdown passed.'
  exit 0
fi

[[ ! -e .env && ! -e .run/services.json ]]
case "$(uname -sm)" in
  "Linux x86_64")
    asset=ollama-linux-amd64.tar.zst
    digest=af4d3fd9162092b20626fcf1c28903d45fffe4b32a58a10343121467122a802d ;;
  "Darwin arm64")
    asset=ollama-darwin.tgz
    digest=9398294c675959cbe0e01aa87682dc01efd36a38d307eaa7ce1ba4bae040ab3c ;;
  *) exit 2 ;;
esac
curl -fsSL --retry 2 "https://github.com/ollama/ollama/releases/download/v0.40.26/$asset" -o ".run/$asset"
echo "$digest  .run/$asset" | shasum -a 256 -c -
# This Linux runner uses CPU inference. Omit the optional GPU libraries.
tar -xf ".run/$asset" -C .run/runtime --exclude='*/cuda*' --exclude='*/rocm*'
python -c 'import pathlib,sys; pathlib.Path(sys.argv[1]).unlink()' ".run/$asset"
df -h .
.venv/bin/python - <<'PY'
from scripts import restore_models as assets
media = [m for m in assets.MANIFEST if m.get("folder", "").startswith(("whisper/", "tts/", "diarization"))]
assert len(media) == 6
assets._restore_entries(media, True, True)
PY
start_runtime
if ! .venv/bin/python scripts/restore_models.py >.run/provision.log 2>&1; then
  grep -E 'Restoring|Error:|Exception:' .run/provision.log | tail -n 15 | cut -d "?" -f1 | cut -c1-180 || true
  touch .run/incomplete
else
  tail -n 1 .run/provision.log
fi
stop_runtime
trap - EXIT

if [[ "$RUNNER_OS" == Linux ]]; then
  # Only the child namespace gets a private loopback device. Drop privileges before running the application.
  sudo unshare --net bash -c '
    ip link set lo up
    exec sudo -H -u "$1" env PATH="$2" LD_LIBRARY_PATH="$3" GITHUB_ACTIONS=true \
      ACCEPTANCE_RUNNER=github-hosted GITHUB_WORKSPACE="$4" bash scripts/accept_native.sh offline
  ' _ "$(id -un)" "$PATH" "${LD_LIBRARY_PATH:-}" "$PWD"
else
  # Restrict the process tree, leaving the runner and its network settings alone.
  sandbox-exec -p '(version 1)(allow default)(deny network-outbound (remote ip "*:*"))(allow network-outbound (remote ip "localhost:*"))' \
    bash scripts/accept_native.sh offline
fi
