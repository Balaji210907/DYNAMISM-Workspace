"""Shared, standard-library-only native bootstrap. All writes stay in the checkout."""
from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import hashlib
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / ".run"
WEB = ROOT / "apps/web"
WIN = os.name == "nt"
NPM = "npm.cmd" if WIN else "npm"
LOCKS = ("requirements-windows.lock", "requirements-paddle.lock")
GIB = 1024**3


def interpreter(folder):
    return ROOT / folder / ("Scripts/python.exe" if WIN else "bin/python")


PY = interpreter(".venv")
PADDLE = interpreter(".venv-paddle")


def output(*args):
    return subprocess.check_output(args, text=True, timeout=30, stderr=subprocess.STDOUT).strip()


def target(system, machine, release, *, ci=False):
    cpu = machine.lower()
    major = release.split(".")[0]
    # Python reports hosted Windows Server releases as e.g. "2025Server".
    desktop = major.isdecimal() and 11 <= int(major) < 100
    hosted = ci and release in ("2022Server", "2025Server")
    if system == "Windows" and cpu in ("amd64", "x86_64") and (desktop or hosted):
        return "windows-x64"
    if system == "Linux" and cpu == "x86_64":
        return "linux-x64"
    if system == "Darwin":
        if cpu == "x86_64":
            raise RuntimeError("Intel macOS lacks pinned torch, paddlepaddle, onnxruntime and cryptography wheels. "
                               "Use native ARM64 Python on Apple Silicon (avoid Rosetta) or a supported x64 host.")
        if cpu == "arm64" and major.isdecimal() and int(major) >= 15:
            return "macos-arm64"
    raise RuntimeError(f"Detected {system} {release} {machine}. Use Windows 11 x64, Ubuntu LTS x64 or macOS 15+ ARM64.")


def ram():
    if WIN:
        from ctypes import wintypes

        class Memory(ctypes.Structure):
            _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD), ("numbers", ctypes.c_uint64 * 7)]
        info = Memory()
        info.length = ctypes.sizeof(info)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(info)):
            raise RuntimeError("Cannot read Windows memory status.")
        return info.numbers[0], info.numbers[1]
    if sys.platform == "darwin":
        total = int(output("sysctl", "-n", "hw.memsize"))
        stats = output("vm_stat").splitlines()
        page = int(stats[0].split("page size of ")[-1].split()[0])
        available = sum(int(line.split(":")[1].strip().rstrip(".")) for line in stats
                        if line.startswith(("Pages free:", "Pages inactive:", "Pages speculative:")))
        return total, page * available
    mem = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
    return tuple(int(mem[k].split()[0]) * 1024 for k in ("MemTotal", "MemAvailable"))


def requested_ports():
    env = {}
    dot = ROOT / ".env"
    if dot.is_file():
        for line in dot.read_text(encoding="utf-8-sig").splitlines():
            key, _, value = line.partition("=")
            env[key.strip()] = value.split(" #", 1)[0].strip().strip("'\"")
    env.update(os.environ)
    ports = [int(env.get("DYNAMISM_API_PORT", "8000")), int(env.get("DYNAMISM_GATEWAY_PORT", "8100")),
             urlsplit(env.get("DYNAMISM_WEB_ORIGIN", "http://127.0.0.1:3000")).port]
    if len(set(ports)) != 3 or not all(p and 0 < p <= 65535 for p in ports):
        raise RuntimeError("Set three distinct valid ports in .env. Match the gateway URL and port.")
    return ports


def check_ports():
    for port in requested_ports():
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError as exc:
                raise RuntimeError(f"Port {port} is occupied. Stop that checkout or change .env and rebuild.") from exc


def preflight(*, ci=False, ports=False):
    system = platform.system()
    release = platform.mac_ver()[0] if system == "Darwin" else platform.release()
    print(f"{system} {release}, {platform.machine()}, Python {platform.python_version()} in {ROOT}", flush=True)
    host = target(system, platform.machine(), release, ci=ci)
    if sys.version_info[:2] != (3, 12) or sys.maxsize <= 2**32:
        raise RuntimeError("Use 64-bit Python 3.12 with venv and pip. See docs/DEVELOPMENT_SETUP.md.")
    if host == "linux-x64":
        distro = platform.freedesktop_os_release()
        print(distro.get("PRETTY_NAME", "Linux"))
        if distro.get("ID") != "ubuntu" or distro.get("VERSION_ID") not in ("22.04", "24.04", "26.04"):
            raise RuntimeError("This installer targets Ubuntu 22.04, 24.04 or 26.04 LTS on x86-64.")
    for file in (".env.example", "apps/web/package-lock.json", "models/install.json", "models/registry.yaml",
                 "database/alembic.ini", *(f"apps/api/{lock}" for lock in LOCKS)):
        if not (ROOT / file).is_file():
            raise RuntimeError(f"Incomplete checkout. Restore {file} from this revision.")
    for exe in ("node", NPM, *(() if ci else ("ollama",))):
        if not shutil.which(exe):
            raise RuntimeError(f"Missing {exe}. Install it on PATH following docs/DEVELOPMENT_SETUP.md.")
    if shutil.which("nvidia-smi"):
        try:
            print("NVIDIA", output("nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"))
        except (OSError, subprocess.SubprocessError):
            print("NVIDIA driver query failed. Use CPU mode or check the installed driver.")
    if not shutil.which("git"):
        print("Git unavailable. Archive installation only, branch sync requires Git.")
    node = output("node", "--version")
    if int(node[1:].split(".")[0]) < 20:
        raise RuntimeError(f"Node {node} detected. Install Node 24 LTS including npm.")
    try:
        output(sys.executable, "-m", "pip", "--version")
        output(sys.executable, "-c", "import ensurepip, venv")
    except subprocess.CalledProcessError as exc:
        raise RuntimeError("Install Python 3.12 pip and venv (Ubuntu python3-pip and python3.12-venv).") from exc
    print(f"Node {node}, npm {output(NPM, '--version')}, {output(sys.executable, '-m', 'pip', '--version')}")
    with tempfile.TemporaryDirectory(dir=ROOT) as scratch:
        Path(scratch, "write-test").touch()
    total, available = ram()
    free = shutil.disk_usage(ROOT).free
    manifest = json.loads((ROOT / "models/install.json").read_text(encoding="utf8"))["models"]
    missing = sum(spec[0] for m in manifest for name, spec in m.get("files", {}).items()
                  if not (ROOT / "models" / m["folder"] / name).is_file())
    print(f"RAM {total/GIB:.1f} GiB total, {str(round(available/GIB, 1)) if available else 'dynamic'} available. "
          f"Free disk {free/GIB:.1f} GiB. Missing local weights {missing/GIB:.1f} GiB.")
    print("CPU available. NVIDIA utility:", bool(shutil.which("nvidia-smi")),
          "Apple Silicon:", host == "macos-arm64", "Import path configured:", bool(os.getenv("DYNAMISM_MODEL_IMPORT")))
    if not ci:
        if total < max(m["installed_bytes"] for m in manifest):
            raise RuntimeError("RAM is below the size of the largest model. See reference hardware in README.")
        if total < 23 * GIB:
            print("Warning: below the tested 24 GB class. All capabilities must still pass startup checks.")
        needed = missing + (1 if PY.exists() else 8) * GIB
        if free < needed:
            raise RuntimeError(f"Need at least {needed/GIB:.1f} GiB free here before restoring software and weights.")
        if not WIN:
            for exe in ("ffmpeg", "ffprobe"):
                if not shutil.which(exe):
                    raise RuntimeError(f"Missing {exe}. Install ffmpeg using apt or Homebrew.")
            if host == "linux-x64":
                for lib in ("GL", "gomp", "glib-2.0"):
                    if not ctypes.util.find_library(lib):
                        raise RuntimeError(f"Missing {lib}. Install the Ubuntu native packages listed in README.")
        from restore_models import tags

        try:
            local = tags()
        except (OSError, ValueError) as exc:
            raise RuntimeError("Start ollama serve on 127.0.0.1:11434, then retry.") from exc
        for m in manifest:
            if m["runtime"] == "ollama":
                digest = local.get(m["id"])
                if digest and digest != m["revision"]:
                    raise RuntimeError(f"Different digest for {m['id']}. Verify the approved tag before setup.")
                print(m["id"], "present" if digest else "needs provisioning")
    if ports:
        check_ports()
    return host


def run(*args, cwd=ROOT):
    subprocess.run(args, cwd=cwd, check=True)


def install_python(folder, lock, torch=None):
    exe = interpreter(folder)
    if not exe.exists():
        run(sys.executable, "-m", "venv", ROOT / folder)
    run(exe, "-c", "import sys; assert sys.version_info[:2] == (3,12) and sys.prefix != sys.base_prefix")
    path = ROOT / "apps/api" / lock
    # pip resolves only missing/mismatched pins. No --upgrade, no global packages.
    pip = [exe, "-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:", "-q"]
    if torch:
        version, index = torch
        if index:
            run(*pip, "--no-deps", "--index-url", "https://download.pytorch.org/whl/" + index, "torch==" + version)
        run(*pip, "-r", path, "torch==" + version)
    else:
        run(*pip, "-r", path)
    run(exe, "-m", "pip", "check")


def web_packages():
    h = hashlib.sha256(output("node", "--version").encode())
    for name in ("package.json", "package-lock.json"):
        h.update((WEB / name).read_bytes())
    stamp = RUN / "web-lock"
    unchanged = stamp.is_file() and stamp.read_text() == h.hexdigest() and (WEB / "node_modules/.package-lock.json").is_file()
    if unchanged and not subprocess.run([NPM, "ls", "--offline", "--depth=0"], cwd=WEB, stdout=subprocess.DEVNULL).returncode:
        return
    run(NPM, "ci", "--no-audit", "--no-fund", cwd=WEB)
    stamp.write_text(h.hexdigest())


def main():
    parser = argparse.ArgumentParser()
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--cpu-only", action="store_true")
    options.add_argument("--cuda128", action="store_true")
    parser.add_argument("--skip-models", action="store_true")
    parser.add_argument("--skip-ollama", action="store_true")
    parser.add_argument("--dependencies-only", action="store_true", help="CI software install without weights or services")
    parser.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    os.chdir(ROOT)
    os.environ.update(NEXT_TELEMETRY_DISABLED="1", PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="True")
    ci = args.dependencies_only
    active = (RUN / "services.json").is_file() and PY.exists()
    host = preflight(ci=ci, ports=not active and not ci)
    if active:
        if not ci and not args.cuda128 and not args.cpu_only and not subprocess.run(
            [PY, "scripts/operate.py", "status"], stderr=subprocess.DEVNULL
        ).returncode:
            print("Already running and healthy. Stop before applying dependency or configuration changes.")
            return
        run(PY, "scripts/operate.py", "ensure-stopped")
        if not ci:
            check_ports()
    if args.preflight:
        return
    RUN.mkdir(exist_ok=True)
    marker = RUN / "cuda128"
    cuda = args.cuda128 or (marker.exists() and not args.cpu_only)
    if cuda and (host == "macos-arm64" or not shutil.which("nvidia-smi")):
        raise RuntimeError("Use --cpu-only or install a compatible NVIDIA driver for CUDA 12.8.")
    torch = ("2.11.0+cu128", "cu128") if cuda else (
        ("2.16.0+cpu", "cpu") if host == "linux-x64" else ("2.16.0", None)
    )
    install_python(".venv", LOCKS[0], torch)
    if cuda:
        run(PY, "-c", "import torch; assert torch.cuda.is_available(), 'CUDA unavailable, check driver or use --cpu-only'")
        marker.write_text(torch[0])
    else:
        marker.unlink(missing_ok=True)
    install_python(".venv-paddle", LOCKS[1])
    run(PADDLE, "-c", "import paddle, paddleocr, cv2")
    run(PY, "-c", "import torch, cv2, onnxruntime, sherpa_onnx, ctranslate2")
    web_packages()
    if ci:
        print("Software installed. No model provisioning or inference performed.")
        return
    flags = (["-SkipModels"] if args.skip_models else []) + (["-SkipOllama"] if args.skip_ollama else [])
    run(PY, "scripts/operate.py", "setup", *flags)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Setup failed: {exc}. Fix the reported prerequisite and rerun. See docs/TROUBLESHOOTING.md.")
