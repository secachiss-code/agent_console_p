"""A real daemon on temporary data for the browser test of the project state.

It serves a test catalog with its own root of trust on loopback and prints one
JSON line when everything is ready. ``catalog off`` on stdin takes the catalog
off the network. A fake CLI stands in for the agent.
"""

# The rigs of the unit tests are found through sys.path, so their types are unknown here.
# pyright: reportMissingImports=false, reportUnknownVariableType=false
# pyright: reportUnknownMemberType=false, reportUnknownArgumentType=false
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import threading
from contextlib import AbstractContextManager
from pathlib import Path

_APP = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(_APP / "scripts"), str(_APP / "tests/unit/infrastructure"),
                str(_APP / "tests/unit/bootstrap")]

from extension_rig import CatalogRig, package  # noqa: E402

from bootstrap import project_idle  # noqa: E402
from bootstrap.app_config import AppConfig  # noqa: E402
from bootstrap.daemon import serve_until_signal  # noqa: E402
from bootstrap.settings_lease import SettingsLease  # noqa: E402
from infrastructure.persistence.browser_setup_store import insert_profile  # noqa: E402
from infrastructure.persistence.local_workspace import register_root  # noqa: E402

_AGENT = "print('agent ready', flush=True)\nimport time\ntime.sleep(600)\n"


def _password(_service: str, _name: str) -> str:
    return "e2e-key"


def _prepare(base: Path) -> tuple[Path, Path]:
    root, settings_path = base / "project", base / "data" / "settings.db"
    root.mkdir()
    settings_path.parent.mkdir()
    _ = (root / "app.py").write_text("x = 1  # FIXME before\n", encoding="utf-8")
    _ = (root / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 1000)
    executable = base / "agent"
    _ = executable.write_text(f"#!{sys.executable} -I\n{_AGENT}", encoding="utf-8")
    executable.chmod(0o755)
    lease = SettingsLease.open(settings_path, _password)
    with lease.connection as settings:
        _ = register_root(settings, root, settings_path)
        _ = insert_profile(settings, "agent", executable)
    lease.close()
    return root, settings_path


def _commands(catalog: AbstractContextManager[None]) -> None:
    for line in sys.stdin:
        if line.strip() == "catalog off":
            _ = catalog.__exit__(None, None, None)
            print(json.dumps({"catalog": "off"}), flush=True)


def main() -> int:
    client = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="aconsole-e2e-") as folder:
        base = Path(folder)
        root, settings_path = _prepare(base)
        if "--bundled" in sys.argv[2:]:
            _ = (root / "app.py").write_text(
                "import os\n\nnumber: int = 'wrong'  # FIXME\n", encoding="utf-8")
            _ = (root / "bench.py").write_text("print(sum(range(1000)))\n", encoding="utf-8")
            _ = (root / ".pre-commit-config.yaml").write_text(
                "repos:\n  - repo: local\n    hooks:\n"
                + "      - id: no-fixme\n        name: Reject FIXME\n"
                + "        language: pygrep\n        entry: FIXME\n        types: [python]\n",
                encoding="utf-8",
            )
            print(json.dumps({"root": str(root)}), flush=True)
            return asyncio.run(serve_until_signal(AppConfig(
                settings_path=settings_path, client_dir=client, project_root=root,
                read_password=_password, local_agents=True)))
        limit = None
        if "--several" in sys.argv[2:]:
            # Minutes become seconds, and the third project meets the limit.
            project_idle.IDLE_S, project_idle.WARNING_S, limit = 12.0, 8.0, 2
        catalog = CatalogRig(base)
        broken = "#!/usr/bin/python3 -IS\nimport sys\nsys.exit('no licence')\n"
        archives: list[Path] = [package(base), package(base, ident="broken", source=broken)]
        archives += sorted((_APP / "pack/extensions").glob("*.zip"))
        catalog.publish(*archives)
        server: AbstractContextManager[None] = catalog.serve()
        _ = server.__enter__()
        threading.Thread(target=_commands, args=(server,), daemon=True).start()
        print(json.dumps({"root": str(root)}), flush=True)
        return asyncio.run(serve_until_signal(AppConfig(
            settings_path=settings_path, client_dir=client, project_root=root,
            read_password=_password, local_agents=True, max_open_projects=limit,
            catalog_url=str(catalog.url),
            catalog_root=base / "catalog" / "metadata" / "1.root.json")))


if __name__ == "__main__":
    raise SystemExit(main())
