"""Reuse a deterministic prefix only after the provider confirmed it (I12).

A provider KV cache may reuse the frozen prompt prefix from I11 only when the
exact same session, provider, and prefix bytes were already delivered. The
registry records that fact in D14's bounded tmpfs cache. Nothing is recorded
before the provider acknowledges the delivery: callers invoke
:meth:`DeliveredPrefixRegistry.confirm` only after the ACK.

The cache key frames each field with its UTF-8 byte length, so replacing one
of the three inputs always produces a different key, even when a value itself
contains the delimiter::

    ACONSOLE-DELIVERED-PREFIX/1|<len>:<session>|<len>:<provider>|<len>:<sha256>

Every lookup is a single cache read, which keeps the steady-state operation
``O(log N)`` in the cache index and ``O(1)`` in extra memory. A missing entry,
a write rejected by the bounded cache, or a restarted cache all return a miss;
callers then send the complete prefix rather than a tail alone.
"""

from __future__ import annotations

from typing import Protocol, final

__all__ = [
    "DELIVERED_MARKER",
    "KEY_SCHEMA",
    "DeliveredPrefixRegistry",
    "PrefixCache",
    "cache_key",
    "confirm",
    "was_delivered",
]

KEY_SCHEMA = "ACONSOLE-DELIVERED-PREFIX/1"
DELIVERED_MARKER = b"1"


class PrefixCache(Protocol):
    """The D14 cache surface needed to remember delivered prefixes."""

    def get(self, key: str) -> bytes | None: ...

    def put(self, key: str, value: bytes) -> bool: ...


@final
class DeliveredPrefixRegistry:
    """Remember which ``(session, provider, prefix)`` triples were ACKed."""

    def __init__(self, cache: PrefixCache | None) -> None:
        self._cache: PrefixCache | None = cache

    def confirm(
        self,
        session_id: str,
        provider_id: str,
        prefix_sha256: str,
    ) -> None:
        """Record a delivery after the provider acknowledged it.

        A rejected write is intentionally ignored: the next turn re-reads the
        cache, sees a miss, and resends the complete prefix. There is no
        in-memory fallback, so an unavailable or restarted cache also
        degrades to a safe miss.
        """
        cache = self._cache
        if cache is None:
            return
        _ = cache.put(
            cache_key(session_id, provider_id, prefix_sha256),
            DELIVERED_MARKER,
        )

    def was_delivered(
        self,
        session_id: str,
        provider_id: str,
        prefix_sha256: str,
    ) -> bool:
        """Return whether this exact prefix was confirmed for this cache key."""
        cache = self._cache
        if cache is None:
            return False
        value = cache.get(cache_key(session_id, provider_id, prefix_sha256))
        return value == DELIVERED_MARKER


def cache_key(
    session_id: str,
    provider_id: str,
    prefix_sha256: str,
) -> str:
    """Encode all three fields with unambiguous length-prefixed boundaries."""
    fields = tuple(_framed(value) for value in (session_id, provider_id, prefix_sha256))
    return KEY_SCHEMA + "|" + "|".join(fields)


def confirm(
    session_id: str,
    provider_id: str,
    prefix_sha256: str,
    *,
    cache: PrefixCache | None,
) -> None:
    """Module-level form of :meth:`DeliveredPrefixRegistry.confirm`."""
    DeliveredPrefixRegistry(cache).confirm(session_id, provider_id, prefix_sha256)


def was_delivered(
    session_id: str,
    provider_id: str,
    prefix_sha256: str,
    *,
    cache: PrefixCache | None,
) -> bool:
    """Module-level form of :meth:`DeliveredPrefixRegistry.was_delivered`."""
    return DeliveredPrefixRegistry(cache).was_delivered(session_id, provider_id, prefix_sha256)


def _framed(value: str) -> str:
    size = len(value.encode("utf-8"))
    return f"{size}:{value}"
