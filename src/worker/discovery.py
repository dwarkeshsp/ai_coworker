from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
import socket
import time

from src.config import AppConfig
from src.google.drive_changes import DriveChangesClient
from src.google.drive_folder_gate import file_passes_monitored_folder_gate
from src.google.drive_comments import DriveCommentsClient
from src.google.docs_client import DocsClient
from src.llm.client import LlmClient
from src.redaction import redact_with_config
from src.storage.state import StateStore
from src.worker.pipeline import (
    enqueue_thread_reply_jobs_for_document,
    process_single_thread_reply_job,
)


def _webhook_callback_url(config: AppConfig) -> str:
    base = config.webhook.public_base_url.strip().rstrip("/")
    path = config.webhook.path.strip()
    if not path.startswith("/"):
        path = f"/{path}"
    if not base:
        raise ValueError(
            "webhook.public_base_url must be configured for shared_docs_auto mode."
        )
    return f"{base}{path}"


def ensure_drive_page_token(
    state_store: StateStore,
    drive_changes_client: DriveChangesClient,
) -> str:
    existing = state_store.get_drive_page_token()
    if existing:
        return existing
    page_token = drive_changes_client.get_start_page_token()
    state_store.set_drive_page_token(page_token)
    return page_token


def bootstrap_watch_channel(
    config: AppConfig,
    state_store: StateStore,
    drive_changes_client: DriveChangesClient,
    force_replace: bool = False,
) -> None:
    page_token = ensure_drive_page_token(state_store, drive_changes_client)
    callback_url = _webhook_callback_url(config)
    existing = state_store.get_watch_channel()

    now_ms = int(time.time() * 1000)
    renew_before_ms = int(config.webhook.renewal_buffer_seconds * 1000)
    if (
        existing
        and not force_replace
        and existing.expiration_ms > 0
        and existing.expiration_ms - now_ms > renew_before_ms
    ):
        if config.runtime.log_thread_diagnostics:
            print(
                "[watch] "
                f"channel_id={existing.channel_id} status=healthy "
                f"expires_in_ms={existing.expiration_ms - now_ms}"
            )
        return

    if existing:
        try:
            drive_changes_client.stop_channel(existing.channel_id, existing.resource_id)
        except Exception as exc:  # best effort
            if config.runtime.log_thread_diagnostics:
                print(
                    "[watch] "
                    f"channel_id={existing.channel_id} status=stop_failed error={exc}"
                )

    channel = drive_changes_client.watch_changes(
        page_token=page_token,
        callback_url=callback_url,
        channel_token=config.webhook.channel_token.strip(),
        ttl_seconds=config.webhook.channel_ttl_seconds,
    )
    state_store.set_watch_channel(
        channel_id=channel.channel_id,
        resource_id=channel.resource_id,
        expiration_ms=channel.expiration_ms,
        page_token=page_token,
        callback_url=callback_url,
        token=config.webhook.channel_token.strip(),
    )
    print(
        "[watch] "
        f"channel_id={channel.channel_id} registered=true expiration_ms={channel.expiration_ms}"
    )


def maybe_renew_watch_channel(
    config: AppConfig,
    state_store: StateStore,
    drive_changes_client: DriveChangesClient,
) -> None:
    if not config.webhook.auto_renew:
        return
    bootstrap_watch_channel(
        config=config,
        state_store=state_store,
        drive_changes_client=drive_changes_client,
        force_replace=False,
    )


def run_drive_changes_sync(
    config: AppConfig,
    state_store: StateStore,
    drive_changes_client: DriveChangesClient,
    drive_comments_client: DriveCommentsClient,
) -> tuple[int, int]:
    state_store.set_kv("drive.last_sync_started_ms", str(int(time.time() * 1000)))
    state_store.set_kv("drive.last_sync_error", "")
    current_page_token = ensure_drive_page_token(state_store, drive_changes_client)
    processed_files = 0
    queued_threads = 0

    while True:
        page = drive_changes_client.list_changes(current_page_token)
        candidates = DriveChangesClient.collect_shared_google_doc_candidates(page.changes)
        gate_cache: dict[str, bool] = {}
        parent_fetch_cache: dict[str, list[str]] = {}

        for file_id, file_dict in candidates:
            if not file_passes_monitored_folder_gate(
                config=config,
                file_id=file_id,
                file_dict=file_dict,
                drive_changes_client=drive_changes_client,
                gate_cache=gate_cache,
                parent_fetch_cache=parent_fetch_cache,
            ):
                if config.runtime.log_thread_diagnostics:
                    print(
                        "[changes-sync] "
                        f"skip file_id={file_id} reason=outside_monitored_folder"
                    )
                continue

            result = enqueue_thread_reply_jobs_for_document(
                file_id=file_id,
                config=config,
                drive_client=drive_comments_client,
                state_store=state_store,
                drive_changes_client=drive_changes_client,
            )
            processed_files += 1
            queued_threads += result.queued_threads

        if page.next_page_token:
            current_page_token = page.next_page_token
            state_store.set_drive_page_token(current_page_token)
            continue
        if page.new_start_page_token:
            state_store.set_drive_page_token(page.new_start_page_token)
        break

    if config.runtime.log_thread_diagnostics:
        print(
            "[changes-sync] "
            f"processed_files={processed_files} queued_threads={queued_threads}"
        )
    state_store.set_kv("drive.last_sync_processed_files", str(processed_files))
    state_store.set_kv("drive.last_sync_replied_threads", str(queued_threads))
    state_store.set_kv("drive.last_sync_completed_ms", str(int(time.time() * 1000)))
    return processed_files, queued_threads


def run_changes_worker_loop(
    config: AppConfig,
    state_store: StateStore,
    drive_changes_client: DriveChangesClient,
    docs_client: DocsClient,
    drive_comments_client: DriveCommentsClient,
    llm_client: LlmClient,
) -> None:
    if config.discovery.full_resync_on_startup:
        state_store.enqueue_job("drive.sync", {"source": "startup"})

    poll_sleep = max(0.2, float(config.discovery.queue_poll_interval_seconds))
    max_parallel = max(1, int(config.discovery.max_parallel_thread_jobs))
    wake_socket = None
    if config.discovery.enable_wake_signal:
        host = config.discovery.wake_signal_host.strip() or "127.0.0.1"
        port = int(config.discovery.wake_signal_port)
        try:
            wake_socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            wake_socket.bind((host, port))
            wake_socket.settimeout(poll_sleep)
        except Exception as exc:
            wake_socket = None
            print(
                "[warn] "
                f"failed to bind wake socket host={host} port={port}; "
                f"falling back to polling only: {exc}"
            )
    print(
        "[startup] "
        f"changes_worker_queue_poll_seconds={poll_sleep} "
        f"max_parallel_thread_jobs={max_parallel} "
        f"wake_signal={bool(wake_socket)}"
    )
    try:
        with ThreadPoolExecutor(max_workers=max_parallel) as executor:
            inflight: dict[Future[bool], tuple[int, int]] = {}
            while True:
                maybe_renew_watch_channel(config, state_store, drive_changes_client)

                completed: list[Future[bool]] = [f for f in inflight if f.done()]
                for future in completed:
                    job_id, attempts = inflight.pop(future)
                    try:
                        _ = future.result()
                        state_store.complete_job(job_id)
                    except Exception as exc:
                        backoff = min(60, 2 * max(1, attempts))
                        safe_error = redact_with_config(str(exc), config)
                        state_store.fail_job(
                            job_id, safe_error, retry_delay_seconds=backoff
                        )
                        print(
                            "[warn] "
                            f"thread reply failed job_id={job_id} attempts={attempts} "
                            f"error={safe_error}"
                        )

                # Priority path: always handle drive.sync jobs first.
                sync_job = state_store.claim_next_job(job_type="drive.sync")
                if sync_job:
                    try:
                        run_drive_changes_sync(
                            config=config,
                            state_store=state_store,
                            drive_changes_client=drive_changes_client,
                            drive_comments_client=drive_comments_client,
                        )
                        state_store.complete_job(sync_job.job_id)
                    except Exception as exc:
                        backoff = min(60, 2 * max(1, sync_job.attempts))
                        safe_error = redact_with_config(str(exc), config)
                        state_store.set_kv("drive.last_sync_error", safe_error)
                        state_store.fail_job(
                            sync_job.job_id, safe_error, retry_delay_seconds=backoff
                        )
                        print(
                            "[warn] "
                            f"changes worker failed job_id={sync_job.job_id} "
                            f"attempts={sync_job.attempts} error={safe_error}"
                        )
                    continue

                if len(inflight) < max_parallel:
                    job = state_store.claim_next_job()
                else:
                    job = None
                if job:
                    if job.job_type != "thread.reply":
                        state_store.complete_job(job.job_id)
                        continue

                    payload = job.payload
                    raw_ack_reply_id = payload.get("ack_reply_id")
                    ack_reply_id = str(raw_ack_reply_id) if raw_ack_reply_id else None
                    future = executor.submit(
                        process_single_thread_reply_job,
                        file_id=str(payload.get("file_id", "")),
                        thread_id=str(payload.get("thread_id", "")),
                        expected_thread_modified_time=str(
                            payload.get("thread_modified_time", "")
                        ),
                        trigger_message_id=str(payload.get("trigger_message_id", "")),
                        ack_reply_id=ack_reply_id,
                        config=config,
                        docs_client=docs_client,
                        drive_client=drive_comments_client,
                        llm_client=llm_client,
                        state_store=state_store,
                    )
                    inflight[future] = (job.job_id, job.attempts)
                    continue

                # Nothing actionable now; block for wake signal or poll timeout.
                if wake_socket is None:
                    time.sleep(poll_sleep)
                    continue
                try:
                    _data, _addr = wake_socket.recvfrom(1024)
                except socket.timeout:
                    pass
                except Exception as exc:
                    print(f"[warn] wake socket recv failed: {exc}")
                    time.sleep(poll_sleep)
    finally:
        if wake_socket is not None:
            wake_socket.close()
