from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from src.config import load_config
from src.google.auth import (
    apply_effective_bot_display_name,
    apply_effective_bot_email,
    get_google_credentials,
)
from src.google.drive_changes import DriveChangesClient
from src.google.docs_client import DocsClient
from src.google.drive_comments import DriveCommentsClient
from src.llm.client import LlmClient
from src.storage.state import StateStore
from src.worker.discovery import (
    bootstrap_watch_channel,
    run_changes_worker_loop,
)
from src.worker.webhook_server import run_webhook_server


def _load_dotenv_if_present(path: str = ".env") -> None:
    env_path = Path(path)
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip().strip("'").strip('"')
        if key and key not in os.environ:
            os.environ[key] = value


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Docs AI collaborator worker")
    parser.add_argument(
        "--config",
        default="config.yaml",
        help="Path to config YAML file.",
    )
    parser.add_argument(
        "--mode",
        choices=[
            "auto",
            "webhook",
            "authorize",
            "changes-worker",
            "bootstrap-watch",
            "status",
        ],
        default="auto",
        help=(
            "Runtime mode. auto runs the changes-worker (Drive push + job queue). "
            "authorize runs OAuth only (no worker). "
            "Use webhook / bootstrap-watch as separate processes for shared-docs mode."
        ),
    )
    parser.add_argument(
        "--force-watch-renew",
        action="store_true",
        help="Force replacement of existing watch channel (bootstrap-watch mode).",
    )
    return parser


def _resolve_mode(cli_mode: str) -> str:
    if cli_mode != "auto":
        return cli_mode
    return "changes-worker"


def _build_llm_client(config, state_store: StateStore) -> LlmClient:
    return LlmClient(
        config.llm,
        gemini_api_key=config.gemini_api_key,
        serper_api_key=config.serper_api_key,
        state_store=state_store,
        llm_pipeline_trace=config.runtime.llm_pipeline_trace,
        llm_pipeline_trace_max_text_chars=config.runtime.llm_pipeline_trace_max_text_chars,
    )


def main() -> None:
    _load_dotenv_if_present(".env")
    parser = _build_parser()
    args = parser.parse_args()
    config = load_config(args.config)
    mode = _resolve_mode(args.mode)

    state_store = StateStore(config.runtime.state_db_path)
    print(
        "[startup] "
        f"mode={mode} "
        "provider=gemini "
        f"model={config.llm.model} "
        "grounding=serper "
        f"max_output_tokens={config.llm.max_output_tokens} "
        f"style_guide_mode={config.runtime.style_guide_mode}"
    )

    try:
        if mode == "status":
            print(json.dumps(state_store.get_operational_status(), indent=2))
            return

        if mode == "webhook":
            run_webhook_server(config=config, state_store=state_store)
            return

        if mode == "authorize":
            get_google_credentials(config)
            apply_effective_bot_email(config)
            apply_effective_bot_display_name(config)
            if config.google_service_account_file.strip():
                print(
                    "[authorize] Service account credentials loaded. "
                    "Next: set webhook.public_base_url (ngrok), then run webhook + changes-worker "
                    "and bootstrap-watch."
                )
            else:
                print(
                    "[authorize] OAuth completed; token saved. "
                    "Next: set webhook.public_base_url (ngrok), then run webhook + changes-worker "
                    "and bootstrap-watch."
                )
            return

        creds = get_google_credentials(config)
        apply_effective_bot_email(config)
        apply_effective_bot_display_name(config)
        if not config.bot_email.strip():
            print(
                "[warn] "
                "bot_email is empty. Mention detection may not work. "
                "Set bot_email in config.yaml, or complete OAuth so the app can cache "
                "your Google account email (userinfo.email scope)."
            )
        drive_changes_client = DriveChangesClient(creds)

        if mode == "bootstrap-watch":
            bootstrap_watch_channel(
                config=config,
                state_store=state_store,
                drive_changes_client=drive_changes_client,
                force_replace=bool(args.force_watch_renew),
            )
            return

        docs_client = DocsClient(creds)
        drive_client = DriveCommentsClient(creds)
        llm_client = _build_llm_client(config, state_store)

        run_changes_worker_loop(
            config=config,
            state_store=state_store,
            drive_changes_client=drive_changes_client,
            docs_client=docs_client,
            drive_comments_client=drive_client,
            llm_client=llm_client,
        )
    finally:
        state_store.close()


if __name__ == "__main__":
    main()
