"""How complete a usage report is: which sources were read and what is missing."""

from __future__ import annotations

import time
from collections.abc import Iterable, Mapping

from application.use_cases.usage_report_dto import ProjectUsage, UsageQuery

_STATES = {"linked": "waiting", "read": "read", "rotated": "rotated",
           "unavailable": "unavailable", "unlinked": "unlinked"}
_BROKEN = ("rotated", "unavailable", "unlinked")


def usage_coverage(
    parts: tuple[ProjectUsage, ...], query: UsageQuery, missing: Iterable[tuple[str, str]],
    summary: Mapping[str, object],
) -> dict[str, object]:
    sources: list[dict[str, object]] = []
    notes: list[str] = []
    partial = False
    read_any = False
    for part in parts:
        notes.extend(part.notes)
        if part.sources is None:
            partial = True
            notes.append("This project's database keeps no list of usage sources.")
            continue
        for source in part.sources:
            if query.agents and source.agent not in query.agents:
                continue
            if query.session_ids and source.work_session_id not in query.session_ids:
                continue
            state = _STATES.get(source.state, source.state)
            if state == "read" and not source.complete:
                state = "reading"
            read_any = read_any or state in ("read", "reading", "rotated")
            partial = partial or state in _BROKEN or source.conflicts > 0
            detail = source.detail
            if source.conflicts:
                detail = (f"{detail}; " if detail else "") + (
                    f"{source.conflicts} repeated requests with other counters were not added")
            sources.append({"project_id": part.project_id, "agent": source.agent,
                            "provider_session_id": source.provider_session_id,
                            "work_session_id": source.work_session_id,
                            "state": state, "detail": detail})
        if part.orphans:
            notes.append(f"No CLI log is linked to: {', '.join(part.orphans)}.")
    lost = [{"project_id": ident, "reason": reason} for ident, reason in missing]
    spent = summary["events"] != 0
    state = "partial" if partial or lost else "complete" if spent or read_any else "unknown"
    return {"state": state, "as_of_ms": time.time_ns() // 1_000_000, "sources": sources,
            "missing_projects": lost, "requests_incomplete": bool(summary["requests_incomplete"]),
            "notes": notes}
