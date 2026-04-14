#!/usr/bin/env bash
# First-time local setup: venv, install, OAuth only, then same stack as dev-up.sh.
# Does not start ngrok — run `ngrok http <listen_port>` in another terminal first
# and set webhook.public_base_url (or DRIVE_WEBHOOK_PUBLIC_BASE_URL).
#
# Usage:
#   ./scripts/dev-first-run.sh
#   SKIP_OAUTH=1 ./scripts/dev-first-run.sh   # token already present; skip browser
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
export ROOT_DIR

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 is required."
  exit 1
fi

if ! python3 -c "import sys; assert sys.version_info >= (3, 12)" 2>/dev/null; then
  echo "Python 3.12+ is required (found: $(python3 --version 2>&1))."
  exit 1
fi

if [ ! -d ".venv" ]; then
  python3 -m venv .venv
  echo "Created .venv."
fi
# shellcheck source=/dev/null
source ".venv/bin/activate"

pip install -q -U pip
pip install -q -e ".[dev]"

if [ ! -f ".env" ]; then
  echo "Missing .env — copy from .env.example and set keys (e.g. GEMINI_API_KEY, GOOGLE_OAUTH_CLIENT_SECRETS)."
  exit 1
fi

if [ ! -f "config.yaml" ]; then
  echo "Missing config.yaml — copy from config.example.yaml and configure llm / webhook, etc."
  exit 1
fi

if [ "${SKIP_OAUTH:-}" != "1" ]; then
  echo "OAuth: sign in as the bot account in your browser when the URL appears..."
  python -m src.main --mode authorize
else
  echo "Skipping OAuth (SKIP_OAUTH=1)."
fi

echo "Checking webhook.public_base_url (or DRIVE_WEBHOOK_PUBLIC_BASE_URL in .env)..."
python - <<'PY'
import os
import sys

os.chdir(os.environ["ROOT_DIR"])
from src.main import _load_dotenv_if_present

_load_dotenv_if_present(".env")
from src.config import load_config

cfg = load_config("config.yaml")
if not (cfg.webhook.public_base_url or "").strip():
    print(
        "Error: webhook.public_base_url is empty (and DRIVE_WEBHOOK_PUBLIC_BASE_URL not set).",
        file=sys.stderr,
    )
    print(
        "Start ngrok, set the HTTPS origin in config.yaml or .env, then run this script again.",
        file=sys.stderr,
    )
    sys.exit(1)
print("public_base_url is set.")
PY

echo
echo "Starting webhook + changes worker + bootstrap-watch (see scripts/dev-up.sh)..."
bash "$ROOT_DIR/scripts/dev-up.sh"
