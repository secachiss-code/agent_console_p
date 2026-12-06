"""I21: suppress repeated processing of the daemon's own vault export.

The fixture exports one note through I25, then delivers the same watchdog
notification twice. Both notifications are echoes and must be dropped. A user
then appends a line outside the managed block; the first notification of that
external digest reaches the observer exactly once and the next one is only a
burst repeat.

The boundary cases keep the same digest on a second path (it must not inherit
another path's key), expire the bounded echo window, and deliver three
concurrent notifications for one external edit. Exactly one event may survive
each burst.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from infrastructure.vault.vault_reconciler import ContentDigest
from infrastructure.vault.vault_watcher import (
    ExportEchoRegistry,
    ObservedChange,
    VaultWatcher,
    canonical_path,
)
from infrastructure.vault.vault_writer import WriteKind, replace_note

_BASE = (
    b"---\r\n"
    b"slug: index-strategy\r\n"
    b"revision: 2\r\n"
    b"status: in_progress\r\n"
    b"---\r\n"
    b"\r\n"
    b"## User notes\r\n"
    b"Keep this paragraph unchanged.\r\n"
    b"\r\n"
    b"<!-- aconsole:managed:start -->\r\n"
    b"Revision 2. Linked node a.\r\n"
    b"<!-- aconsole:managed:end -->\r\n"
)
_EXPORTED = _BASE.replace(
    b"Revision 2. Linked node a.\r\n",
    b"Revision 3. Linked node a and b.\r\n",
)
_EXTERNAL = _EXPORTED.replace(
    b"Keep this paragraph unchanged.\r\n",
    b"Keep this paragraph unchanged.\r\nA user paragraph written outside.\r\n",
)


class _Clock:
    def __init__(self, now: float = 1_700_000_000.0) -> None:
        self.now: float = now

    def __call__(self) -> float:
        return self.now


def _write(path: Path, payload: bytes) -> None:
    _ = path.write_bytes(payload)


def test_two_export_notifications_are_suppressed_then_external_change_once(
    tmp_path: Path,
) -> None:
    asyncio.run(_export_then_external(tmp_path))


async def _export_then_external(tmp_path: Path) -> None:
    path = tmp_path / "index-strategy.md"
    _write(path, _BASE)
    calls: list[ObservedChange] = []
    watcher = VaultWatcher(
        registry=ExportEchoRegistry(window_seconds=60.0),
        reconciler=calls.append,
    )

    exported = replace_note(path, ContentDigest.of(_BASE), _EXPORTED)
    assert exported.kind is WriteKind.REPLACED

    assert await watcher.on_change(path) is None
    assert await watcher.on_change(path) is None
    assert watcher.suppressed_count == 2
    assert watcher.processed_count == 0
    assert calls == []

    _write(path, _EXTERNAL)
    first = await watcher.on_change(path)
    second = await watcher.on_change(path)

    assert first is not None
    assert second is None
    assert first.path == path
    assert first.canonical_path == canonical_path(path)
    assert first.digest == ContentDigest.of(_EXTERNAL)
    assert first.content == _EXTERNAL
    assert b"A user paragraph written outside." in first.content
    assert first.previous_digest == ContentDigest.of(_EXPORTED)
    assert first.revision.content == _EXTERNAL
    assert first.revision.digest == ContentDigest.of(_EXTERNAL)
    assert watcher.processed_count == 1
    assert watcher.suppressed_count == 3
    assert calls == [first]


def test_same_export_digest_on_another_path_is_not_suppressed(tmp_path: Path) -> None:
    asyncio.run(_two_paths(tmp_path))


async def _two_paths(tmp_path: Path) -> None:
    exported_path = tmp_path / "exported.md"
    other_path = tmp_path / "other.md"
    _write(exported_path, _EXPORTED)
    _write(other_path, _EXPORTED)
    watcher = VaultWatcher(
        registry=ExportEchoRegistry(window_seconds=60.0),
        exported={exported_path: ContentDigest.of(_EXPORTED)},
    )

    assert await watcher.on_change(exported_path) is None

    other = await watcher.on_change(other_path)
    assert other is not None
    assert other.path == other_path
    assert other.canonical_path == canonical_path(other_path)
    assert other.digest == ContentDigest.of(_EXPORTED)
    assert other.content == _EXPORTED
    assert watcher.processed_count == 1
    assert watcher.suppressed_count == 1


def test_echo_window_is_bounded_and_then_the_same_digest_is_observed(
    tmp_path: Path,
) -> None:
    asyncio.run(_window_expiry(tmp_path))


async def _window_expiry(tmp_path: Path) -> None:
    path = tmp_path / "index-strategy.md"
    _write(path, _EXPORTED)
    clock = _Clock()
    watcher = VaultWatcher(
        registry=ExportEchoRegistry(window_seconds=5.0, clock=clock),
        exported={path: ContentDigest.of(_EXPORTED)},
    )

    assert await watcher.on_change(path) is None
    assert watcher.suppressed_count == 1

    clock.now += 5.0
    expired = await watcher.on_change(path)

    assert expired is not None
    assert expired.digest == ContentDigest.of(_EXPORTED)
    assert watcher.processed_count == 1
    assert watcher.pending_paths == 1


def test_concurrent_external_notifications_collapse_to_one_event(tmp_path: Path) -> None:
    asyncio.run(_concurrent_notifications(tmp_path))


async def _concurrent_notifications(tmp_path: Path) -> None:
    path = tmp_path / "index-strategy.md"
    _write(path, _EXTERNAL)
    watcher = VaultWatcher(registry=ExportEchoRegistry(window_seconds=60.0))

    results = await asyncio.gather(
        watcher.on_change(path),
        watcher.on_change(path),
        watcher.on_change(path),
    )

    observed = [result for result in results if result is not None]
    assert len(observed) == 1
    assert observed[0].digest == ContentDigest.of(_EXTERNAL)
    assert watcher.processed_count == 1
    assert watcher.suppressed_count == 2
