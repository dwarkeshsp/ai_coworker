from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any

import httpx

from src.config import LlmConfig
from src.domain.models import DocContext
from src.search.serper import SearchHit, dedupe_hits_by_url, search as serper_search
from src.storage.state import StateStore

_DOC_SEARCH_SUMMARY_KV_PREFIX = "doc_search_summary_v1:"


class LlmClient:
    """Gemini replies grounded on Serper Google Search results (no Gemini web_search tool)."""

    def __init__(
        self,
        config: LlmConfig,
        gemini_api_key: str = "",
        serper_api_key: str = "",
        state_store: StateStore | None = None,
        *,
        llm_pipeline_trace: bool = False,
        llm_pipeline_trace_max_text_chars: int = 4000,
    ) -> None:
        self._config = config
        self._gemini_api_key = gemini_api_key
        self._serper_key = serper_api_key
        self._state_store = state_store
        self._last_debug: dict[str, Any] = {}
        self._llm_pipeline_trace = llm_pipeline_trace
        self._llm_pipeline_trace_max_text_chars = max(256, llm_pipeline_trace_max_text_chars)
        self._last_pipeline_trace: dict[str, Any] = {}

        if not self._gemini_api_key:
            raise ValueError(
                "GEMINI_API_KEY (or GOOGLE_API_KEY) is required for the Gemini API."
            )
        if not self._serper_key:
            raise ValueError(
                "Serper is required for web grounding: set SERPER_API_KEY in the environment."
            )

    def generate_reply(self, user_message: str, context: DocContext) -> str:
        self._doc_search_summary_cache_hit = False
        self._doc_search_summary_source = ""
        self._last_pipeline_trace = {}
        trace: dict[str, Any] | None = {} if self._llm_pipeline_trace else None

        now_utc = datetime.now(timezone.utc)
        now_local = now_utc.astimezone()
        current_time_context = (
            "Current date/time context (authoritative):\n"
            f"- UTC: {now_utc.isoformat()}\n"
            f"- Local: {now_local.isoformat()} ({now_local.tzname()})\n"
        )

        style_guide = (context.style_guide_text or "").strip() or "No style guide provided."
        target_thread = context.active_threads[0] if context.active_threads else None
        current_highlight = target_thread.anchor_quote if target_thread else ""

        all_threads_json = json.dumps(
            [
                {
                    "thread_id": thread.thread_id,
                    "anchor_quote": thread.anchor_quote,
                    "messages": [
                        {
                            "author_display_name": message.author_display_name,
                            "role": message.role,
                            "plain_text": message.plain_text,
                            "created_time": message.created_time,
                        }
                        for message in thread.messages
                    ],
                }
                for thread in context.active_threads
            ],
            ensure_ascii=True,
        )

        doc_search_summary = self._doc_search_summary_for_queries(context)
        if trace is not None:
            trace["doc_search_summary"] = {
                "source": self._doc_search_summary_source,
                "cache_hit": self._doc_search_summary_cache_hit,
                "text": self._truncate_for_trace(doc_search_summary),
            }

        # --- Stage 1: search queries (Gemini, no tools) ---
        query_gen_user = (
            f"{current_time_context}\n\n"
            "DOCUMENT_SUMMARY_FOR_SEARCH:\n"
            f"{doc_search_summary}\n\n"
            "CURRENT_HIGHLIGHTED_TEXT:\n"
            f"{current_highlight}\n\n"
            "CURRENT_COMMENT_QUERY:\n"
            f"{user_message}\n\n"
            "COMMENT_THREADS_SUMMARY_JSON:\n"
            f"{all_threads_json[:12000]}\n"
        )
        query_gen_system = (
            "You propose web search queries to help answer the user's comment in a Google Doc. "
            "Output a single JSON object only, no markdown fences, no other text. "
            'Schema: {"queries": ["query1", "query2"]} with 1 to '
            f"{self._config.max_search_queries} short search strings. "
            "Use an empty list if the question needs no external web information "
            "(e.g. only about text already in the thread). "
            "Queries must be plain text suitable for Google Search."
        )
        q_data = self._call_gemini_generate_content(
            system_text=query_gen_system,
            user_text=query_gen_user,
            max_output_tokens=self._config.query_gen_max_output_tokens,
            include_thinking_config=False,
            include_tools=False,
        )
        q_text = self._extract_text_output(q_data).strip()
        queries = self._parse_search_queries(q_text)
        if trace is not None:
            trace["query_generation"] = {
                "raw_model_text": self._truncate_for_trace(q_text),
                "parsed_queries": list(queries),
            }

        # --- Stage 2: Serper Google Search API ---
        all_hits: list[SearchHit] = []
        search_errors: list[str] = []
        per_query_trace: list[dict[str, Any]] = []
        for q in queries:
            row: dict[str, Any] = {"query": q, "error": None, "hits": []}
            try:
                hits = serper_search(
                    q,
                    api_key=self._serper_key,
                    num=self._config.serper_results_per_query,
                )
                all_hits.extend(hits)
                row["hits"] = [
                    {"title": h.title, "link": h.link, "snippet": h.snippet}
                    for h in hits
                ]
            except Exception as exc:
                err = f"{q!r}: {exc}"
                search_errors.append(err)
                row["error"] = str(exc)
            if trace is not None:
                per_query_trace.append(row)

        unique_hits = dedupe_hits_by_url(all_hits)[: self._config.max_grounding_hits]
        verified_block = self._format_verified_block(unique_hits)
        if trace is not None:
            trace["serper"] = {
                "per_query": per_query_trace,
                "deduped_hits_for_prompt": [
                    {"title": h.title, "link": h.link, "snippet": h.snippet}
                    for h in unique_hits
                ],
                "search_errors": list(search_errors),
            }
            trace["verified_block"] = self._truncate_for_trace(verified_block)

        final_system = (
            "You are a research assistant operating in a Google Doc comment thread. "
            "Be concise; plain text only, no markdown. "
            "When you cite external facts or link to sources, you MUST only use URLs listed under "
            "VERIFIED_WEB_RESULTS below. Do not invent, guess, or fabricate URLs. "
            "If VERIFIED_WEB_RESULTS is empty, answer from the document and thread only and do not add web links. "
            "Be a thought partner: push back when useful, stay concrete."
        )
        user_text = (
            f"{current_time_context}\n\n"
            "STYLE_GUIDE:\n"
            f"{style_guide[:12000]}\n\n"
            "FULL_DOCUMENT_MARKDOWN:\n"
            f"{context.document_markdown}\n\n"
            "ALL_ACTIVE_COMMENT_THREADS:\n"
            f"{all_threads_json}\n\n"
            "CURRENT_HIGHLIGHTED_TEXT:\n"
            f"{current_highlight}\n\n"
            f"{verified_block}\n\n"
            "CURRENT_COMMENT_QUERY:\n"
            f"{user_message}"
        )

        data = self._call_gemini_generate_content(
            system_text=final_system,
            user_text=user_text,
            max_output_tokens=self._config.max_output_tokens,
            include_thinking_config=True,
            include_tools=False,
        )
        reply_text = self._extract_text_output(data).strip()
        self._last_debug = {
            "provider": "gemini",
            "model": self._config.model,
            "grounding": "serper",
            "search_queries": queries,
            "search_hit_count": len(unique_hits),
            "search_errors": search_errors,
            "response_chars": len(reply_text),
            "response_url_count": len(self._extract_urls(reply_text)),
            "asked_for_sources": self._asks_for_sources(user_message),
            "doc_search_summary_chars": len(doc_search_summary),
            "doc_search_summary_cache_hit": self._doc_search_summary_cache_hit,
            "doc_search_summary_source": self._doc_search_summary_source,
        }
        if trace is not None:
            trace["final"] = {
                "model": self._config.model,
                "reply_full_length": len(reply_text),
                "reply_text": self._truncate_for_trace(reply_text),
                "urls_in_reply": self._extract_urls(reply_text),
            }
            self._last_pipeline_trace = trace
        return reply_text

    def _doc_search_summary_kv_key(self, file_id: str) -> str:
        return f"{_DOC_SEARCH_SUMMARY_KV_PREFIX}{file_id}"

    def _try_load_cached_doc_search_summary(
        self, file_id: str, doc_hash: str
    ) -> str | None:
        if not self._state_store or not file_id:
            return None
        raw = self._state_store.get_kv(self._doc_search_summary_kv_key(file_id))
        if not raw:
            return None
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return None
        if data.get("h") != doc_hash:
            return None
        text = data.get("t")
        return text if isinstance(text, str) else None

    def _save_cached_doc_search_summary(
        self, file_id: str, doc_hash: str, text: str
    ) -> None:
        if not self._state_store or not file_id:
            return
        self._state_store.set_kv(
            self._doc_search_summary_kv_key(file_id),
            json.dumps({"h": doc_hash, "t": text}, ensure_ascii=False),
        )

    def _doc_search_summary_for_queries(self, context: DocContext) -> str:
        """Summarize document for search-query planning; cache by file_id + content hash."""
        md = context.document_markdown or ""
        cfg = self._config
        stripped = md.strip()
        if not stripped:
            self._doc_search_summary_source = "empty"
            return "(The document body is empty.)"

        if not cfg.doc_search_summary_enabled:
            self._doc_search_summary_source = "disabled"
            return stripped[: cfg.doc_search_summary_max_input_chars]

        doc_hash = hashlib.sha256(md.encode("utf-8")).hexdigest()
        file_id = (context.file_id or "").strip()

        cached = self._try_load_cached_doc_search_summary(file_id, doc_hash)
        if cached is not None:
            self._doc_search_summary_cache_hit = True
            self._doc_search_summary_source = "cache"
            return cached

        if len(stripped) <= cfg.doc_search_summary_short_circuit_max_chars:
            self._doc_search_summary_source = "short_circuit"
            self._save_cached_doc_search_summary(file_id, doc_hash, stripped)
            return stripped

        self._doc_search_summary_source = "llm"
        excerpt = md[: cfg.doc_search_summary_max_input_chars]
        system = (
            "You summarize Google Doc body text so a planner can propose web search queries later. "
            "Output plain text only (short bullets or short paragraphs). Cover: main topics, key entities "
            "(names, products, organizations, dates, figures), and claims someone might verify online. "
            "Do not invent facts beyond the document. No preamble."
        )
        user = f"DOCUMENT MARKDOWN (may be truncated):\n\n{excerpt}"
        data = self._call_gemini_generate_content(
            system_text=system,
            user_text=user,
            max_output_tokens=cfg.doc_search_summary_max_output_tokens,
            include_thinking_config=False,
            include_tools=False,
        )
        text = self._extract_text_output(data).strip()
        if not text:
            text = stripped[:4000]
        self._save_cached_doc_search_summary(file_id, doc_hash, text)
        return text

    def _format_verified_block(self, hits: list[SearchHit]) -> str:
        if not hits:
            return (
                "VERIFIED_WEB_RESULTS:\n"
                "(No web results were retrieved. Answer using only the document and thread context; "
                "do not invent URLs.)"
            )
        lines = ["VERIFIED_WEB_RESULTS:", "(Cite only these URLs when linking to external sources.)"]
        for i, h in enumerate(hits, start=1):
            lines.append(f"{i}. {h.title}")
            lines.append(f"   URL: {h.link}")
            lines.append(f"   Snippet: {h.snippet[:500]}")
        return "\n".join(lines)

    def _parse_search_queries(self, raw: str) -> list[str]:
        text = raw.strip()
        if text.startswith("```"):
            text = re.sub(r"^```(?:json)?\s*", "", text)
            text = re.sub(r"\s*```\s*$", "", text)
        try:
            data = json.loads(text)
            qs = data.get("queries")
            if isinstance(qs, list):
                out = [str(q).strip() for q in qs if str(q).strip()]
                return out[: self._config.max_search_queries]
        except json.JSONDecodeError:
            pass

        loose = self._parse_search_queries_loose(text)
        if loose:
            return loose[: self._config.max_search_queries]

        # Do not treat a truncated JSON line as a literal search query.
        if text.lstrip().startswith("{"):
            return []

        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        return lines[: self._config.max_search_queries]

    def _parse_search_queries_loose(self, text: str) -> list[str]:
        """If JSON is truncated mid-stream, pull complete string literals from the queries array."""
        m = re.search(r'["\']queries["\']\s*:\s*\[', text, re.IGNORECASE | re.DOTALL)
        if not m:
            return []
        chunk = text[m.end() :]
        rb = chunk.find("]")
        if rb != -1:
            chunk = chunk[:rb]
        out: list[str] = []
        n = self._config.max_search_queries
        for match in re.finditer(r'"((?:\\.|[^"\\])*)"', chunk):
            if len(out) >= n:
                break
            try:
                q = json.loads(match.group(0))
            except json.JSONDecodeError:
                continue
            if isinstance(q, str) and q.strip():
                out.append(q.strip())
        return out

    def _call_gemini_generate_content(
        self,
        *,
        system_text: str,
        user_text: str,
        max_output_tokens: int,
        include_thinking_config: bool,
        include_tools: bool,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "system_instruction": {"parts": [{"text": system_text}]},
            "contents": [{"role": "user", "parts": [{"text": user_text}]}],
            "generationConfig": {
                "temperature": self._config.temperature,
                "maxOutputTokens": max_output_tokens,
            },
        }
        if include_thinking_config:
            thinking_level = (self._config.thinking_level or "").strip().lower()
            if thinking_level:
                payload["generationConfig"]["thinkingConfig"] = {
                    "thinkingLevel": thinking_level
                }
        if include_tools:
            payload["tools"] = [{"google_search": {}}]

        with httpx.Client(timeout=120.0) as client:
            response = client.post(
                (
                    f"{self._config.api_base.rstrip('/')}/models/"
                    f"{self._config.model}:generateContent"
                ),
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": self._gemini_api_key,
                },
                json=payload,
            )
            response.raise_for_status()
            return response.json()

    def _extract_text_output(self, data: dict[str, Any]) -> str:
        parts: list[str] = []
        for candidate in data.get("candidates", []):
            for part in candidate.get("content", {}).get("parts", []):
                maybe_text = part.get("text")
                if maybe_text:
                    parts.append(maybe_text)
        return "\n".join(parts).strip()

    def _extract_urls(self, text: str) -> list[str]:
        urls: list[str] = []
        for raw in text.split():
            token = raw.strip("()[]{}<>,.;'\"")
            if token.startswith("http://") or token.startswith("https://"):
                urls.append(token)
        seen: set[str] = set()
        deduped: list[str] = []
        for url in urls:
            if url not in seen:
                seen.add(url)
                deduped.append(url)
        return deduped

    def _asks_for_sources(self, user_message: str) -> bool:
        message_lower = (user_message or "").lower()
        return any(
            phrase in message_lower
            for phrase in (
                "find this source",
                "source",
                "links",
                "link please",
                "cite",
                "citation",
                "reference",
                "where is this from",
                "prove",
            )
        )

    def get_last_debug(self) -> dict[str, Any]:
        return dict(self._last_debug)

    def get_last_pipeline_trace(self) -> dict[str, Any]:
        return dict(self._last_pipeline_trace)

    def _truncate_for_trace(self, text: str) -> str:
        m = self._llm_pipeline_trace_max_text_chars
        if len(text) <= m:
            return text
        head = m // 2
        tail = max(0, m - head - 40)
        return text[:head] + "\n... [truncated] ...\n" + text[-tail:]
