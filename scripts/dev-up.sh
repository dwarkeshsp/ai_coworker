#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_DIR="$ROOT_DIR/.state/dev-run"
LOG_DIR="$RUN_DIR/logs"
WEBHOOK_PID_FILE="$RUN_DIR/webhook.pid"
WORKER_PID_FILE="$RUN_DIR/worker.pid"

mkdir -p "$LOG_DIR"

if [ -f "$ROOT_DIR/.venv/bin/activate" ]; then
  # shellcheck source=/dev/null
  source "$ROOT_DIR/.venv/bin/activate"
fi

if [ -f "$WEBHOOK_PID_FILE" ] && kill -0 "$(cat "$WEBHOOK_PID_FILE")" 2>/dev/null; then
  echo "Webhook process already running (pid $(cat "$WEBHOOK_PID_FILE"))."
else
  nohup python -m src.main --mode webhook >"$LOG_DIR/webhook.log" 2>&1 &
  echo $! >"$WEBHOOK_PID_FILE"
  echo "Started webhook (pid $(cat "$WEBHOOK_PID_FILE"))."
fi

if [ -f "$WORKER_PID_FILE" ] && kill -0 "$(cat "$WORKER_PID_FILE")" 2>/dev/null; then
  echo "Changes worker already running (pid $(cat "$WORKER_PID_FILE"))."
else
  nohup python -m src.main --mode changes-worker >"$LOG_DIR/worker.log" 2>&1 &
  echo $! >"$WORKER_PID_FILE"
  echo "Started changes worker (pid $(cat "$WORKER_PID_FILE"))."
fi

sleep 1
if python -m src.main --mode bootstrap-watch --force-watch-renew >"$LOG_DIR/bootstrap.log" 2>&1; then
  echo "Bootstrapped Drive watch channel."
else
  echo "Bootstrap failed. Check $LOG_DIR/bootstrap.log for details."
fi

echo
echo "Logs:"
echo "  $LOG_DIR/webhook.log"
echo "  $LOG_DIR/worker.log"
echo "  $LOG_DIR/bootstrap.log"
echo
echo "Status:"
python -m src.main --mode status || true
