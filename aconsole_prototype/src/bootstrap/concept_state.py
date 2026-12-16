"""The whole state of the Concepts tab for one concept, one revision and one dialog."""

from __future__ import annotations

from application.use_cases.concept_source import ConceptSource, SourceLike
from bootstrap.concept_turns import ORIGIN, blocked
from contracts import concept_dto as dto
from contracts.web_dto import WebProviderView, WebSource
from infrastructure.persistence import concept_call_store as calls
from infrastructure.persistence import concept_work_store as concepts
from infrastructure.persistence import web_task_store as store
from infrastructure.persistence.project_db_registry import ProjectResources


def concept_state(
    resources: ProjectResources, project: str, catalog: tuple[WebProviderView, ...],
    chosen: dto.ConceptReadParams,
) -> dto.ConceptState:
    with resources.reads.connection() as connection:
        items = concepts.list_concepts(connection, project)
        slug = chosen.slug or (items[0].slug if items else "")
        head = concepts.head(connection, project, slug) if slug else 0
        saved = concepts.read_concept(connection, project, slug, chosen.revision) if head else None
        if saved is None:
            return dto.ConceptState(concepts=items, providers=catalog)
        title, inferred = saved.body.title, False
        if saved.revision_num != head:
            kept = concepts.revision_title(connection, slug, saved.revision_num)
            inferred = kept is None
            title = kept or (concepts.read_concept(connection, project, slug) or saved).body.title
        dialogs = store.session_tasks(connection, f"{ORIGIN}{slug}")
        shown = None if chosen.new_dialog else (
            chosen.dialog if any(item.task_id == chosen.dialog for item in dialogs)
            else dialogs[0].task_id if dialogs else None)
        task = next((item for item in dialogs if item.task_id == shown), None)
        waiting = (blocked(connection, shown) or task.head_reason) if task and shown else ""
        return dto.ConceptState(
            concepts=items, providers=catalog, selected=slug, title=title,
            markdown=saved.body.markdown_content, revision=saved.revision_num, current=head,
            title_inferred=inferred, new_dialog=chosen.new_dialog,
            files=concepts.files_allowed(connection, slug), sources=_sources(saved.body.sources),
            dialogs=dialogs, dialog=shown,
            messages=store.list_messages(connection, shown) if shown else (),
            calls=calls.visible_calls(connection, shown) if shown else (), blocked=waiting)


def _sources(found: tuple[SourceLike, ...]) -> tuple[WebSource, ...]:
    """Saved sources come as records or plain addresses, by the age of the revision."""
    shown: list[WebSource] = []
    for item in found:
        if isinstance(item, ConceptSource):
            shown.append(WebSource(url=item.url, title=item.title))
        elif isinstance(item, str):
            shown.append(WebSource(url=item))
        else:
            shown.append(WebSource(url=item.get("url", ""), title=item.get("title", "")))
    return tuple(source for source in shown if source.url)
