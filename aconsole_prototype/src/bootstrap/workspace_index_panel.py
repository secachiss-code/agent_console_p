"""The Index panel: status, an explicit reindex, and search are separate requests."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, replace

from bootstrap.browser_errors import invalid
from bootstrap.workspace_code_panel import code_panel
from bootstrap.workspace_services import WorkspaceServices
from bootstrap.workspace_usage_panel import describe_missing
from contracts.browser_command_dto import WorkspacePanelParams
from infrastructure.git.workspace_git_reads import search_tracked
from infrastructure.index.project_indexer_dto import IndexState, IndexStatus
from infrastructure.persistence.code_index_reads import index_counts, line_hits
from infrastructure.persistence.code_map_reads import path_hits
from infrastructure.persistence.file_inventory_store import outdated_paths
from infrastructure.persistence.keyed_loop_locks import KeyedLoopLocks
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.visible_projects_reads import all_hits

_searches = KeyedLoopLocks()
"""One search of a project at a time: the others must not take every read connection."""


async def index_panel(
    resources: ProjectResources, services: WorkspaceServices, request: WorkspacePanelParams,
) -> dict[str, object]:
    if request.view:
        return await code_panel(resources, services, request)
    if request.scope not in ("project", "all"):
        raise invalid("Unknown search scope.")
    if request.reindex:
        _ = services.indexer(resources).refresh()
        await asyncio.sleep(0)
    status = asdict(_status(resources, services))
    query = (request.selection or "").strip()
    if not query:
        return {"data": (), "status": status}
    if request.scope == "all":
        hits, missing = await asyncio.to_thread(all_hits, services.visible_projects(), query)
        return {"data": hits, "status": status, "notice":
                f"Not searched: {describe_missing(missing)}." if missing else ""}
    project = resources.project_id
    # A text that is in no word start needs a scan of the whole project.
    async with _searches[project]:
        found = await asyncio.to_thread(_find, resources, query)
    return {"data": found or await search_tracked(services.root(), project, query),
            "status": status}


def _find(resources: ProjectResources, query: str) -> tuple[dict[str, object], ...]:
    project = resources.project_id
    with resources.reads.connection() as connection:
        stale = outdated_paths(connection)
        return tuple({**hit, "outdated": hit["path"] in stale}
                     for hit in (*path_hits(connection, project, query),
                                 *line_hits(connection, project, query)))


def _status(resources: ProjectResources, services: WorkspaceServices) -> IndexStatus:
    """The current pass, or the saved index when this daemon has not run one yet."""
    status = services.indexer(resources).status
    if status.state is IndexState.READY or status.files:
        return status
    with resources.reads.connection() as connection:
        files, symbols, stamp = index_counts(connection)
    state = status.state if status.state is not IndexState.IDLE \
        else IndexState.READY if files else IndexState.IDLE
    return replace(status, state=state, files=files, symbols=symbols,
                   updated_at_epoch_ms=stamp)
