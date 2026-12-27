"""Download the local text-to-speech models once, on purpose.

The application never downloads model weights by itself. Run this when you want local
audio output:

    .venv/Scripts/python.exe scripts/fetch_tts_model.py            # English (Kokoro)
    .venv/Scripts/python.exe scripts/fetch_tts_model.py --indian   # Hindi + Tamil

English uses Kokoro-82M (Apache-2.0) through sherpa-onnx. Hindi and Tamil use Indic
Tiny TTS (CC-BY-4.0 weights, MIT code, ONNX Runtime only) with a female and a male voice.
Nothing is sent to a vendor after download. Everything runs on this machine.
"""

from __future__ import annotations

import argparse
import shutil
import sys
import tarfile
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
KOKORO_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"
    "kokoro-int8-multi-lang-v1_0.tar.bz2"
)
KOKORO_DIR = REPO_ROOT / "models" / "tts" / "kokoro"
INDIAN_MODELS = {
    "hi": "sulabhkatiyar/indic-tiny-tts-hindi",
    "ta": "sulabhkatiyar/indic-tiny-tts-tamil",
}
SKIP_PATTERNS = ["*.safetensors", "samples/*", "assets/*", ".gitattributes"]


def fetch_kokoro() -> int:
    if (KOKORO_DIR / "model.int8.onnx").is_file():
        print(f"Kokoro already installed at {KOKORO_DIR}")
        return 0
    KOKORO_DIR.parent.mkdir(parents=True, exist_ok=True)
    archive = KOKORO_DIR.parent / "kokoro-int8-multi-lang-v1_0.tar.bz2"
    if not archive.is_file():
        print(f"Downloading Kokoro from {KOKORO_URL} ...")
        with urllib.request.urlopen(KOKORO_URL) as response, archive.open("wb") as target:  # noqa: S310
            shutil.copyfileobj(response, target)
    print("Extracting ...")
    with tarfile.open(archive, "r:bz2") as tar:
        tar.extractall(KOKORO_DIR.parent, filter="data")
    extracted = KOKORO_DIR.parent / "kokoro-int8-multi-lang-v1_0"
    if extracted.is_dir():
        if KOKORO_DIR.exists():
            raise FileExistsError("Preserving existing Kokoro directory. Check its contents before retrying.")
        extracted.rename(KOKORO_DIR)
    print(f"Done. Kokoro is at {KOKORO_DIR}")
    return 0


def fetch_indian(languages: list[str]) -> int:
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        print("huggingface_hub is not installed. Run: pip install huggingface_hub", file=sys.stderr)
        return 1
    for code in languages:
        repo = INDIAN_MODELS[code]
        target = REPO_ROOT / "models" / "tts" / f"indic-tiny-{code}"
        target.mkdir(parents=True, exist_ok=True)
        print(f"Downloading {repo} into {target} ...")
        snapshot_download(repo_id=repo, local_dir=str(target), ignore_patterns=SKIP_PATTERNS)
        print(f"Done. {code} is at {target}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Download local text-to-speech models")
    parser.add_argument("--indian", action="store_true", help="Also fetch Hindi and Tamil (Indic Tiny TTS)")
    parser.add_argument("--only-indian", action="store_true", help="Fetch only Hindi and Tamil")
    args = parser.parse_args(argv)
    status = 0
    if not args.only_indian:
        status = fetch_kokoro()
    if args.indian or args.only_indian:
        status = status or fetch_indian(["hi", "ta"])
    if not args.indian and not args.only_indian:
        print("Add --indian to fetch the Hindi and Tamil voices too.")
    return status


if __name__ == "__main__":
    raise SystemExit(main())
