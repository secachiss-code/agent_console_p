"""The published starter packages, run by the real sandbox against a real project."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from workspace_rig import WorkspaceRig  # pyright: ignore[reportImplicitRelativeImport]

from application.interfaces.outbound.extension_store_protocol import ProjectCheck
from contracts.project_state_dto import FindingsQuery, RunsQuery
from infrastructure.extensions.manifest_reader import current_platform
from infrastructure.extensions.package_storage import PackageStorage

_PACKAGES = Path(__file__).resolve().parents[3] / "pack/extensions"
pytestmark = [pytest.mark.thread_unsafe, pytest.mark.skipif(
    not _PACKAGES.is_dir(), reason="scripts/build_extensions.py has not built the packages")]


def test_ruff_and_profiler_report_the_checked_revision(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            _ = (rig.root / "app.py").write_text(
                "import os\nimport subprocess\n\n\ndef run(name):\n"
                + "    return subprocess.call('ls ' + name, shell=True)\n", encoding="utf-8")
            _ = (rig.root / "bench.py").write_text(
                "def work():\n    return sum(range(1000))\n\n\nprint(work())\n", encoding="utf-8")
            storage = PackageStorage(tmp_path / "data" / "extensions")
            for name in ("ruff", "python-profiler"):
                archive = _PACKAGES / f"{name}-{current_platform()}.zip"
                sha256, manifest = storage.add(archive)
                rig.extensions.registry.activate(sha256, manifest)
            analysis = rig.space.services.analysis(await rig.resources())
            analysis.start()
            manage = rig.extensions.manage
            for extension, check, settings in (
                ("ruff", "lint", {"select": ""}), ("ruff", "security", {}),
                ("python-profiler", "profile", {"script": "bench.py", "arguments": ""}),
            ):
                manage.configure(ProjectCheck(
                    rig.project, extension, check, True, dict(settings)))
            async with asyncio.timeout(60):
                while (await analysis.read.status(None)).freshness.health != "findings":
                    await asyncio.sleep(0.1)
                found = await analysis.read.findings(None, FindingsQuery(path="app.py"))
                assert {("lint", "F401", "error", 1), ("security", "S602", "error", 6)} <= {
                    (item.check_id, item.rule, item.severity, item.line) for item in found.items}

                # The profiler never starts by itself.
                runs = await analysis.read.runs(None, RunsQuery())
                assert all(run.kind != "profile" for run in runs.items)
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
