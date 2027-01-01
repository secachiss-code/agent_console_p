"""«Исправить»: safe fixes of Ruff, model fixes by a CLI in a fresh session, the queue.

The packages are the real starter ones in the real sandbox; the CLI is a fake
Claude Code that edits its work copy and answers in Claude's JSON.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import msgspec
import pytest
from tests.unit.bootstrap.workspace_rig import WorkspaceRig

from application.interfaces.outbound.extension_store_protocol import ProjectCheck
from bootstrap.finding_fixes import FindingFixes
from bootstrap.project_analysis import ProjectAnalysis
from contracts.finding_fix_dto import FixItem, FixTarget
from contracts.project_state_dto import FindingsQuery, ProjectStatus

_PACKAGES = Path(os.environ.get("ACONSOLE_TEST_EXTENSIONS_DIR")
                 or Path(__file__).resolve().parents[3] / "pack/extensions")
pytestmark = [pytest.mark.thread_unsafe, pytest.mark.skipif(
    not (_PACKAGES / "bundle.json").is_file(), reason="the starter bundle has not been built")]

# Edits the work copy as the test asks, then answers like ``claude -p --output-format json``.
_CLAUDE = """
import json, os, pathlib, sys
for path, text in json.loads(os.environ.get("FAKE_EDITS", "{}")).items():
    pathlib.Path(path).write_text(text)
pathlib.Path(os.environ["FAKE_SEEN"]).write_text(json.dumps(
    [os.getcwd(), sys.argv[1:], sys.stdin.read()]))
print(json.dumps({"type": "result", "result": "Removed the unused variable", "is_error": False,
                  "total_cost_usd": 0.01, "usage": {"input_tokens": 10, "output_tokens": 5,
                  "cache_read_input_tokens": 3}}))
"""


async def _settled(analysis: ProjectAnalysis) -> ProjectStatus:
    _ = await analysis.indexer.refresh(full=False)
    async with asyncio.timeout(120):
        while (status := await analysis.read.status(None)).freshness.health == "updating":
            await asyncio.sleep(0.05)
    return status


async def _ruff(rig: WorkspaceRig) -> tuple[ProjectAnalysis, FindingFixes]:
    manage = rig.extensions.manage
    manage.install("ruff")
    await manage.wait("ruff")
    manage.configure(ProjectCheck(rig.project, "ruff", "lint", True, {"select": ""}))
    resources = await rig.resources()
    analysis = rig.space.services.analysis(resources)
    analysis.start()
    _ = await _settled(analysis)
    return analysis, rig.space.services.fixes(resources)


async def _target(analysis: ProjectAnalysis, path: str, rule: str) -> FixTarget:
    found = await analysis.read.findings(None, FindingsQuery(path=path, rule=rule))
    item = found.items[0]
    return FixTarget(extension_id=item.extension_id, check_id=item.check_id, rule=item.rule,
                     path=item.path, line=item.line, message=item.message,
                     severity=item.severity)


async def _done(fixes: FindingFixes) -> list[FixItem]:
    """Wait until nothing runs, waits, or waits for the project's check to confirm it."""
    async with asyncio.timeout(120):
        while (queue := fixes.view(50)).state != "idle" or fixes.pending_confirmations():
            await asyncio.sleep(0.05)
    return list(queue.items)


def test_safe_fix_of_the_extension_is_checked_and_applied(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path, bundled_extensions_dir=_PACKAGES) as rig:
            _ = (rig.root / "app.py").write_text("import os\n\nx = 1\n", encoding="utf-8")
            analysis, fixes = await _ruff(rig)
            target = await _target(analysis, "app.py", "F401")
            batch_id, added, duplicates = fixes.add((target,), "auto", "", "", request_id="r1")
            assert (added, duplicates) == (1, 0)
            assert fixes.add((target,), "auto", "", "", request_id="r1") == (batch_id, 1, 0)
            (item,) = await _done(fixes)
            assert (item.state, item.method, item.verified, item.files, item.tried) == (
                "applied", "auto", True, ("app.py",), ("safe",)), item
            assert item.check is not None and item.check.confirmed == "yes"
            assert (item.check.rule_before, item.check.rule_after) == (1, 0)
            view = fixes.batch(batch_id, 0, 10)
            assert (view.batch.total, view.processed, view.confirmed, view.state) == (
                1, 1, 1, "done")
            kinds = {event.kind for event in fixes.events_page(item.fix_id, "", 0, 100).items}
            assert {"stage", "state"} <= kinds
            assert view.tokens.coverage == "none"
            assert (rig.root / "app.py").read_text(encoding="utf-8") == "\nx = 1\n"
            assert "-import os" in fixes.history.text(item.fix_id, "diff")
            assert item.stage == "apply" and 0 < item.started_at_ms <= item.finished_at_ms
            queue = fixes.view(10)
            assert (queue.batch_total, queue.batch_done) == (0, 0)
            status = await _settled(analysis)
            assert status.totals.errors == 0
            # Gone already: a second request skips it without a run.
            _ = fixes.add((target,), "auto", "", "")
            assert (await _done(fixes))[0].state == "skipped"

    asyncio.run(scenario())


def test_model_fixes_in_a_fresh_session_on_a_copy_after_the_safe_fix_found_none(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path, bundled_extensions_dir=_PACKAGES) as rig:
            source = "def run():\n    value = 1\n    return 2\n"
            _ = (rig.root / "calc.py").write_text(source, encoding="utf-8")
            seen = tmp_path / "seen.json"
            os.environ["FAKE_SEEN"] = str(seen)
            os.environ["FAKE_EDITS"] = '{"calc.py": "def run():\\n    return 2\\n"}'
            _ = rig.profile("claude", _CLAUDE)
            analysis, fixes = await _ruff(rig)
            target = await _target(analysis, "calc.py", "F841")
            _ = fixes.add((target,), "smart", "claude", "haiku", apply="auto_single")
            (item,) = await _done(fixes)
            assert (item.state, item.method, item.verified, item.tried) == (
                "applied", "smart", True, ("safe", "model")), item
            assert (item.tokens_in, item.tokens_out, item.tokens_cached) == (10, 5, 3)
            assert item.usage == "cli" and item.prompt is not None
            assert item.prompt.stable_bytes > 0 and item.prompt.tail_bytes > 0
            log = fixes.events_page(item.fix_id, "", 0, 500).items
            assert any(event.kind == "out" and '"result"' in event.text for event in log)
            fixed = "def run():\n    return 2\n"
            assert (rig.root / "calc.py").read_text(encoding="utf-8") == fixed
            folder, argv, task = msgspec.json.decode(
                seen.read_bytes(), type=tuple[str, list[str], str])
            assert folder != str(rig.root) and not Path(folder).exists()
            assert argv[0] == "-p" and "F841" in task and "calc.py:2" in task
            assert argv[argv.index("--model") + 1] == "haiku"

            # A change of two files waits for the person; then it goes in.
            _ = (rig.root / "calc.py").write_text(source, encoding="utf-8")
            _ = await _settled(analysis)
            os.environ["FAKE_EDITS"] = ('{"calc.py": "def run():\\n    return 2\\n", '
                                        '"notes.txt": "why\\n"}')
            _ = fixes.add((await _target(analysis, "calc.py", "F841"),), "model", "claude", "")
            review = (await _done(fixes))[0]
            assert (review.state, review.files) == ("review", ("calc.py", "notes.txt")), review
            assert (rig.root / "calc.py").read_text(encoding="utf-8") == source
            assert (await fixes.apply(review.fix_id)).state == "applied_pending_check"
            assert (rig.root / "notes.txt").read_text(encoding="utf-8") == "why\n"
            assert (await _done(fixes))[0].state == "applied"
            # Deciding again gives the known result, not a second write.
            assert (await fixes.apply(review.fix_id)).state == "applied"

            # By default a model's change of one file waits to be looked at.
            _ = (rig.root / "calc.py").write_text(source, encoding="utf-8")
            _ = await _settled(analysis)
            os.environ["FAKE_EDITS"] = '{"calc.py": "def run():\\n    return 2\\n"}'
            _ = fixes.add((await _target(analysis, "calc.py", "F841"),), "model", "claude", "")
            waiting = (await _done(fixes))[0]
            assert waiting.state == "review", waiting
            assert fixes.discard(waiting.fix_id).state == "discarded"
            assert (rig.root / "calc.py").read_text(encoding="utf-8") == source

            # A model that changes nothing fails, and the project stays as it was.
            _ = (rig.root / "calc.py").write_text(source, encoding="utf-8")
            _ = await _settled(analysis)
            os.environ["FAKE_EDITS"] = "{}"
            _ = fixes.add((await _target(analysis, "calc.py", "F841"),), "model", "claude", "")
            failed = (await _done(fixes))[0]
            assert failed.state == "failed" and failed.reason, failed
            fixes.control("retry")
            again = (await _done(fixes))[0]
            assert (again.fix_id, again.state, again.attempt) == (failed.fix_id, "failed", 2)
            assert fixes.batch(again.batch_id, 0, 10).batch.total == 1

    asyncio.run(scenario())


def test_pyright_reads_the_projects_environment_and_ruff_spares_asserts_in_tests(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path, bundled_extensions_dir=_PACKAGES) as rig:
            site = rig.root / ".venv" / "lib" / "python3.15t" / "site-packages" / "extpkg"
            site.mkdir(parents=True)
            _ = (site / "__init__.py").write_text("def answer() -> int:\n    return 1\n",
                                                  encoding="utf-8")
            _ = (rig.root / "app.py").write_text(
                "from extpkg import answer\n\ntext: str = answer()\nassert text\n",
                encoding="utf-8")
            (rig.root / "tests").mkdir()
            _ = (rig.root / "tests" / "test_app.py").write_text("assert 1\n", encoding="utf-8")
            manage = rig.extensions.manage
            for name in ("pyright", "ruff"):
                manage.install(name)
                await manage.wait(name)
            manage.configure(ProjectCheck(rig.project, "pyright", "types", True, {}))
            manage.configure(ProjectCheck(rig.project, "ruff", "security", True, {}))
            analysis = rig.space.services.analysis(await rig.resources())
            analysis.start()
            status = await _settled(analysis)
            assert status.failed_checks == 0, status
            found = await analysis.read.findings(None, FindingsQuery(path="app.py"))
            assert {(item.rule, item.severity) for item in found.items} == {
                ("reportAssignmentType", "error"), ("S101", "warning")}, found.items
            tests = await analysis.read.findings(None, FindingsQuery(path="tests"))
            assert tests.total == 0, tests.items

    asyncio.run(scenario())
