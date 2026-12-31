"""Portable bootstrap checks run without importing model runtimes."""

import os
import socket

import pytest
from scripts import native


@pytest.mark.parametrize(("system", "arch", "release", "expected"), [
    ("Windows", "AMD64", "11", "windows-x64"),
    ("Linux", "x86_64", "6.8", "linux-x64"),
    ("Darwin", "arm64", "15.0", "macos-arm64"),
])
def test_native_targets(system, arch, release, expected):
    assert native.target(system, arch, release) == expected


def test_missing_wheels_are_reported():
    with pytest.raises(RuntimeError, match="paddlepaddle"):
        native.target("Darwin", "x86_64", "15")
    with pytest.raises(RuntimeError, match="macOS 15"):
        native.target("Darwin", "arm64", "14")


def test_configured_ports_and_no_env_overwrite(tmp_path, monkeypatch):
    monkeypatch.setattr(native, "ROOT", tmp_path)
    dot = tmp_path / ".env"
    dot.write_text("DYNAMISM_API_PORT=8234\nDYNAMISM_GATEWAY_PORT=8345\nDYNAMISM_WEB_ORIGIN=http://127.0.0.1:3321\n")
    original = dot.read_bytes()
    for key in ("DYNAMISM_API_PORT", "DYNAMISM_GATEWAY_PORT", "DYNAMISM_WEB_ORIGIN"):
        monkeypatch.delenv(key, raising=False)
    assert native.requested_ports() == [8234, 8345, 3321]
    monkeypatch.setenv("DYNAMISM_API_PORT", "8345")
    with pytest.raises(RuntimeError, match="distinct"):
        native.requested_ports()
    assert dot.read_bytes() == original


def test_port_conflict_preserves_listener(monkeypatch):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        monkeypatch.setattr(native, "requested_ports", lambda: [port])
        with pytest.raises(RuntimeError, match="occupied"):
            native.check_ports()
        assert listener.getsockname()[1] == port
    native.check_ports()


def test_paths_are_checkout_relative(tmp_path, monkeypatch):
    base = tmp_path / "Native Δ Test"
    monkeypatch.setattr(native, "ROOT", base)
    path = native.interpreter(".venv-paddle")
    assert path.is_relative_to(base)
    assert path.name == ("python.exe" if os.name == "nt" else "python")


def test_ocr_cache_path_keeps_same_directory(tmp_path):
    from scripts.paddle_ocr_worker import _cache_path

    cache = tmp_path / "Native Δ Release"
    cache.mkdir()
    try:
        path = _cache_path(cache)
    except RuntimeError as exc:
        assert os.name == "nt" and "ASCII checkout" in str(exc)
    else:
        assert cache.samefile(path)
        assert os.name != "nt" or path.isascii()


def test_server_versions_allowed_only_for_software_checks():
    for release in ("2022Server", "2025Server"):
        assert native.target("Windows", "AMD64", release, ci=True) == "windows-x64"
        with pytest.raises(RuntimeError, match="Windows 11"):
            native.target("Windows", "AMD64", release)
    for release in ("10", "unknown", "2019Server"):
        with pytest.raises(RuntimeError, match="Windows 11"):
            native.target("Windows", "AMD64", release, ci=True)


def test_restore_accepts_only_coherent_verified_speech_snapshots(tmp_path, monkeypatch):
    from hashlib import sha256

    from scripts import restore_models as assets

    def specs(records):
        return {name: [len(data), sha256(data).hexdigest()] for name, data in records.items()}

    old = {"lexicon": b"first", "weights": b"one"}
    new = {"lexicon": b"second", "weights": b"four"}
    model = {"id": "test", "folder": "speech", "runtime": "local", "files": specs(new), "legacy_files": specs(old)}
    target = tmp_path / "speech"
    target.mkdir()
    monkeypatch.setattr(assets, "MODELS", tmp_path)
    monkeypatch.delenv("DYNAMISM_MODEL_IMPORT", raising=False)
    for snapshot in (new, old):
        for name, data in snapshot.items():
            (target / name).write_bytes(data)
        assets._restore_entries([model], False, True)
    (target / "weights").write_bytes(b"bad")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        assets._restore_entries([model], False, True)
    (target / "weights").write_bytes(new["weights"])
    with pytest.raises(ValueError, match="incorrect size"):
        assets._restore_entries([model], False, True)
    assert (target / "lexicon").read_bytes() == old["lexicon"]
