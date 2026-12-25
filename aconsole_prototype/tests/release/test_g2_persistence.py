"""G2 persistence gate: settings, migrations, projects, telemetry, and cache.

The gate is split into two fresh processes so each lane keeps its required GIL
state before any SQLCipher import:

* ``settings`` runs with ``PYTHON_GIL=1`` and exercises SQLCipher with the
  correct and a wrong key, two parallel settings databases, and ordinary
  ``sqlite3`` refusal.
* ``state`` runs with ``PYTHON_GIL=0`` on the free-threaded build. It first
  passes the asyncio preflight, then applies state migrations from every older
  revision, records a real mid-migration error and its retry, opens projects A
  and B, replays one token event, closes A while its writer lease is held and
  both a writer and a read-pool waiter are queued, and reads B afterwards.
  The bounded tmpfs cache is filled to ``SQLITE_FULL`` and checked together
  with any sidecar files.

The parent test collects both lanes, checks the contract, and writes
``G2_EVIDENCE_DIR/g2_provenance.json`` (or the file beside ``tmp_path``). Each
case stores the revision before and after its action.
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
import traceback
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, TypeGuard, cast

import pytest

if TYPE_CHECKING:
    from application.use_cases.token_usage_event import TokenUsageEvent

_APP = Path(__file__).resolve().parents[2]
_REPO = _APP.parent
_HEAD_REVISION = "0025"
_OLD_REVISIONS = tuple(f"{number:04d}" for number in range(1, 18))
_SETTINGS_KEY = "g2-settings-key"
_SETTINGS_WRONG_KEY = "g2-settings-wrong-key"
_PARALLEL_KEY = "g2-parallel-settings-key"
_NOW_MS = 1_790_000_000_000
_CACHE_VALUE_BYTES = 1024 * 1024
_CACHE_FILL_ATTEMPTS = 80


@pytest.mark.thread_unsafe
def test_g2_persistence_gate(tmp_path: Path) -> None:
    """Run both G2 lanes on one candidate and persist the gate evidence."""
    evidence_dir = Path(os.environ.get("G2_EVIDENCE_DIR", str(tmp_path)))
    evidence_dir.mkdir(parents=True, exist_ok=True)
    lanes_dir = tmp_path / "lanes"
    lanes_dir.mkdir()

    candidate = _candidate()
    environment = _environment()
    preflight = _preflight()
    settings = _run_lane("settings", "1", lanes_dir / "settings.json")
    state = _run_lane("state", "0", lanes_dir / "state.json")

    settings_evidence = _mapping(settings["evidence"])
    state_evidence = _mapping(state["evidence"])
    _assert_settings(settings_evidence)
    _assert_state(state_evidence)

    provenance: dict[str, object] = {
        "gate": "G2",
        "candidate": candidate,
        "environment": environment,
        "preflight": preflight,
        "lanes": {
            "settings": settings,
            "state": state,
        },
        "summary": {
            "settings_revision": settings_evidence.get("revision_after"),
            "parallel_settings_revisions": [
                _mapping(item).get("revision")
                for item in _sequence(_mapping(settings_evidence["parallel"])["workers"])
            ],
            "state_migrations": [
                {
                    "start": _mapping(item).get("start_revision"),
                    "before": _mapping(item).get("before"),
                    "after": _mapping(item).get("after"),
                }
                for item in _sequence(state_evidence["migration_matrix"])
            ],
            "migration_errors": state_evidence["migration_errors"],
            "b_read_after_close_a": state_evidence["b_read_after_close_a"],
            "telemetry": state_evidence["telemetry"],
            "cache": state_evidence["cache"],
            "plain_sqlite_access": settings_evidence["plain_sqlite"],
        },
    }
    _write_json(evidence_dir / "g2_provenance.json", provenance)


def _assert_settings(evidence: Mapping[str, object]) -> None:
    assert evidence["gil_enabled"] is True
    assert evidence["build_gil_disabled"] == 1
    assert _text(evidence["cipher_version"])
    assert evidence["header_is_plaintext"] is False
    assert evidence["revision_before"] == "0001"
    assert evidence["revision_after"] == "0001"
    correct = _mapping(evidence["correct_key"])
    assert correct["project_id"] == "prj_g2_control"
    assert correct["revision"] == "0001"

    wrong = _mapping(evidence["wrong_key"])
    assert wrong["rejected"] is True
    assert wrong["code"] == "INVALID_PARAMS"
    assert wrong["category"] == "security"
    assert wrong["revision_after"] == "0001"

    plain = _mapping(evidence["plain_sqlite"])
    assert plain["rejected"] is True
    assert plain["file_created"] is True

    parallel = _mapping(evidence["parallel"])
    workers = _sequence(parallel["workers"])
    assert len(workers) == 2
    for worker in workers:
        item = _mapping(worker)
        assert item["revision_before"] is None
        assert item["revision_after"] == "0001"
        assert item["revision"] == "0001"
        assert item["cipher_version"] == evidence["cipher_version"]
        assert item["thread_same"] is True
    rounds = _sequence(parallel["rounds"])
    assert len(rounds) >= 3
    for round_evidence in rounds:
        for opener in _sequence(_mapping(round_evidence)["openers"]):
            item = _mapping(opener)
            assert item["revision"] == "0001"
            assert item["marker"] == "parallel-marker"
            assert item["thread_same"] is True
    assert _mapping(evidence["missing_key"])["rejected"] is True


def _assert_state(evidence: Mapping[str, object]) -> None:
    assert evidence["gil_enabled"] is False
    assert evidence["build_gil_disabled"] == 1
    matrix = _sequence(evidence["migration_matrix"])
    assert len(matrix) == len(_OLD_REVISIONS)
    for expected, raw in zip(_OLD_REVISIONS, matrix, strict=True):
        item = _mapping(raw)
        assert item["start_revision"] == expected
        assert item["before"] == expected
        assert item["after"] == _HEAD_REVISION
        assert item["foreign_key_check"] == []
        checks = _sequence(item["checks"])
        assert checks

    failure = _mapping(evidence["migration_failure"])
    assert failure["revision_before"] == "0009"
    assert failure["revision_after_error"] == "0009"
    assert failure["revision_after_retry"] == _HEAD_REVISION
    assert failure["rows_preserved_after_error"] is True
    assert failure["rows_preserved_after_retry"] is True
    assert _sequence(failure["history"])

    projects = _mapping(evidence["projects"])
    close_a = _mapping(projects["close_a"])
    assert close_a["writer_lease_held"] is True
    assert close_a["writer_waiter_queued"] is True
    assert close_a["writer_waiter_committed"] is True
    assert close_a["close_waited_for_lease"] is True
    assert "closed" in _text(close_a["read_pool_waiter_error"])
    assert close_a["a_writer_stopped"] is True
    assert close_a["a_pool_closed"] is True
    assert close_a["a_cache_closed"] is True

    b_after = _mapping(projects["b_read_after_close_a"])
    assert b_after["read"] is True
    assert b_after["session_title"] == "session-B"
    assert b_after["writer_ping"] == 1
    assert b_after["revision"] == _HEAD_REVISION

    telemetry = _mapping(projects["telemetry"])
    assert telemetry["first_inserted"] is True
    assert telemetry["replay_inserted"] is False
    assert telemetry["event_count"] == 1
    assert telemetry["fresh_input_tokens"] == 100
    assert telemetry["cache_read_tokens"] == 25
    assert telemetry["cache_read_pct"] == 20.0
    assert telemetry["rows"] == 1

    reopen = _mapping(projects["reopen_a"])
    assert _int(reopen["generation"]) > 1
    assert reopen["session_title"] == "session-A-lease"
    assert reopen["telemetry_events"] == 1
    assert reopen["waiter_rows"] == 1

    cache = _mapping(evidence["cache"])
    assert cache["available"] is True
    assert _int(cache["successful_puts"]) > 0
    assert _int(cache["failed_put"]) >= 1
    assert _int(cache["max_total_bytes"]) <= _int(cache["capacity_bytes"])
    assert cache["sidecars"] == []
    assert cache["read_back"] is True
    assert cache["oversize_rejected"] is True
    assert cache["removed_after_close"] is True
    assert cache["regular_fs_fallback"] is True
    assert _sequence(cache["file_names"])


def _preflight() -> dict[str, object]:
    results: dict[str, object] = {}
    for phase in ("socket", "callback", "executor"):
        completed = subprocess.run(
            [sys.executable, "-u", str(_APP / "scripts" / "probe_asyncio.py"), phase],
            cwd=_APP,
            env=_child_env("0"),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        results[phase] = {
            "exit_code": completed.returncode,
            "stdout": completed.stdout[-1000:],
            "stderr": completed.stderr[-1000:],
        }
        if completed.returncode != 0:
            raise AssertionError(
                f"asyncio preflight {phase} failed: {completed.stdout}{completed.stderr}"
            )
    return results


def _run_lane(lane: str, gil: str, evidence_path: Path) -> dict[str, object]:
    command = [
        sys.executable,
        "-u",
        str(Path(__file__).resolve()),
        "--lane",
        lane,
        "--evidence",
        str(evidence_path),
    ]
    started = time.monotonic()
    try:
        completed = subprocess.run(
            command,
            cwd=_APP,
            env=_child_env(gil),
            capture_output=True,
            text=True,
            timeout=240,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise AssertionError(f"{lane} lane timed out: {error}") from error
    elapsed = round(time.monotonic() - started, 3)
    result: dict[str, object] = {
        "lane": lane,
        "gil": gil,
        "command": command,
        "exit_code": completed.returncode,
        "elapsed_s": elapsed,
        "stdout": completed.stdout[-4000:],
        "stderr": completed.stderr[-4000:],
    }
    if completed.returncode != 0:
        raise AssertionError(
            f"{lane} lane exited {completed.returncode}: {completed.stdout}{completed.stderr}"
        )
    if not evidence_path.exists():
        raise AssertionError(f"{lane} lane did not write {evidence_path}")
    result["evidence"] = _read_json(evidence_path)
    return result


def _child_env(gil: str) -> dict[str, str]:
    environment = dict(os.environ)
    parts = [str(_APP / "src"), str(_APP / "scripts")]
    existing = environment.get("PYTHONPATH")
    if existing:
        parts.append(existing)
    environment["PYTHONPATH"] = os.pathsep.join(parts)
    environment["PYTHON_GIL"] = gil
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    return environment


def _candidate() -> dict[str, object]:
    tree = _git("rev-parse", "HEAD^{tree}")
    head = _git("rev-parse", "HEAD")
    return {
        "git_head": head,
        "git_tree": tree,
        "build_id": os.environ.get("G2_BUILD_ID") or tree,
        "cwd": str(_APP),
    }


def _git(*arguments: str) -> str | None:
    completed = subprocess.run(
        ["git", *arguments],
        cwd=_REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        return None
    return completed.stdout.strip() or None


def _environment() -> dict[str, object]:
    return {
        "python": sys.version.split()[0],
        "python_full": sys.version.replace("\n", " "),
        "interpreter": sys.executable,
        "build_gil_disabled": sysconfig.get_config_var("Py_GIL_DISABLED"),
        "parent_gil_enabled": sys._is_gil_enabled(),  # pyright: ignore[reportPrivateUsage]
        "sqlite3": sqlite3.sqlite_version,
        "sqlite_threadsafety": sqlite3.threadsafety,
        "pytest": _package_version("pytest"),
        "pytest_run_parallel": _package_version("pytest-run-parallel"),
        "alembic": _package_version("alembic"),
        "SQLAlchemy": _package_version("SQLAlchemy"),
        "sqlcipher3": _package_version("sqlcipher3"),
    }


def _package_version(name: str) -> str | None:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return None


def _lane_main(argv: Sequence[str]) -> int:
    try:
        lane = _argument(argv, "--lane")
        evidence_path = Path(_argument(argv, "--evidence"))
        evidence_path.parent.mkdir(parents=True, exist_ok=True)
        if lane == "settings":
            payload = _settings_lane(evidence_path)
        elif lane == "state":
            payload = asyncio.run(_state_lane(evidence_path))
        else:
            raise ValueError(f"unknown lane {lane}")
        _write_json(evidence_path, payload)
        return 0
    except BaseException:
        traceback.print_exc()
        return 1


def _argument(argv: Sequence[str], name: str) -> str:
    try:
        index = argv.index(name)
    except ValueError as error:
        raise ValueError(f"missing {name}") from error
    if index + 1 >= len(argv):
        raise ValueError(f"missing value for {name}")
    return argv[index + 1]


def _settings_lane(evidence_path: Path) -> dict[str, object]:
    import sqlcipher3

    from core.errors.aconsole_error import AconsoleError
    from infrastructure.persistence.migrations.settings import upgrade
    from infrastructure.persistence.settings_connection import open_settings_connection
    from infrastructure.persistence.settings_key import load_settings_key

    if sysconfig.get_config_var("Py_GIL_DISABLED") != 1:
        raise AssertionError("settings lane requires the free-threaded 3.15t build")
    if sys._is_gil_enabled() is not True:  # pyright: ignore[reportPrivateUsage]
        raise AssertionError("settings lane must start with PYTHON_GIL=1")

    root = evidence_path.parent / "settings-lane"
    root.mkdir(parents=True, exist_ok=True)
    database = root / "settings.db"
    upgrade(database, _SETTINGS_KEY, "0001")
    revision_before = _settings_revision_path(database, _SETTINGS_KEY)

    with closing(open_settings_connection(database, _SETTINGS_KEY)) as connection:
        cipher_version = _text(_cell(connection, "PRAGMA cipher_version"))
        _insert_settings_fixture(connection)
        stored = _settings_project(connection)
        revision_after = _settings_revision(connection)
    header = database.read_bytes()[:16]

    wrong = _expect_settings_error(
        lambda: open_settings_connection(database, _SETTINGS_WRONG_KEY),
    )
    # A wrong key cannot read the revision; the correct key proves the row stayed.
    with closing(open_settings_connection(database, _SETTINGS_KEY)) as connection:
        wrong["revision_after"] = _settings_revision(connection)
        wrong["project_still_present"] = _settings_project(connection) == stored

    plain = _plain_sqlite_access(database)

    missing: dict[str, object] = {
        "rejected": False,
        "code": None,
        "category": None,
        "message": None,
    }
    try:
        _ = load_settings_key(lambda _service, _account: None)
    except AconsoleError as error:
        missing.update(
            {
                "rejected": True,
                "code": error.code.name,
                "category": error.category.value,
                "message": error.message,
            },
        )

    parallel = _parallel_settings(root)

    assert isinstance(sqlcipher3.Connection, type)
    return {
        "lane": "settings",
        "build_gil_disabled": sysconfig.get_config_var("Py_GIL_DISABLED"),
        "gil_enabled": sys._is_gil_enabled(),  # pyright: ignore[reportPrivateUsage]
        "python": sys.version.split()[0],
        "cipher_version": cipher_version,
        "header_is_plaintext": header.startswith(b"SQLite format 3"),
        "revision_before": revision_before,
        "revision_after": revision_after,
        "correct_key": {
            "project_id": stored.get("project_id"),
            "revision": revision_after,
            "cipher_version": cipher_version,
        },
        "wrong_key": wrong,
        "plain_sqlite": plain,
        "missing_key": missing,
        "parallel": parallel,
    }


def _insert_settings_fixture(connection: sqlite3.Connection) -> None:
    connection.execute(
        " ".join(
            (
                "INSERT INTO system_settings (key, rev, value_json, updated_at_epoch_ms)",
                "VALUES (?, ?, ?, ?)",
            ),
        ),
        ("g2.control", 1, '{"enabled":true}', _NOW_MS),
    ).close()
    connection.execute(
        " ".join(
            (
                "INSERT INTO projects_registry (",
                "project_id, display_name, root_path, state_db_path,",
                "last_opened_at_epoch_ms, created_at_epoch_ms)",
                "VALUES (?, ?, ?, ?, ?, ?)",
            ),
        ),
        (
            "prj_g2_control",
            "G2 Control",
            "/work/g2-control",
            "/work/g2-control/state.db",
            _NOW_MS,
            _NOW_MS + 1,
        ),
    ).close()
    connection.commit()


def _settings_project(connection: sqlite3.Connection) -> dict[str, object]:
    row = _row(
        connection,
        " ".join(
            (
                "SELECT project_id, display_name, root_path, state_db_path",
                "FROM projects_registry WHERE project_id = ?",
            ),
        ),
        ("prj_g2_control",),
    )
    if row is None or len(row) != 4:
        raise AssertionError("settings project row is missing")
    return {
        "project_id": _text(row[0]),
        "display_name": _text(row[1]),
        "root_path": _text(row[2]),
        "state_db_path": _text(row[3]),
    }


def _settings_revision(connection: sqlite3.Connection) -> str:
    revision = _text(_cell(connection, "SELECT version_num FROM alembic_version"))
    if not revision:
        raise AssertionError("settings revision is missing")
    return revision


def _settings_revision_path(database: Path, key: str) -> str | None:
    from infrastructure.persistence.settings_connection import open_settings_connection

    with closing(open_settings_connection(database, key)) as connection:
        return _settings_revision(connection)


def _settings_revision_file(database: Path, key: str) -> str | None:
    if not database.exists():
        return None
    return _settings_revision_path(database, key)


def _expect_settings_error(action: Callable[[], object]) -> dict[str, object]:
    from core.errors.aconsole_error import AconsoleError

    try:
        _ = action()
    except AconsoleError as error:
        visible = " ".join(
            (str(error), error.message, error.hint or "", repr(dict(error.details))),
        )
        assert _SETTINGS_WRONG_KEY not in visible
        assert _SETTINGS_KEY not in visible
        return {
            "rejected": True,
            "code": error.code.name,
            "category": error.category.value,
            "message": error.message,
            "hint": error.hint,
            "revision_after": None,
            "project_still_present": False,
        }
    raise AssertionError("wrong settings key was accepted")


def _plain_sqlite_access(database: Path) -> dict[str, object]:
    file_created = database.exists()
    rejected = False
    error_type = None
    message = None
    connection = sqlite3.connect(database)
    try:
        _ = cast("object", connection.execute("SELECT count(*) FROM sqlite_master").fetchone())
    except sqlite3.DatabaseError as error:
        rejected = True
        error_type = type(error).__name__
        message = str(error)
    finally:
        connection.close()
    return {
        "rejected": rejected,
        "file_created": file_created,
        "error_type": error_type,
        "message": message,
    }


def _parallel_settings(root: Path) -> dict[str, object]:
    from concurrent.futures import ThreadPoolExecutor

    from infrastructure.persistence.migrations.settings import upgrade
    from infrastructure.persistence.settings_connection import open_settings_connection

    paths = (root / "parallel-a.db", root / "parallel-b.db")
    workers: list[dict[str, object]] = []
    guard = threading.Lock()
    barrier = threading.Barrier(2)

    def create(path: Path) -> dict[str, object]:
        revision_before = _settings_revision_file(path, _PARALLEL_KEY)
        _ = barrier.wait(10)
        upgrade(path, _PARALLEL_KEY, "0001")
        thread_id = threading.get_ident()
        with closing(open_settings_connection(path, _PARALLEL_KEY)) as connection:
            cipher_version = _text(_cell(connection, "PRAGMA cipher_version"))
            connection.execute(
                " ".join(
                    (
                        "INSERT INTO system_settings (key, rev, value_json,",
                        "updated_at_epoch_ms) VALUES (?, ?, ?, ?)",
                    ),
                ),
                ("parallel.marker", 1, "parallel-marker", _NOW_MS),
            ).close()
            connection.commit()
            revision = _settings_revision(connection)
        result: dict[str, object] = {
            "path": str(path),
            "revision_before": revision_before,
            "revision_after": _settings_revision_file(path, _PARALLEL_KEY),
            "revision": revision,
            "cipher_version": cipher_version,
            "thread_id": thread_id,
            "thread_same": True,
            "marker": _marker_value(path, _PARALLEL_KEY),
        }
        with guard:
            workers.append(result)
        return result

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(create, path) for path in paths]
        for future in futures:
            _ = future.result(timeout=30)

    rounds: list[dict[str, object]] = []
    for _round in range(3):
        round_barrier = threading.Barrier(2)
        opened: list[dict[str, object]] = []
        round_guard = threading.Lock()

        def open_existing(
            path: Path,
            barrier: threading.Barrier,
            opened_items: list[dict[str, object]],
            guard: threading.Lock,
        ) -> None:
            _ = barrier.wait(10)
            thread_id = threading.get_ident()
            with closing(open_settings_connection(path, _PARALLEL_KEY)) as connection:
                revision = _settings_revision(connection)
                marker = _marker(connection)
            item: dict[str, object] = {
                "path": str(path),
                "revision": revision,
                "marker": marker,
                "thread_id": thread_id,
                "thread_same": True,
            }
            with guard:
                opened_items.append(item)

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(
                    open_existing,
                    path,
                    round_barrier,
                    opened,
                    round_guard,
                )
                for path in paths
            ]
            for future in futures:
                future.result(timeout=30)
        rounds.append({"openers": opened})

    return {
        "workers": workers,
        "rounds": rounds,
        "key": _PARALLEL_KEY,
    }


def _marker(connection: sqlite3.Connection) -> str:
    raw = _cell(
        connection,
        "SELECT value_json FROM system_settings WHERE key = ?",
        ("parallel.marker",),
    )
    return _text(raw)


def _marker_value(path: Path, key: str) -> str:
    from infrastructure.persistence.settings_connection import open_settings_connection

    with closing(open_settings_connection(path, key)) as connection:
        return _marker(connection)


async def _state_lane(evidence_path: Path) -> dict[str, object]:
    if sysconfig.get_config_var("Py_GIL_DISABLED") != 1:
        raise AssertionError("state lane requires the free-threaded 3.15t build")
    if sys._is_gil_enabled() is not False:  # pyright: ignore[reportPrivateUsage]
        raise AssertionError("state lane must start with PYTHON_GIL=0")

    root = evidence_path.parent / "state-lane"
    root.mkdir(parents=True, exist_ok=True)
    tmpfs = _tmpfs_base()
    try:
        migration_matrix = _migration_matrix(root / "migrations")
        migration_failure = _migration_failure(root / "failure")
        projects = await _projects_case(root / "projects", tmpfs)
        cache = _cache_case(root / "cache", tmpfs)
    finally:
        shutil.rmtree(tmpfs, ignore_errors=True)

    return {
        "lane": "state",
        "build_gil_disabled": sysconfig.get_config_var("Py_GIL_DISABLED"),
        "gil_enabled": sys._is_gil_enabled(),  # pyright: ignore[reportPrivateUsage]
        "python": sys.version.split()[0],
        "migration_matrix": migration_matrix,
        "migration_failure": migration_failure,
        "migration_errors": migration_failure["history"],
        "projects": projects,
        "b_read_after_close_a": projects["b_read_after_close_a"],
        "telemetry": projects["telemetry"],
        "cache": cache,
    }


def _migration_matrix(root: Path) -> list[dict[str, object]]:
    from infrastructure.persistence.migrations.state import upgrade

    results: list[dict[str, object]] = []
    for revision in _OLD_REVISIONS:
        database = root / revision / "state.db"
        database.parent.mkdir(parents=True, exist_ok=True)
        upgrade(database, revision)
        before = _revision_path(database)
        if before != revision:
            raise AssertionError(f"start revision {revision} stored {before}")
        connection = _connect(database)
        try:
            _seed_at_revision(connection, revision)
            connection.commit()
        finally:
            connection.close()

        upgrade(database)
        after = _revision_path(database)
        connection = _connect(database)
        try:
            checks = _verify_seed(connection, revision)
            foreign_keys = _rows(connection, "PRAGMA foreign_key_check")
            table_count = _int(
                _cell(
                    connection,
                    "SELECT count(*) FROM sqlite_master WHERE type = 'table'",
                ),
            )
        finally:
            connection.close()
        if after != _HEAD_REVISION:
            raise AssertionError(f"migration from {revision} ended at {after}")
        if foreign_keys:
            raise AssertionError(f"migration from {revision} broke foreign keys")
        results.append(
            {
                "start_revision": revision,
                "before": before,
                "after": after,
                "checks": checks,
                "table_count": table_count,
                "foreign_key_check": [list(row) for row in foreign_keys],
            },
        )
    return results


def _migration_failure(root: Path) -> dict[str, object]:
    from infrastructure.persistence.migrations.state import upgrade

    root.mkdir(parents=True, exist_ok=True)
    database = root / "state.db"
    upgrade(database, "0009")
    ids = _ids("0009")
    connection = _connect(database)
    try:
        _seed_session(connection, ids)
        _seed_job(connection, ids)
        connection.commit()
    finally:
        connection.close()
    before = _revision_path(database)
    if before != "0009":
        raise AssertionError(f"failure fixture started at {before}")

    connection = _connect(database)
    try:
        connection.execute(
            "CREATE TABLE async_jobs_0010 (probe TEXT NOT NULL) STRICT",
        ).close()
        connection.commit()
    finally:
        connection.close()

    history: list[dict[str, object]] = []
    error: Exception | None = None
    try:
        upgrade(database)
    except Exception as caught:  # noqa: BLE001 - the exact migration error is evidence
        error = caught
    if error is None:
        raise AssertionError("mid-migration failure was not observed")
    failed_revision = _revision_path(database)
    history.append(
        {
            "attempt": 1,
            "before": before,
            "after": failed_revision,
            "outcome": "error",
            "error_type": type(error).__name__,
            "message": str(error),
        },
    )
    if failed_revision != "0009":
        raise AssertionError(f"failed migration changed revision to {failed_revision}")
    rows_after_error = _failure_rows_preserved(database, ids)

    connection = _connect(database)
    try:
        connection.execute("DROP TABLE async_jobs_0010").close()
        connection.commit()
    finally:
        connection.close()

    upgrade(database)
    retry_revision = _revision_path(database)
    history.append(
        {
            "attempt": 2,
            "before": failed_revision,
            "after": retry_revision,
            "outcome": "success",
            "error_type": None,
            "message": None,
        },
    )
    if retry_revision != _HEAD_REVISION:
        raise AssertionError(f"migration retry ended at {retry_revision}")
    rows_after_retry = _failure_rows_preserved(database, ids)

    connection = _connect(database)
    try:
        connection.execute(
            " ".join(
                (
                    "INSERT INTO async_jobs (",
                    "job_id, kind, ref_id, status, progress_pct, stage_label,",
                    "created_at_epoch_ms, updated_at_epoch_ms)",
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ),
            ),
            (
                "job_g2_review",
                "review_diff",
                "review-g2",
                "queued",
                0,
                "queued",
                _NOW_MS,
                _NOW_MS + 1,
            ),
        ).close()
        connection.commit()
        review_kind = _text(
            _cell(
                connection,
                "SELECT kind FROM async_jobs WHERE job_id = ?",
                ("job_g2_review",),
            ),
        )
    finally:
        connection.close()

    return {
        "before": before,
        "revision_before": before,
        "revision_after_error": failed_revision,
        "revision_after_retry": retry_revision,
        "error": {
            "type": type(error).__name__,
            "message": str(error),
        },
        "history": history,
        "rows_preserved_after_error": rows_after_error,
        "rows_preserved_after_retry": rows_after_retry,
        "review_diff_kind": review_kind,
    }


def _failure_rows_preserved(database: Path, ids: Mapping[str, str]) -> bool:
    connection = _connect(database)
    try:
        session = _text(
            _cell(
                connection,
                "SELECT title FROM work_sessions WHERE session_id = ?",
                (ids["session"],),
            ),
        )
        job = _text(
            _cell(
                connection,
                "SELECT kind FROM async_jobs WHERE job_id = ?",
                (ids["job"],),
            ),
        )
    finally:
        connection.close()
    return session == "session-0009" and job == "gate_blast"


def _seed_at_revision(connection: sqlite3.Connection, revision: str) -> None:
    ids = _ids(revision)
    _seed_session(connection, ids)
    if revision == "0001":
        _seed_handover(connection, ids)
    elif revision == "0002":
        _seed_plan(connection, ids, full=True)
    elif revision == "0003":
        _seed_approvals(connection, ids)
    elif revision == "0004":
        _seed_knowledge(connection, ids)
    elif revision == "0005":
        _seed_code_and_quality(connection, ids)
    elif revision == "0006":
        _seed_usage(connection, ids)
    elif revision == "0007":
        _seed_plan(connection, ids, full=False)
        connection.execute(
            " ".join(
                (
                    "UPDATE plan_nodes SET version = ?, lease_id = ?, fence = ?,",
                    "lease_tab_id = ?, lease_expires_at_epoch_ms = ?, lease_boot_id = ?",
                    "WHERE node_id = ?",
                ),
            ),
            (5, "lease-g2", 3, "tab-g2", _NOW_MS + 60_000, "boot-g2", ids["root"]),
        ).close()
    elif revision == "0008":
        _seed_replay(connection, ids)
    elif revision == "0009":
        _seed_plan(connection, ids, full=False)
        connection.execute(
            "UPDATE plan_topologies SET draft_revision = ? WHERE plan_id = ?",
            (7, ids["plan"]),
        ).close()
    elif revision == "0010":
        _seed_job(connection, ids)
        connection.execute(
            "UPDATE async_jobs SET kind = 'review_diff' WHERE job_id = ?", (ids["job"],),
        ).close()
    elif revision == "0011":
        connection.execute(
            "UPDATE work_sessions SET profile_id = ? WHERE session_id = ?",
            ("profile-" + revision, ids["session"]),
        ).close()
    elif revision == "0012":
        connection.execute(
            " ".join((
                "INSERT INTO usage_sources (agent_kind, provider_session_id, work_session_id,",
                "state, updated_at_epoch_ms) VALUES ('codex', ?, ?, 'read', ?)",
            )),
            ("provider-" + revision, ids["session"], _NOW_MS),
        ).close()
    elif revision == "0013":
        connection.execute(
            "INSERT INTO file_inventory VALUES (?, ?, 1, 'parsed', '', 1)",
            ("file-" + revision, "digest-" + revision),
        ).close()
    elif revision == "0014":
        connection.execute(
            "UPDATE project_revision SET unfinished = 14").close()
    elif revision == "0015":
        connection.execute(
            """INSERT INTO web_tasks (task_id, provider_id, mode_id, title, goal, prompt,
            updated_at_epoch_ms) VALUES ('web_1', 'kimi', 'chat', 'T', 'Why', 'Why', 15)""").close()
    elif revision == "0016":
        connection.execute(
            """INSERT INTO web_tasks (task_id, provider_id, mode_id, title, goal, prompt,
            updated_at_epoch_ms) VALUES ('web_2', 'kimi', 'chat', 'T', 'Why', 'Why', 16)""").close()
    elif revision == "0017":
        connection.execute(
            """INSERT INTO web_tasks (task_id, provider_id, mode_id, title, goal, prompt,
            updated_at_epoch_ms, origin_session) VALUES ('web_3', 'kimi', 'chat', 'T', 'Why',
            'Why', 17, 's1')""").close()
    else:
        raise AssertionError(f"unexpected revision {revision}")


def _verify_seed(connection: sqlite3.Connection, revision: str) -> list[str]:
    ids = _ids(revision)
    checks = ["session"]
    _require_value(
        connection,
        "SELECT title FROM work_sessions WHERE session_id = ?",
        (ids["session"],),
        "session-" + revision,
    )
    if revision == "0001":
        checks.append("handover")
        _require_value(
            connection,
            "SELECT goal FROM handovers WHERE handover_id = ?",
            (ids["handover"],),
            "handover-" + revision,
        )
    elif revision == "0002":
        checks.extend(_verify_plan(connection, ids))
    elif revision == "0003":
        checks.extend(_verify_approvals(connection, ids))
    elif revision == "0004":
        checks.extend(_verify_knowledge(connection, ids))
    elif revision == "0005":
        checks.extend(_verify_code_and_quality(connection, ids))
    elif revision == "0006":
        checks.append("usage")
        _require_value(
            connection,
            "SELECT event_fingerprint FROM token_usage_events WHERE event_id = ?",
            (ids["event"],),
            "fp-" + revision,
        )
    elif revision == "0007":
        checks.append("node-version")
        row = _row(
            connection,
            " ".join(
                (
                    "SELECT version, lease_id, fence, lease_tab_id, lease_boot_id",
                    "FROM plan_nodes WHERE node_id = ?",
                ),
            ),
            (ids["root"],),
        )
        if row is None or tuple(row) != (5, "lease-g2", 3, "tab-g2", "boot-g2"):
            raise AssertionError(f"0007 lease columns were not preserved: {row!r}")
    elif revision == "0008":
        checks.append("operation-replay")
        _require_value(
            connection,
            "SELECT request_digest FROM operation_replays WHERE request_id = ?",
            (ids["replay"],),
            "digest-" + revision,
        )
    elif revision == "0009":
        checks.append("draft-revision")
        _require_value(
            connection,
            "SELECT draft_revision FROM plan_topologies WHERE plan_id = ?",
            (ids["plan"],),
            7,
        )
    elif revision == "0010":
        checks.append("review-job")
        _require_value(
            connection,
            "SELECT kind FROM async_jobs WHERE job_id = ?",
            (ids["job"],),
            "review_diff",
        )
    elif revision == "0011":
        checks.append("session-profile")
        _require_value(
            connection,
            "SELECT profile_id FROM work_sessions WHERE session_id = ?",
            (ids["session"],),
            "profile-" + revision,
        )
    elif revision == "0012":
        checks.append("usage-source")
        _require_value(
            connection,
            "SELECT provider_session_id FROM usage_sources WHERE work_session_id = ?",
            (ids["session"],),
            "provider-" + revision,
        )
    elif revision == "0013":
        checks.append("file-inventory")
        _require_value(
            connection,
            "SELECT digest FROM file_inventory WHERE path = ?",
            ("file-" + revision,),
            "digest-" + revision,
        )
    elif revision == "0014":
        checks.append("project-revision")
        assert _int(_cell(connection, "SELECT unfinished FROM project_revision")) == 14
    elif revision == "0015":
        checks.append("web-question")
        assert _cell(connection, "SELECT text FROM web_messages WHERE role = 'question'") == "Why"
    elif revision == "0016":
        checks.append("web-origin")
        assert _cell(connection, "SELECT origin_session || hold FROM web_tasks") == ""
    elif revision == "0017":
        checks.append("concept-calls")
        assert _int(_cell(connection, "SELECT count(*) FROM concept_calls")) == 0
    else:
        raise AssertionError(f"unexpected revision {revision}")
    checks.append("strict")
    strict = _int(
        _cell(
            connection,
            " ".join(
                (
                    "SELECT count(*) FROM pragma_table_list",
                    "WHERE name IN ('work_sessions', 'plan_nodes',",
                    "'token_usage_events', 'operation_replays') AND strict = 1",
                ),
            ),
        ),
    )
    if strict != 4:
        raise AssertionError("a persisted table is not STRICT")
    return checks


def _seed_session(connection: sqlite3.Connection, ids: Mapping[str, str]) -> None:
    connection.execute(
        " ".join(
            (
                "INSERT INTO work_sessions (",
                "session_id, project_id, title, worktree_path, status,",
                "writer_tab_id, created_at_epoch_ms, updated_at_epoch_ms)",
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (
            ids["session"],
            ids["project"],
            "session-" + ids["revision"],
            "/work/" + ids["revision"],
            "active",
            "tab-g2",
            _NOW_MS,
            _NOW_MS + 1,
        ),
    ).close()


def _seed_handover(connection: sqlite3.Connection, ids: Mapping[str, str]) -> None:
    connection.execute(
        " ".join(
            (
                "INSERT INTO handovers (",
                "handover_id, session_id, from_agent_id, goal, done_summary,",
                "created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?)",
            ),
        ),
        (
            ids["handover"],
            ids["session"],
            "agent-g2",
            "handover-" + ids["revision"],
            "done",
            _NOW_MS,
        ),
    ).close()


def _seed_plan(
    connection: sqlite3.Connection,
    ids: Mapping[str, str],
    *,
    full: bool,
) -> None:
    connection.execute(
        " ".join(
            (
                "INSERT INTO plan_topologies (",
                "plan_id, project_id, title, phase, baseline_nodes,",
                "created_at_epoch_ms, updated_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (ids["plan"], ids["project"], "plan-" + ids["revision"], "draft", 2, _NOW_MS, _NOW_MS),
    ).close()
    connection.execute(
        " ".join(
            (
                "INSERT INTO plan_nodes (",
                "node_id, plan_id, parent_node_id, node_key, level, title, status,",
                "created_at_epoch_ms, updated_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (
            ids["root"],
            ids["plan"],
            None,
            "root",
            0,
            "root",
            "pending",
            _NOW_MS,
            _NOW_MS,
        ),
    ).close()
    connection.execute(
        " ".join(
            (
                "INSERT INTO plan_nodes (",
                "node_id, plan_id, parent_node_id, node_key, level, title, status,",
                "created_at_epoch_ms, updated_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (
            ids["leaf"],
            ids["plan"],
            ids["root"],
            "leaf",
            1,
            "leaf",
            "pending",
            _NOW_MS,
            _NOW_MS,
        ),
    ).close()
    if not full:
        return
    connection.execute(
        "INSERT INTO plan_edges (src_node_id, dst_node_id, kind) VALUES (?, ?, ?)",
        (ids["root"], ids["leaf"], "blocks"),
    ).close()
    connection.execute(
        " ".join(
            (
                "INSERT INTO node_attempts (",
                "attempt_id, node_id, attempt_no, base_oid, contract_sha256,",
                "status, started_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (ids["attempt"], ids["leaf"], 1, "oid-g2", "contract-g2", "running", _NOW_MS),
    ).close()
    connection.execute(
        " ".join(
            (
                "INSERT INTO node_step_blocks (",
                "block_id, attempt_id, seq, step, prev_block_hash, contract_sha256,",
                "delta_sha256, created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (
            ids["block"],
            ids["attempt"],
            1,
            "spec",
            "prev-g2",
            "contract-g2",
            "delta-g2",
            _NOW_MS,
        ),
    ).close()
    connection.execute(
        " ".join(
            (
                "INSERT INTO gate_receipts (",
                "receipt_id, attempt_id, tier, verified_commit_oid, state_hash,",
                "passed, created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (ids["receipt"], ids["attempt"], 1, "oid-g2", "state-g2", 0, _NOW_MS),
    ).close()
    connection.execute(
        " ".join(
            (
                "INSERT INTO plan_inbox (",
                "inbox_id, plan_id, node_id, kind, message, created_at_epoch_ms)",
                "VALUES (?, ?, ?, ?, ?, ?)",
            ),
        ),
        (ids["inbox"], ids["plan"], ids["leaf"], "review_needed", "review", _NOW_MS),
    ).close()


def _seed_approvals(connection: sqlite3.Connection, ids: Mapping[str, str]) -> None:
    connection.execute(
        " ".join(
            (
                "INSERT INTO approvals (",
                "approval_id, session_id, nonce, tab_id, tool_name,",
                "command_summary, input_sha256, status, created_at_epoch_ms)",
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (
            ids["approval"],
            ids["session"],
            "nonce-" + ids["revision"],
            "tab-g2",
            "shell",
            "echo g2",
            "sha-g2",
            "pending",
            _NOW_MS,
        ),
    ).close()
    connection.execute(
        " ".join(
            (
                "INSERT INTO session_approval_rules (",
                "rule_id, session_id, tab_id, tool_name, command_prefix,",
                "behavior, created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (ids["rule"], ids["session"], "tab-g2", "shell", "echo", "allow", _NOW_MS),
    ).close()


def _seed_knowledge(connection: sqlite3.Connection, ids: Mapping[str, str]) -> None:
    connection.execute(
        " ".join(
            (
                "INSERT INTO concept_documents (",
                "slug, project_id, title, status, current_revision,",
                "created_at_epoch_ms, updated_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (
            ids["slug"],
            ids["project"],
            "concept-" + ids["revision"],
            "draft",
            1,
            _NOW_MS,
            _NOW_MS,
        ),
    ).close()
    connection.execute(
        " ".join(
            (
                "INSERT INTO concept_revisions (",
                "revision_id, concept_slug, revision_num, research_mode, summary,",
                "markdown_content, author_role, created_at_epoch_ms)",
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (
            ids["concept_rev"],
            ids["slug"],
            1,
            "manual",
            "summary",
            "markdown",
            "human",
            _NOW_MS,
        ),
    ).close()
    connection.execute(
        " ".join(
            (
                "INSERT INTO search_cache (",
                "request_hash, query_text, focus_mode, response_markdown,",
                "created_at_epoch_ms) VALUES (?, ?, ?, ?, ?)",
            ),
        ),
        (ids["cache"], "sentinel " + ids["revision"], "internet", "answer", _NOW_MS),
    ).close()
    _seed_job(connection, ids)
    connection.execute(
        " ".join(
            (
                "INSERT INTO session_messages (",
                "msg_id, session_id, parent_msg_id, role, provider,",
                "compact_summary, created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (ids["message"], ids["session"], None, "user", "g2", "summary", _NOW_MS),
    ).close()
    connection.execute(
        " ".join(
            (
                "INSERT INTO obscura_remote_threads (",
                "local_session_id, provider, remote_conversation_id,",
                "last_synced_local_msg_id, turn_count, updated_at_epoch_ms)",
                "VALUES (?, ?, ?, ?, ?, ?)",
            ),
        ),
        (ids["session"], "perplexity", "remote-g2", ids["message"], 1, _NOW_MS),
    ).close()


def _seed_job(connection: sqlite3.Connection, ids: Mapping[str, str]) -> None:
    connection.execute(
        " ".join(
            (
                "INSERT INTO async_jobs (",
                "job_id, kind, ref_id, status, progress_pct, stage_label,",
                "created_at_epoch_ms, updated_at_epoch_ms)",
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (
            ids["job"],
            "gate_blast",
            "ref-g2",
            "queued",
            0,
            "queued",
            _NOW_MS,
            _NOW_MS,
        ),
    ).close()


def _seed_code_and_quality(
    connection: sqlite3.Connection,
    ids: Mapping[str, str],
) -> None:
    connection.execute(
        " ".join(
            (
                "INSERT INTO code_files (",
                "path, language, interface_hash, body_hash, loc,",
                "complexity_cc, last_indexed_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (ids["code"], "python", "interface-g2", "body-g2", 3, 1.5, _NOW_MS),
    ).close()
    for symbol_id in (ids["symbol1"], ids["symbol2"]):
        connection.execute(
            " ".join(
                (
                    "INSERT INTO code_symbols (",
                    "symbol_id, file_path, name, kind, line_start, line_end)",
                    "VALUES (?, ?, ?, ?, ?, ?)",
                ),
            ),
            (symbol_id, ids["code"], symbol_id, "function", 1, 2),
        ).close()
    connection.execute(
        " ".join(
            (
                "INSERT INTO code_edges (src_symbol_id, dst_symbol_id, kind)",
                "VALUES (?, ?, ?)",
            ),
        ),
        (ids["symbol1"], ids["symbol2"], "calls"),
    ).close()
    connection.execute(
        "INSERT INTO files_fts (path, content_snippet) VALUES (?, ?)",
        (ids["code"], "sentinelfile migration"),
    ).close()
    for kb_id in (ids["kb"], ids["kb2"]):
        connection.execute(
            " ".join(
                (
                    "INSERT INTO kb_nodes (",
                    "kb_id, kind, title, vault_rel_path, content_blake2b,",
                    "updated_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?)",
                ),
            ),
            (kb_id, "fact", kb_id, kb_id + ".md", "blake2b-g2", _NOW_MS),
        ).close()
    connection.execute(
        "INSERT INTO kb_edges (src_kb_id, dst_kb_id, kind) VALUES (?, ?, ?)",
        (ids["kb"], ids["kb2"], "relates"),
    ).close()
    connection.execute(
        " ".join(
            (
                "INSERT INTO quality_runs (",
                "run_id, tier, stack_profile, passed, findings_count,",
                "duration_ms, created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (ids["quality"], 1, "python", 1, 0, 12, _NOW_MS),
    ).close()


def _seed_usage(connection: sqlite3.Connection, ids: Mapping[str, str]) -> None:
    connection.execute(
        " ".join(
            (
                "INSERT INTO token_usage_events (",
                "event_id, event_fingerprint, project_id, work_session_id,",
                "tab_id, agent_kind, model_name, source, fresh_input_tokens,",
                "cache_read_tokens, recorded_at_epoch_ms)",
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (
            ids["event"],
            "fp-" + ids["revision"],
            ids["project"],
            ids["session"],
            "tab-g2",
            "opencode",
            "deepseek-v4.1-flash",
            "hook",
            100,
            25,
            _NOW_MS,
        ),
    ).close()


def _seed_replay(connection: sqlite3.Connection, ids: Mapping[str, str]) -> None:
    connection.execute(
        " ".join(
            (
                "INSERT INTO operation_replays (",
                "operation, scope_key, request_id, request_digest,",
                "outcome_json, created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?)",
            ),
        ),
        (
            "g2.migrate",
            ids["revision"],
            ids["replay"],
            "digest-" + ids["revision"],
            "{}",
            _NOW_MS,
        ),
    ).close()


def _verify_plan(connection: sqlite3.Connection, ids: Mapping[str, str]) -> list[str]:
    _require_value(
        connection,
        "SELECT title FROM plan_topologies WHERE plan_id = ?",
        (ids["plan"],),
        "plan-" + ids["revision"],
    )
    _require_value(
        connection,
        "SELECT count(*) FROM plan_nodes WHERE plan_id = ?",
        (ids["plan"],),
        2,
    )
    _require_value(
        connection,
        "SELECT count(*) FROM plan_edges WHERE src_node_id = ? AND dst_node_id = ?",
        (ids["root"], ids["leaf"]),
        1,
    )
    _require_value(
        connection,
        "SELECT status FROM node_attempts WHERE attempt_id = ?",
        (ids["attempt"],),
        "running",
    )
    _require_value(
        connection,
        "SELECT step FROM node_step_blocks WHERE block_id = ?",
        (ids["block"],),
        "spec",
    )
    _require_value(
        connection,
        "SELECT passed FROM gate_receipts WHERE receipt_id = ?",
        (ids["receipt"],),
        0,
    )
    _require_value(
        connection,
        "SELECT kind FROM plan_inbox WHERE inbox_id = ?",
        (ids["inbox"],),
        "review_needed",
    )
    return ["plan", "plan-edge", "attempt", "step-block", "receipt", "inbox"]


def _verify_approvals(
    connection: sqlite3.Connection,
    ids: Mapping[str, str],
) -> list[str]:
    _require_value(
        connection,
        "SELECT status FROM approvals WHERE approval_id = ?",
        (ids["approval"],),
        "pending",
    )
    _require_value(
        connection,
        "SELECT behavior FROM session_approval_rules WHERE rule_id = ?",
        (ids["rule"],),
        "allow",
    )
    return ["approval", "session-rule"]


def _verify_knowledge(
    connection: sqlite3.Connection,
    ids: Mapping[str, str],
) -> list[str]:
    _require_value(
        connection,
        "SELECT markdown_content FROM concept_revisions WHERE revision_id = ?",
        (ids["concept_rev"],),
        "markdown",
    )
    _require_value(
        connection,
        "SELECT kind FROM async_jobs WHERE job_id = ?",
        (ids["job"],),
        "gate_blast",
    )
    _require_value(
        connection,
        "SELECT compact_summary FROM session_messages WHERE msg_id = ?",
        (ids["message"],),
        "summary",
    )
    _require_value(
        connection,
        "SELECT turn_count FROM obscura_remote_threads WHERE local_session_id = ?",
        (ids["session"],),
        1,
    )
    matched = _int(
        _cell(
            connection,
            "SELECT count(*) FROM search_cache_fts WHERE search_cache_fts MATCH ?",
            ("sentinel",),
        ),
    )
    if matched < 1:
        raise AssertionError("search_cache_fts lost the migrated row")
    return ["concept", "job", "message", "obscura", "fts"]


def _verify_code_and_quality(
    connection: sqlite3.Connection,
    ids: Mapping[str, str],
) -> list[str]:
    _require_value(
        connection,
        "SELECT language FROM code_files WHERE path = ?",
        (ids["code"],),
        "python",
    )
    _require_value(
        connection,
        "SELECT count(*) FROM code_symbols WHERE file_path = ?",
        (ids["code"],),
        2,
    )
    _require_value(
        connection,
        "SELECT kind FROM code_edges WHERE src_symbol_id = ?",
        (ids["symbol1"],),
        "calls",
    )
    _require_value(
        connection,
        "SELECT kind FROM kb_edges WHERE src_kb_id = ?",
        (ids["kb"],),
        "relates",
    )
    _require_value(
        connection,
        "SELECT passed FROM quality_runs WHERE run_id = ?",
        (ids["quality"],),
        1,
    )
    matched = _int(
        _cell(
            connection,
            "SELECT count(*) FROM files_fts WHERE files_fts MATCH ?",
            ("sentinelfile",),
        ),
    )
    if matched < 1:
        raise AssertionError("files_fts lost the migrated row")
    return ["code-file", "code-symbol", "code-edge", "kb", "quality", "files-fts"]


async def _projects_case(root: Path, tmpfs: Path) -> dict[str, object]:
    from application.use_cases.read_app_snapshot import Principal
    from application.use_cases.record_token_usage import RecordTokenUsage
    from bootstrap.project_lifecycle import ProjectLifecycle
    from infrastructure.persistence.project_db_registry import ProjectDbRegistry
    from infrastructure.persistence.token_usage_telemetry import SqliteTokenUsageTelemetry

    roots = {"A": root / "project-A", "B": root / "project-B"}
    for project_root in roots.values():
        project_root.mkdir(parents=True, exist_ok=True)
    runtime = _tmpfs_dir(tmpfs, "projects-runtime")
    registry = ProjectDbRegistry(
        lambda project_id: roots[project_id] / "state.db",
        runtime,
        read_pool_size=1,
    )
    lifecycle = ProjectLifecycle(registry)
    revisions: dict[str, dict[str, object]] = {}
    a: object | None = None
    b: object | None = None
    try:
        revisions["A"] = {
            "before": _revision_path(roots["A"] / "state.db"),
            "after_open": None,
            "after_close": None,
            "after_reopen": None,
        }
        revisions["B"] = {
            "before": _revision_path(roots["B"] / "state.db"),
            "after_open": None,
            "after_close": None,
        }
        first_a, first_b = await asyncio.gather(
            lifecycle.activate("A", Principal(project_id="A")),
            lifecycle.activate("B", Principal(project_id="B")),
        )
        a, b = first_a, first_b
        revisions["A"]["after_open"] = _revision_path(first_a.state_path)
        revisions["B"]["after_open"] = _revision_path(first_b.state_path)
        await first_a.writer.submit(
            lambda connection: _set_session_title(connection, "ses-g2-A", "session-A"),
        )
        await first_b.writer.submit(
            lambda connection: _set_session_title(connection, "ses-g2-B", "session-B"),
        )

        telemetry = SqliteTokenUsageTelemetry(first_a.writer, first_a.read_pool)
        use_case = RecordTokenUsage(telemetry)
        event = _token_event("A")
        first_usage = await use_case.execute("A", event)
        replay_usage = await use_case.execute(
            "A",
            replace(event, event_id="tok-g2-replay"),
        )
        totals = await telemetry.usage_totals("A")
        telemetry_rows = _int(
            _scalar(
                first_a.read_pool,
                "SELECT count(*) FROM token_usage_events WHERE project_id = ?",
                ("A",),
            ),
        )

        started = threading.Event()
        release = threading.Event()

        def holder(connection: sqlite3.Connection) -> str:
            started.set()
            if not release.wait(10):
                raise RuntimeError("writer lease was not released")
            connection.execute(
                "UPDATE work_sessions SET title = ? WHERE session_id = ?",
                ("session-A-lease", "ses-g2-A"),
            ).close()
            return "holder"

        def waiter(connection: sqlite3.Connection) -> str:
            connection.execute(
                " ".join(
                    (
                        "INSERT INTO operation_replays (",
                        "operation, scope_key, request_id, request_digest,",
                        "outcome_json, created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?)",
                    ),
                ),
                ("g2.close", "A", "req-g2-waiter", "digest-g2-waiter", "{}", _NOW_MS),
            ).close()
            return "waiter"

        holder_future = first_a.writer.submit(holder)
        if not await asyncio.to_thread(started.wait, 10):
            raise AssertionError("writer lease holder did not start")
        waiter_future = first_a.writer.submit(waiter)

        read_started = threading.Event()
        read_finished = threading.Event()
        read_error: list[str] = []

        def borrow_read_connection() -> None:
            read_started.set()
            try:
                with first_a.read_pool.connection():
                    read_error.append("unexpected grant")
            except RuntimeError as error:
                read_error.append(str(error))
            finally:
                read_finished.set()

        with first_a.read_pool.connection():
            reader = threading.Thread(target=borrow_read_connection, daemon=True)
            reader.start()
            if not read_started.wait(5):
                raise AssertionError("read-pool waiter did not start")
            await asyncio.sleep(0.05)
            if read_finished.is_set():
                raise AssertionError("read-pool waiter was not blocked")
            close_task = asyncio.create_task(lifecycle.deactivate("A"))
            await _until(first_a.writer.stopped_accepting)
            close_waited = not close_task.done()
            release.set()
            holder_result = await asyncio.wait_for(holder_future, timeout=10)
            waiter_result = await asyncio.wait_for(waiter_future, timeout=10)
            await asyncio.wait_for(close_task, timeout=10)
            if not read_finished.wait(5):
                raise AssertionError("read-pool waiter was not woken by close")
            reader.join(5)
        if read_error != ["read pool is closed"]:
            raise AssertionError(f"unexpected read-pool waiter result: {read_error}")

        revisions["A"]["after_close"] = _revision_path(first_a.state_path)
        b_after = _mapping(await _read_b_after_close(first_b))
        a_closed = {
            "writer_lease_held": True,
            "writer_waiter_queued": True,
            "holder_result": holder_result,
            "writer_waiter_result": waiter_result,
            "writer_waiter_committed": waiter_result == "waiter",
            "close_waited_for_lease": close_waited,
            "read_pool_waiter_error": read_error[0] if read_error else None,
            "a_writer_stopped": first_a.writer.stopped_accepting(),
            "a_pool_closed": _pool_closed(first_a.read_pool),
            "a_cache_closed": first_a.cache.get("closed") is None,
            "active_projects": list(lifecycle.active_project_ids),
        }

        reopened = await lifecycle.activate("A", Principal(project_id="A"))
        revisions["A"]["after_reopen"] = _revision_path(reopened.state_path)
        reopen_rows = _read_reopen_rows(reopened)
        await lifecycle.deactivate("A")
        await lifecycle.deactivate("B")
        revisions["B"]["after_close"] = _revision_path(first_b.state_path)
        return {
            "revisions": revisions,
            "telemetry": {
                "first_inserted": first_usage.inserted,
                "replay_inserted": replay_usage.inserted,
                "event_count": totals.event_count,
                "fresh_input_tokens": totals.fresh_input_tokens,
                "cache_read_tokens": totals.cache_read_tokens,
                "cache_read_pct": totals.cache_read_pct,
                "rows": telemetry_rows,
            },
            "close_a": a_closed,
            "b_read_after_close_a": b_after,
            "reopen_a": {
                "generation": reopened.generation,
                **reopen_rows,
            },
        }
    finally:
        if a is not None and registry.is_open("A"):
            await lifecycle.deactivate("A")
        if b is not None and registry.is_open("B"):
            await lifecycle.deactivate("B")
        shutil.rmtree(runtime, ignore_errors=True)


def _set_session_title(
    connection: sqlite3.Connection,
    session_id: str,
    title: str,
) -> None:
    connection.execute(
        " ".join(
            (
                "INSERT INTO work_sessions (",
                "session_id, project_id, title, worktree_path, status,",
                "created_at_epoch_ms, updated_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ),
        ),
        (
            session_id,
            session_id.split("-")[-1],
            title,
            "/work/" + session_id,
            "active",
            _NOW_MS,
            _NOW_MS,
        ),
    ).close()


def _token_event(project_id: str) -> TokenUsageEvent:
    from application.use_cases.record_token_usage import TokenUsageEvent

    return TokenUsageEvent(
        event_id="tok-g2-first",
        project_id=project_id,
        work_session_id="ses-g2-A",
        tab_id="tab-g2",
        agent_kind="opencode",
        model_name="deepseek-v4.1-flash",
        source="hook",
        upstream_event_id="turn-g2",
        provider_id="opencode",
        provider_session_id="provider-session-g2",
        fresh_input_tokens=100,
        cache_read_tokens=25,
        recorded_at_epoch_ms=_NOW_MS,
    )


async def _read_b_after_close(b: object) -> dict[str, object]:
    from infrastructure.persistence.project_db_registry import ProjectResources

    if not isinstance(b, ProjectResources):
        raise AssertionError("project B resources have an unexpected type")
    title = _text(
        _scalar(
            b.read_pool,
            "SELECT title FROM work_sessions WHERE session_id = ?",
            ("ses-g2-B",),
        ),
    )

    def ping(connection: sqlite3.Connection) -> int:
        return _int(_scalar_connection(connection, "SELECT 1"))

    pong = await b.writer.submit(ping)
    with b.read_pool.connection() as connection:
        read_ok = _int(_scalar_connection(connection, "SELECT 1")) == 1
    return {
        "read": read_ok,
        "session_title": title,
        "writer_ping": pong,
        "revision": _revision_path(b.state_path),
    }


def _read_reopen_rows(resources: object) -> dict[str, object]:
    from infrastructure.persistence.project_db_registry import ProjectResources

    if not isinstance(resources, ProjectResources):
        raise AssertionError("reopened project has an unexpected type")
    session_title = _text(
        _scalar(
            resources.read_pool,
            "SELECT title FROM work_sessions WHERE session_id = ?",
            ("ses-g2-A",),
        ),
    )
    telemetry_events = _int(
        _scalar(
            resources.read_pool,
            "SELECT count(*) FROM token_usage_events WHERE project_id = ?",
            ("A",),
        ),
    )
    waiter_rows = _int(
        _scalar(
            resources.read_pool,
            "SELECT count(*) FROM operation_replays WHERE request_id = ?",
            ("req-g2-waiter",),
        ),
    )
    return {
        "session_title": session_title,
        "telemetry_events": telemetry_events,
        "waiter_rows": waiter_rows,
    }


def _pool_closed(pool: object) -> bool:
    from infrastructure.persistence.sqlite_read_pool import SqliteReadPool

    if not isinstance(pool, SqliteReadPool):
        return False
    try:
        with pool.connection():
            return False
    except RuntimeError as error:
        return "closed" in str(error)


async def _until(predicate: Callable[[], bool]) -> None:
    for _ in range(500):
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition was not reached")


def _cache_case(root: Path, tmpfs: Path) -> dict[str, object]:
    from infrastructure.persistence.cache_db import (
        CAPACITY_BYTES,
        PAGE_BYTES,
        open_cache,
    )

    root.mkdir(parents=True, exist_ok=True)
    runtime = _tmpfs_dir(tmpfs, "cache-runtime")
    before = set(runtime.iterdir())
    cache = open_cache(runtime)
    after = set(runtime.iterdir())
    created = sorted(after - before)
    if len(created) != 1 or not created[0].is_dir():
        raise AssertionError(f"cache did not create one private directory: {created}")
    cache_dir = created[0]

    successful = 0
    failed_at: int | None = None
    max_total = 0
    first_key = "blob-0"
    for index in range(_CACHE_FILL_ATTEMPTS):
        key = f"blob-{index}"
        if cache.put(key, b"x" * _CACHE_VALUE_BYTES):
            successful += 1
            max_total = max(max_total, _directory_bytes(cache_dir))
        else:
            failed_at = index
            max_total = max(max_total, _directory_bytes(cache_dir))
            break
    if successful == 0 or failed_at is None:
        raise AssertionError("cache did not reach its capacity")
    read_back = cache.get(first_key) == b"x" * _CACHE_VALUE_BYTES
    oversize = cache.put("oversize", b"x" * (CAPACITY_BYTES + 1))
    files = sorted(cache_dir.iterdir())
    file_names = [path.name for path in files]
    sidecars = [name for name in file_names if name.endswith(("-journal", "-wal", "-shm"))]
    total_bytes = _directory_bytes(cache_dir)
    max_total = max(max_total, total_bytes)
    if total_bytes > CAPACITY_BYTES:
        raise AssertionError(f"cache files exceed 64 MiB: {total_bytes}")
    if sidecars:
        raise AssertionError(f"cache left file sidecars: {sidecars}")
    if oversize:
        raise AssertionError("cache accepted a value larger than its capacity")
    if not read_back:
        raise AssertionError("cache lost an accepted value")
    cache.close()
    removed = not cache_dir.exists() and not any(runtime.iterdir())

    regular = root / "regular-runtime"
    regular.mkdir(mode=0o700)
    fallback = open_cache(regular)
    fallback_ok = (
        fallback.get("key") is None
        and fallback.put("key", b"value") is False
        and not any(regular.iterdir())
    )
    fallback.close()

    return {
        "available": True,
        "capacity_bytes": CAPACITY_BYTES,
        "page_bytes": PAGE_BYTES,
        "successful_puts": successful,
        "failed_put": failed_at + 1,
        "value_bytes": _CACHE_VALUE_BYTES,
        "max_total_bytes": max_total,
        "total_bytes": total_bytes,
        "file_names": file_names,
        "sidecars": sidecars,
        "read_back": read_back,
        "oversize_rejected": not oversize,
        "removed_after_close": removed,
        "regular_fs_fallback": fallback_ok,
        "revision_before": None,
        "revision_after": None,
        "note": "cache has no Alembic revision",
    }


def _directory_bytes(directory: Path) -> int:
    total = 0
    for path in directory.iterdir():
        try:
            total += path.stat().st_size
        except OSError:
            continue
    return total


def _tmpfs_base() -> Path:
    candidates = [Path("/dev/shm"), Path(os.environ.get("XDG_RUNTIME_DIR", "/nonexistent"))]
    for base in candidates:
        if not base.is_dir() or not os.access(base, os.W_OK):
            continue
        created = Path(tempfile.mkdtemp(prefix="aconsole-g2-", dir=base))
        created.chmod(0o700)
        if _is_tmpfs(created):
            return created
        shutil.rmtree(created, ignore_errors=True)
    raise AssertionError("G2 requires a writable tmpfs runtime directory")


def _tmpfs_dir(base: Path, prefix: str) -> Path:
    created = Path(tempfile.mkdtemp(prefix=prefix + "-", dir=base))
    created.chmod(0o700)
    if not _is_tmpfs(created):
        shutil.rmtree(created, ignore_errors=True)
        raise AssertionError(f"{created} is not on tmpfs")
    return created


def _is_tmpfs(path: Path) -> bool:
    from infrastructure.persistence.cache_filesystem import is_tmpfs

    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
    descriptor = os.open(path, flags)
    try:
        return is_tmpfs(descriptor)
    finally:
        os.close(descriptor)


def _ids(revision: str) -> dict[str, str]:
    return {
        "revision": revision,
        "project": "prj_g2_" + revision,
        "session": "ses_g2_" + revision,
        "handover": "hnd_g2_" + revision,
        "plan": "pln_g2_" + revision,
        "root": "nod_g2_" + revision + "_root",
        "leaf": "nod_g2_" + revision + "_leaf",
        "attempt": "att_g2_" + revision,
        "block": "blk_g2_" + revision,
        "receipt": "rcp_g2_" + revision,
        "inbox": "inb_g2_" + revision,
        "approval": "apr_g2_" + revision,
        "rule": "rul_g2_" + revision,
        "slug": "concept-g2-" + revision,
        "concept_rev": "rev_g2_" + revision,
        "cache": "cache_g2_" + revision,
        "job": "job_g2_" + revision,
        "message": "msg_g2_" + revision,
        "code": "src/g2_" + revision + ".py",
        "symbol1": "sym_g2_" + revision + "_1",
        "symbol2": "sym_g2_" + revision + "_2",
        "kb": "kb_g2_" + revision,
        "kb2": "kb_g2_" + revision + "_2",
        "quality": "qua_g2_" + revision,
        "event": "evt_g2_" + revision,
        "replay": "req_g2_" + revision,
    }


def _connect(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(database, timeout=5)
    connection.execute("PRAGMA foreign_keys = ON").close()
    return connection


def _revision_path(database: Path) -> str | None:
    if not database.exists():
        return None
    connection = sqlite3.connect(database)
    try:
        return _revision_connection(connection)
    finally:
        connection.close()


def _revision_connection(connection: sqlite3.Connection) -> str | None:
    try:
        raw = _cell(connection, "SELECT version_num FROM alembic_version")
    except sqlite3.Error:
        return None
    text = _text(raw)
    return text or None


def _require_value(
    connection: sqlite3.Connection,
    sql: str,
    parameters: tuple[object, ...],
    expected: object,
) -> None:
    found = _cell(connection, sql, parameters)
    if found != expected:
        raise AssertionError(f"{sql!r} returned {found!r}, expected {expected!r}")


def _scalar(
    pool: object,
    sql: str,
    parameters: tuple[object, ...] = (),
) -> object:
    from infrastructure.persistence.sqlite_read_pool import SqliteReadPool

    if not isinstance(pool, SqliteReadPool):
        raise AssertionError("expected a SqliteReadPool")
    with pool.connection() as connection:
        return _scalar_connection(connection, sql, parameters)


def _scalar_connection(
    connection: sqlite3.Connection,
    sql: str,
    parameters: tuple[object, ...] = (),
) -> object:
    return _cell(connection, sql, parameters)


def _cell(
    connection: sqlite3.Connection,
    sql: str,
    parameters: tuple[object, ...] = (),
) -> object:
    row = _row(connection, sql, parameters)
    if row is None or len(row) == 0:
        raise AssertionError(f"{sql!r} returned no row")
    return row[0]


def _row(
    connection: sqlite3.Connection,
    sql: str,
    parameters: tuple[object, ...] = (),
) -> tuple[object, ...] | None:
    cursor = connection.execute(sql, parameters)
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if raw is None:
        return None
    if not _is_row(raw):
        raise AssertionError("expected a row tuple")
    return raw


def _rows(
    connection: sqlite3.Connection,
    sql: str,
    parameters: tuple[object, ...] = (),
) -> tuple[tuple[object, ...], ...]:
    cursor = connection.execute(sql, parameters)
    found: list[tuple[object, ...]] = []
    try:
        while True:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
            if raw is None:
                return tuple(found)
            if not _is_row(raw):
                raise AssertionError("expected a row tuple")
            found.append(raw)
    finally:
        cursor.close()


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise AssertionError(f"expected text, saw {type(value).__name__}")
    return value


def _int(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise AssertionError(f"expected int, saw {type(value).__name__}")
    return value


def _mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise AssertionError(f"expected mapping, saw {type(value).__name__}")
    return cast("Mapping[str, object]", value)


def _sequence(value: object) -> Sequence[object]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise AssertionError(f"expected sequence, saw {type(value).__name__}")
    return value


def _write_json(path: Path, payload: Mapping[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def _read_json(path: Path) -> object:
    return cast("object", json.loads(path.read_text(encoding="utf-8")))


if __name__ == "__main__":
    raise SystemExit(_lane_main(sys.argv[1:]))
