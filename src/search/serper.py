"""Serper.dev Google Search API (https://serper.dev)."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

SERPER_SEARCH_URL = "https://google.serper.dev/search"


@dataclass(frozen=True)
class SearchHit:
    title: str
    link: str
    snippet: str


def search(
    query: str,
    *,
    api_key: str,
    num: int = 5,
    timeout_seconds: float = 30.0,
) -> list[SearchHit]:
    """Run a single Google search via Serper."""
    q = (query or "").strip()
    if not q:
        return []
    if not api_key.strip():
        raise ValueError("Serper API key is empty")

    n = min(max(1, num), 100)
    headers = {"X-API-KEY": api_key.strip(), "Content-Type": "application/json"}
    payload = {"q": q, "num": n}

    with httpx.Client(timeout=timeout_seconds) as client:
        response = client.post(SERPER_SEARCH_URL, headers=headers, json=payload)
        response.raise_for_status()
        data = response.json()

    organic = data.get("organic") or []
    out: list[SearchHit] = []
    for item in organic:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        link = str(item.get("link") or "").strip()
        snippet = str(item.get("snippet") or "").strip()
        if not link:
            continue
        out.append(SearchHit(title=title or link, link=link, snippet=snippet))
    return out


def dedupe_hits_by_url(hits: list[SearchHit]) -> list[SearchHit]:
    seen: set[str] = set()
    unique: list[SearchHit] = []
    for h in hits:
        if h.link in seen:
            continue
        seen.add(h.link)
        unique.append(h)
    return unique
