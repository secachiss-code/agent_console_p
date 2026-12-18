"""The whole local path: files, queue, sandboxed tools, reports, session baselines."""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import final

import msgspec
import pytest
from workspace_rig import WorkspaceRig  # pyright: ignore[reportImplicitRelativeImport]

from application.interfaces.outbound.extension_store_protocol import ProjectCheck
from application.use_cases.read_project_state import ReadProjectState
from bootstrap.extension_services import ExtensionServices
from bootstrap.project_analysis import ProjectAnalysis
from contracts.project_state_dto import FileQuery, FindingsQuery, ProjectStatus, RunsQuery
from core.errors.aconsole_error import AconsoleError
from infrastructure.extensions.package_storage import PackageStorage

sys.path.insert(0, str(Path(__file__).parents[1] / "infrastructure"))
from extension_rig import MARKS, package  # noqa: E402  # pyright: ignore[reportMissingImports, reportUnknownVariableType]

pytestmark = pytest.mark.thread_unsafe
_SLOW_MARKS = str(MARKS).replace(  # pyright: ignore[reportUnknownArgumentType]
    "found = []", "found = []\nimport time; time.sleep(1.5)")
_HEAD = "#!/usr/bin/python3 -IS\nimport json, sys, time\nrequest = json.load(sys.stdin)\n"


@final
class _Project:
    def __init__(self, rig: WorkspaceRig, analysis: ProjectAnalysis,
                 extensions: ExtensionServices, base: Path) -> None:
        self.rig = rig
        self.analysis = analysis
        self.manage = extensions.manage
        self.storage = PackageStorage(base / "data" / "extensions")
        self.base = base

    def install(self, ident: str = "marks", **options: object) -> None:
        archive: Path = package(  # pyright: ignore[reportUnknownVariableType]
            self.base, ident=ident, **options)
        sha256, manifest = self.storage.add(archive)  # pyright: ignore[reportUnknownArgumentType]
        self.manage.registry.activate(sha256, manifest)
        self.enable(ident)

    def enable(self, ident: str = "marks", *, level: str = "low", on: bool = True) -> None:
        self.manage.configure(ProjectCheck(
            self.rig.project, ident, "scan", on, {"level": level}))

    def write(self, name: str, text: str) -> None:
        _ = (self.rig.root / name).write_text(text, encoding="utf-8")

    async def until(self, ready: Callable[[ProjectStatus], bool],
                    session: str | None = None) -> ProjectStatus:
        try:
            async with asyncio.timeout(20):
                while not ready(status := await self.analysis.read.status(session)):
                    await asyncio.sleep(0.05)
                return status
        except TimeoutError:
            raise AssertionError(await self.analysis.read.status(session)) from None

    async def settled(self, session: str | None = None) -> ProjectStatus:
        """Compare the files now and wait for every check they need."""
        _ = await self.analysis.indexer.refresh(full=False)
        return await self.until(lambda item: item.freshness.health != "updating", session)


async def _open(rig: WorkspaceRig, base: Path) -> _Project:
    resources = await rig.resources()
    analysis = rig.space.services.analysis(resources)
    analysis.start()
    return _Project(rig, analysis, rig.extensions, base)


def test_sessions_count_from_their_own_start(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            project = await _open(rig, tmp_path)
            project.write("a.py", "x = 1  # FIXME old\n")
            assert (await project.settled()).freshness.health == "no_checks"
            project.install()
            assert (await project.settled()).totals.warnings == 1

            _ = rig.profile("claude", "import time; time.sleep(60)")
            first = await rig.session("first", "claude")
            second = await rig.session("second", "claude")
            await rig.start(first)
            # A shift of lines is not a new problem, a new file with one is.
            project.write("a.py", "\n\nx = 1  # FIXME old\n")
            project.write("b.py", "y = 1  # FIXME! new\n")
            status = await project.settled(first)
            assert status.session is not None
            assert (status.session.appeared, status.session.errors) == (1, 1)
            await rig.start(second)
            other = await project.settled(second)
            assert other.session is not None and other.session.appeared == 0
            assert other.totals == status.totals and other.totals.errors == 1

            # The same problem that grew counts, its correction does not.
            project.write("a.py", "x = 1  #  FIXME old\ny = 2 # FIXME two\n")
            status = await project.settled(second)
            assert status.session is not None and status.session.appeared == 1
            page = await project.analysis.read.findings(second, FindingsQuery(since_start=True))
            assert [(item.path, item.line, item.since_start) for item in page.items] == [
                ("a.py", 2, "new")]

            # A restart of the agent keeps the base, only a person moves it.
            await rig.terminals.stop_sessions(rig.project, second)
            await rig.start(second)
            assert (await project.settled(second)).session == status.session
            await project.analysis.begin_session(second, reset=True)
            status = await project.settled(second)
            assert status.session is not None and status.session.appeared == 0

            # Another setting of the tool leaves nothing to compare with.
            project.enable(level="high")
            status = await project.settled(second)
            assert status.session is not None
            assert (status.session.appeared, status.session.without_base) == (0, 3)

    asyncio.run(scenario())


def test_equal_inputs_reuse_the_report_and_quick_edits_merge(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            project = await _open(rig, tmp_path)
            project.write("a.py", "x = 1\n")
            project.install()
            assert (await project.settled()).freshness.health == "clean"
            project.write("a.py", "x = 1  # FIXME\n")
            assert (await project.settled()).totals.warnings == 1
            runs = (await project.analysis.read.runs(None, RunsQuery())).total
            project.write("a.py", "x = 1\n")
            assert (await project.settled()).freshness.health == "clean"
            assert (await project.analysis.read.runs(None, RunsQuery())).total == runs

            for number in range(5):
                project.write("a.py", f"x = {number}  # FIXME\n")
                await asyncio.sleep(0.05)
            assert (await project.settled()).totals.warnings == 1
            assert (await project.analysis.read.runs(None, RunsQuery())).total <= runs + 2

            # A declared input such as a configuration file asks for a new report.
            before = (await project.analysis.read.runs(None, RunsQuery())).total
            project.write("marks.toml", "x = 1\n")
            _ = await project.settled()
            assert (await project.analysis.read.runs(None, RunsQuery())).total == before + 1

    asyncio.run(scenario())


def test_broken_tool_is_a_failure_next_to_a_working_one(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            project = await _open(rig, tmp_path)
            project.write("a.py", "x = 1\n")
            project.install()
            project.install("broken", source=_HEAD + "sys.exit('no licence')")
            status = await project.settled()
            assert (status.freshness.health, status.failed_checks) == ("partial", 1)
            assert any("no licence" in reason for reason in status.freshness.incomplete)
            context = await project.analysis.read.file_context(None, FileQuery(path="a.py"))
            assert context.checks == {"broken/scan": "failed", "marks/scan": "fresh"}

            failed = await project.analysis.read.runs(None, RunsQuery(failed=True))
            assert [run.state for run in failed.items] == ["failed"]
            await project.analysis.queue.request(("broken", "scan"))
            _ = await project.until(lambda item: item.freshness.health == "updating"
                                    or not item.failed_checks)
            assert (await project.settled()).failed_checks == 1
            assert (await project.analysis.read.runs(None, RunsQuery())).total == 3

            project.enable("broken", on=False)
            assert (await project.settled()).freshness.health == "clean"

    asyncio.run(scenario())


def test_edit_during_a_run_never_takes_the_old_report(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            project = await _open(rig, tmp_path)
            project.write("a.py", "x = 1  # FIXME\n")
            project.install(source=_SLOW_MARKS)
            _ = await project.until(lambda item: any(check.running for check in item.checks))
            project.write("a.py", "x = 1\n")
            _ = await project.analysis.indexer.refresh(full=False)
            seen: set[int] = set()
            async with asyncio.timeout(20):
                while (status := await project.analysis.read.status(None)).freshness.health \
                        == "updating":
                    seen.add(status.totals.warnings)
                    await asyncio.sleep(0.05)
            assert (status.freshness.health, seen) == ("clean", {0})

    asyncio.run(scenario())


def test_closing_the_project_stops_the_tool(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            project = await _open(rig, tmp_path)
            project.write("a.py", "x = 1\n")
            project.install(source=_HEAD + "time.sleep(60)")
            _ = await project.until(lambda item: any(check.running for check in item.checks))
            async with asyncio.timeout(5):
                await project.analysis.close()
            runs = await project.analysis.read.runs(None, RunsQuery())
            assert [run.state for run in runs.items] == ["cancelled"]

    asyncio.run(scenario())


def test_pages_stay_small_and_cursors_belong_to_one_list(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            project = await _open(rig, tmp_path)
            project.write("a.py", "".join(
                f"x{number} = 1  # FIXME {'long ' * 100}\n" for number in range(150)))
            project.install()
            assert (await project.settled()).totals.warnings == 150
            read = project.analysis.read
            lines: list[int] = []
            cursor = ""
            while True:
                page = await read.findings(None, FindingsQuery(limit=100, cursor=cursor))
                assert page.total == 150
                assert len(json.dumps([item.message for item in page.items])) < 32 * 1024
                lines.extend(item.line for item in page.items)
                if page.next_cursor is None:
                    break
                cursor = page.next_cursor
            assert lines == list(range(1, 151))
            with pytest.raises(AconsoleError, match="limit"):
                _ = await read.findings(None, FindingsQuery(limit=101))
            project.write("b.py", "y = 1  # FIXME\n")
            _ = await project.settled()
            with pytest.raises(AconsoleError, match="changed"):
                _ = await read.findings(None, FindingsQuery(limit=100, cursor=cursor))

    asyncio.run(scenario())


def test_compact_and_full_pages_always_move_on(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            project = await _open(rig, tmp_path)
            # The first finding is far larger than the others (reports keep 2000 characters).
            project.write("a.py", f"x0 = 1  # FIXME {'huge ' * 9000}\n" + "".join(
                f"x{number} = 1  # FIXME {'long ' * 60}\n" for number in range(1, 40)))
            project.install()
            assert (await project.settled()).totals.warnings == 40
            read = project.analysis.read
            for detail, budget in (("compact", 8 * 1024), ("full", 32 * 1024)):
                lines: list[int] = []
                cursors: list[str] = []
                cursor = ""
                while True:
                    page = await read.findings(None, FindingsQuery(
                        limit=100, cursor=cursor, detail=detail))
                    assert page.detail == detail
                    assert page.items, "a page never comes back empty while more is left"
                    assert len(msgspec.json.encode(page)) <= budget
                    lines.extend(item.line for item in page.items)
                    if page.next_cursor is None:
                        break
                    assert page.next_cursor not in cursors
                    cursors.append(cursor := page.next_cursor)
                assert lines == list(range(1, 41))
                first = await read.findings(None, FindingsQuery(limit=100, detail=detail))
                assert first.items[0].truncated is (detail == "compact")
                assert len(first.items[0].message) > 1000 or detail == "compact"
            # Measured twenty times larger, the first finding no longer fits a full answer:
            # it comes alone, shortened, and the cursor moves past it.
            inflated = ReadProjectState(
                project.analysis, lambda value: 20 * len(msgspec.json.encode(value)))
            first = await inflated.findings(None, FindingsQuery(limit=100, detail="full"))
            assert [item.line for item in first.items] == [1]
            assert first.items[0].truncated and first.next_cursor
            following = await inflated.findings(None, FindingsQuery(
                limit=100, detail="full", cursor=first.next_cursor))
            assert following.items[0].line == 2
            short = await read.findings(None, FindingsQuery(limit=100, detail="compact"))
            assert all(len(item.message) <= 160 for item in short.items)
            # The browser and a query without detail keep the full answer.
            assert (await read.findings(None, FindingsQuery(limit=5))).detail == "full"
            with pytest.raises(AconsoleError, match="detail"):
                _ = await read.findings(None, FindingsQuery(detail="tiny"))

            compact = await read.file_context(None, FileQuery(path="a.py", detail="compact"))
            whole = await read.file_context(None, FileQuery(path="a.py", detail="full"))
            assert (compact.detail, compact.truncated) == ("compact", True)
            assert len(msgspec.json.encode(compact)) <= 8 * 1024
            assert len(whole.findings) > len(compact.findings)

    asyncio.run(scenario())
