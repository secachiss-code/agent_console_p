"""Requests of a usage report's filter, grouped with their cache diagnostics (0023)."""

from __future__ import annotations

import sqlite3
from contextlib import closing

from application.use_cases.usage_report_dto import CacheCell

_GAP = """CASE WHEN d.provider_request_key IS NULL THEN 'unknown'
    WHEN d.gap_ms IS NULL AND d.comparison_ref IS NULL THEN 'first'
    WHEN d.gap_ms IS NULL THEN 'unknown' WHEN d.gap_ms < 60000 THEN 'lt_1m'
    WHEN d.gap_ms < 300000 THEN '1_5m' WHEN d.gap_ms < 1800000 THEN '5_30m'
    WHEN d.gap_ms < 7200000 THEN '30_120m' ELSE 'gt_2h' END"""


def cache_cells(
    connection: sqlite3.Connection, where: str, params: list[object], known: str,
) -> tuple[CacheCell, ...]:
    """Exact requests (``known``: the precision column) of the ledger filter ``where``."""
    with closing(connection.execute(
        f"""SELECT e.agent_kind, e.model_name, {_GAP} AS gap,
        COALESCE(d.cause_code, 'none'), COALESCE(d.cause_origin, 'unknown'),
        COALESCE(d.observed_ttl, ''), COUNT(*), SUM(e.cache_read_tokens > 0),
        SUM(e.fresh_input_tokens), SUM(e.cache_write_tokens), SUM(e.cache_read_tokens),
        SUM(e.output_tokens), SUM(d.cache_write_5m), SUM(d.cache_write_1h),
        SUM(d.coverage = 'inconsistent')
        FROM (SELECT * FROM token_usage_events WHERE {where}) AS e
        LEFT JOIN cache_request_diagnostics AS d ON d.project_id = e.project_id
            AND d.agent_kind = e.agent_kind AND d.provider_request_key = e.provider_request_key
        WHERE {known} IS 1
        GROUP BY 1, 2, 3, 4, 5, 6""", params,
    )) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    return tuple(CacheCell(
        str(agent), str(model), str(gap), str(code), str(origin), str(ttl),
        *(_int(value) for value in counts[:6]),
        write_5m=_maybe(counts[6]), write_1h=_maybe(counts[7]), inconsistent=_int(counts[8]),
    ) for agent, model, gap, code, origin, ttl, *counts in rows)


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _maybe(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None

