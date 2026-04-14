from __future__ import annotations

import pytest

from src.config import AppConfig, DiscoveryConfig, normalize_folder_scope
from src.google.drive_folder_gate import file_passes_monitored_folder_gate


def _cfg(
    *,
    monitored_folder_id: str = "",
    folder_scope: str = "direct_only",
) -> AppConfig:
    return AppConfig(
        discovery=DiscoveryConfig(
            monitored_folder_id=monitored_folder_id,
            folder_scope=folder_scope,
        ),
    )


def test_normalize_folder_scope_aliases() -> None:
    assert normalize_folder_scope("") == "direct_only"
    assert normalize_folder_scope("direct") == "direct_only"
    assert normalize_folder_scope("nested") == "descendants"


def test_normalize_folder_scope_invalid() -> None:
    with pytest.raises(ValueError, match="Invalid discovery.folder_scope"):
        normalize_folder_scope("maybe")


def test_gate_empty_monitored_always_passes() -> None:
    cfg = _cfg(monitored_folder_id="")
    fake = _FakeDrive({})
    assert file_passes_monitored_folder_gate(
        config=cfg,
        file_id="doc1",
        file_dict={"parents": ["other"]},
        drive_changes_client=fake,
        gate_cache={},
        parent_fetch_cache={},
    )


def test_direct_only_accepts_immediate_child() -> None:
    cfg = _cfg(monitored_folder_id="folderA", folder_scope="direct_only")
    fake = _FakeDrive({})
    assert file_passes_monitored_folder_gate(
        config=cfg,
        file_id="doc1",
        file_dict={"parents": ["folderA", "other"]},
        drive_changes_client=fake,
        gate_cache={},
        parent_fetch_cache={},
    )


def test_direct_only_rejects_nested_only() -> None:
    cfg = _cfg(monitored_folder_id="folderA", folder_scope="direct_only")
    fake = _FakeDrive({})
    assert not file_passes_monitored_folder_gate(
        config=cfg,
        file_id="doc1",
        file_dict={"parents": ["subfolder"]},
        drive_changes_client=fake,
        gate_cache={},
        parent_fetch_cache={},
    )


def test_descendants_accepts_nested_doc() -> None:
    cfg = _cfg(monitored_folder_id="folderA", folder_scope="descendants")
    # doc -> sub -> folderA
    fake = _FakeDrive(
        {
            "doc1": ["sub"],
            "sub": ["folderA"],
        }
    )
    assert file_passes_monitored_folder_gate(
        config=cfg,
        file_id="doc1",
        file_dict={"parents": ["sub"]},
        drive_changes_client=fake,
        gate_cache={},
        parent_fetch_cache={},
    )


def test_descendants_rejects_unrelated_tree() -> None:
    cfg = _cfg(monitored_folder_id="folderA", folder_scope="descendants")
    fake = _FakeDrive(
        {
            "doc1": ["x"],
            "x": ["y"],
            "y": [],
        }
    )
    assert not file_passes_monitored_folder_gate(
        config=cfg,
        file_id="doc1",
        file_dict={"parents": ["x"]},
        drive_changes_client=fake,
        gate_cache={},
        parent_fetch_cache={},
    )


def test_descendants_handles_cycle() -> None:
    cfg = _cfg(monitored_folder_id="folderA", folder_scope="descendants")
    fake = _FakeDrive(
        {
            "doc1": ["a"],
            "a": ["b"],
            "b": ["a"],
        }
    )
    assert not file_passes_monitored_folder_gate(
        config=cfg,
        file_id="doc1",
        file_dict={"parents": ["a"]},
        drive_changes_client=fake,
        gate_cache={},
        parent_fetch_cache={},
    )


def test_gate_cache_short_circuits_second_call() -> None:
    cfg = _cfg(monitored_folder_id="folderA", folder_scope="direct_only")
    fake = _FakeDrive({})
    cache: dict[str, bool] = {}
    assert file_passes_monitored_folder_gate(
        config=cfg,
        file_id="doc1",
        file_dict={"parents": ["other"]},
        drive_changes_client=fake,
        gate_cache=cache,
        parent_fetch_cache={},
    ) is False
    assert file_passes_monitored_folder_gate(
        config=cfg,
        file_id="doc1",
        file_dict={"parents": ["folderA"]},
        drive_changes_client=fake,
        gate_cache=cache,
        parent_fetch_cache={},
    ) is False


def test_fetches_parents_when_file_dict_omits_parents() -> None:
    cfg = _cfg(monitored_folder_id="folderA", folder_scope="direct_only")
    fake = _FakeDrive({"doc1": ["folderA"]})
    assert file_passes_monitored_folder_gate(
        config=cfg,
        file_id="doc1",
        file_dict={},
        drive_changes_client=fake,
        gate_cache={},
        parent_fetch_cache={},
    )


class _FakeDrive:
    def __init__(self, parent_map: dict[str, list[str]]) -> None:
        self._parent_map = parent_map

    def get_file_parents(self, file_id: str) -> list[str]:
        return list(self._parent_map.get(file_id, []))


def test_collect_shared_google_doc_candidates_dedupes() -> None:
    from src.google.drive_changes import DriveChangesClient, GOOGLE_DOC_MIME_TYPE

    changes = [
        {
            "removed": False,
            "file": {
                "id": "doc1",
                "mimeType": GOOGLE_DOC_MIME_TYPE,
                "trashed": False,
                "parents": ["f1"],
                "capabilities": {"canComment": True, "canEdit": False},
            },
        },
        {
            "removed": False,
            "file": {
                "id": "doc1",
                "mimeType": GOOGLE_DOC_MIME_TYPE,
                "trashed": False,
                "parents": ["f1"],
                "capabilities": {"canComment": True, "canEdit": False},
            },
        },
    ]
    got = DriveChangesClient.collect_shared_google_doc_candidates(changes)
    assert len(got) == 1
    assert got[0][0] == "doc1"
