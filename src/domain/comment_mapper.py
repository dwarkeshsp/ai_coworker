from __future__ import annotations

from src.domain.models import CommentThread, MessageRole, ThreadMessage


def map_comments_to_threads(
    comments: list[dict],
    bot_display_name: str,
    include_only_unresolved: bool = True,
) -> list[CommentThread]:
    threads: list[CommentThread] = []
    normalized_bot_name = (bot_display_name or "").strip().lower()

    for comment in comments:
        if comment.get("deleted"):
            continue
        if include_only_unresolved and comment.get("resolved", False):
            continue

        top_author = (comment.get("author", {}).get("displayName") or "").strip()
        top_author_is_me = bool(comment.get("author", {}).get("me", False))
        top_content = (comment.get("content") or "").strip()
        role: MessageRole = (
            "assistant" if top_author.lower() == normalized_bot_name else "user"
        )

        messages = [
            ThreadMessage(
                message_id=comment.get("id", ""),
                author_display_name=top_author,
                author_is_authenticated_user=top_author_is_me,
                role=role,
                plain_text=top_content,
                created_time=comment.get("createdTime", ""),
            )
        ]

        for reply in comment.get("replies", []):
            if reply.get("deleted"):
                continue
            author_name = (reply.get("author", {}).get("displayName") or "").strip()
            reply_author_is_me = bool(reply.get("author", {}).get("me", False))
            reply_role: MessageRole = (
                "assistant"
                if author_name.lower() == normalized_bot_name
                else "user"
            )
            messages.append(
                ThreadMessage(
                    message_id=reply.get("id", ""),
                    author_display_name=author_name,
                    author_is_authenticated_user=reply_author_is_me,
                    role=reply_role,
                    plain_text=(reply.get("content") or "").strip(),
                    created_time=reply.get("createdTime", ""),
                    action=(reply.get("action") or "").strip(),
                )
            )

        thread = CommentThread(
            thread_id=comment.get("id", ""),
            modified_time=comment.get("modifiedTime", ""),
            resolved=bool(comment.get("resolved", False)),
            anchor_quote=(comment.get("quotedFileContent", {}).get("value") or "").strip(),
            mention_emails=comment.get("mentionedEmailAddresses", []) or [],
            messages=messages,
        )
        threads.append(thread)

    return threads

