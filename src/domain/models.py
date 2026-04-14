from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Literal

MessageRole = Literal["user", "assistant"]


@dataclass
class ThreadMessage:
    message_id: str
    author_display_name: str
    author_is_authenticated_user: bool
    role: MessageRole
    plain_text: str
    created_time: str
    action: str = ""


@dataclass
class CommentThread:
    thread_id: str
    modified_time: str
    resolved: bool
    anchor_quote: str
    mention_emails: list[str] = field(default_factory=list)
    messages: list[ThreadMessage] = field(default_factory=list)


@dataclass
class DocContext:
    document_markdown: str
    style_guide_text: str
    active_threads: list[CommentThread]
    # Drive file id; used to cache document summaries for query generation.
    file_id: str = ""

    def to_prompt_payload(self) -> dict:
        return {
            "document_markdown": self.document_markdown,
            "style_guide_text": self.style_guide_text,
            "file_id": self.file_id,
            "active_threads": [
                {
                    "thread_id": thread.thread_id,
                    "modified_time": thread.modified_time,
                    "anchor_quote": thread.anchor_quote,
                    "mention_emails": thread.mention_emails,
                    "messages": [asdict(message) for message in thread.messages],
                }
                for thread in self.active_threads
            ],
        }


def iso_now() -> str:
    return datetime.utcnow().isoformat() + "Z"

