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
