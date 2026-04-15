from __future__ import annotations

from src.config import AppConfig, DiscoveryConfig, WebhookConfig
from src.redaction import REDACTED, redact_secrets, redact_with_config


def test_redacts_literal_secret_values() -> None:
    secret = "AIzaSy" + "X" * 33
    msg = f"Server error '500' for url 'https://x/?key={secret}'"
    out = redact_secrets(msg, [secret])
    assert secret not in out
    assert REDACTED in out


def test_redacts_url_query_key_even_without_literal_match() -> None:
    msg = "Server error '500' for url 'https://x/y?key=NOT-IN-CONFIG-9999999'"
    out = redact_secrets(msg, [])
    assert "NOT-IN-CONFIG-9999999" not in out
    assert "key=" + REDACTED in out


def test_redacts_multiple_url_param_aliases() -> None:
    msg = "https://x/?api_key=abcdefgh1234 https://x/?access_token=zzzzzzzzzz"
    out = redact_secrets(msg, [])
    assert "abcdefgh1234" not in out
    assert "zzzzzzzzzz" not in out
    assert out.count(REDACTED) == 2


def test_skips_short_or_empty_secret_literals() -> None:
    # Avoid false positives that would munge benign substrings.
    out = redact_secrets("the quick brown fox", ["", "abc"])
    assert out == "the quick brown fox"


def test_empty_or_none_text_is_returned_unchanged() -> None:
    assert redact_secrets("", ["any-secret-here"]) == ""


def test_redact_with_config_pulls_known_secret_fields() -> None:
    cfg = AppConfig(
        discovery=DiscoveryConfig(),
        webhook=WebhookConfig(channel_token="webhook-token-123456"),
        gemini_api_key="gemini-key-abcdef0123456789",
        serper_api_key="serper-key-zzzzzzzzzzzzzzzz",
    )
    msg = (
        "boom https://x/?key=gemini-key-abcdef0123456789 "
        "serper=serper-key-zzzzzzzzzzzzzzzz "
        "token=webhook-token-123456"
    )
    out = redact_with_config(msg, cfg)
    assert "gemini-key-abcdef0123456789" not in out
    assert "serper-key-zzzzzzzzzzzzzzzz" not in out
    assert "webhook-token-123456" not in out


def test_real_httpx_status_error_message_is_scrubbed() -> None:
    """Mirrors the actual ``httpx.HTTPStatusError`` format observed in prod."""
    secret = "AIzaSy" + "Y" * 33
    msg = (
        f"Server error '500 Internal Server Error' for url 'https://"
        f"generativelanguage.googleapis.com/v1beta/models/gemini-2.5-pro"
        f":generateContent?key={secret}'\n"
        "For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/500"
    )
    out = redact_secrets(msg, [secret])
    assert secret not in out
    # Both the literal-match path and the URL-param path collapse to a marker.
    assert REDACTED in out
