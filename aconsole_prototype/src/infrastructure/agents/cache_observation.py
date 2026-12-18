"""What a provider log tells about the prompt cache of one request, next to its usage.

An observation names its request by the provider request key of the usage
event. ``flags`` are events seen in the log since the previous request that can
change the cached prefix: ``compacted``, ``tools_changed``, ``config_changed``,
``effort_changed``, ``resumed``, ``model_changed``. ``write_5m``/``write_1h``
split the cache write by lifetime when the provider reports it (``None``: not
reported). ``coverage`` is ``complete`` or ``inconsistent`` when the counters
of the record do not add up.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class CacheObservation:
    request_key: str
    metric_source: str
    flags: tuple[str, ...] = ()
    effort: str = ""
    write_5m: int | None = None
    write_1h: int | None = None
    coverage: str = "complete"
