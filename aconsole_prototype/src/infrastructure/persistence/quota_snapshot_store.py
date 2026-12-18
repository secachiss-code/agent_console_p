"""Confirmed subscription windows, shared by projects using the same registered profile."""

from __future__ import annotations

from contextlib import closing
from time import time

from contracts.cli_limits_dto import CliQuotaWindow
from domain.policies.quota_policy import QuotaPolicy
from domain.policies.quota_window_state import QuotaWindowState
from infrastructure.persistence.project_registry_store import ProjectRegistryQuery


def save_windows(
    settings: ProjectRegistryQuery, profile: str, source: str,
    windows: tuple[CliQuotaWindow, ...], observed_ms: int,
) -> None:
    for window in windows:
        if not 0 <= window.used_percent <= 100 or window.resets_at is None:
            continue
        if window.resets_at * 1000 <= observed_ms:
            continue
        settings.execute(
            """INSERT INTO quota_snapshots (provider_id, window_kind, utilization_pct,
            resets_at_epoch_ms, source, updated_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(provider_id, window_kind) DO UPDATE SET
            utilization_pct = excluded.utilization_pct,
            resets_at_epoch_ms = excluded.resets_at_epoch_ms, source = excluded.source,
            updated_at_epoch_ms = excluded.updated_at_epoch_ms
            WHERE excluded.updated_at_epoch_ms >= quota_snapshots.updated_at_epoch_ms""",
            (profile, window.label, window.used_percent, window.resets_at * 1000,
             source, observed_ms),
        ).close()


def quota_report(settings: ProjectRegistryQuery) -> list[dict[str, object]]:
    """Only active, time-bounded windows of still-registered profiles."""
    with closing(settings.execute(
        """SELECT q.provider_id, q.window_kind, q.utilization_pct, q.resets_at_epoch_ms,
        q.source, q.updated_at_epoch_ms FROM quota_snapshots q
        JOIN agent_profiles p ON p.agent_id = q.provider_id
        WHERE q.resets_at_epoch_ms > ? AND q.updated_at_epoch_ms >= p.updated_at_epoch_ms
        ORDER BY q.provider_id, q.window_kind""",
        (int(time() * 1000),),
    )) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    result: list[dict[str, object]] = []
    for profile, kind, used, reset, source, updated in rows:
        if not isinstance(used, (float, int)) or not isinstance(reset, int):
            continue
        state = QuotaWindowState(str(profile), str(kind), float(used), reset / 1000)
        result.append({"profile_id": profile, "window_kind": kind, "used_percent": used,
                       "resets_at_ms": reset, "source": source, "observed_at_ms": updated,
                       "severity": QuotaPolicy().evaluate(state, False).severity.value})
    return result


def load_windows(
    settings: ProjectRegistryQuery, profile: str,
) -> tuple[tuple[CliQuotaWindow, ...], int | None]:
    """Last confirmed, still open windows of a profile and when the newest was seen."""
    with closing(settings.execute(
        """SELECT window_kind, utilization_pct, resets_at_epoch_ms, updated_at_epoch_ms
        FROM quota_snapshots WHERE provider_id = ? AND resets_at_epoch_ms > ?
        ORDER BY window_kind""",
        (profile, int(time() * 1000)),
    )) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    windows: list[CliQuotaWindow] = []
    newest: int | None = None
    for kind, used, reset, updated in rows:
        if not isinstance(used, (float, int)) or not isinstance(reset, int):
            continue
        windows.append(CliQuotaWindow(str(kind), float(used), reset // 1000))
        if isinstance(updated, int) and (newest is None or updated > newest):
            newest = updated
    return tuple(windows), newest
