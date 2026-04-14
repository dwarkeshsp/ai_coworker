from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


def normalize_folder_scope(raw: str) -> str:
    s = (raw or "").strip().lower()
    if s in ("", "direct_only", "direct"):
        return "direct_only"
    if s in ("descendants", "nested", "recursive"):
        return "descendants"
    raise ValueError(
        f"Invalid discovery.folder_scope={raw!r}; use 'direct_only' or 'descendants'."
    )


@dataclass
class DiscoveryConfig:
    queue_poll_interval_seconds: float = 2.0
    full_resync_on_startup: bool = True
    max_parallel_thread_jobs: int = 4
    enable_wake_signal: bool = True
    wake_signal_host: str = "127.0.0.1"
    wake_signal_port: int = 8765
    monitored_folder_id: str = ""
    folder_scope: str = "direct_only"


@dataclass
class WebhookConfig:
    public_base_url: str = ""
    listen_host: str = "0.0.0.0"
    listen_port: int = 8080
    path: str = "/google/drive/events"
    channel_token: str = ""
    channel_ttl_seconds: int = 86400
    renewal_buffer_seconds: int = 3600
    auto_renew: bool = True


@dataclass
class LlmConfig:
    """Gemini-only; web grounding is via Serper (see SERPER_API_KEY)."""

    api_base: str = "https://generativelanguage.googleapis.com/v1beta"
    model: str = "gemini-2.5-pro"
    max_output_tokens: int = 1200
    temperature: float = 0.2
    thinking_level: str = ""
    # Query generation (stage 1) + Serper result caps
    query_gen_max_output_tokens: int = 768
    serper_results_per_query: int = 5
    max_search_queries: int = 3
    max_grounding_hits: int = 15
    # Cached doc summary for search-query generation
    doc_search_summary_enabled: bool = True
    doc_search_summary_max_input_chars: int = 28000
    doc_search_summary_max_output_tokens: int = 512
    doc_search_summary_short_circuit_max_chars: int = 2500


@dataclass
class RuntimeConfig:
    state_db_path: str = ".state/worker_state.sqlite3"
    max_reply_chars: int = 3500
    include_only_active_threads: bool = True
    send_ack_reply: bool = True
    ack_reply_text: str = "Thinking..."
    style_guide_mode: str = "disabled"
    log_thread_diagnostics: bool = True
    llm_pipeline_trace: bool = False
    llm_pipeline_trace_max_text_chars: int = 4000
    llm_pipeline_trace_dir: str = ""


@dataclass
class AppConfig:
    style_guide_doc_id: str = ""
    style_guide_file_path: str = ""
    bot_email: str = ""
    bot_display_name: str = ""
    discovery: DiscoveryConfig = field(default_factory=DiscoveryConfig)
    webhook: WebhookConfig = field(default_factory=WebhookConfig)
    llm: LlmConfig = field(default_factory=LlmConfig)
    runtime: RuntimeConfig = field(default_factory=RuntimeConfig)
    google_service_account_file: str = ""
    google_oauth_client_secrets: str = ""
    google_oauth_token_file: str = ".tokens/google-oauth-token.json"
    gemini_api_key: str = ""
    serper_api_key: str = ""


def _deep_get(data: dict[str, Any], key: str, default: Any) -> Any:
    return data.get(key, default)


def load_config(path: str) -> AppConfig:
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}

    discovery = raw.get("discovery", {}) or {}
    webhook = raw.get("webhook", {}) or {}
    llm = raw.get("llm", {}) or {}
    runtime = raw.get("runtime", {}) or {}

    cfg = AppConfig(
        style_guide_doc_id=str(_deep_get(raw, "style_guide_doc_id", "")),
        style_guide_file_path=str(_deep_get(raw, "style_guide_file_path", "")),
        bot_email=str(_deep_get(raw, "bot_email", "")),
        bot_display_name=str(_deep_get(raw, "bot_display_name", "")),
        discovery=DiscoveryConfig(
            queue_poll_interval_seconds=float(
                _deep_get(discovery, "queue_poll_interval_seconds", 2.0)
            ),
            full_resync_on_startup=bool(
                _deep_get(discovery, "full_resync_on_startup", True)
            ),
            max_parallel_thread_jobs=int(
                _deep_get(discovery, "max_parallel_thread_jobs", 4)
            ),
            enable_wake_signal=bool(_deep_get(discovery, "enable_wake_signal", True)),
            wake_signal_host=str(_deep_get(discovery, "wake_signal_host", "127.0.0.1")),
            wake_signal_port=int(_deep_get(discovery, "wake_signal_port", 8765)),
            monitored_folder_id=str(_deep_get(discovery, "monitored_folder_id", "")).strip(),
            folder_scope=normalize_folder_scope(
                str(_deep_get(discovery, "folder_scope", "direct_only"))
            ),
        ),
        webhook=WebhookConfig(
            public_base_url=str(_deep_get(webhook, "public_base_url", "")),
            listen_host=str(_deep_get(webhook, "listen_host", "0.0.0.0")),
            listen_port=int(_deep_get(webhook, "listen_port", 8080)),
            path=str(_deep_get(webhook, "path", "/google/drive/events")),
            channel_token=str(_deep_get(webhook, "channel_token", "")),
            channel_ttl_seconds=int(_deep_get(webhook, "channel_ttl_seconds", 86400)),
            renewal_buffer_seconds=int(_deep_get(webhook, "renewal_buffer_seconds", 3600)),
            auto_renew=bool(_deep_get(webhook, "auto_renew", True)),
        ),
        llm=LlmConfig(
            api_base=str(
                _deep_get(
                    llm,
                    "api_base",
                    "https://generativelanguage.googleapis.com/v1beta",
                )
            ),
            model=str(_deep_get(llm, "model", "gemini-2.5-pro")),
            max_output_tokens=int(_deep_get(llm, "max_output_tokens", 1200)),
            temperature=float(_deep_get(llm, "temperature", 0.2)),
            thinking_level=str(_deep_get(llm, "thinking_level", "")).strip().lower(),
            query_gen_max_output_tokens=int(
                _deep_get(llm, "query_gen_max_output_tokens", 768)
            ),
            serper_results_per_query=int(
                _deep_get(llm, "serper_results_per_query", 5)
            ),
            max_search_queries=int(_deep_get(llm, "max_search_queries", 3)),
            max_grounding_hits=int(_deep_get(llm, "max_grounding_hits", 15)),
            doc_search_summary_enabled=bool(
                _deep_get(llm, "doc_search_summary_enabled", True)
            ),
            doc_search_summary_max_input_chars=int(
                _deep_get(llm, "doc_search_summary_max_input_chars", 28000)
            ),
            doc_search_summary_max_output_tokens=int(
                _deep_get(llm, "doc_search_summary_max_output_tokens", 512)
            ),
            doc_search_summary_short_circuit_max_chars=int(
                _deep_get(llm, "doc_search_summary_short_circuit_max_chars", 2500)
            ),
        ),
        runtime=RuntimeConfig(
            state_db_path=str(_deep_get(runtime, "state_db_path", ".state/worker_state.sqlite3")),
            max_reply_chars=int(_deep_get(runtime, "max_reply_chars", 3500)),
            include_only_active_threads=bool(
                _deep_get(runtime, "include_only_active_threads", True)
            ),
            send_ack_reply=bool(_deep_get(runtime, "send_ack_reply", True)),
            ack_reply_text=str(
                _deep_get(
                    runtime,
                    "ack_reply_text",
                    "Thinking...",
                )
            ),
            style_guide_mode=str(_deep_get(runtime, "style_guide_mode", "disabled")),
            log_thread_diagnostics=bool(
                _deep_get(runtime, "log_thread_diagnostics", True)
            ),
            llm_pipeline_trace=bool(_deep_get(runtime, "llm_pipeline_trace", False)),
            llm_pipeline_trace_max_text_chars=int(
                _deep_get(runtime, "llm_pipeline_trace_max_text_chars", 4000)
            ),
            llm_pipeline_trace_dir=str(
                _deep_get(runtime, "llm_pipeline_trace_dir", "")
            ).strip(),
        ),
    )

    # Environment overrides for secrets/runtime credentials.
    cfg.google_service_account_file = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "")
    cfg.google_oauth_client_secrets = os.getenv("GOOGLE_OAUTH_CLIENT_SECRETS", "")
    cfg.google_oauth_token_file = os.getenv(
        "GOOGLE_OAUTH_TOKEN_FILE", ".tokens/google-oauth-token.json"
    )
    cfg.gemini_api_key = os.getenv("GEMINI_API_KEY", os.getenv("GOOGLE_API_KEY", ""))
    cfg.serper_api_key = os.getenv("SERPER_API_KEY", "").strip()
    if not cfg.bot_email:
        cfg.bot_email = os.getenv("BOT_EMAIL", "")
    if not cfg.bot_display_name:
        cfg.bot_display_name = os.getenv("BOT_DISPLAY_NAME", "")
    if not cfg.webhook.channel_token:
        cfg.webhook.channel_token = os.getenv("DRIVE_WEBHOOK_CHANNEL_TOKEN", "")
    public_base = os.getenv("DRIVE_WEBHOOK_PUBLIC_BASE_URL", "")
    if public_base:
        cfg.webhook.public_base_url = public_base

    return cfg

