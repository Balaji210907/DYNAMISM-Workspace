"""Restore only the reviewed snapshot. Never replace an existing mismatched file."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "models"
MANIFEST = json.loads((MODELS / "install.json").read_text())["models"]
OLLAMA = "http://127.0.0.1:11434"


def tags():
    with urllib.request.urlopen(OLLAMA + "/api/tags", timeout=10) as r:
        return {row["name"]: row["digest"] for row in json.load(r)["models"]}


def verify(path, spec, deep=True):
    if not path.is_file() or path.stat().st_size != spec[0]:
        raise ValueError(f"Missing or incorrect size: {path}")
    if deep:
        with path.open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != spec[1]:
                raise ValueError(f"SHA-256 mismatch. Quarantine this file before retrying: {path}")


def download(model, names, scratch):
    url = model["source"]
    if url.startswith("https://huggingface.co/"):
        from huggingface_hub import snapshot_download

        if model["id"] == "vikhyatk/moondream2" and "__init__.py" in names:
            (scratch / "__init__.py").touch()
        snapshot_download(
            model["id"],
            revision=model["revision"],
            local_dir=scratch,
            allow_patterns=names,
            max_workers=2,
            token=False,
        )
        return
    if not url.startswith("https://github.com/k2-fsa/sherpa-onnx/releases/download/"):
        raise ValueError("Unexpected model host")
    archive = scratch / "source.bin"
    with urllib.request.urlopen(url, timeout=180) as r, archive.open("xb") as out:
        shutil.copyfileobj(r, out, 1024 * 1024)
    if model.get("archive_sha256"):
        verify(archive, (model["download_bytes"], model["archive_sha256"]))
    if url.endswith(".onnx"):
        archive.rename(scratch / names[0])
        return
    with tarfile.open(archive, "r:bz2") as tf:
        for info in tf:
            name = info.name.partition("/")[2]
            if info.isfile() and name in names and info.size == model["files"][name][0]:
                target = scratch / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with tf.extractfile(info) as src, target.open("xb") as dest:
                    shutil.copyfileobj(src, dest)


def _snapshot_files(model, folder, imported):
    """Use an earlier snapshot only when all changed files match that same release."""
    legacy = model.get("legacy_files")
    if legacy:
        for name, (size, _) in legacy.items():
            path = folder / name
            if not path.exists() and imported is not None:
                path = imported / name
            if not path.is_file() or path.stat().st_size != size:
                break
        else:
            return {**model["files"], **legacy}
    return model["files"]


def prepare(install=False, deep=False, *, skip_models=False, skip_ollama=False):
    _restore_entries(MANIFEST, install, deep, skip_models=skip_models, skip_ollama=skip_ollama)


def _restore_entries(entries, install, deep, *, skip_models=False, skip_ollama=False):
    """The application always requires the full manifest. CI can stage media files first."""
    available = tags() if any(m["runtime"] == "ollama" for m in entries) else {}
    cache = os.environ.get("DYNAMISM_MODEL_IMPORT")
    if install:
        missing_bytes = sum(
            spec[0]
            for entry in entries
            if "files" in entry
            for rel, spec in entry["files"].items()
            if not (MODELS / entry["folder"] / rel).exists()
        )
        if shutil.disk_usage(MODELS).free < missing_bytes + 1024**3:
            raise RuntimeError("Insufficient storage for the missing model files and installation cache")
    for model in entries:
        ref = model["id"]
        if model["runtime"] == "ollama":
            if ref not in available and install and not skip_ollama:
                storage = Path(os.getenv("OLLAMA_MODELS", Path.home() / ".ollama/models"))
                if shutil.disk_usage(storage if storage.exists() else Path.home()).free < model["installed_bytes"] * 2:
                    raise RuntimeError("Insufficient Ollama storage")
                subprocess.run(["ollama", "pull", ref], check=True, env={**os.environ, "OLLAMA_HOST": OLLAMA})
                available = tags()
            if available.get(ref) != model["revision"]:
                raise ValueError(
                    f"{ref} missing or digest differs. Verify the approved tag with ollama show."
                )
            continue
        folder = MODELS / model["folder"]
        imported = Path(cache) / model["folder"] if cache else None
        files = _snapshot_files(model, folder, imported)
        missing = []
        for name, spec in files.items():
            dest = folder / name
            if not dest.resolve().is_relative_to(MODELS.resolve()):
                raise ValueError("Unexpected model path")
            if dest.exists() or not install or skip_models:
                verify(dest, spec, deep)
            else:
                missing.append(name)
        if not missing:
            continue
        print(f"Restoring {ref} ({len(missing)} files)", flush=True)
        need = sum(files[name][0] for name in missing)
        if shutil.disk_usage(MODELS).free < 2 * need + 512 * 1024**2:
            raise RuntimeError(f"Insufficient free disk for {ref}")
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=MODELS) as tmp:
            scratch = Path(tmp)
            if cache:
                for name in missing:
                    src = Path(cache) / model["folder"] / name
                    verify(src, files[name])
                    (scratch / name).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(src, scratch / name)
            else:
                download(model, missing, scratch)
            for name in missing:
                verify(scratch / name, files[name])
            for name in missing:
                target = folder / name
                target.parent.mkdir(parents=True, exist_ok=True)
                (scratch / name).rename(target)
    print(f"Verified {len(entries)} runtime entries ({'SHA-256' if deep else 'sizes'} and Ollama digests).")


if __name__ == "__main__":
    prepare(install=True, deep=True)
