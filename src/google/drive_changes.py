from __future__ import annotations

import uuid
from dataclasses import dataclass

from googleapiclient.discovery import build

GOOGLE_DOC_MIME_TYPE = "application/vnd.google-apps.document"


@dataclass
class DriveWatchChannel:
    channel_id: str
    resource_id: str
    expiration_ms: int


@dataclass
class DriveChangesPage:
    changes: list[dict]
    next_page_token: str | None
    new_start_page_token: str | None


class DriveChangesClient:
    def __init__(self, credentials) -> None:
        self._service = build(
            "drive",
            "v3",
            credentials=credentials,
            cache_discovery=False,
        )

    def get_start_page_token(self) -> str:
        response = self._service.changes().getStartPageToken().execute()
        token = response.get("startPageToken")
        if not token:
            raise RuntimeError("Drive API did not return startPageToken.")
        return str(token)

    def list_changes(self, page_token: str) -> DriveChangesPage:
        response = (
            self._service.changes()
            .list(
                pageToken=page_token,
                pageSize=100,
                includeRemoved=True,
                restrictToMyDrive=False,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
                fields=(
                    "changes("
                    "fileId,"
                    "removed,"
                    "file("
                    "id,"
                    "name,"
                    "mimeType,"
                    "trashed,"
                    "shared,"
                    "parents,"
                    "capabilities(canComment,canEdit)"
                    ")"
                    "),"
                    "nextPageToken,"
                    "newStartPageToken"
                ),
            )
            .execute()
        )
        return DriveChangesPage(
            changes=list(response.get("changes", [])),
            next_page_token=response.get("nextPageToken"),
            new_start_page_token=response.get("newStartPageToken"),
        )

    def watch_changes(
        self,
        page_token: str,
        callback_url: str,
        channel_token: str,
        ttl_seconds: int,
    ) -> DriveWatchChannel:
        channel_id = str(uuid.uuid4())
        body: dict[str, str] = {
            "id": channel_id,
            "type": "web_hook",
            "address": callback_url,
        }
        if channel_token:
            body["token"] = channel_token
        if ttl_seconds > 0:
            body["params"] = {"ttl": str(int(ttl_seconds))}

        response = (
            self._service.changes()
            .watch(
                pageToken=page_token,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
                restrictToMyDrive=False,
                body=body,
                fields="id,resourceId,expiration",
            )
            .execute()
        )
        expiration_raw = response.get("expiration")
        expiration_ms = int(expiration_raw) if expiration_raw else 0
        return DriveWatchChannel(
            channel_id=str(response.get("id", channel_id)),
            resource_id=str(response.get("resourceId", "")),
            expiration_ms=expiration_ms,
        )

    def stop_channel(self, channel_id: str, resource_id: str) -> None:
        body = {"id": channel_id, "resourceId": resource_id}
        self._service.channels().stop(body=body).execute()

    def get_file_parents(self, file_id: str) -> list[str]:
        response = (
            self._service.files()
            .get(
                fileId=file_id,
                fields="id,parents",
                supportsAllDrives=True,
            )
            .execute()
        )
        return [str(x) for x in (response.get("parents") or [])]

    @staticmethod
    def collect_shared_google_doc_candidates(
        changes: list[dict],
    ) -> list[tuple[str, dict]]:
        """Eligible shared Google Docs from a changes page, with file metadata (incl. parents)."""
        seen: set[str] = set()
        out: list[tuple[str, dict]] = []
        for change in changes:
            if bool(change.get("removed", False)):
                continue
            file = change.get("file") or {}
            if not file:
                continue
            if file.get("mimeType") != GOOGLE_DOC_MIME_TYPE:
                continue
            if bool(file.get("trashed", False)):
                continue

            capabilities = file.get("capabilities") or {}
            can_comment = bool(capabilities.get("canComment", False))
            can_edit = bool(capabilities.get("canEdit", False))
            if not (can_comment or can_edit):
                continue

            file_id = file.get("id") or change.get("fileId")
            if not file_id:
                continue
            fid = str(file_id)
            if fid in seen:
                continue
            seen.add(fid)
            out.append((fid, file))
        return out

    @staticmethod
    def extract_shared_google_doc_file_ids(changes: list[dict]) -> list[str]:
        return [
            fid
            for fid, _ in DriveChangesClient.collect_shared_google_doc_candidates(changes)
        ]
