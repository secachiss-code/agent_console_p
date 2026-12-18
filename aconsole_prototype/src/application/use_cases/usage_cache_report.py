"""The «Эффективность кэширования» part of a token usage report."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from application.use_cases.cache_miss_cause import GAP_BUCKETS
from application.use_cases.usage_report_dto import CacheCell, ProjectUsage

_GAPS = ("first", *(name for name, _ in GAP_BUCKETS), "unknown")


def cache_section(parts: Iterable[ProjectUsage]) -> dict[str, object]:
    """Prompt cache efficiency of the exact requests of the report's filter.

    ``R_tokens`` = read / (fresh + write + read); ``R_requests`` = requests that
    read anything / requests. Only rows that are exactly one request count;
    ``diagnosed`` says how many of them have a diagnostics row (0.2.27+).
    """
    parts = tuple(parts)
    if all(part.cache is None for part in parts):
        return {"known": False}
    cells = [cell for part in parts for cell in part.cache or ()]
    total = _cache_sum(cells)
    causes: defaultdict[tuple[str, str], list[CacheCell]] = defaultdict(list)
    gaps: defaultdict[str, list[CacheCell]] = defaultdict(list)
    models: defaultdict[str, list[CacheCell]] = defaultdict(list)
    for cell in cells:
        if cell.cause not in ("hit", "none"):
            causes[cell.cause, cell.origin].append(cell)
        gaps[cell.gap].append(cell)
        models[cell.model].append(cell)
    five = [cell.write_5m for cell in cells if cell.write_5m is not None]
    hour = [cell.write_1h for cell in cells if cell.write_1h is not None]
    return {
        "known": True, **total,
        "diagnosed": sum(cell.requests for cell in cells if cell.cause != "none"),
        "inconsistent": sum(cell.inconsistent for cell in cells),
        "causes": sorted(({"cause": cause, "origin": origin, **_cache_sum(group)}
                          for (cause, origin), group in causes.items()),
                         key=lambda row: (-_number(row["requests"]), str(row["cause"]))),
        "gaps": [{"gap": gap, **_cache_sum(gaps[gap])} for gap in _GAPS if gap in gaps],
        "models": sorted(({"model": model, **_cache_sum(group)}
                          for model, group in models.items()),
                         key=lambda row: (-_number(row["requests"]), str(row["model"]))),
        "ttl_writes": {"5m": sum(five) if five else None, "1h": sum(hour) if hour else None},
        "warming": {"requests": 0, "known": False},
    }


def _cache_sum(cells: Iterable[CacheCell]) -> dict[str, object]:
    requests = with_read = fresh = write = read = output = 0
    for cell in cells:
        requests += cell.requests
        with_read += cell.with_read
        fresh += cell.fresh
        write += cell.cache_write
        read += cell.cache_read
        output += cell.output
    whole = fresh + write + read
    return {"requests": requests, "with_read": with_read, "fresh": fresh, "cache_write": write,
            "cache_read": read, "output": output, "input": whole,
            "r_tokens": round(read * 100 / whole, 2) if whole else None,
            "r_requests": round(with_read * 100 / requests, 2) if requests else None}


def _number(value: object) -> int:
    return value if isinstance(value, int) else 0
