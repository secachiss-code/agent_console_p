"""Create OpenCode sessions and read the token usage of their finished messages.

Usage comes from ``GET /api/session/<id>/message``, newest first, down to the
last settled message. Output and reasoning are separate counters there; both
are output tokens for the ledger. A message counts once it is finished. Only
the last model message can still be running, so the position stops before it.
"""

from __future__ import annotations

import urllib.parse

import msgspec

from application.use_cases.token_usage_event import TokenUsageEvent
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.cache_observation import CacheObservation
from infrastructure.agents.opencode_permission_client import OpenCodePermissions
from infrastructure.agents.usage_fact import count, text, usage_event
from infrastructure.agents.usage_log_dto import UsageBatch, UsageCursor, UsageSource
from infrastructure.agents.usage_source_error import UsageSourceError

_PAGE = 50
_RECENT = 5
_MODEL_MESSAGES = ("assistant", "compaction")
_SWITCHES = {"model-switched": "model_changed", "agent-switched": "config_changed"}


def create_session(client: OpenCodePermissions) -> str | None:
    """Open a session in the server's own folder; ``None`` when the server refused."""
    data = _data(client.request("POST", "/api/session", {}))
    ident = data.get("id") if isinstance(data, dict) else None
    return ident if isinstance(ident, str) and ident else None


def child_sessions(client: OpenCodePermissions, parent: str) -> tuple[str, ...]:
    found: list[str] = []
    query: dict[str, str] = {"parentID": parent, "limit": str(_PAGE), "order": "asc"}
    while True:
        page = client.request("GET", f"/api/session?{urllib.parse.urlencode(query)}")
        rows = _data(page)
        if not isinstance(rows, list):
            raise UsageSourceError("OpenCode did not list the child sessions")
        for row in rows:
            ident = row.get("id") if isinstance(row, dict) else None
            if isinstance(ident, str):
                found.append(ident)
        following = _next(page)
        if not rows or following is None:
            return tuple(dict.fromkeys(found))
        query = {"cursor": following, "limit": str(_PAGE)}


def read_session(
    client: OpenCodePermissions, source: UsageSource, project_id: str, cursor: UsageCursor,
) -> UsageBatch:
    messages = _messages_after(client, source.provider_session_id, cursor.last_message)
    models = [row for row in messages if row.get("type") in _MODEL_MESSAGES]
    running = models[-1] if models and not _finished(models[-1]) else None
    settled = messages if running is None else messages[:messages.index(running)]
    events: list[TokenUsageEvent] = []
    seen: list[CacheObservation] = []
    flags = list(cursor.flags)
    for row in settled:
        kind = row.get("type")
        if kind in _SWITCHES:
            flags.append(_SWITCHES[str(kind)])
        if kind not in _MODEL_MESSAGES or not _finished(row):
            continue
        event = _event(source, project_id, row)
        if event is None:
            continue
        events.append(event)
        seen.append(CacheObservation(
            request_key=event.provider_request_key or "", metric_source="opencode_api",
            flags=tuple(dict.fromkeys(flags))))
        flags = ["compacted"] if kind == "compaction" else []
    last = text(settled[-1].get("id")) if settled else cursor.last_message
    return UsageBatch(tuple(events), msgspec.structs.replace(
        cursor, last_message=last, flags=tuple(dict.fromkeys(flags))),
        unfinished=running is not None, observations=tuple(seen))


def _messages_after(
    client: OpenCodePermissions, session: str, last: str,
) -> list[dict[str, JsonValue]]:
    """Messages newer than ``last`` in their order; all of them when it is gone."""
    path = f"/api/session/{urllib.parse.quote(session)}/message"
    # A repeated read usually meets ``last`` at once, so it asks for a short page.
    query: dict[str, str] = {"limit": str(_RECENT if last else _PAGE), "order": "desc"}
    found: list[dict[str, JsonValue]] = []
    while True:
        page = client.request("GET", f"{path}?{urllib.parse.urlencode(query)}")
        rows = _data(page)
        if not isinstance(rows, list):
            raise UsageSourceError(f"OpenCode did not return the messages of {session}")
        for row in rows:
            if isinstance(row, dict):
                if last and row.get("id") == last:
                    return found[::-1]
                found.append(row)
        following = _next(page)
        if not rows or following is None:
            return found[::-1]
        query = {"cursor": following, "limit": str(_PAGE)}


def _finished(row: dict[str, JsonValue]) -> bool:
    time = row.get("time")
    return row.get("status") in ("completed", "failed") or (
        isinstance(time, dict) and bool(time.get("completed")))


def _event(
    source: UsageSource, project: str, row: dict[str, JsonValue],
) -> TokenUsageEvent | None:
    tokens, ident = row.get("tokens"), text(row.get("id"))
    if not isinstance(tokens, dict) or not ident:
        return None
    cache, model, time = tokens.get("cache"), row.get("model"), row.get("time")
    cached = cache if isinstance(cache, dict) else {}
    names = model if isinstance(model, dict) else {}
    at = (time.get("completed") or time.get("created")) if isinstance(time, dict) else None
    cost = row.get("cost")
    return usage_event(
        source, project,
        "/".join(part for key in ("providerID", "id") if (part := text(names.get(key)))),
        upstream=ident, provider_session=source.provider_session_id,
        fresh=count(tokens.get("input")), cache_read=count(cached.get("read")),
        cache_write=count(cached.get("write")),
        output=count(tokens.get("output")) + count(tokens.get("reasoning")),
        at_ms=int(at) if isinstance(at, (int, float)) else None,
        request_key=f"{source.provider_session_id}:{ident}",
        cost_usd=float(cost) if isinstance(cost, (int, float)) and cost >= 0 else None,
    )


def _data(page: JsonValue | None) -> JsonValue:
    return page.get("data") if isinstance(page, dict) else None


def _next(page: JsonValue | None) -> str | None:
    cursor = page.get("cursor") if isinstance(page, dict) else None
    following = cursor.get("next") if isinstance(cursor, dict) else None
    return following if isinstance(following, str) and following else None
