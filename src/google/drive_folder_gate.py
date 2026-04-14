from __future__ import annotations

from collections import deque

from src.config import AppConfig
from src.google.drive_changes import DriveChangesClient


def file_passes_monitored_folder_gate(
    *,
    config: AppConfig,
    file_id: str,
    file_dict: dict | None,
    drive_changes_client: DriveChangesClient,
    gate_cache: dict[str, bool],
    parent_fetch_cache: dict[str, list[str]],
) -> bool:
    monitored = config.discovery.monitored_folder_id.strip()
    if not monitored:
        return True

    if file_id in gate_cache:
        return gate_cache[file_id]

    parents: list[str] | None = None
    if file_dict is not None:
        raw = file_dict.get("parents")
        if raw is not None:
            parents = [str(x) for x in raw]

    if parents is None:
        parents = _cached_parents(file_id, drive_changes_client, parent_fetch_cache)

    scope = config.discovery.folder_scope
    if scope == "direct_only":
        ok = monitored in parents
        gate_cache[file_id] = ok
        return ok

    if monitored in parents:
        gate_cache[file_id] = True
        return True

    visited: set[str] = set()
    ok = _walk_ancestors_has_folder(
        parents,
        monitored,
        drive_changes_client,
        parent_fetch_cache,
        visited,
    )
    gate_cache[file_id] = ok
    return ok


def _cached_parents(
    file_id: str,
    drive: DriveChangesClient,
    parent_fetch_cache: dict[str, list[str]],
) -> list[str]:
    if file_id not in parent_fetch_cache:
        parent_fetch_cache[file_id] = drive.get_file_parents(file_id)
    return parent_fetch_cache[file_id]


def _walk_ancestors_has_folder(
    initial_parents: list[str],
    monitored_folder_id: str,
    drive: DriveChangesClient,
    parent_fetch_cache: dict[str, list[str]],
    visited: set[str],
) -> bool:
    q = deque(initial_parents)
    while q:
        pid = q.popleft()
        if pid == monitored_folder_id:
            return True
        if pid in visited:
            continue
        visited.add(pid)
        for gp in _cached_parents(pid, drive, parent_fetch_cache):
            q.append(gp)
    return False
