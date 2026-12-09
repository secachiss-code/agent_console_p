"""Compose the selected workspace's read-only browser panels."""

from dataclasses import asdict

from application.use_cases.read_app_snapshot import Principal
from application.use_cases.search_code_index import SearchCodeIndex
from contracts.command_dto import WorkspacePanelParams
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.git.workspace_git_reads import search_tracked, workspace_diff
from infrastructure.persistence.code_index_store import ProjectCodeIndex
from infrastructure.persistence.concept_revision_store import SqliteConceptRevisionStore
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.token_usage_telemetry import SqliteTokenUsageTelemetry
from infrastructure.persistence.workspace_panel_reads import concepts, plans


async def read_panel(
    resources: ProjectResources, principal: Principal, request: WorkspacePanelParams,
) -> dict[str, object]:
    panel, selection = request.panel, request.selection
    if selection is not None and (len(selection) > 256 or any(c in selection for c in "\0\r\n")):
        raise _invalid("The selection must be a single line of at most 256 characters.")
    project = resources.project_id
    root = resources.state_db_path.parent
    if panel == "plan":
        with resources.reads.connection() as connection:
            return plans(connection, project, selection)
    if panel == "diff":
        return await workspace_diff(root, selection)
    if panel == "tokens":
        usage = SqliteTokenUsageTelemetry(resources.writer, resources.reads)
        dimension = selection or "session"
        if dimension not in ("session", "project"):
            raise _invalid("Unknown token usage scope.")
        session = request.session_id if dimension == "session" else None
        totals = await (
            usage.session_totals(project, session) if session else usage.usage_totals(project)
        )
        data = {**asdict(totals), "session_id": session} if totals.event_count else None
        return {"choices": ({"id": "session", "title": "This session"},
                            {"id": "project", "title": "Entire project"}),
                "selected": dimension, "data": data,
                "empty": f"No token usage has been recorded for this {dimension}."}
    if panel == "concepts":
        return await _concept(resources, selection)
    if panel == "index":
        if selection is None or not selection.strip():
            return {"data": ()}
        query = selection.strip()
        expression = '"' + query.replace('"', '""') + '"'
        with resources.reads.connection() as connection:
            index = SearchCodeIndex(ProjectCodeIndex(connection, project))
            hits = index.search(principal, expression, 100)
        if hits:
            return {"data": hits}
        return {"data": await search_tracked(root, project, query)}
    raise _invalid("Unknown workspace panel.")


async def _concept(resources: ProjectResources, selection: str | None) -> dict[str, object]:
    project = resources.project_id
    with resources.reads.connection() as connection:
        choices = concepts(connection, project)
    choice = next((row for row in choices if row["id"] == selection), None)
    if selection is None and choices:
        choice = choices[0]
    data = None
    if choice is not None:
        slug, revision = choice["id"], choice["revision"]
        if isinstance(slug, str) and isinstance(revision, int):
            store = SqliteConceptRevisionStore(project, resources.writer, resources.reads)
            saved = await store.read_revision(slug, revision)
            if saved is not None:
                data = {"project_id": project, "slug": slug, "revision_num": revision,
                        "title": saved.title, "status": saved.status, "summary": saved.summary,
                        "markdown_content": saved.markdown_content, "sources": saved.sources}
    return {"choices": choices, "selected": choice["id"] if choice else None, "data": data}


def _invalid(message: str) -> AconsoleError:
    return AconsoleError(ErrorCode.INVALID_PARAMS, ErrorCategory.VALIDATION, message)
