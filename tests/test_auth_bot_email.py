from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.config import AppConfig, DiscoveryConfig
from src.google.auth import apply_effective_bot_display_name, apply_effective_bot_email


def test_apply_effective_bot_email_prefers_explicit_config() -> None:
    cfg = AppConfig(
        bot_email="already@example.com",
        discovery=DiscoveryConfig(),
    )
    apply_effective_bot_email(cfg)
    assert cfg.bot_email == "already@example.com"


def test_apply_effective_bot_email_from_oauth_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "oauth-user-email.txt"
    cache.write_text("bot@example.com\n", encoding="utf-8")
    monkeypatch.setenv("GOOGLE_OAUTH_USER_EMAIL_FILE", str(cache))

    cfg = AppConfig(
        bot_email="",
        google_oauth_token_file=str(tmp_path / "token.json"),
        discovery=DiscoveryConfig(),
    )
    apply_effective_bot_email(cfg)
    assert cfg.bot_email == "bot@example.com"


def test_apply_effective_bot_display_name_prefers_explicit_config() -> None:
    cfg = AppConfig(
        bot_display_name="Custom Bot",
        discovery=DiscoveryConfig(),
    )
    apply_effective_bot_display_name(cfg)
    assert cfg.bot_display_name == "Custom Bot"


def test_apply_effective_bot_display_name_from_oauth_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = tmp_path / "oauth-user-display-name.txt"
    cache.write_text("Doc Bot\n", encoding="utf-8")
    monkeypatch.setenv("GOOGLE_OAUTH_USER_DISPLAY_NAME_FILE", str(cache))

    cfg = AppConfig(
        bot_display_name="",
        google_oauth_token_file=str(tmp_path / "token.json"),
        discovery=DiscoveryConfig(),
    )
    apply_effective_bot_display_name(cfg)
    assert cfg.bot_display_name == "Doc Bot"


def test_apply_effective_bot_display_name_defaults_without_cache() -> None:
    cfg = AppConfig(
        bot_display_name="",
        discovery=DiscoveryConfig(),
    )
    apply_effective_bot_display_name(cfg)
    assert cfg.bot_display_name == "AI Collaborator"


def test_apply_effective_bot_email_from_service_account(tmp_path: Path) -> None:
    sa = tmp_path / "sa.json"
    sa.write_text(
        json.dumps({"client_email": "svc@project.iam.gserviceaccount.com"}),
        encoding="utf-8",
    )
    cfg = AppConfig(
        bot_email="",
        google_service_account_file=str(sa),
        discovery=DiscoveryConfig(),
    )
    apply_effective_bot_email(cfg)
    assert cfg.bot_email == "svc@project.iam.gserviceaccount.com"
