from __future__ import annotations

from googleapiclient.discovery import build


COMMENT_FIELDS = (
    "comments("
    "id,"
    "content,"
    "htmlContent,"
    "createdTime,"
    "modifiedTime,"
    "resolved,"
    "deleted,"
    "anchor,"
    "mentionedEmailAddresses,"
    "quotedFileContent(value,mimeType),"
    "author(displayName,me),"
    "replies("
    "id,"
    "content,"
    "htmlContent,"
    "createdTime,"
    "modifiedTime,"
    "deleted,"
    "action,"
    "author(displayName,me)"
    ")"
    "),"
    "nextPageToken"
)


class DriveCommentsClient:
    def __init__(self, credentials) -> None:
        self._service = build(
            "drive",
            "v3",
            credentials=credentials,
            cache_discovery=False,
        )

    def list_comments(self, file_id: str) -> list[dict]:
        comments: list[dict] = []
        page_token = None
        while True:
            response = (
                self._service.comments()
                .list(
                    fileId=file_id,
                    includeDeleted=False,
                    pageToken=page_token,
                    pageSize=100,
                    fields=COMMENT_FIELDS,
                )
                .execute()
            )
            comments.extend(response.get("comments", []))
            page_token = response.get("nextPageToken")
            if not page_token:
                break
        return comments

    def create_reply(self, file_id: str, comment_id: str, content: str) -> dict:
        body = {"content": content}
        return (
            self._service.replies()
            .create(
                fileId=file_id,
                commentId=comment_id,
                body=body,
                fields="id,content,createdTime,author/displayName",
            )
            .execute()
        )

    def update_reply(
        self, file_id: str, comment_id: str, reply_id: str, content: str
    ) -> dict:
        body = {"content": content}
        return (
            self._service.replies()
            .update(
                fileId=file_id,
                commentId=comment_id,
                replyId=reply_id,
                body=body,
                fields="id,content,modifiedTime,author/displayName",
            )
            .execute()
        )

