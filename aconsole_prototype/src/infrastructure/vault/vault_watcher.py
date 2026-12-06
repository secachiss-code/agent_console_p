"""Suppress the repeat processing of the daemon's own vault export (I21).

A file watcher reports one write as a burst of several notifications. The
daemon also receives notifications for the bytes that I25 has just written
itself. Re-processing those notifications would make the daemon import its own
export as if a user had edited the note.

The watcher therefore remembers a pair of the canonical path and the digest of
the bytes written by the export. Two notifications of that same export are
suppressed for a bounded window. The first different digest is emitted exactly
once and all later notifications carrying the same external digest are
collapsed into that one event. A key always includes the canonical path, so the
same digest on another note is not suppressed by somebody else's export.

The watcher does not perform the database side of reconciliation. It returns an
:class:`ObservedChange` with the observed revision; an optional callback can
receive that event once, which lets the composition root hand it to I20 without
the watcher depending on the database.
"""

from __future__ import annotations

import inspect
import os
import threading
import time
import weakref
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast, final, override

from infrastructure.vault.vault_reconciler import ContentDigest, NoteRevision

__all__ = [
    "DEFAULT_ECHO_WINDOW_SECONDS",
    "DEFAULT_MAX_DIGESTS_PER_PATH",
    "DEFAULT_MAX_PATHS",
    "EchoBook",
    "EchoRegistry",
    "ExportEchoRegistry",
    "ExportRegistry",
    "ObservedChange",
    "VaultWatcher",
    "canonical_path",
    "clear_exports",
    "note_export",
    "on_change",
    "record_export",
    "remember_export",
    "reset_export_history",
]

DEFAULT_ECHO_WINDOW_SECONDS = 30.0
DEFAULT_MAX_PATHS = 1024
DEFAULT_MAX_DIGESTS_PER_PATH = 8

_MISSING = object()
type _Clock = Callable[[], float]
type _Handler = Callable[..., object]


@dataclass(frozen=True, slots=True, init=False)
class ObservedChange:
    """One non-echo note change that should be passed to I20.

    ``digest`` is computed from the bytes currently on disk unless the caller
    supplies an explicit digest. ``path`` is the path as reported by the
    watcher and ``canonical_path`` is the normalized key used by the export
    registry. ``previous_digest`` is the last digest seen for this path, which
    is useful when explaining why an event was emitted.
    """

    path: Path
    digest: ContentDigest
    content: bytes
    previous_digest: ContentDigest | None
    canonical_path: Path
    decision: object | None

    def __init__(
        self,
        path: Path | str,
        digest: object = _MISSING,
        *,
        content: object = _MISSING,
        bytes: object = _MISSING,
        raw: object = _MISSING,
        text: object = _MISSING,
        data: object = _MISSING,
        observed_digest: object = _MISSING,
        previous_digest: object = None,
        canonical_path: Path | str | None = None,
        decision: object = None,
    ) -> None:
        payload = _first_present(content, bytes, raw, text, data)
        raw_bytes = b"" if payload is _MISSING else _payload_bytes(payload)
        supplied = _first_present(digest, observed_digest)
        resolved = ContentDigest.of(raw_bytes) if supplied is _MISSING else _as_digest(supplied)
        source = Path(path)
        key_path = _canonical_path(source) if canonical_path is None else Path(canonical_path)
        object.__setattr__(self, "path", source)
        object.__setattr__(self, "digest", resolved)
        object.__setattr__(self, "content", raw_bytes)
        object.__setattr__(
            self,
            "previous_digest",
            None if previous_digest is None else _as_digest(previous_digest),
        )
        object.__setattr__(self, "canonical_path", key_path)
        object.__setattr__(self, "decision", decision)

    @property
    def actual(self) -> ContentDigest:
        return self.digest

    @property
    def actual_digest(self) -> ContentDigest:
        return self.digest

    @property
    def observed_digest(self) -> ContentDigest:
        return self.digest

    @property
    def hash(self) -> str:
        return self.digest.value

    @property
    def sha256(self) -> str:
        return self.digest.value

    @property
    def hexdigest(self) -> str:
        return self.digest.value

    @property
    def bytes(self) -> bytes:
        return self.content

    @property
    def raw(self) -> bytes:
        return self.content

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="surrogateescape")

    @property
    def note_path(self) -> Path:
        return self.path

    @property
    def file(self) -> Path:
        return self.path

    @property
    def revision(self) -> NoteRevision:
        return NoteRevision(
            content=self.content,
            digest=self.digest,
            reference=str(self.path),
        )

    @property
    def kind(self) -> str:
        return "external"

    @property
    def external(self) -> bool:
        return True

    @property
    def is_external(self) -> bool:
        return True

    @property
    def echo(self) -> bool:
        return False

    @property
    def is_echo(self) -> bool:
        return False

    @property
    def suppressed(self) -> bool:
        return False

    @property
    def changed(self) -> bool:
        return True

    def with_decision(self, decision: object) -> ObservedChange:
        """Return the same observation with a reconciliation result attached."""
        return ObservedChange(
            self.path,
            self.digest,
            content=self.content,
            previous_digest=self.previous_digest,
            canonical_path=self.canonical_path,
            decision=decision,
        )

    @override
    def __str__(self) -> str:
        return f"observed {self.digest.value} at {self.path}"


@dataclass(frozen=True, slots=True)
class _Seen:
    digest: ContentDigest
    echoed: bool


@final
class ExportEchoRegistry:
    """Bounded map of ``(canonical path, export digest)`` pairs.

    Every entry expires after ``window_seconds``. Remembering the same pair
    refreshes only that entry; a burst of identical notifications therefore
    stays suppressed for the whole window without growing the map. The number
    of paths and the number of digests per path are also capped, so a noisy
    directory cannot make the registry unbounded.
    """

    def __init__(
        self,
        window_seconds: float | None = None,
        *,
        ttl_seconds: float | None = None,
        window: float | None = None,
        max_age_seconds: float | None = None,
        clock: object | None = None,
        max_paths: int = DEFAULT_MAX_PATHS,
        max_digests_per_path: int = DEFAULT_MAX_DIGESTS_PER_PATH,
    ) -> None:
        if max_paths <= 0:
            raise ValueError("max_paths must be positive")
        if max_digests_per_path <= 0:
            raise ValueError("max_digests_per_path must be positive")
        selected = _first_present(window_seconds, ttl_seconds, window, max_age_seconds)
        resolved_window = (
            DEFAULT_ECHO_WINDOW_SECONDS if selected is _MISSING else _as_float(selected)
        )
        if resolved_window < 0:
            raise ValueError("echo window must not be negative")
        self._window_seconds = resolved_window
        self._clock = _as_clock(clock)
        self._max_paths = max_paths
        self._max_digests_per_path = max_digests_per_path
        self._entries: dict[str, OrderedDict[str, float]] = {}
        self._lock = threading.RLock()

    @property
    def window_seconds(self) -> float:
        return self._window_seconds

    @property
    def ttl_seconds(self) -> float:
        return self._window_seconds

    @property
    def window(self) -> float:
        return self._window_seconds

    def remember(
        self,
        path: object,
        digest: object = _MISSING,
        *,
        at: float | None = None,
    ) -> ContentDigest:
        """Remember one exported digest for one canonical path."""
        source, supplied = _export_pair(path, digest)
        resolved = _as_digest(supplied)
        key = _canonical_text(source)
        now = self._now(at)
        with self._lock:
            self._prune_locked(now)
            entries: OrderedDict[str, float] | None = self._entries.get(key)
            if entries is None:
                while len(self._entries) >= self._max_paths:
                    oldest = next(iter(self._entries))
                    del self._entries[oldest]
                entries = OrderedDict[str, float]()
                self._entries[key] = entries
            entries[resolved.value] = now + self._window_seconds
            entries.move_to_end(resolved.value)
            while len(entries) > self._max_digests_per_path:
                oldest_digest = next(iter(entries))
                del entries[oldest_digest]
        return resolved

    def matches(
        self,
        path: Path | str,
        digest: object,
        *,
        at: float | None = None,
    ) -> bool:
        """Return whether this exact path and digest were exported recently."""
        resolved = _as_digest(digest)
        key = os.fspath(_canonical_path(path))
        now = self._now(at)
        with self._lock:
            self._prune_locked(now)
            entries = self._entries.get(key)
            if entries is None:
                return False
            expiry = entries.get(resolved.value)
            return expiry is not None and expiry > now

    def remember_digest(
        self,
        path: object,
        digest: object = _MISSING,
        *,
        at: float | None = None,
    ) -> ContentDigest:
        """Alias for :meth:`remember`."""
        return self.remember(path, digest, at=at)

    def record(
        self,
        path: object,
        digest: object = _MISSING,
        *,
        at: float | None = None,
    ) -> ContentDigest:
        """Alias for :meth:`remember` used by composition code."""
        return self.remember(path, digest, at=at)

    def note(
        self,
        path: object,
        digest: object = _MISSING,
        *,
        at: float | None = None,
    ) -> ContentDigest:
        """Alias for :meth:`remember` used by echo-book callers."""
        return self.remember(path, digest, at=at)

    def add(
        self,
        path: object,
        digest: object = _MISSING,
        *,
        at: float | None = None,
    ) -> ContentDigest:
        """Alias for :meth:`remember`."""
        return self.remember(path, digest, at=at)

    def is_suppressed(
        self,
        path: Path | str,
        digest: object,
        *,
        at: float | None = None,
    ) -> bool:
        """Alias for :meth:`matches` phrased as the watcher decision."""
        return self.matches(path, digest, at=at)

    def contains(
        self,
        path: Path | str,
        digest: object,
        *,
        at: float | None = None,
    ) -> bool:
        """Alias for :meth:`matches`."""
        return self.matches(path, digest, at=at)

    def forget(self, path: Path | str, digest: object | None = None) -> None:
        """Remove one digest, or every digest, remembered for a path."""
        key = os.fspath(_canonical_path(path))
        with self._lock:
            if digest is None:
                _ = self._entries.pop(key, None)
                return
            resolved = _as_digest(digest)
            entries = self._entries.get(key)
            if entries is None:
                return
            _ = entries.pop(resolved.value, None)
            if not entries:
                _ = self._entries.pop(key, None)

    def clear(self, path: Path | str | None = None) -> None:
        """Remove one path, or every remembered export when path is ``None``."""
        with self._lock:
            if path is None:
                self._entries.clear()
                return
            _ = self._entries.pop(os.fspath(_canonical_path(path)), None)

    @property
    def pending_paths(self) -> int:
        now = self._now(None)
        with self._lock:
            self._prune_locked(now)
            return len(self._entries)

    @property
    def pending_digests(self) -> int:
        now = self._now(None)
        with self._lock:
            self._prune_locked(now)
            return sum(len(entries) for entries in self._entries.values())

    def __len__(self) -> int:
        return self.pending_paths

    def __contains__(self, item: object) -> bool:
        if isinstance(item, tuple):
            pair = cast(tuple[object, ...], item)
            if len(pair) == 2:
                path, digest = pair
                return self.matches(cast(Path | str, path), digest)
        return False

    def _now(self, at: float | None) -> float:
        return self._clock() if at is None else float(at)

    def _prune_locked(self, now: float) -> None:
        for key in tuple(self._entries):
            entries = self._entries[key]
            for digest in tuple(entries):
                if entries[digest] <= now:
                    del entries[digest]
            if not entries:
                del self._entries[key]


ExportRegistry = ExportEchoRegistry
EchoRegistry = ExportEchoRegistry
EchoBook = ExportEchoRegistry

_REGISTRIES: weakref.WeakSet[ExportEchoRegistry] = weakref.WeakSet()
_REGISTRIES_LOCK = threading.Lock()


def register_export_registry(registry: ExportEchoRegistry) -> None:
    """Include ``registry`` in the fan-out used by the I25 writer."""
    with _REGISTRIES_LOCK:
        _REGISTRIES.add(registry)


@final
class VaultWatcher:
    """Collapse file notifications and suppress echoes of our own exports."""

    def __init__(
        self,
        registry: ExportEchoRegistry | None = None,
        *,
        echo_registry: ExportEchoRegistry | None = None,
        export_registry: ExportEchoRegistry | None = None,
        echo_book: ExportEchoRegistry | None = None,
        exports: ExportEchoRegistry | Mapping[object, object] | None = None,
        exported: Mapping[object, object] | None = None,
        exported_digests: Mapping[object, object] | None = None,
        reconciler: object = None,
        reconcile: object = None,
        reconcile_fn: object = None,
        sink: object = None,
        handler: object = None,
        callback: object = None,
        on_observed: object = None,
        on_change: object = None,
        clock: object | None = None,
        window_seconds: float | None = None,
        ttl_seconds: float | None = None,
        window: float | None = None,
        max_paths: int = DEFAULT_MAX_PATHS,
        max_seen_paths: int | None = None,
    ) -> None:
        seed: Mapping[object, object] | None = exported
        if seed is None:
            seed = exported_digests
        chosen = registry
        if chosen is None:
            chosen = echo_registry
        if chosen is None:
            chosen = export_registry
        if chosen is None:
            chosen = echo_book
        if isinstance(exports, ExportEchoRegistry):
            if chosen is None:
                chosen = exports
        elif exports is not None:
            seed = exports
        if chosen is None:
            if (
                window_seconds is not None
                or ttl_seconds is not None
                or window is not None
                or clock is not None
            ):
                chosen = ExportEchoRegistry(
                    window_seconds=window_seconds,
                    ttl_seconds=ttl_seconds,
                    window=window,
                    clock=clock,
                    max_paths=max_paths,
                )
            else:
                chosen = _GLOBAL_EXPORT_REGISTRY
        register_export_registry(chosen)
        self._registry = chosen
        selected_handler = _first_present(
            reconciler,
            reconcile,
            reconcile_fn,
            sink,
            handler,
            callback,
            on_observed,
            on_change,
        )
        self._handler = _as_handler(selected_handler)
        self._max_seen_paths = max_paths if max_seen_paths is None else max_seen_paths
        if self._max_seen_paths <= 0:
            raise ValueError("max_seen_paths must be positive")
        self._seen: OrderedDict[str, _Seen] = OrderedDict()
        self._lock = threading.RLock()
        self._suppressed_count = 0
        self._processed_count = 0
        if seed is not None:
            for path, digest in seed.items():
                _ = chosen.remember(cast(Path | str, path), digest)

    @property
    def registry(self) -> ExportEchoRegistry:
        return self._registry

    @property
    def export_registry(self) -> ExportEchoRegistry:
        return self._registry

    @property
    def echo_registry(self) -> ExportEchoRegistry:
        return self._registry

    @property
    def echo_book(self) -> ExportEchoRegistry:
        return self._registry

    @property
    def suppressed_count(self) -> int:
        return self._suppressed_count

    @property
    def suppressed_events(self) -> int:
        return self._suppressed_count

    @property
    def processed_count(self) -> int:
        return self._processed_count

    @property
    def emitted_count(self) -> int:
        return self._processed_count

    @property
    def pending_paths(self) -> int:
        with self._lock:
            return len(self._seen)

    def remember_export(
        self,
        path: object,
        digest: object = _MISSING,
        *,
        at: float | None = None,
    ) -> ContentDigest:
        """Remember the digest of bytes that the daemon has just exported."""
        return self._registry.remember(path, digest, at=at)

    def record_export(
        self,
        path: object,
        digest: object = _MISSING,
        *,
        at: float | None = None,
    ) -> ContentDigest:
        """Alias for :meth:`remember_export`."""
        return self.remember_export(path, digest, at=at)

    def note_export(
        self,
        path: object,
        digest: object = _MISSING,
        *,
        at: float | None = None,
    ) -> ContentDigest:
        """Alias for :meth:`remember_export`."""
        return self.remember_export(path, digest, at=at)

    def remember(
        self,
        path: object,
        digest: object = _MISSING,
        *,
        at: float | None = None,
    ) -> ContentDigest:
        """Alias for :meth:`remember_export`."""
        return self.remember_export(path, digest, at=at)

    def record(
        self,
        path: object,
        digest: object = _MISSING,
        *,
        at: float | None = None,
    ) -> ContentDigest:
        """Alias for :meth:`remember_export`."""
        return self.remember_export(path, digest, at=at)

    def forget(self, path: Path | str, digest: object | None = None) -> None:
        self._registry.forget(path, digest)
        with self._lock:
            _ = self._seen.pop(os.fspath(_canonical_path(path)), None)

    def clear(self, path: Path | str | None = None) -> None:
        self._registry.clear(path)
        with self._lock:
            if path is None:
                self._seen.clear()
                self._suppressed_count = 0
                self._processed_count = 0
            else:
                _ = self._seen.pop(os.fspath(_canonical_path(path)), None)

    def reset(self) -> None:
        """Forget every export, digest, and counter."""
        self.clear()

    async def on_change(
        self,
        path: Path | str,
        *,
        digest: object = None,
    ) -> ObservedChange | None:
        """Return one non-echo change, or ``None`` for an echo or a burst.

        The current bytes are read for every notification. A digest that is
        still in the export registry is an echo and never reaches a callback.
        A different external digest is emitted once; a second notification
        with the same digest is collapsed even after the export window ends.
        """
        source = Path(path)
        key_path = _canonical_path(source)
        key = os.fspath(key_path)
        supplied = _MISSING if digest is None else digest
        with self._lock:
            content = _read_note(key_path)
            if content is None:
                return None
            observed = ContentDigest.of(content) if supplied is _MISSING else _as_digest(supplied)
            previous = self._seen.get(key)
            if self._registry.matches(key_path, observed):
                self._suppressed_count += 1
                self._remember_seen_locked(key, _Seen(observed, echoed=True))
                return None
            if previous is not None and previous.digest == observed and not previous.echoed:
                self._suppressed_count += 1
                return None
            self._registry.forget(key_path)
            self._remember_seen_locked(key, _Seen(observed, echoed=False))
            self._processed_count += 1
            change = ObservedChange(
                source,
                observed,
                content=content,
                previous_digest=None if previous is None else previous.digest,
                canonical_path=key_path,
            )
        if self._handler is not None:
            result = await _dispatch(self._handler, change)
            if isinstance(result, ObservedChange):
                return result
            if result is not None:
                change = change.with_decision(result)
        return change

    async def observe(
        self,
        path: Path | str,
        *,
        digest: object = None,
    ) -> ObservedChange | None:
        """Alias for :meth:`on_change`."""
        return await self.on_change(path, digest=digest)

    async def observe_change(
        self,
        path: Path | str,
        *,
        digest: object = None,
    ) -> ObservedChange | None:
        """Alias for :meth:`on_change`."""
        return await self.on_change(path, digest=digest)

    async def close(self) -> None:
        """Stop accepting events; the registry may still be used by the writer."""
        with self._lock:
            self._seen.clear()

    async def aclose(self) -> None:
        """Alias for :meth:`close`."""
        await self.close()

    def stop(self) -> None:
        """Synchronous shutdown alias for :meth:`close`."""
        with self._lock:
            self._seen.clear()

    async def __aenter__(self) -> VaultWatcher:
        return self

    async def __aexit__(
        self,
        exc_type: object,
        exc: object,
        traceback: object,
    ) -> None:
        await self.close()

    def _remember_seen_locked(self, key: str, seen: _Seen) -> None:
        self._seen[key] = seen
        self._seen.move_to_end(key)
        while len(self._seen) > self._max_seen_paths:
            _ = self._seen.popitem(last=False)


def remember_export(
    path: object,
    digest: object = _MISSING,
    *,
    at: float | None = None,
) -> ContentDigest:
    """Record an I25 export in every live watcher registry."""
    with _REGISTRIES_LOCK:
        registries = tuple(_REGISTRIES)
    resolved: ContentDigest | None = None
    for registry in registries:
        resolved = registry.remember(path, digest, at=at)
    if resolved is None:
        resolved = _GLOBAL_EXPORT_REGISTRY.remember(path, digest, at=at)
    return resolved


def note_export(
    path: object,
    digest: object = _MISSING,
    *,
    at: float | None = None,
) -> ContentDigest:
    """Alias for :func:`remember_export`."""
    return remember_export(path, digest, at=at)


def record_export(
    path: object,
    digest: object = _MISSING,
    *,
    at: float | None = None,
) -> ContentDigest:
    """Alias for :func:`remember_export`."""
    return remember_export(path, digest, at=at)


def clear_exports(path: Path | str | None = None) -> None:
    """Clear remembered exports in all live registries."""
    with _REGISTRIES_LOCK:
        registries = tuple(_REGISTRIES)
    for registry in registries:
        registry.clear(path)


def reset_export_history() -> None:
    """Clear every export registry and the default watcher's burst state."""
    _DEFAULT_WATCHER.clear()
    clear_exports()


async def on_change(
    path: Path | str,
    *,
    digest: object = None,
) -> ObservedChange | None:
    """Process one notification through the module default watcher."""
    return await _DEFAULT_WATCHER.on_change(path, digest=digest)


def canonical_path(path: Path | str) -> Path:
    """Return the normalized registry key for a note path."""
    return _canonical_path(path)


def _canonical_path(path: Path | str) -> Path:
    return Path(os.path.normcase(os.path.realpath(os.fspath(path))))


def _canonical_text(path: Path | str) -> str:
    return os.fspath(_canonical_path(path))


def _read_note(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


def _as_handler(value: object) -> _Handler | None:
    if value is None or value is _MISSING:
        return None
    if callable(value):
        return value
    for name in (
        "observe",
        "observe_change",
        "on_change",
        "handle",
        "process",
        "reconcile",
    ):
        candidate = _attribute(value, name)
        if candidate is not _MISSING and callable(candidate):
            return candidate
    raise TypeError("handler must be callable or expose an observe/on_change method")


async def _dispatch(handler: _Handler, change: ObservedChange) -> object:
    args, kwargs = _handler_invocation(handler, change)
    result = handler(*args, **kwargs)
    if inspect.isawaitable(result):
        return await cast(Awaitable[object], result)
    return result


def _handler_invocation(
    handler: _Handler,
    change: ObservedChange,
) -> tuple[tuple[object, ...], dict[str, object]]:
    try:
        parameters = tuple(inspect.signature(handler).parameters.values())
    except TypeError, ValueError:
        return (change,), {}
    positional = [
        parameter
        for parameter in parameters
        if parameter.kind
        in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    names = [parameter.name for parameter in positional]
    path_names = {"path", "note_path", "file", "canonical_path"}
    digest_names = {
        "digest",
        "observed_digest",
        "actual_digest",
        "content_digest",
        "sha256",
    }
    event_names = {"change", "event", "observed", "observation", "value"}
    variadic = any(parameter.kind is inspect.Parameter.VAR_POSITIONAL for parameter in parameters)
    if not variadic:
        if len(names) >= 3 and set(names[:3]) <= {"base", "local", "remote"}:
            return (change.digest, change.revision, change.revision), {}
        if len(names) >= 3 and names[0] in path_names:
            return (change.path, change.digest, change.content), {}
        if len(names) >= 2:
            if names[0] in path_names or names[0] not in event_names:
                if names[1] in digest_names or names[0] in path_names:
                    return (change.path, change.digest), {}
        if names:
            if names[0] in path_names:
                return (change.path,), {}
            if names[0] in digest_names:
                return (change.digest,), {}
        if not positional:
            for parameter in parameters:
                if parameter.kind is inspect.Parameter.KEYWORD_ONLY and parameter.name in {
                    "change",
                    "event",
                    "observed",
                    "observation",
                }:
                    return (), {parameter.name: change}
    return (change,), {}


def _as_clock(clock: object | None) -> _Clock:
    if clock is None:
        return time.monotonic
    if callable(clock):
        function = cast(Callable[[], object], clock)
        return lambda: _as_float(function())
    for name in ("monotonic", "now"):
        candidate = _attribute(clock, name)
        if candidate is not _MISSING and callable(candidate):
            function = cast(Callable[[], object], candidate)
            return lambda function=function: _as_float(function())
    raise TypeError("clock must be callable or expose monotonic()/now()")


def _as_float(value: object) -> float:
    if isinstance(value, bool):
        raise TypeError("numeric value expected")
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        return float(value)
    raise TypeError("numeric value expected")


def _first_present(*values: object) -> object:
    for value in values:
        if value is not None and value is not _MISSING:
            return value
    return _MISSING


def _export_pair(path: object, digest: object) -> tuple[Path | str, object]:
    if digest is not _MISSING:
        if not isinstance(path, (Path, str)):
            raise TypeError("export path must be a Path or text")
        return path, digest
    outcome_path = _attribute(path, "path")
    if outcome_path is _MISSING:
        outcome_path = _attribute(path, "note_path")
    if not isinstance(outcome_path, (Path, str)):
        raise TypeError("export path is required")
    return outcome_path, path


def _as_digest(value: object) -> ContentDigest:
    if isinstance(value, ContentDigest):
        return value
    if isinstance(value, NoteRevision):
        return value.digest
    if isinstance(value, str):
        return ContentDigest(value)
    if isinstance(value, bytes):
        return ContentDigest.of(value)
    if isinstance(value, bytearray):
        return ContentDigest.of(bytes(value))
    if isinstance(value, memoryview):
        return ContentDigest.of(value.tobytes())
    for name in (
        "digest",
        "actual",
        "actual_digest",
        "current_digest",
        "result_digest",
        "content_digest",
        "sha256",
        "hexdigest",
        "value",
    ):
        candidate = _attribute(value, name)
        if (
            candidate is not _MISSING
            and candidate is not None
            and candidate is not value
            and candidate != ""
        ):
            return _as_digest(candidate)
    content = _attribute(value, "content")
    if content is not _MISSING and content is not value:
        return ContentDigest.of(content)
    raise ValueError("content digest is required")


def _payload_bytes(value: object) -> bytes:
    if isinstance(value, NoteRevision):
        return value.content
    if isinstance(value, bytes):
        return value
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, memoryview):
        return value.tobytes()
    if isinstance(value, str):
        return value.encode("utf-8")
    if isinstance(value, ContentDigest):
        return value.value.encode("ascii")
    payload = _attribute(value, "content")
    if payload is _MISSING:
        payload = _attribute(value, "bytes")
    if payload is _MISSING:
        payload = _attribute(value, "text")
    if payload is _MISSING or payload is value:
        raise ValueError("note content must be bytes or text")
    return _payload_bytes(payload)


def _attribute(value: object, name: str) -> object:
    try:
        result: object = object.__getattribute__(value, name)  # pyright: ignore[reportAny]
    except AttributeError:
        return _MISSING
    return result


_GLOBAL_EXPORT_REGISTRY = ExportEchoRegistry()
register_export_registry(_GLOBAL_EXPORT_REGISTRY)
_DEFAULT_WATCHER = VaultWatcher(_GLOBAL_EXPORT_REGISTRY)
