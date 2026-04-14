from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import socket

from src.config import AppConfig
from src.storage.state import StateStore


class _DriveWebhookHandler(BaseHTTPRequestHandler):
    server_version = "DocsAIDriveWebhook/1.0"

    def _send(self, code: int, body: str = "") -> None:
        payload = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if payload:
            self.wfile.write(payload)

    def do_POST(self) -> None:  # noqa: N802 (stdlib method name)
        config: AppConfig = self.server.app_config  # type: ignore[attr-defined]
        state_store: StateStore = self.server.state_store  # type: ignore[attr-defined]
        expected_path = config.webhook.path.strip() or "/google/drive/events"
        if self.path != expected_path:
            self._send(404, "not found")
            return

        channel_token = self.headers.get("X-Goog-Channel-Token", "")
        expected_token = config.webhook.channel_token.strip()
        if expected_token and channel_token.strip() != expected_token:
            self._send(401, "invalid channel token")
            return

        channel_id = self.headers.get("X-Goog-Channel-Id", "").strip()
        message_number = self.headers.get("X-Goog-Message-Number", "").strip()
        resource_state = self.headers.get("X-Goog-Resource-State", "").strip()
        resource_id = self.headers.get("X-Goog-Resource-Id", "").strip()

        if not channel_id or not message_number:
            self._send(400, "missing required headers")
            return

        is_new = state_store.enqueue_drive_notification(
            channel_id=channel_id,
            message_number=message_number,
            resource_state=resource_state,
            resource_id=resource_id,
        )
        if is_new:
            _send_worker_wake_signal(config)
        if config.runtime.log_thread_diagnostics:
            print(
                "[webhook] "
                f"channel_id={channel_id} message_number={message_number} "
                f"resource_state={resource_state or 'unknown'} queued={is_new}"
            )
        self._send(200, "ok")

    def do_GET(self) -> None:  # noqa: N802 (stdlib method name)
        self._send(200, "ok")

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        # Keep logs controlled and consistent with the worker output.
        return


def _send_worker_wake_signal(config: AppConfig) -> None:
    if not config.discovery.enable_wake_signal:
        return
    host = config.discovery.wake_signal_host.strip() or "127.0.0.1"
    port = int(config.discovery.wake_signal_port)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.1)
            sock.sendto(b"wake", (host, port))
    except Exception as exc:
        if config.runtime.log_thread_diagnostics:
            print(f"[webhook] wake_signal_failed host={host} port={port} error={exc}")


def run_webhook_server(config: AppConfig, state_store: StateStore) -> None:
    host = config.webhook.listen_host
    port = int(config.webhook.listen_port)
    server = ThreadingHTTPServer((host, port), _DriveWebhookHandler)
    setattr(server, "app_config", config)
    setattr(server, "state_store", state_store)
    print(
        "[startup] "
        f"webhook_listen=http://{host}:{port}{config.webhook.path} "
        f"token_protected={bool(config.webhook.channel_token.strip())}"
    )
    try:
        server.serve_forever()
    finally:
        server.server_close()
