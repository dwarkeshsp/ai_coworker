from __future__ import annotations

from googleapiclient.discovery import build

from src.domain.markdown_export import docs_json_to_markdown


class DocsClient:
    def __init__(self, credentials) -> None:
        self._service = build(
            "docs",
            "v1",
            credentials=credentials,
            cache_discovery=False,
        )

    def get_document(self, document_id: str) -> dict:
        return (
            self._service.documents()
            .get(documentId=document_id, includeTabsContent=True)
            .execute()
        )

    def get_document_markdown(self, document_id: str) -> str:
        payload = self.get_document(document_id)
        return docs_json_to_markdown(payload)

