"""Redact secrets from error messages before they are logged or persisted.

Used at the boundaries that emit exception strings to durable sinks (stdout
captured into log files, SQLite ``job_queue.last_error``, ``kv_state`` rows
surfaced via ``--mode status``). Catching leaks at the output sites is
defense-in-depth; the call sites that actually create those strings should
also avoid putting secrets into URLs or other formats that ``str(exc)``
captures verbatim.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from src.config import AppConfig

REDACTED = "***REDACTED***"

# Catches API keys passed as URL query parameters by libraries (e.g. legacy
# ``?key=<gemini_api_key>`` style). The character class is broad enough to
# survive httpx's quoting but stops at common URL/JSON delimiters.
_URL_API_KEY_RE = re.compile(
    r"([?&])(key|api_key|apikey|access_token)=[^&\s'\"<>]+",
    re.IGNORECASE,
)

# Minimum length for a literal-string secret to be eligible for redaction.
# Avoids accidentally scrubbing benign short tokens or empty config values.
_MIN_LITERAL_LEN = 8


def redact_secrets(text: str, secrets: Iterable[str]) -> str:
    """Replace known secret values and ``?key=...`` URL params with a marker.

    Safe to call with ``None``-ish inputs: returns the original ``text``
    unchanged when it is empty.
    """
    if not text:
        return text
    out = text
    for secret in secrets:
        if secret and len(secret) >= _MIN_LITERAL_LEN:
            out = out.replace(secret, REDACTED)
    out = _URL_API_KEY_RE.sub(rf"\1\2={REDACTED}", out)
    return out


def secrets_from_config(config: AppConfig) -> list[str]:
    """Collect secret-bearing fields from ``AppConfig`` for ``redact_secrets``."""
    return [
        config.gemini_api_key,
        config.serper_api_key,
        config.webhook.channel_token,
    ]


def redact_with_config(text: str, config: AppConfig) -> str:
    return redact_secrets(text, secrets_from_config(config))
