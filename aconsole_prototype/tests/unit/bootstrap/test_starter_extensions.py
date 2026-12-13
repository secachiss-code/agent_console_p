"""The published starter packages, run by the real sandbox against a real project."""

from __future__ import annotations

import asyncio
import os
import shutil
from pathlib import Path

import pytest
from workspace_rig import WorkspaceRig  # pyright: ignore[reportImplicitRelativeImport]

from application.interfaces.outbound.extension_store_protocol import ProjectCheck
from contracts.project_state_dto import FindingsQuery, ProjectStatus, RunsQuery
from infrastructure.extensions.manifest_reader import current_platform

_PACKAGES = Path(os.environ.get("ACONSOLE_TEST_EXTENSIONS_DIR")
                 or Path(__file__).resolve().parents[3] / "pack/extensions")
pytestmark = [pytest.mark.thread_unsafe, pytest.mark.skipif(
    not (_PACKAGES / "bundle.json").is_file(), reason="the starter bundle has not been built")]

_HOOKS = """\
repos:
  - repo: local
    hooks:
      - id: no-fixme
        name: Reject FIXME
        language: pygrep
        entry: FIXME
        types: [python]
"""


def test_offline_starter_tools_install_and_report_the_checked_revision(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path, bundled_extensions_dir=_PACKAGES) as rig:
            _ = (rig.root / "app.py").write_text(
                "import os\nimport subprocess\nnumber: int = 'text'  # FIXME\n\n\ndef run(name):\n"
                + "    return subprocess.call('ls ' + name, shell=True)\n", encoding="utf-8")
            _ = (rig.root / "bench.py").write_text(
                "def work():\n    return sum(range(1000))\n\n\nprint(work())\n", encoding="utf-8")
            _ = (rig.root / ".pre-commit-config.yaml").write_text(_HOOKS, encoding="utf-8")
            names = {"ruff", "python-profiler", "pyright", "vulture", "pre-commit"}
            manage = rig.extensions.manage
            assert rig.extensions.catalog_bundled
            await manage.refresh()
            for name in sorted(names):
                manage.install(name)
                await manage.wait(name)
            assert set(rig.extensions.registry.installed()) == names, (
                rig.extensions.registry.operations())
            analysis = rig.space.services.analysis(await rig.resources())
            analysis.start()
            for extension, check, settings in (
                ("ruff", "lint", {"select": ""}), ("ruff", "security", {}),
                ("pyright", "types", {}),
                ("vulture", "dead-code", {}), ("pre-commit", "hooks", {}),
                ("python-profiler", "profile", {"script": "bench.py", "arguments": ""}),
            ):
                manage.configure(ProjectCheck(
                    rig.project, extension, check, True, dict(settings)))
            async with asyncio.timeout(60):
                expected = {("lint", "F401", "error", 1), ("security", "S602", "error", 7),
                            ("types", "reportAssignmentType", "error", 3),
                            ("dead-code", "V104", "warning", 1)}
                while True:
                    found = await analysis.read.findings(None, FindingsQuery(path="app.py"))
                    if expected <= {
                        (item.check_id, item.rule, item.severity, item.line) for item in found.items
                    }:
                        break
                    runs = await analysis.read.runs(None, RunsQuery(failed=True))
                    assert not runs.items, runs.items
                    await asyncio.sleep(0.1)

                runs = await analysis.read.runs(None, RunsQuery())
                assert all(item.extension_id not in {"pre-commit", "python-profiler"}
                           for item in runs.items)
                for count in (1, 2):
                    await analysis.queue.request(("pre-commit", "hooks"))
                    while True:
                        runs = await analysis.read.runs(None, RunsQuery())
                        hooks = [item for item in runs.items if item.extension_id == "pre-commit"]
                        assert all(item.state in ("running", "succeeded") for item in hooks), hooks
                        if len([item for item in hooks if item.state == "succeeded"]) == count:
                            break
                        await asyncio.sleep(0.1)
                hooks_report = await analysis.read.findings(
                    None, FindingsQuery(path=".pre-commit-config.yaml"))
                assert [(item.rule, item.line) for item in hooks_report.items] == [
                    ("pre-commit:no-fixme", 1)]
                await analysis.queue.request(("python-profiler", "profile"))
                while not (done := [run for run in (
                    await analysis.read.runs(None, RunsQuery())).items
                        if run.kind == "profile" and run.state != "running"]):
                    await asyncio.sleep(0.1)
            run = (await analysis.read.runs(None, RunsQuery(run_id=done[0].run_id))).items[0]
            assert (run.state, run.reason, run.current) == ("succeeded", "", True)
            assert run.measurement is not None
            assert ("work", "bench.py") in {
                (item.name, item.path) for item in run.measurement.functions}

    asyncio.run(scenario())

    async def reopen() -> None:
        async with WorkspaceRig(tmp_path, bundled_extensions_dir=_PACKAGES) as rig:
            assert set(rig.extensions.registry.installed()) == {
                "ruff", "python-profiler", "pyright", "vulture", "pre-commit",
            }
            assert any(check.extension_id == "pre-commit"
                       for check in rig.extensions.manage.enabled(rig.project))

    asyncio.run(reopen())


def test_modified_bundle_cannot_install_a_package(tmp_path: Path) -> None:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    _ = shutil.copyfile(_PACKAGES / "bundle.json", bundle / "bundle.json")
    archive = bundle / f"python-profiler-{current_platform()}.zip"
    _ = archive.write_bytes(b"modified archive")

    async def scenario() -> None:
        async with WorkspaceRig(tmp_path, bundled_extensions_dir=bundle) as rig:
            manage = rig.extensions.manage
            manage.install("python-profiler")
            await manage.wait("python-profiler")
            assert rig.extensions.registry.installed() == {}
            assert "повреждён" in rig.extensions.registry.operations()["python-profiler"].error
            assert archive.read_bytes() == b"modified archive"

    asyncio.run(scenario())


def test_vulture_reads_the_newest_syntax_and_names_what_it_cannot(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path, bundled_extensions_dir=_PACKAGES) as rig:
            # Python before 3.14 refuses this handler.
            _ = (rig.root / "new.py").write_text(
                "import os\ntry:\n    print()\nexcept OSError, ValueError:\n    raise\n",
                encoding="utf-8")
            manage = rig.extensions.manage
            manage.install("vulture")
            await manage.wait("vulture")
            manage.configure(ProjectCheck(rig.project, "vulture", "dead-code", True, {}))
            analysis = rig.space.services.analysis(await rig.resources())
            analysis.start()

            async def settled() -> ProjectStatus:
                _ = await analysis.indexer.refresh(full=False)
                async with asyncio.timeout(60):
                    while (status := await analysis.read.status(None)
                           ).freshness.health == "updating":
                        await asyncio.sleep(0.05)
                return status

            status = await settled()
            assert (status.freshness.health, status.totals.warnings) == ("findings", 1), status
            _ = (rig.root / "bad.py").write_text("x = 1\ndef broken(:\n", encoding="utf-8")
            status = await settled()
            assert status.failed_checks == 1
            assert "bad.py:2: " in status.checks[0].reason
            assert "def broken(:" in status.checks[0].reason

    asyncio.run(scenario())
