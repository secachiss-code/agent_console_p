"""Screens of «Код»: the project map, one file, changes with their patches, and Git."""

from __future__ import annotations

from bootstrap.browser_errors import invalid
from bootstrap.workspace_services import WorkspaceServices
from contracts.browser_command_dto import WorkspacePanelParams
from domain.analysis.code_facts_dto import ROLES
from infrastructure.git.git_change_reads import MODES, change_list, file_patch
from infrastructure.git.git_overview_reads import git_overview, is_repository, runner
from infrastructure.index.test_config import test_roots
from infrastructure.persistence.code_change_reads import local_patch, recent_changes
from infrastructure.persistence.code_facts_store import set_override
from infrastructure.persistence.code_map_reads import (
    ROLE_FILTERS,
    code_map,
    file_detail,
    roles_by_path,
)
from infrastructure.persistence.project_db_registry import ProjectResources

VIEWS = ("map", "file", "changes", "patch", "git", "role")


async def code_panel(
    resources: ProjectResources, services: WorkspaceServices, request: WorkspacePanelParams,
) -> dict[str, object]:
    view, path = request.view, _path(request.path)
    if view not in VIEWS:
        raise invalid("Unknown index view.")
    if view == "map":
        role = request.role or "source"
        if role not in ROLE_FILTERS:
            raise invalid("Unknown role filter.")
        with resources.reads.connection() as connection:
            return {"data": code_map(connection, role)}
    if path is None and view in ("file", "patch", "role"):
        raise invalid("A project-relative path is required.")
    if view == "file":
        with resources.reads.connection() as connection:
            return {"data": file_detail(connection, path or "")}
    if view == "role":
        return {"data": await _set_role(resources, services, path or "", request.role)}
    if view == "git":
        return {"data": await git_overview(services.root(), request.target)}
    return {"data": await _changes(resources, services, request, path)}


async def _changes(
    resources: ProjectResources, services: WorkspaceServices, request: WorkspacePanelParams,
    path: str | None,
) -> dict[str, object]:
    root = services.root()
    mode = request.mode or ("worktree" if await is_repository(runner(root)) else "local")
    if mode != "local" and mode not in MODES:
        raise invalid("Unknown comparison.")
    if request.view == "patch":
        if mode == "local":
            with resources.reads.connection() as connection:
                return local_patch(connection, path or "")
        return await file_patch(root, mode, path or "", request.target, request.base,
                                request.parent)
    with resources.reads.connection() as connection:
        detected = recent_changes(connection)
        roles = roles_by_path(connection)
    if mode == "local":
        return {"mode": mode, "repository": False, "files": detected}
    found = await change_list(root, mode, request.target, request.base, request.parent)
    times = {str(item["path"]): item["detected_at_ms"] for item in detected}
    files = found.get("files")
    if isinstance(files, list):
        for item in files:  # pyright: ignore[reportUnknownVariableType]
            if isinstance(item, dict):
                name = str(item.get("path"))  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
                item["detected_at_ms"] = times.get(name)
                item["role"] = roles.get(name, "")
    return {"mode": mode, **found}


async def _set_role(
    resources: ProjectResources, services: WorkspaceServices, path: str, role: str | None,
) -> dict[str, object]:
    if role is not None and role != "" and role not in ROLES:
        raise invalid("Unknown role.")
    roots = test_roots(services.root())
    changed = await resources.writer.submit(
        lambda connection: set_override(connection, path, role or None, roots))
    return {"path": path, "role": role or None, "changed": changed}


def _path(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    if len(value) > 1024 or value.startswith("/") or "\0" in value or "\n" in value \
            or any(part in ("..", "") for part in value.rstrip("/").split("/")):
        raise invalid("The path must be project-relative.")
    return value
