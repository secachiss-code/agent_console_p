"""The likely reason one provider request read little of the prompt cache.

A request *lost* its cache when it had enough input to be cached
(``MIN_CACHED`` tokens) and read less than half of it from the cache. The
cause is chosen in this order, and its origin says how sure it is:

* ``provider``: a diagnosis the provider returned (only the direct API lab);
* ``observed``: an event of the log before the request: another model,
  compaction, other tools, a configuration or effort change, a resumed session;
* ``inferred``: the first request of a provider session, or a pause longer
  than the lifetime the cache most likely had;
* ``unknown``: nothing explains it.

A request that read most of its input from the cache has cause ``hit``. Gaps
are measured between the times the log recorded the requests, which may
differ from when they were sent.
"""

from __future__ import annotations

from dataclasses import dataclass

MIN_CACHED = 1024
_OBSERVED = ("model_changed", "compacted", "tools_changed", "config_changed", "effort_changed",
             "resumed")
_MINUTE = 60_000
_DEFAULT_TTL_MS = {"claude": 5 * _MINUTE, "codex": 30 * _MINUTE, "opencode": 30 * _MINUTE}
GAP_BUCKETS: tuple[tuple[str, int | None], ...] = (
    ("lt_1m", _MINUTE), ("1_5m", 5 * _MINUTE), ("5_30m", 30 * _MINUTE),
    ("30_120m", 120 * _MINUTE), ("gt_2h", None))


@dataclass(frozen=True, slots=True)
class CacheCause:
    code: str
    origin: str


def ttl_ms(agent: str, write_1h: int | None) -> int:
    """The lifetime a cache entry most likely had: 1 hour once a 1h write was seen."""
    if write_1h:
        return 60 * _MINUTE
    return _DEFAULT_TTL_MS.get(agent, 5 * _MINUTE)


def lost(fresh: int, write: int, read: int) -> bool:
    whole = fresh + write + read
    return whole >= MIN_CACHED and read * 2 < whole


def cause(
    agent: str, *, fresh: int, write: int, read: int, flags: tuple[str, ...],
    gap_ms: int | None, first: bool, ttl: int, provider: str = "",
) -> CacheCause:
    if provider:
        return CacheCause(provider, "provider")
    if not lost(fresh, write, read):
        return CacheCause("hit", "observed")
    for flag in _OBSERVED:
        if flag in flags:
            return CacheCause(flag, "observed")
    if first:
        return CacheCause("first_request", "inferred")
    if gap_ms is not None and gap_ms > ttl:
        return CacheCause("ttl_expired", "inferred")
    del agent
    return CacheCause("unknown", "unknown")


def gap_bucket(gap_ms: int | None) -> str:
    """``first`` without a previous request, else the bucket of the pause."""
    if gap_ms is None:
        return "first"
    for name, limit in GAP_BUCKETS:
        if limit is None or gap_ms < limit:
            return name
    return GAP_BUCKETS[-1][0]
