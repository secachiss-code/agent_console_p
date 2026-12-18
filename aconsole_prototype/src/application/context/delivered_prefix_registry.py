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

Since 0.2.27 the key may also name the generation of the history and the model
(``generation``/``model``, appended only when given, so old keys stay valid): a
compaction, reset or a restore of an unconfirmed history starts a new
generation and every earlier delivery stops counting. The value records how far
the delivery is confirmed, in this order: ``delivered`` (the provider ACKed
it), ``present`` (it is in the current history of the CLI), ``read`` (the
provider reported a cache read of it). Only a confirmed delivery lets a caller
send the tail alone; a write rejected by the cache or a restart is a miss.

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
PRESENT_MARKER = b"2"
READ_MARKER = b"3"
STATES = {DELIVERED_MARKER: "delivered", PRESENT_MARKER: "present", READ_MARKER: "read"}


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
        *,
        generation: int = 0,
        model: str = "",
        marker: bytes = DELIVERED_MARKER,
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
        key = cache_key(session_id, provider_id, prefix_sha256, generation=generation,
                        model=model)
        if marker not in STATES or (cache.get(key) or b"0") > marker:
            return
        _ = cache.put(key, marker)

    def state(
        self,
        session_id: str,
        provider_id: str,
        prefix_sha256: str,
        *,
        generation: int = 0,
        model: str = "",
    ) -> str:
        """``formed`` (nothing confirmed), ``delivered``, ``present`` or ``read``."""
        cache = self._cache
        if cache is None:
            return "formed"
        value = cache.get(cache_key(session_id, provider_id, prefix_sha256,
                                    generation=generation, model=model))
        return STATES.get(value or b"", "formed")

    def was_delivered(
        self,
        session_id: str,
        provider_id: str,
        prefix_sha256: str,
        *,
        generation: int = 0,
        model: str = "",
    ) -> bool:
        """Return whether this exact prefix was confirmed for this cache key."""
        return self.state(session_id, provider_id, prefix_sha256, generation=generation,
                          model=model) != "formed"


def cache_key(
    session_id: str,
    provider_id: str,
    prefix_sha256: str,
    *,
    generation: int = 0,
    model: str = "",
) -> str:
    """Encode all fields with unambiguous length-prefixed boundaries."""
    values = [session_id, provider_id, prefix_sha256]
    if generation or model:
        values += [str(generation), model]
    fields = tuple(_framed(value) for value in values)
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
