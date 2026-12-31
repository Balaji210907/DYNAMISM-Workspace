"""Native service manager. All commands resolve relative to the checkout."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import secrets
import shutil
import socket
import subprocess as sp
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

from native import NPM, PADDLE, PY, WIN, preflight
from restore_models import prepare

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / ".run"
WEB = ROOT / "apps/web"
STATE = RUN / "services.json"
DOT = ROOT / ".env"
TOOLS = RUN / "tools"
HOST = "127.0.0.1"
os.chdir(ROOT)
sys.path[:0] = [str(ROOT / "apps/api"), str(ROOT)]
os.environ.update(
    PYTHONPATH=os.pathsep.join(sys.path[:2]),
    NEXT_TELEMETRY_DISABLED="1",
    DYNAMISM_REPO_ROOT=str(ROOT),
    PYTHONUTF8="1",
    PATH=str(TOOLS) + os.pathsep + os.environ["PATH"],
)


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run(*args, cwd=ROOT):
    sp.run(args, check=True, cwd=cwd)


def config(create=False):
    from dotenv import dotenv_values

    if not DOT.exists() and create:
        import re

        template = Path(".env.example").read_text(encoding="utf8")
        for key in (
            "DYNAMISM_API_PORT",
            "DYNAMISM_WEB_ORIGIN",
            "DYNAMISM_GATEWAY_PORT",
            "DYNAMISM_GATEWAY_URL",
            "DYNAMISM_DATA_DIR",
        ):
            if os.getenv(key):
                template = re.sub(rf"(?m)^{key}=.*$", lambda _, key=key: f"{key}={os.environ[key]}", template)
        for role in ("ADMIN", "AUTHOR", "REVIEWER"):
            template += f"\nDYNAMISM_{role}_DEFAULT_PASSWORD={secrets.token_urlsafe(24)}"
        with open(DOT, "x", encoding="utf8", opener=lambda path, flags: os.open(path, flags, 0o600)) as stream:
            stream.write(template + "\n")
        print("Created .env with unique initial passwords. Keep it private.")
    require(DOT.exists(), "Run scripts/setup.ps1 to create .env")
    for k, v in dotenv_values(DOT).items():
        if k.startswith("DYNAMISM_") and v is not None:
            os.environ.setdefault(k, v)
    from dynamism.config import load_settings

    cfg = load_settings()
    require(
        cfg.require_auth and cfg.assistant_provider == "router", "Use auth=true and assistant provider router"
    )
    require(
        cfg.api_host == HOST and os.getenv("DYNAMISM_GATEWAY_HOST", HOST) == HOST,
        "Native scripts support loopback only",
    )
    gateway = int(os.getenv("DYNAMISM_GATEWAY_PORT", "8100"))
    web = urlsplit(cfg.web_origin).port
    require(
        web and cfg.web_origin == f"http://{HOST}:{web}" and cfg.gateway_url == f"http://{HOST}:{gateway}",
        "Check DYNAMISM_WEB_ORIGIN and GATEWAY_URL against the configured ports",
    )
    require(len({web, gateway, cfg.api_port}) == 3, "Choose distinct application ports")
    require(cfg.effective_database_url.startswith("sqlite:///"), "This deployment uses SQLite")
    if create:
        Path(cfg.effective_database_url[10:]).resolve().parent.mkdir(parents=True, exist_ok=True)
    os.environ.update(
        DYNAMISM_DATA_DIR=str(cfg.data_dir.resolve()),
        DYNAMISM_DATABASE_URL=cfg.effective_database_url,
        NEXT_PUBLIC_API_BASE_URL=f"http://{HOST}:{cfg.api_port}/api/v1",
    )
    require(not cfg.local_token, "The browser client uses session cookies. Check DYNAMISM_LOCAL_TOKEN.")
    if not Path(cfg.effective_database_url[10:]).exists():
        for role in ("ADMIN", "AUTHOR", "REVIEWER"):
            require(
                os.getenv(f"DYNAMISM_{role}_DEFAULT_PASSWORD"),
                f"Set the {role} initial password in your existing .env before seeding a new database.",
            )
    return cfg


def ports(cfg):
    return [urlsplit(cfg.gateway_url).port, cfg.api_port, urlsplit(cfg.web_origin).port]


def check_free(cfg):
    for port in ports(cfg):
        with socket.socket() as sock:
            try:
                sock.bind((HOST, port))
            except OSError as exc:
                raise RuntimeError(
                    f"Port {port} is occupied. Stop your checkout or change .env and rebuild."
                ) from exc


def media(install=False):
    if WIN and install and not all(shutil.which(e) for e in ("ffmpeg", "ffprobe")):
        url = "https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.1-essentials_build.zip"
        expected = "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"
        TOOLS.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=RUN) as tmp:
            archive = Path(tmp) / "media.zip"
            local = os.getenv("DYNAMISM_FFMPEG_ARCHIVE")
            if local:
                archive = Path(local)
            else:
                urllib.request.urlretrieve(url, archive)
            with archive.open("rb") as f:
                require(
                    hashlib.file_digest(f, "sha256").hexdigest() == expected, "FFmpeg ZIP checksum mismatch"
                )
            with zipfile.ZipFile(archive) as z:
                for name in ("ffmpeg.exe", "ffprobe.exe"):
                    entry = next(n for n in z.namelist() if n.endswith("/bin/" + name))
                    if not (TOOLS / name).exists():
                        with z.open(entry) as src, (TOOLS / name).open("xb") as dst:
                            shutil.copyfileobj(src, dst)
    for exe in ("ffmpeg", "ffprobe"):
        require(shutil.which(exe), f"Missing {exe}, run setup")
        sp.run([exe, "-version"], stdout=sp.DEVNULL, check=True)


def check_deps():
    import psutil

    print(
        f"RAM {psutil.virtual_memory().total / 1e9:.1f} GB. NVIDIA utility: {bool(shutil.which('nvidia-smi'))}"
    )
    for exe in (PY, PADDLE):
        require(exe.exists(), f"Missing {exe.name} in {exe.parent}. Run setup.")
        run(exe, "-m", "pip", "check")
    require((WEB / "node_modules/next/dist/bin/next").exists(), "Restore Node packages with setup")
    media()


def build():
    run(NPM, "run", "build", cwd=WEB)
    (RUN / "api-base").write_text(os.environ["NEXT_PUBLIC_API_BASE_URL"])


def records():
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def _posix_identity(proc, cmd, web, marker):
    """Verify an isolated session even when the runtime rewrites its process title."""
    import psutil

    if os.getsid(proc.pid) != proc.pid:
        return False
    binary = shutil.which("node") if web else psutil.Process().exe()
    if not binary or not os.path.samefile(proc.exe(), binary):
        return False
    actual = proc.cmdline()
    # The macOS framework launcher can change argv[0]. Next sets process.title
    # after startup, replacing the entire argument vector on Linux.
    if actual and actual[1:] == cmd[1:]:
        return True
    if web and actual and actual[0].startswith("next-server"):
        return True
    return bool(marker and proc.environ().get("DYNAMISM_SERVICE_ID") == marker)


def owned(row):
    import psutil

    cmd = row["cmd"]
    local = (
        row["cwd"] == str(ROOT)
        and cmd[0] == str(PY)
        and cmd[1:2] == ["-m"]
        and cmd[2:3] in (["services.model_gateway.app"], ["uvicorn"], ["dynamism.worker"])
    )
    web = row["cwd"] == str(WEB) and cmd[:3] == ["node", "node_modules/next/dist/bin/next", "start"]
    require(local or web, "Process record does not belong to this checkout")
    try:
        p = psutil.Process(row["pid"])
        if p.create_time() != row["created"] or p.cwd() != row["cwd"]:
            return None
        if WIN:
            return p if p.cmdline() == cmd else None
        if _posix_identity(p, cmd, web, row.get("marker")):
            return p
    except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
        return None
    return None


def stop():
    import psutil

    for name, row in reversed(list(records().items())):
        proc = owned(row)
        if proc is None:
            require(not psutil.pid_exists(row["pid"]), f"Refusing to terminate unverified PID for {name}")
            continue
        for child in [*reversed(proc.children(recursive=True)), proc]:
            try:
                child.terminate()
                child.wait(15)
            except psutil.NoSuchProcess:
                pass
        print("Stopped", name)
    STATE.unlink(missing_ok=True)


def launch(name, args, cwd=ROOT):
    import psutil

    marker = secrets.token_hex(16)
    with (RUN / f"{name}.log").open("ab") as stream:
        child = sp.Popen(
            args,
            cwd=cwd,
            env={**os.environ, "DYNAMISM_SERVICE_ID": marker},
            stdin=sp.DEVNULL,
            stdout=stream,
            stderr=sp.STDOUT,
            **({"creationflags": sp.CREATE_NO_WINDOW | sp.CREATE_NEW_PROCESS_GROUP} if WIN else {"start_new_session": True}),
        )
    p = psutil.Process(child.pid)
    rows = records()
    rows[name] = dict(pid=p.pid, created=p.create_time(), cmd=list(map(str, args)), cwd=str(cwd), marker=marker)
    pending = STATE.with_suffix(".tmp")
    pending.write_text(json.dumps(rows))
    pending.replace(STATE)
    print(f"Started {name} (PID {p.pid})", flush=True)


def wait_for(url, expected, seconds=100):
    import httpx

    end = time.monotonic() + seconds
    error = ""
    while time.monotonic() < end:
        try:
            r = httpx.get(url, timeout=30, follow_redirects=True, trust_env=False)
            if r.is_success and expected(r):
                return
            error = f"HTTP {r.status_code}, readiness condition unmet"
        except (httpx.HTTPError, ValueError) as exc:
            error = str(exc)
        time.sleep(1)
    raise RuntimeError(f"{url} failed readiness ({error}). Inspect .run logs.")


def wait_for_owned(row, seconds):
    """A macOS framework launcher can still be replacing itself immediately after Popen."""
    import psutil

    end = time.monotonic() + seconds
    while True:
        proc = owned(row)
        if proc is not None or time.monotonic() >= end or not psutil.pid_exists(row["pid"]):
            return proc
        time.sleep(0.1)


def health(cfg, seconds=12):
    base = os.environ["NEXT_PUBLIC_API_BASE_URL"]
    rows = records()
    for name in ("gateway", "api", "worker", "web"):
        require(
            name in rows and wait_for_owned(rows[name], min(8, seconds)) is not None,
            f"{name} down or unverified. Inspect .run/{name}.log",
        )
    wait_for(
        cfg.gateway_url + "/health",
        lambda r: r.json()["status"] == "ok"
        and all(x["state"] in ("AVAILABLE", "BUSY") for x in r.json()["models"]),
        seconds,
    )
    wait_for(base + "/health/ready", lambda r: r.json()["status"] == "ready", seconds)
    wait_for(base + "/health/worker", lambda r: r.json()["status"] == "ok", seconds)
    wait_for(cfg.web_origin + "/login", lambda r: "DYNAMISM" in r.text.upper(), seconds)
    print("Gateway, API, SQLite, worker heartbeat and web ready.", cfg.web_origin, base)


def smoke(cfg):
    import httpx

    headers = {"Authorization": "Bearer " + cfg.gateway_token} if cfg.gateway_token else {}
    with httpx.Client(base_url=cfg.gateway_url, timeout=240, headers=headers, trust_env=False) as client:
        chat = (
            client.post(
                "/v1/infer",
                json=dict(
                    request_id="setup_chat",
                    capability="chat",
                    messages=[dict(role="user", content="Reply only with the word READY")],
                    constraints=dict(max_output_tokens=32, temperature=0),
                ),
            )
            .raise_for_status()
            .json()
        )
        require(
            chat["model"]["is_mock"] is False and chat["output"]["content"].strip(), "Chat inference failed"
        )
        embed = (
            client.post(
                "/v1/embed", json=dict(request_id="setup_embed", capability="embeddings", inputs=["evidence"])
            )
            .raise_for_status()
            .json()
        )
        require(embed["dimensions"] == [768], "Embedding inference failed")
        result = (
            client.post(
                "/v1/rerank",
                json=dict(request_id="setup_rank", query="ocean", documents=["a bicycle", "sea water"]),
            )
            .raise_for_status()
            .json()
        )
        require(result["results"][0]["index"] == 1, "Reranking failed")
        client.post("/v1/models/mdl_bge_reranker_v2_m3/unload").raise_for_status()
        from PIL import Image, ImageDraw

        page = Image.new("RGB", (750, 170), "white")
        ImageDraw.Draw(page).text((35, 40), "DYNAMISM 2026", font_size=54, fill="black")
        payload = io.BytesIO()
        page.save(payload, format="PNG")
        ocr = client.post(
            "/v1/ocr",
            json={
                "request_id": "setup_ocr",
                "filename": "check.png",
                "image_base64": base64.b64encode(payload.getvalue()).decode("ascii"),
            },
        )
        require("2026" in ocr.raise_for_status().text, "OCR failed to recover the synthetic year")
    base = os.environ["NEXT_PUBLIC_API_BASE_URL"]
    with httpx.Client(base_url=base + "/", trust_env=False, timeout=30) as client:
        require(client.get("projects").status_code == 401, "Anonymous access unexpectedly permitted")
        response = client.get("auth/me").raise_for_status()
        require(response.json()["authenticated"] is False, "Unexpected authenticated session")
    print("Verified chat, embeddings, reranking, OCR, session and access checks")


def main(action):
    RUN.mkdir(exist_ok=True)
    if action == "stop":
        stop()
        return
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    if action not in ("migrate", "ensure-stopped"):
        preflight()
    if action == "preflight":
        if STATE.exists() and PY.exists():
            run(PY, "scripts/operate.py", "ensure-stopped")
        return
    if action == "ensure-stopped":
        require(not any(map(owned, records().values())), "Stop this checkout before setup")
        return
    cfg = config(action == "setup")
    if action == "verify":
        health(cfg)
        smoke(cfg)
        run(PY, "scripts/verify_live_workflows.py")
        return
    if action == "migrate":
        require(not any(map(owned, records().values())), "Stop this checkout before migration")
        import argparse

        parser = argparse.ArgumentParser()
        parser.add_argument("-Down", action="store_true")
        parser.add_argument("-Revision", default="head")
        opts = parser.parse_args(sys.argv[2:])
        run(
            PY,
            "-m",
            "alembic",
            "-c",
            "database/alembic.ini",
            "downgrade" if opts.Down else "upgrade",
            opts.Revision,
        )
        return
    if action == "status":
        health(cfg)
        return
    running = any(map(owned, records().values()))
    if action == "doctor":
        check_deps()
        prepare(deep=True)
        if running:
            health(cfg)
        else:
            check_free(cfg)
            print("Stopped. Ports free.")
        import sqlite3

        path = Path(cfg.effective_database_url[10:]).resolve()
        require(path.is_file(), "Missing SQLite file. Check DYNAMISM_DATA_DIR and run setup.")
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
            require(db.execute("pragma quick_check").fetchone()[0] == "ok", "SQLite integrity check failed")
            print("Migration revision:", db.execute("select version_num from alembic_version").fetchone())
        return
    require(action in ("setup", "start"), "Unknown command")
    if running and action == "start" and "--build" not in sys.argv:
        health(cfg)
        return
    require(not running, "This checkout is running. Stop it before setup or a rebuild.")
    check_free(cfg)
    STATE.unlink(missing_ok=True)
    if action == "setup":
        media(True)
        prepare(True, True, skip_models="-SkipModels" in sys.argv, skip_ollama="-SkipOllama" in sys.argv)
        run(PADDLE, "scripts/paddle_ocr_worker.py", "--health")
        run(PY, "scripts/check_media.py")

    else:
        prepare()
    check_deps()
    if action == "setup":
        run(PY, "-m", "alembic", "-c", "database/alembic.ini", "upgrade", "head")
    if action == "setup" or "--build" in sys.argv:
        build()
    require(
        (WEB / ".next/BUILD_ID").exists()
        and (RUN / "api-base").exists()
        and (RUN / "api-base").read_text() == os.environ["NEXT_PUBLIC_API_BASE_URL"],
        "Web build missing or API address changed. Rebuild with scripts/start.ps1 --build.",
    )
    os.environ.update(
        HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="True"
    )
    base = os.environ["NEXT_PUBLIC_API_BASE_URL"]
    try:
        launch("gateway", [PY, "-m", "services.model_gateway.app"])
        wait_for(cfg.gateway_url + "/health", lambda r: r.json()["status"] == "ok")
        launch("api", [PY, "-m", "uvicorn", "dynamism.main:app", "--host", HOST, "--port", str(cfg.api_port)])
        wait_for(base + "/health/ready", lambda r: r.json()["status"] == "ready")
        launch("worker", [PY, "-m", "dynamism.worker", "--poll-interval", "1"])
        launch(
            "web",
            ["node", "node_modules/next/dist/bin/next", "start", "-H", HOST, "-p", str(ports(cfg)[2])],
            WEB,
        )
        health(cfg, 100)
        if action == "setup":
            smoke(cfg)
    except BaseException as cause:
        try:
            stop()
        except Exception as cleanup:
            raise RuntimeError(f"Startup failed ({cause}). Cleanup also failed ({cleanup}).") from cause
        raise


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Exception as error:
        if type(error).__name__ == "ValidationError":
            fields = [str(issue["loc"]) for issue in error.errors(include_input=False)]
            print(f"Invalid .env settings: {fields}. Check docs/TROUBLESHOOTING.md", file=sys.stderr)
            sys.exit(1)
        print(f"Operation failed: {error}. See docs/TROUBLESHOOTING.md and .run logs.", file=sys.stderr)
        sys.exit(1)
