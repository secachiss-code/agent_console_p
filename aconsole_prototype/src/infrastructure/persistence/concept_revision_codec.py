"""Row and source codecs for the K01 concept revision store."""

from __future__ import annotations

import sqlite3
import time
import uuid
from collections.abc import Mapping
from typing import TypeGuard

from application.use_cases.concept_body import ConceptBody
from application.use_cases.concept_revision import ConceptRevision
from application.use_cases.concept_source import ConceptSource, SourceLike
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue


def revision_values(revision: ConceptRevision) -> tuple[object, ...]:
    """Return the twelve ``concept_revisions`` values in insert order; the title is kept."""
    body = revision.body
    return (
        revision.revision_id,
        revision.concept_slug,
        revision.revision_num,
        body.research_mode,
        body.summary or body.title or revision.concept_slug,
        body.markdown_content,
        sources_json(body.sources),
        body.prompt_used,
        body.verified_commit_oid,
        body.author_role,
        revision.created_at_epoch_ms,
        body.title or revision.concept_slug,
    )


def revision_from_row(row: tuple[object, ...]) -> ConceptRevision:
    """Rebuild one revision from the fourteen selected columns."""
    if len(row) != 14:
        raise RuntimeError("concept revision row has an unexpected shape")
    body = ConceptBody(
        title=text(row[11]),
        summary=text(row[4]),
        markdown_content=text(row[5]),
        sources=sources_from_json(text(row[6])),
        research_mode=text(row[3]),
        prompt_used=optional_text(row[7]),
        verified_commit_oid=optional_text(row[8]),
        author_role=text(row[9]),
        status=text(row[12]),
    )
    return ConceptRevision(
        revision_id=text(row[0]),
        project_id=text(row[13]),
        concept_slug=text(row[1]),
        revision_num=integer(row[2]),
        body=body,
        created_at_epoch_ms=integer(row[10]),
    )


def sources_json(sources: tuple[SourceLike, ...]) -> str:
    return JsonSerializer.dumps([source_value(source) for source in sources])


def source_value(source: SourceLike) -> JsonValue:
    if isinstance(source, ConceptSource):
        concept_source: dict[str, JsonValue] = {"url": source.url}
        if source.title:
            concept_source["title"] = source.title
        return concept_source
    if isinstance(source, str):
        return {"url": source}
    mapping: dict[str, JsonValue] = {}
    for key, item in mapping_items(source):
        mapping[key] = item
    return mapping


def sources_from_json(payload: str) -> tuple[SourceLike, ...]:
    try:
        value = JsonSerializer.loads(payload)
    except Exception:
        return ()
    if not isinstance(value, list):
        return ()
    sources: list[SourceLike] = []
    for item in value:
        if isinstance(item, str):
            sources.append(item)
            continue
        if isinstance(item, dict):
            mapped: dict[str, str] = {}
            for key, raw in item.items():
                if isinstance(raw, str):
                    mapped[key] = raw
            if mapped:
                sources.append(mapped)
    return tuple(sources)


def mapping_items(mapping: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    """Keep mapping iteration in one typed helper."""
    return tuple(mapping.items())


def rows(value: object) -> tuple[tuple[object, ...], ...]:
    if not isinstance(value, list):
        return ()
    listed: list[object] = value  # pyright: ignore[reportUnknownVariableType]
    result: list[tuple[object, ...]] = []
    for item in listed:
        if is_row(item):
            result.append(item)
    return tuple(result)


def select_head(
    connection: sqlite3.Connection,
    slug: str,
    sql: str,
) -> tuple[str, int] | None:
    cursor = connection.execute(sql, (slug,))
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if not is_row(raw) or len(raw) != 2:
        return None
    return text(raw[0]), integer(raw[1])


def read_current_head(
    connection: sqlite3.Connection,
    slug: str,
    project_id: str,
    sql: str,
) -> int:
    cursor = connection.execute(sql, (slug, project_id))
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if not is_row(raw) or len(raw) != 1:
        return 0
    return integer(raw[0])


def mint_revision_id() -> str:
    return f"rev_{uuid.uuid7().hex}"


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def text(value: object) -> str:
    return value if isinstance(value, str) else ""


def optional_text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def integer(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


__all__ = [
    "integer",
    "is_row",
    "mint_revision_id",
    "now_ms",
    "optional_text",
    "read_current_head",
    "revision_from_row",
    "revision_values",
    "rows",
    "select_head",
    "sources_from_json",
    "sources_json",
    "text",
]
