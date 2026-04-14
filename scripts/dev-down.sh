#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_DIR="$ROOT_DIR/.state/dev-run"
WEBHOOK_PID_FILE="$RUN_DIR/webhook.pid"
WORKER_PID_FILE="$RUN_DIR/worker.pid"

stop_pid_file() {
  local pid_file="$1"
  local name="$2"

  if [ ! -f "$pid_file" ]; then
    echo "$name not running (no pid file)."
    return
  fi

  local pid
  pid="$(cat "$pid_file")"
  if kill -0 "$pid" 2>/dev/null; then
    kill "$pid" 2>/dev/null || true
    sleep 0.5
    if kill -0 "$pid" 2>/dev/null; then
      kill -9 "$pid" 2>/dev/null || true
    fi
    echo "Stopped $name (pid $pid)."
  else
    echo "$name pid file exists but process is not running (pid $pid)."
  fi

  rm -f "$pid_file"
}

stop_pid_file "$WORKER_PID_FILE" "changes worker"
stop_pid_file "$WEBHOOK_PID_FILE" "webhook"

echo "Done."
