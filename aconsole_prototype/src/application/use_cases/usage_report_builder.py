"""One report of saved token usage: summary, series, breakdowns and coverage from the same rows.

Each project database answers with ``UsageSlot`` rows: the usage of one
15-minute UTC slot, owner, agent and model. Every time zone is a whole number
of quarter hours away from UTC, so a slot lies inside one local day of any
zone, and every figure of the report is a sum of the same slots under one
filter. ``requests`` counts rows that are exactly one provider request; a row
with confirmed tokens and unknown request boundaries (or an old row of unknown
precision) is in the tokens and sets ``requests_incomplete``. The period ``[from, to)``
is read in the zone ``tz`` from local midnight to the exclusive midnight of ``to``.
"""

from __future__ import annotations

import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from application.use_cases.usage_cache_report import cache_section
from application.use_cases.usage_price import estimate_cost
from application.use_cases.usage_report_dto import ProjectUsage, UsageQuery, UsageSlot

COUNTERS = ("fresh", "cache_write", "cache_read", "output")
_STATES = {"linked": "waiting", "read": "read", "rotated": "rotated",
           "unavailable": "unavailable", "unlinked": "unlinked"}
_BROKEN = ("rotated", "unavailable", "unlinked")


def default_period(tz: ZoneInfo, days: int = 30) -> tuple[date, date]:
    """The last ``days`` calendar days in ``tz``, today included."""
    today = datetime.now(tz).date()
    return today - timedelta(days=days - 1), today + timedelta(days=1)


def bucket_key(slot_ms: int, query: UsageQuery) -> str:
    local = datetime.fromtimestamp(slot_ms / 1000, query.tz).date().isoformat()
    return local[:{"day": 10, "month": 7, "year": 4}[query.bucket]]


def intervals(query: UsageQuery) -> list[tuple[str, int, int]]:
    """``(key, from_ms, to_ms)`` of every interval of the period, oldest first."""
    found: list[tuple[str, date, date]] = []
    day = query.start
    while day < query.end:
        if query.bucket == "day":
            following = day + timedelta(days=1)
        elif query.bucket == "month":
            following = date(day.year + day.month // 12, day.month % 12 + 1, 1)
        else:
            following = date(day.year + 1, 1, 1)
        following = min(following, query.end)
        found.append((day.isoformat()[:{"day": 10, "month": 7, "year": 4}[query.bucket]],
                      day, following))
        day = following
    return [(key, query.edge_ms(first), query.edge_ms(last)) for key, first, last in found]


def build_report(
    parts: Iterable[ProjectUsage], query: UsageQuery, *, scope: str,
    missing: Iterable[tuple[str, str]] = (), names: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """The answer of ``usage.read``; ``missing`` holds ``(project_id, reason)``."""
    parts = tuple(parts)
    owner_is_project = scope == "all"
    labels: dict[str, str] = dict(names or {})
    cells: list[tuple[str, str, UsageSlot]] = []
    for part in parts:
        if not owner_is_project:
            labels.update(part.names)
        for slot in part.slots:
            owner = part.project_id if owner_is_project else slot.owner
            cells.append((bucket_key(slot.slot_ms, query), owner, slot))
    summary = _sum(slot for _, _, slot in cells)
    by_bucket: defaultdict[str, list[UsageSlot]] = defaultdict(list)
    for bucket, _, slot in cells:
        by_bucket[bucket].append(slot)
    series = [{"key": key, "from_ms": start, "to_ms": end, **_sum(by_bucket.get(key, ()))}
              for key, start, end in intervals(query)]
    coverage = _coverage(parts, query, missing, summary)
    if coverage["state"] == "unknown":
        summary = {**summary, "known": False}
    breakdown = {
        "agent": _group(cells, lambda owner, slot: slot.agent),
        "model": _group(cells, lambda owner, slot: slot.model),
        "project" if owner_is_project else "session": _group(cells, lambda owner, slot: owner),
    }
    plans: defaultdict[tuple[str, str | None, str | None, int | None], list[UsageSlot]] = (
        defaultdict(list))
    for part in parts:
        for slot in part.slots:
            plans[part.project_id, slot.plan_id, slot.plan_node_id, slot.attempt_no].append(slot)
    plan_usage = [
        {"project_id": project, "plan_id": plan, "plan_node_id": node, "attempt_no": attempt,
         "plan_title": slots[0].plan_title, "node_title": slots[0].node_title,
         **_sum(slots)} for (project, plan, node, attempt), slots in plans.items()
    ]
    delivered: defaultdict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0, 0, 0])
    for part in parts:
        for mode, tool, *counts in part.deliveries:
            total = delivered[mode, tool]
            for index, value in enumerate(counts):
                total[index] += value
    context = {"deliveries": [
        {"mode": mode, "tool": tool, "answers": answers, "bytes": size, "truncated": cut,
         "unchanged": same}
        for (mode, tool), (answers, size, cut, same) in sorted(delivered.items())]}
    return {"scope": scope, "tz": query.tz.key, "bucket": query.bucket, "context": context,
            "period": {"from": query.start.isoformat(), "to": query.end.isoformat(),
                       "from_ms": query.start_ms, "to_ms": query.end_ms},
            "summary": summary, "series": series, "breakdown": breakdown,
            "names": labels, "coverage": coverage, "plan_usage": plan_usage,
            "cache": cache_section(parts)}


def day_rows(
    parts: Iterable[ProjectUsage], query: UsageQuery, *, owner_is_project: bool,
) -> tuple[dict[str, object], ...]:
    """Usage per local day, owner, agent and model: the rows of the old panel answer."""
    groups: defaultdict[tuple[str, str, str, str], list[UsageSlot]] = defaultdict(list)
    for part in parts:
        for slot in part.slots:
            owner = part.project_id if owner_is_project else slot.owner
            day = datetime.fromtimestamp(slot.slot_ms / 1000, query.tz).date().isoformat()
            groups[day, owner, slot.agent, slot.model].append(slot)
    return tuple(
        {"day": day, "owner": owner, "agent": agent, "model": model,
         "requests": sum(slot.events for slot in slots),
         **{name: sum(getattr(slot, name) for slot in slots) for name in COUNTERS}}
        for (day, owner, agent, model), slots in sorted(groups.items()))


def _sum(slots: Iterable[UsageSlot]) -> dict[str, object]:
    total: dict[str, int] = dict.fromkeys(("events", "requests", *COUNTERS), 0)
    unknown = 0
    cost = 0.0
    cost_known = True
    for slot in slots:
        equivalent = estimate_cost(slot)
        if equivalent is None:
            cost_known = False
        else:
            cost += equivalent
        total["events"] += slot.events
        total["requests"] += slot.requests
        unknown += slot.unknown
        for name in COUNTERS:
            total[name] += getattr(slot, name)
    new = total["fresh"] + total["cache_write"] + total["output"]
    whole_input = total["fresh"] + total["cache_write"] + total["cache_read"]
    return {**total, "new": new, "full": new + total["cache_read"],
            "cache_read_pct": round(total["cache_read"] * 100 / whole_input, 2)
            if whole_input else None,
            "requests_incomplete": unknown > 0, "known": True,
            "cost_usd_est": cost if cost_known and total["events"] else None}


def _group(
    cells: list[tuple[str, str, UsageSlot]], key: Callable[[str, UsageSlot], str],
) -> list[dict[str, object]]:
    groups: defaultdict[str, list[UsageSlot]] = defaultdict(list)
    for _, owner, slot in cells:
        groups[key(owner, slot)].append(slot)
    ranked = sorted(groups.items(), key=lambda item: (
        -sum(slot.fresh + slot.cache_write + slot.output for slot in item[1]), item[0]))
    return [{"id": ident, **_sum(slots)} for ident, slots in ranked]


def _coverage(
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
