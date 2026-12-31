from __future__ import annotations

import re

import pytest


def test_ids_have_type_prefix_and_sortable_ulid() -> None:
    from dynamism.ids import new_id, new_ulid

    identifier = new_id("tsk")
    assert re.fullmatch(r"tsk_[0-9A-HJKMNP-TV-Z]{26}", identifier)
    assert new_ulid() < new_ulid()


def test_invalid_prefix_rejected() -> None:
    from dynamism.ids import new_id

    with pytest.raises(ValueError):
        new_id("toolong")


def test_config_refuses_public_bind() -> None:
    from dynamism.config import Settings

    with pytest.raises(ValueError):
        Settings(api_host="0.0.0.0", allow_network_exposure=False)


def test_config_allows_explicit_exposure() -> None:
    from dynamism.config import Settings

    settings = Settings(api_host="0.0.0.0", allow_network_exposure=True)
    assert settings.api_host == "0.0.0.0"


def test_config_rejects_bad_log_level(tmp_path) -> None:
    from dynamism.config import Settings

    with pytest.raises(ValueError):
        Settings(data_dir=tmp_path, log_level="LOUD")


def test_config_defaults_to_loopback(tmp_path) -> None:
    from dynamism.config import Settings

    settings = Settings(data_dir=tmp_path)
    assert settings.api_host == "127.0.0.1"
    assert settings.effective_database_url.startswith("sqlite:///")


def test_scene_budget_respects_device_modality_and_explicit_settings(monkeypatch):
    from dynamism.config import Settings
    from dynamism.services.understanding import vision

    monkeypatch.delenv("DYNAMISM_VLM_TIME_BUDGET_SECONDS", raising=False)
    automatic = Settings(_env_file=None)
    monkeypatch.setattr(vision, "resolve_device", lambda _: "cpu")
    assert vision.scene_budget(automatic, "image") == 600
    assert vision.scene_budget(automatic, "video") is None
    for value in ("0", "60", "1200"):
        monkeypatch.setenv("DYNAMISM_VLM_TIME_BUDGET_SECONDS", value)
        explicit = Settings(_env_file=None)
        assert vision.scene_budget(explicit, "image") is None
        assert explicit.vlm_time_budget_seconds == float(value)
    monkeypatch.setattr(vision, "resolve_device", lambda _: "cuda")
    assert vision.scene_budget(automatic, "image") is None
