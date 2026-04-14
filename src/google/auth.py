from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
from google.auth.transport.requests import Request
from google.oauth2 import service_account
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from src.config import AppConfig

# Include "openid" so the request matches Google's token response when using userinfo.*
# scopes (oauthlib compares granted vs requested and errors if they differ).
DRIVE_SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/documents.readonly",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
]


def get_google_credentials(config: AppConfig) -> Credentials:
    if config.google_service_account_file:
        service_file = Path(config.google_service_account_file)
        if not service_file.exists():
            raise FileNotFoundError(
                f"Service account file not found: {config.google_service_account_file}"
            )
        creds = service_account.Credentials.from_service_account_file(
            str(service_file), scopes=DRIVE_SCOPES
        )
        return creds

    token_path = Path(config.google_oauth_token_file)
    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), DRIVE_SCOPES)

    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())

    if not creds or not creds.valid:
        if not config.google_oauth_client_secrets:
            raise ValueError(
                "OAuth client secrets are required when service account is not configured. "
                "Set GOOGLE_OAUTH_CLIENT_SECRETS."
            )
        client_secret_path = Path(config.google_oauth_client_secrets)
        if not client_secret_path.exists():
            raise FileNotFoundError(
                f"OAuth client secrets file not found: {config.google_oauth_client_secrets}"
            )
        flow = InstalledAppFlow.from_client_secrets_file(
            str(client_secret_path), DRIVE_SCOPES
        )
        creds = flow.run_local_server(
            host="localhost",
            port=0,
            open_browser=False,
            authorization_prompt_message=(
                "Open this URL in your browser and authorize access:\n{url}\n"
            ),
            success_message=(
                "Authorization received. You can return to the terminal."
            ),
        )
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(creds.to_json(), encoding="utf-8")

    _ensure_oauth_user_profile_cached(config, creds)
    return creds


def oauth_user_email_cache_path(config: AppConfig) -> Path:
    env = os.environ.get("GOOGLE_OAUTH_USER_EMAIL_FILE", "").strip()
    if env:
        return Path(env)
    return Path(config.google_oauth_token_file).parent / "oauth-user-email.txt"


def oauth_user_display_name_cache_path(config: AppConfig) -> Path:
    env = os.environ.get("GOOGLE_OAUTH_USER_DISPLAY_NAME_FILE", "").strip()
    if env:
        return Path(env)
    return Path(config.google_oauth_token_file).parent / "oauth-user-display-name.txt"


def _fetch_google_userinfo(access_token: str) -> tuple[str, str]:
    response = httpx.get(
        "https://www.googleapis.com/oauth2/v3/userinfo",
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=30.0,
    )
    response.raise_for_status()
    data = response.json()
    email = (data.get("email") or "").strip()
    if not email:
        raise RuntimeError("Google userinfo response did not include an email address.")
    name = (data.get("name") or "").strip()
    return email, name


def _ensure_oauth_user_profile_cached(config: AppConfig, creds: Credentials) -> None:
    if config.google_service_account_file:
        return
    if not creds.token:
        return
    try:
        email, name = _fetch_google_userinfo(creds.token)
    except httpx.HTTPStatusError as exc:
        print(
            "[warn] "
            "Could not fetch Google account profile (needed for automatic bot_email / "
            "bot_display_name). Set bot_email and bot_display_name in config.yaml, or "
            "delete your OAuth token file and authorize again so userinfo scopes are "
            f"granted. Details: {exc}"
        )
        return
    except Exception as exc:
        print(
            "[warn] "
            "Could not fetch Google account profile for OAuth caches. "
            f"Details: {exc}"
        )
        return
    email_path = oauth_user_email_cache_path(config)
    email_path.parent.mkdir(parents=True, exist_ok=True)
    email_path.write_text(email + "\n", encoding="utf-8")
    if name:
        name_path = oauth_user_display_name_cache_path(config)
        name_path.parent.mkdir(parents=True, exist_ok=True)
        name_path.write_text(name + "\n", encoding="utf-8")


def apply_effective_bot_email(config: AppConfig) -> None:
    """If bot_email is unset, fill from OAuth email cache or service-account JSON."""
    if config.bot_email.strip():
        return

    if not config.google_service_account_file:
        cache_path = oauth_user_email_cache_path(config)
        if cache_path.exists():
            text = cache_path.read_text(encoding="utf-8").strip()
            first_line = text.splitlines()[0].strip() if text else ""
            if first_line:
                config.bot_email = first_line
                return

    sa_path_str = config.google_service_account_file
    if sa_path_str:
        sa_path = Path(sa_path_str)
        if sa_path.exists():
            data = json.loads(sa_path.read_text(encoding="utf-8"))
            client_email = (data.get("client_email") or "").strip()
            if client_email:
                config.bot_email = client_email


def apply_effective_bot_display_name(config: AppConfig) -> None:
    """If bot_display_name is unset, fill from OAuth name cache; else default."""
    if config.bot_display_name.strip():
        return

    if not config.google_service_account_file:
        cache_path = oauth_user_display_name_cache_path(config)
        if cache_path.exists():
            text = cache_path.read_text(encoding="utf-8").strip()
            first_line = text.splitlines()[0].strip() if text else ""
            if first_line:
                config.bot_display_name = first_line
                return

    if not config.bot_display_name.strip():
        config.bot_display_name = "AI Collaborator"
