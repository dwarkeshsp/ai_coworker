from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from src.config import AppConfig
from src.domain.comment_mapper import map_comments_to_threads
from src.domain.models import CommentThread, DocContext
from src.google.docs_client import DocsClient
from src.google.drive_changes import DriveChangesClient
from src.google.drive_comments import DriveCommentsClient
from src.google.drive_folder_gate import file_passes_monitored_folder_gate
from src.llm.client import LlmClient
from src.storage.state import StateStore


@dataclass
class ThreadJobEnqueueResult:
    file_id: str
    queued_threads: int
    skipped_threads: int


def _contains_trigger_mention(thread: CommentThread, bot_email: str) -> bool:
    if not bot_email.strip():
        return False
    normalized = bot_email.strip().lower()
    mention_set = {email.strip().lower() for email in thread.mention_emails}
    return normalized in mention_set


def _text_has_explicit_bot_mention(text: str, bot_email: str) -> bool:
    if not bot_email.strip():
        return False
    normalized = bot_email.strip().lower()
    lowered = (text or "").lower()
    return normalized in lowered or f"@{normalized}" in lowered


def _latest_message_has_explicit_mention(thread: CommentThread, bot_email: str) -> bool:
    if not thread.messages:
        return False
    return _text_has_explicit_bot_mention(thread.messages[-1].plain_text, bot_email)


def _evaluate_thread(
    file_id: str,
    thread: CommentThread,
    state_store: StateStore,
    bot_display_name: str,
    bot_email: str,
) -> tuple[bool, str]:
    if thread.resolved:
        return False, "resolved"
    if not thread.messages:
        return False, "empty_thread"

    last_message = thread.messages[-1]
    if not _contains_trigger_mention(thread, bot_email):
        return False, "missing_mention"
    if not _latest_message_has_explicit_mention(thread, bot_email):
        return False, "latest_message_missing_explicit_mention"

    previous_modified = state_store.get_last_modified(file_id, thread.thread_id)
    if previous_modified and previous_modified == thread.modified_time:
        return False, "already_processed_same_modified_time"

    last_bot_reply_id = state_store.get_last_bot_reply_id(file_id, thread.thread_id)
    if last_bot_reply_id and last_message.message_id == last_bot_reply_id:
        return False, "latest_message_is_last_bot_reply"

    if (
        bot_display_name
        and last_message.author_display_name.strip().lower()
        == bot_display_name.strip().lower()
    ):
        return False, "latest_message_matches_bot_display_name"

    return True, "triggered"


def _split_reply(text: str, max_chars: int) -> list[str]:
    clean = text.strip()
    if len(clean) <= max_chars:
        return [clean]

    chunks: list[str] = []
    paragraphs = [p for p in clean.split("\n\n") if p.strip()]
    current = ""
    for paragraph in paragraphs:
        candidate = paragraph if not current else f"{current}\n\n{paragraph}"
        if len(candidate) <= max_chars:
            current = candidate
            continue
        if current:
            chunks.append(current)
            current = ""
        if len(paragraph) <= max_chars:
            current = paragraph
            continue

        # Long paragraph: split by sentence first to avoid clipped endings.
        sentences = [
            s.strip()
            for s in re.split(r"(?<=[\.\?\!])\s+", paragraph.strip())
            if s.strip()
        ]
        sentence_buffer = ""
        for sentence in sentences:
            sentence_candidate = (
                sentence if not sentence_buffer else f"{sentence_buffer} {sentence}"
            )
            if len(sentence_candidate) <= max_chars:
                sentence_buffer = sentence_candidate
                continue
            if sentence_buffer:
                chunks.append(sentence_buffer)
                sentence_buffer = ""
            if len(sentence) <= max_chars:
                sentence_buffer = sentence
                continue
            # Extremely long sentence fallback.
            start = 0
            while start < len(sentence):
                end = min(start + max_chars, len(sentence))
                piece = sentence[start:end]
                if end < len(sentence):
                    split_at = piece.rfind(" ")
                    if split_at > max_chars // 3:
                        end = start + split_at
                        piece = sentence[start:end]
                chunks.append(piece.strip())
                start = end
        if sentence_buffer:
            current = sentence_buffer
    if current:
        chunks.append(current)
    return [c for c in chunks if c.strip()]


def _create_or_update_reply(
    drive_client: DriveCommentsClient,
    file_id: str,
    thread_id: str,
    ack_reply_id: str | None,
    content: str,
) -> str | None:
    _ = ack_reply_id
    payload = drive_client.create_reply(
        file_id=file_id,
        comment_id=thread_id,
        content=content,
    )
    return payload.get("id")


def _publish_reply_chunks(
    drive_client: DriveCommentsClient,
    file_id: str,
    thread_id: str,
    chunks: list[str],
    ack_reply_id: str | None,
) -> str | None:
    if not chunks:
        return ack_reply_id

    last_reply_id = ack_reply_id
    for idx, chunk in enumerate(chunks):
        body = chunk
        if len(chunks) > 1:
            body = f"(Part {idx + 1}/{len(chunks)})\n{chunk}"
        reply_payload = drive_client.create_reply(
            file_id=file_id,
            comment_id=thread_id,
            content=body,
        )
        last_reply_id = reply_payload.get("id") or last_reply_id
    return last_reply_id


def _context_for_prompt(
    file_id: str,
    target_thread: CommentThread,
    all_active_threads: list[CommentThread],
    document_markdown: str,
    style_guide_text: str,
) -> DocContext:
    # Keep target thread first for stronger local relevance.
    ordered_threads = [target_thread] + [
        thread
        for thread in all_active_threads
        if thread.thread_id != target_thread.thread_id
    ]
    return DocContext(
        file_id=file_id,
        document_markdown=document_markdown,
        style_guide_text=style_guide_text,
        active_threads=ordered_threads,
    )


def _style_guide_for_mode(raw_style: str, mode: str) -> str:
    normalized = (mode or "disabled").strip().lower()
    if normalized == "disabled":
        return ""
    if normalized == "full":
        return raw_style
    # Minimal voice/tone mode, intentionally excluding strict brevity/format rules.
    if normalized == "voice":
        voice_lines: list[str] = []
        capture = False
        for line in raw_style.splitlines():
            stripped = line.strip()
            if stripped.lower().startswith("voice & style"):
                capture = True
                continue
            if stripped.lower().startswith("response format"):
                break
            if capture and stripped:
                voice_lines.append(stripped)
        if voice_lines:
            return "Voice & Style\n" + "\n".join(voice_lines)
    return ""


def _safe_trace_filename_part(value: str, max_len: int = 96) -> str:
    out = "".join(c if c.isalnum() or c in "-_" else "_" for c in value)
    return out[:max_len] if len(out) > max_len else out


def _emit_llm_pipeline_trace_if_enabled(
    config: AppConfig,
    file_id: str,
    thread_id: str,
    llm_client: LlmClient,
) -> None:
    if not config.runtime.llm_pipeline_trace:
        return
    trace = llm_client.get_last_pipeline_trace()
    if not trace:
        return
    payload = {"file_id": file_id, "thread_id": thread_id, "trace": trace}
    trace_dir = (config.runtime.llm_pipeline_trace_dir or "").strip()
    if trace_dir:
        out_dir = Path(trace_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        fname = f"{ts}_{_safe_trace_filename_part(file_id)}_{_safe_trace_filename_part(thread_id)}.json"
        out_path = out_dir / fname
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[llm-trace] path={out_path}", flush=True)
    else:
        print("[llm-trace] " + json.dumps(payload, ensure_ascii=False), flush=True)


def _load_style_guide_text(config: AppConfig, docs_client: DocsClient) -> str:
    style_guide_raw = ""
    if config.style_guide_doc_id:
        style_guide_raw = docs_client.get_document_markdown(config.style_guide_doc_id)
    elif config.style_guide_file_path:
        style_path = Path(config.style_guide_file_path)
        if style_path.exists():
            style_guide_raw = style_path.read_text(encoding="utf-8")
    return _style_guide_for_mode(style_guide_raw, config.runtime.style_guide_mode)


def _find_thread_by_id(threads: list[CommentThread], thread_id: str) -> CommentThread | None:
    for thread in threads:
        if thread.thread_id == thread_id:
            return thread
    return None


def enqueue_thread_reply_jobs_for_document(
    file_id: str,
    config: AppConfig,
    drive_client: DriveCommentsClient,
    state_store: StateStore,
    drive_changes_client: DriveChangesClient | None = None,
) -> ThreadJobEnqueueResult:
    if config.discovery.monitored_folder_id.strip() and drive_changes_client is not None:
        if not file_passes_monitored_folder_gate(
            config=config,
            file_id=file_id,
            file_dict=None,
            drive_changes_client=drive_changes_client,
            gate_cache={},
            parent_fetch_cache={},
        ):
            if config.runtime.log_thread_diagnostics:
                print(
                    "[thread-enqueue] "
                    f"file_id={file_id} decision=skip reason=outside_monitored_folder"
                )
            return ThreadJobEnqueueResult(
                file_id=file_id, queued_threads=0, skipped_threads=0
            )

    comments_payload = drive_client.list_comments(file_id)
    threads = map_comments_to_threads(
        comments_payload,
        bot_display_name=config.bot_display_name,
        include_only_unresolved=config.runtime.include_only_active_threads,
    )

    queued = 0
    skipped = 0
    for thread in threads:
        should_reply, reason = _evaluate_thread(
            file_id=file_id,
            thread=thread,
            state_store=state_store,
            bot_display_name=config.bot_display_name,
            bot_email=config.bot_email,
        )
        if config.runtime.log_thread_diagnostics:
            print(
                "[thread-enqueue] "
                f"file_id={file_id} thread_id={thread.thread_id} "
                f"decision={'enqueue' if should_reply else 'skip'} reason={reason}"
            )
        if not should_reply:
            skipped += 1
            continue

        trigger_message_id = thread.messages[-1].message_id
        ack_reply_id = None
        if config.runtime.send_ack_reply:
            ack_text = (
                config.runtime.ack_reply_text.strip()
                or "Got it — I am reviewing the document and will reply shortly."
            )
            ack_payload = drive_client.create_reply(
                file_id=file_id,
                comment_id=thread.thread_id,
                content=ack_text,
            )
            ack_reply_id = ack_payload.get("id")

        dedupe_key = f"thread-reply:{file_id}:{thread.thread_id}:{thread.modified_time}"
        job_id = state_store.enqueue_unique_job(
            dedupe_key=dedupe_key,
            job_type="thread.reply",
            payload={
                "file_id": file_id,
                "thread_id": thread.thread_id,
                "thread_modified_time": thread.modified_time,
                "trigger_message_id": trigger_message_id,
                "ack_reply_id": ack_reply_id,
            },
        )
        if job_id is None:
            skipped += 1
            if config.runtime.log_thread_diagnostics:
                print(
                    "[thread-enqueue] "
                    f"file_id={file_id} thread_id={thread.thread_id} dedupe=hit"
                )
            continue
        queued += 1

    return ThreadJobEnqueueResult(
        file_id=file_id,
        queued_threads=queued,
        skipped_threads=skipped,
    )


def process_single_thread_reply_job(
    file_id: str,
    thread_id: str,
    expected_thread_modified_time: str,
    trigger_message_id: str,
    ack_reply_id: str | None,
    config: AppConfig,
    docs_client: DocsClient,
    drive_client: DriveCommentsClient,
    llm_client: LlmClient,
    state_store: StateStore,
) -> bool:
    comments_payload = drive_client.list_comments(file_id)
    threads = map_comments_to_threads(
        comments_payload,
        bot_display_name=config.bot_display_name,
        include_only_unresolved=config.runtime.include_only_active_threads,
    )
    thread = _find_thread_by_id(threads, thread_id)
    if not thread:
        return False

    if thread.resolved or not thread.messages:
        should_reply = False
        reason = "resolved_or_empty"
    else:
        trigger_message = next(
            (msg for msg in thread.messages if msg.message_id == trigger_message_id),
            None,
        )
        if trigger_message is None:
            should_reply = False
            reason = "trigger_message_missing"
        elif trigger_message.role != "user":
            should_reply = False
            reason = "trigger_message_not_user"
        elif not _contains_trigger_mention(thread, config.bot_email):
            should_reply = False
            reason = "missing_mention"
        elif not _text_has_explicit_bot_mention(
            trigger_message.plain_text, config.bot_email
        ):
            should_reply = False
            reason = "trigger_message_missing_explicit_mention"
        else:
            previous_modified = state_store.get_last_modified(file_id, thread.thread_id)
            if previous_modified and previous_modified == thread.modified_time:
                should_reply = False
                reason = "already_processed_same_modified_time"
            else:
                should_reply = True
                reason = "triggered"

    if expected_thread_modified_time and thread.modified_time < expected_thread_modified_time:
        should_reply = False
        reason = "thread_older_than_enqueue"
    if config.runtime.log_thread_diagnostics:
        print(
            "[thread-process] "
            f"file_id={file_id} thread_id={thread.thread_id} "
            f"decision={'reply' if should_reply else 'skip'} reason={reason}"
        )
    if not should_reply:
        if ack_reply_id:
            skip_text = (
                "I could not complete this request from the queued trigger. "
                "Please @mention me again in your latest comment."
            )
            last_reply_id = _create_or_update_reply(
                drive_client=drive_client,
                file_id=file_id,
                thread_id=thread.thread_id,
                ack_reply_id=ack_reply_id,
                content=skip_text,
            )
            state_store.upsert_thread(
                file_id=file_id,
                thread_id=thread.thread_id,
                last_modified_time=thread.modified_time,
                last_bot_reply_id=last_reply_id,
            )
        return False

    document_markdown = docs_client.get_document_markdown(file_id)
    style_guide_text = _load_style_guide_text(config, docs_client)
    latest_user_message = next(
        (
            msg.plain_text
            for msg in thread.messages
            if msg.message_id == trigger_message_id
        ),
        thread.messages[-1].plain_text,
    )
    context = _context_for_prompt(
        file_id=file_id,
        target_thread=thread,
        all_active_threads=threads,
        document_markdown=document_markdown,
        style_guide_text=style_guide_text,
    )

    try:
        llm_reply = llm_client.generate_reply(latest_user_message, context)
        _emit_llm_pipeline_trace_if_enabled(
            config=config,
            file_id=file_id,
            thread_id=thread.thread_id,
            llm_client=llm_client,
        )
    except Exception as exc:
        error_text = (
            "I ran into an error while processing this request. "
            "Please try again in a moment."
        )
        last_reply_id = _create_or_update_reply(
            drive_client=drive_client,
            file_id=file_id,
            thread_id=thread.thread_id,
            ack_reply_id=ack_reply_id,
            content=error_text,
        )
        state_store.upsert_thread(
            file_id=file_id,
            thread_id=thread.thread_id,
            last_modified_time=thread.modified_time,
            last_bot_reply_id=last_reply_id,
        )
        raise RuntimeError(
            f"llm generation failed for thread {thread.thread_id}: {exc}"
        ) from exc

    llm_debug = llm_client.get_last_debug()
    if config.runtime.log_thread_diagnostics:
        print(
            "[llm] "
            f"file_id={file_id} thread_id={thread.thread_id} "
            f"response_chars={llm_debug.get('response_chars', 0)} "
            f"response_urls={llm_debug.get('response_url_count', 0)} "
            f"provider={llm_debug.get('provider', '')} "
            f"model={llm_debug.get('model', '')} "
            f"grounding={llm_debug.get('grounding', '')} "
            f"search_hits={llm_debug.get('search_hit_count', 0)} "
            f"doc_sum_src={llm_debug.get('doc_search_summary_source', '')} "
            f"doc_sum_cache={llm_debug.get('doc_search_summary_cache_hit', False)}"
        )

    if not llm_reply:
        empty_text = (
            "I could not generate a useful response this time. "
            "Please try again."
        )
        last_reply_id = _create_or_update_reply(
            drive_client=drive_client,
            file_id=file_id,
            thread_id=thread.thread_id,
            ack_reply_id=ack_reply_id,
            content=empty_text,
        )
        state_store.upsert_thread(
            file_id=file_id,
            thread_id=thread.thread_id,
            last_modified_time=thread.modified_time,
            last_bot_reply_id=last_reply_id,
        )
        return False

    chunks = _split_reply(llm_reply, config.runtime.max_reply_chars)
    if config.runtime.log_thread_diagnostics:
        print(
            "[reply] "
            f"file_id={file_id} thread_id={thread.thread_id} "
            f"parts={len(chunks)} max_reply_chars={config.runtime.max_reply_chars}"
        )
    last_reply_id = _publish_reply_chunks(
        drive_client=drive_client,
        file_id=file_id,
        thread_id=thread.thread_id,
        chunks=chunks,
        ack_reply_id=ack_reply_id,
    )

    state_store.upsert_thread(
        file_id=file_id,
        thread_id=thread.thread_id,
        last_modified_time=thread.modified_time,
        last_bot_reply_id=last_reply_id,
    )
    return True

