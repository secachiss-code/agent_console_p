"""Extract the most recent observed subscription windows from a rollout batch."""

from __future__ import annotations

from contracts.cli_limits_dto import CliQuotaWindow
from infrastructure.agents.codex_quota_adapter import parse_window
from infrastructure.agents.usage_fact import epoch_ms, is_object


def observed_windows(
    rows: list[tuple[int, dict[str, object]]],
) -> tuple[tuple[int, tuple[CliQuotaWindow, ...]], ...]:
    found: list[tuple[int, tuple[CliQuotaWindow, ...]]] = []
    for _, row in rows:
        payload = row.get("payload")
        if row.get("type") != "event_msg" or not is_object(payload):
            continue
        limits = payload.get("rate_limits")
        if payload.get("type") != "token_count" or not is_object(limits):
            continue
        if limits.get("limit_id") not in (None, "codex"):
            continue
        at = epoch_ms(row.get("timestamp"))
        if at is None:
            continue
        windows: list[CliQuotaWindow] = []
        for key in ("primary", "secondary"):
            window = limits.get(key)
            if not is_object(window):
                continue
            if (parsed := parse_window(window)) is not None:
                windows.append(parsed)
        if windows:
            found.append((at, tuple(windows)))
    return tuple(found)
