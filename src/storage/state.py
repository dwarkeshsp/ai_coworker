from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class WatchChannelState:
    channel_id: str
    resource_id: str
    expiration_ms: int
    page_token: str
    callback_url: str
    token: str
    updated_at_ms: int


@dataclass
class QueueJob:
    job_id: int
    job_type: str
    payload: dict
    attempts: int


class StateStore:
    def __init__(self, db_path: str) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._db_path, timeout=30, check_same_thread=False)
        self._lock = threading.RLock()
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS thread_state (
                    file_id TEXT NOT NULL,
                    thread_id TEXT NOT NULL,
                    last_modified_time TEXT NOT NULL,
                    last_bot_reply_id TEXT,
                    PRIMARY KEY (file_id, thread_id)
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS kv_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS drive_watch_channel (
                    channel_id TEXT PRIMARY KEY,
                    resource_id TEXT NOT NULL,
                    expiration_ms INTEGER NOT NULL,
                    page_token TEXT NOT NULL,
                    callback_url TEXT NOT NULL,
                    token TEXT NOT NULL,
                    updated_at_ms INTEGER NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS drive_notification_dedupe (
                    channel_id TEXT NOT NULL,
                    message_number TEXT NOT NULL,
                    received_at_ms INTEGER NOT NULL,
                    PRIMARY KEY (channel_id, message_number)
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS job_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    available_at_ms INTEGER NOT NULL,
                    created_at_ms INTEGER NOT NULL,
                    updated_at_ms INTEGER NOT NULL,
                    last_error TEXT
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS job_dedupe_keys (
                    dedupe_key TEXT PRIMARY KEY,
                    created_at_ms INTEGER NOT NULL
                )
                """
            )
            self._conn.commit()

    @staticmethod
    def _now_ms() -> int:
        return int(time.time() * 1000)

    def get_last_modified(self, file_id: str, thread_id: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT last_modified_time
                FROM thread_state
                WHERE file_id = ? AND thread_id = ?
                """,
                (file_id, thread_id),
            ).fetchone()
            if not row:
                return None
            return str(row[0])

    def get_last_bot_reply_id(self, file_id: str, thread_id: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT last_bot_reply_id
                FROM thread_state
                WHERE file_id = ? AND thread_id = ?
                """,
                (file_id, thread_id),
            ).fetchone()
            if not row:
                return None
            value = row[0]
            if value is None:
                return None
            return str(value)

    def upsert_thread(
        self,
        file_id: str,
        thread_id: str,
        last_modified_time: str,
        last_bot_reply_id: str | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO thread_state (file_id, thread_id, last_modified_time, last_bot_reply_id)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(file_id, thread_id)
                DO UPDATE SET
                  last_modified_time = excluded.last_modified_time,
                  last_bot_reply_id = excluded.last_bot_reply_id
                """,
                (file_id, thread_id, last_modified_time, last_bot_reply_id),
            )
            self._conn.commit()

    def get_kv(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM kv_state WHERE key = ?",
                (key,),
            ).fetchone()
            if not row:
                return None
            return str(row[0])

    def set_kv(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO kv_state (key, value)
                VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )
            self._conn.commit()

    def get_drive_page_token(self) -> str | None:
        return self.get_kv("drive.page_token")

    def set_drive_page_token(self, page_token: str) -> None:
        self.set_kv("drive.page_token", page_token)

    def get_watch_channel(self) -> WatchChannelState | None:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT
                    channel_id,
                    resource_id,
                    expiration_ms,
                    page_token,
                    callback_url,
                    token,
                    updated_at_ms
                FROM drive_watch_channel
                ORDER BY updated_at_ms DESC
                LIMIT 1
                """
            ).fetchone()
            if not row:
                return None
            return WatchChannelState(
                channel_id=str(row[0]),
                resource_id=str(row[1]),
                expiration_ms=int(row[2]),
                page_token=str(row[3]),
                callback_url=str(row[4]),
                token=str(row[5]),
                updated_at_ms=int(row[6]),
            )

    def set_watch_channel(
        self,
        channel_id: str,
        resource_id: str,
        expiration_ms: int,
        page_token: str,
        callback_url: str,
        token: str,
    ) -> None:
        now_ms = self._now_ms()
        with self._lock:
            self._conn.execute("DELETE FROM drive_watch_channel")
            self._conn.execute(
                """
                INSERT INTO drive_watch_channel (
                    channel_id,
                    resource_id,
                    expiration_ms,
                    page_token,
                    callback_url,
                    token,
                    updated_at_ms
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    channel_id,
                    resource_id,
                    int(expiration_ms),
                    page_token,
                    callback_url,
                    token,
                    now_ms,
                ),
            )
            self._conn.commit()

    def clear_watch_channel(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM drive_watch_channel")
            self._conn.commit()

    def enqueue_job(
        self,
        job_type: str,
        payload: dict,
        delay_seconds: float = 0,
    ) -> int:
        now_ms = self._now_ms()
        available_at_ms = now_ms + int(max(0, delay_seconds) * 1000)
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO job_queue (
                    job_type,
                    payload_json,
                    status,
                    attempts,
                    available_at_ms,
                    created_at_ms,
                    updated_at_ms
                )
                VALUES (?, ?, 'pending', 0, ?, ?, ?)
                """,
                (job_type, json.dumps(payload), available_at_ms, now_ms, now_ms),
            )
            self._conn.commit()
            return int(cursor.lastrowid)

    def enqueue_unique_job(
        self,
        dedupe_key: str,
        job_type: str,
        payload: dict,
        delay_seconds: float = 0,
    ) -> int | None:
        now_ms = self._now_ms()
        with self._lock:
            inserted = self._conn.execute(
                """
                INSERT OR IGNORE INTO job_dedupe_keys (dedupe_key, created_at_ms)
                VALUES (?, ?)
                """,
                (dedupe_key, now_ms),
            ).rowcount
            if not inserted:
                self._conn.commit()
                return None
            return self.enqueue_job(job_type=job_type, payload=payload, delay_seconds=delay_seconds)

    def enqueue_drive_notification(
        self,
        channel_id: str,
        message_number: str,
        resource_state: str,
        resource_id: str,
    ) -> bool:
        now_ms = self._now_ms()
        with self._lock:
            inserted = self._conn.execute(
                """
                INSERT OR IGNORE INTO drive_notification_dedupe (
                    channel_id,
                    message_number,
                    received_at_ms
                )
                VALUES (?, ?, ?)
                """,
                (channel_id, message_number, now_ms),
            ).rowcount
            if not inserted:
                self._conn.commit()
                return False
            self.enqueue_job(
                "drive.sync",
                {
                    "channel_id": channel_id,
                    "message_number": message_number,
                    "resource_state": resource_state,
                    "resource_id": resource_id,
                },
            )
            self.prune_notification_dedupe(keep_ms=7 * 24 * 60 * 60 * 1000)
            return True

    def claim_next_job(self, job_type: str | None = None) -> QueueJob | None:
        now_ms = self._now_ms()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            if job_type:
                row = self._conn.execute(
                    """
                    SELECT id, job_type, payload_json, attempts
                    FROM job_queue
                    WHERE status = 'pending' AND available_at_ms <= ? AND job_type = ?
                    ORDER BY id ASC
                    LIMIT 1
                    """,
                    (now_ms, job_type),
                ).fetchone()
            else:
                row = self._conn.execute(
                    """
                    SELECT id, job_type, payload_json, attempts
                    FROM job_queue
                    WHERE status = 'pending' AND available_at_ms <= ?
                    ORDER BY id ASC
                    LIMIT 1
                    """,
                    (now_ms,),
                ).fetchone()
            if not row:
                self._conn.execute("COMMIT")
                return None
            job_id = int(row[0])
            attempts = int(row[3]) + 1
            self._conn.execute(
                """
                UPDATE job_queue
                SET status = 'processing',
                    attempts = ?,
                    updated_at_ms = ?
                WHERE id = ?
                """,
                (attempts, now_ms, job_id),
            )
            self._conn.execute("COMMIT")
            return QueueJob(
                job_id=job_id,
                job_type=str(row[1]),
                payload=json.loads(row[2]),
                attempts=attempts,
            )

    def complete_job(self, job_id: int) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM job_queue WHERE id = ?", (job_id,))
            self._conn.commit()

    def fail_job(self, job_id: int, error: str, retry_delay_seconds: float = 5) -> None:
        now_ms = self._now_ms()
        available_at_ms = now_ms + int(max(0, retry_delay_seconds) * 1000)
        with self._lock:
            self._conn.execute(
                """
                UPDATE job_queue
                SET status = 'pending',
                    available_at_ms = ?,
                    updated_at_ms = ?,
                    last_error = ?
                WHERE id = ?
                """,
                (available_at_ms, now_ms, error[:2000], job_id),
            )
            self._conn.commit()

    def prune_notification_dedupe(self, keep_ms: int) -> None:
        cutoff_ms = self._now_ms() - int(keep_ms)
        with self._lock:
            self._conn.execute(
                """
                DELETE FROM drive_notification_dedupe
                WHERE received_at_ms < ?
                """,
                (cutoff_ms,),
            )
            self._conn.commit()

    def get_operational_status(self) -> dict:
        with self._lock:
            watch = self.get_watch_channel()
            now_ms = self._now_ms()
            queue_rows = self._conn.execute(
                """
                SELECT status, COUNT(*)
                FROM job_queue
                GROUP BY status
                """
            ).fetchall()
            queue_by_status = {str(row[0]): int(row[1]) for row in queue_rows}

            dedupe_row = self._conn.execute(
                "SELECT COUNT(*) FROM drive_notification_dedupe"
            ).fetchone()
            dedupe_count = int(dedupe_row[0]) if dedupe_row else 0

            last_error_row = self._conn.execute(
                """
                SELECT last_error, updated_at_ms
                FROM job_queue
                WHERE last_error IS NOT NULL AND TRIM(last_error) != ''
                ORDER BY updated_at_ms DESC
                LIMIT 1
                """
            ).fetchone()

            def _kv_int(key: str) -> int | None:
                raw = self.get_kv(key)
                if raw is None or not raw.strip():
                    return None
                try:
                    return int(raw)
                except ValueError:
                    return None

            status = {
                "drive_page_token_present": bool(self.get_drive_page_token()),
                "watch_channel": None,
                "queue": {
                    "pending": queue_by_status.get("pending", 0),
                    "processing": queue_by_status.get("processing", 0),
                    "total": sum(queue_by_status.values()),
                },
                "notification_dedupe_count": dedupe_count,
                "last_sync": {
                    "started_at_ms": _kv_int("drive.last_sync_started_ms"),
                    "completed_at_ms": _kv_int("drive.last_sync_completed_ms"),
                    "processed_files": _kv_int("drive.last_sync_processed_files"),
                    "replied_threads": _kv_int("drive.last_sync_replied_threads"),
                    "last_error": self.get_kv("drive.last_sync_error") or "",
                },
                "last_queue_error": None,
            }
            if watch:
                status["watch_channel"] = {
                    "channel_id": watch.channel_id,
                    "resource_id": watch.resource_id,
                    "expiration_ms": watch.expiration_ms,
                    "expires_in_ms": max(0, watch.expiration_ms - now_ms)
                    if watch.expiration_ms
                    else None,
                    "callback_url": watch.callback_url,
                    "updated_at_ms": watch.updated_at_ms,
                }
            if last_error_row:
                status["last_queue_error"] = {
                    "message": str(last_error_row[0]),
                    "updated_at_ms": int(last_error_row[1]),
                }
            return status

    def close(self) -> None:
        with self._lock:
            self._conn.close()

