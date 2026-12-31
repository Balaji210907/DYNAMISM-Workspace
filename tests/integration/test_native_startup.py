"""Start an actual API process with a disposable SQLite database and no model downloads."""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx


def test_native_api_startup(tmp_path):
    root = Path(__file__).resolve().parents[2]
    data = tmp_path / "Data Δ"
    data.mkdir()
    database = data / "smoke.db"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(root / "apps/api"), str(root)]),
               DYNAMISM_DATA_DIR=str(data), DYNAMISM_DATABASE_URL=f"sqlite:///{database.as_posix()}",
               DYNAMISM_REQUIRE_AUTH="true", DYNAMISM_GATEWAY_URL="http://127.0.0.1:9",
               DYNAMISM_ENVIRONMENT="test")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "dynamism.main:app", "--host", "127.0.0.1",
                             "--port", str(port)], cwd=root, env=env, stdin=subprocess.DEVNULL)
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{port}/api/v1/", trust_env=False, timeout=5) as client:
            end = time.monotonic() + 75
            while time.monotonic() < end:
                assert proc.poll() is None
                try:
                    ready = client.get("health/ready")
                    if ready.is_success and ready.json()["status"] == "ready":
                        break
                except httpx.ConnectError:
                    pass
                time.sleep(0.3)
            else:
                raise AssertionError("API failed to start")
            assert database.is_file()
            assert client.get("projects").status_code == 401
    finally:
        if proc.poll() is None:
            proc.terminate()
        proc.wait(20)


def test_managed_runtime_identity(tmp_path):
    """Exercise the launcher in a separate interpreter without touching real service records."""
    root = Path(__file__).resolve().parents[2]
    script = r"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / "scripts"))
import operate as manager

scratch = Path(sys.argv[1])
manager.RUN = scratch
manager.STATE = scratch / "services.json"
manager.WEB = scratch / "web"
manager.ROOT = scratch
manager.PY = Path(sys.executable)
entry = manager.WEB / "node_modules/next/dist/bin/next"
entry.parent.mkdir(parents=True)
entry.write_text("process.title = 'next-server (test)'; setTimeout(() => {}, 60000)")
(scratch / "dynamism").mkdir()
(scratch / "dynamism/__init__.py").touch()
(scratch / "dynamism/worker.py").write_text("import time; time.sleep(60)")
import os
os.environ["PYTHONPATH"] = str(scratch)
try:
    manager.launch("worker", [manager.PY, "-m", "dynamism.worker"], scratch)
    manager.launch("web", ["node", "node_modules/next/dist/bin/next", "start"], manager.WEB)
    for name, row in manager.records().items():
        assert manager.wait_for_owned(row, 8), name
    time.sleep(1)
    for name, row in manager.records().items():
        assert manager.owned(row), name
        assert manager.wait_for_owned(dict(row, created=row["created"] + 1), 0.15) is None
    from unittest.mock import patch
    with patch.object(manager, "owned", side_effect=[None, manager.owned(row)]) as check:
        assert manager.wait_for_owned(row, 2)
        assert check.call_count == 2
finally:
    manager.stop()
assert not manager.STATE.exists()
"""
    subprocess.run([sys.executable, "-c", script, str(tmp_path)], cwd=root, timeout=60, check=True)
