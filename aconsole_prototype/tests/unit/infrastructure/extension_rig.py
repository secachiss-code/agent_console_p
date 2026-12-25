"""A signed test catalog on loopback with its own root of trust, and small packages."""

from __future__ import annotations

import threading
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from datetime import timedelta
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import final, override

import msgspec
from extension_catalog import build, create_keys, pack

from contracts.extension_dto import CatalogRelease, SettingField
from infrastructure.extensions.catalog_client import CatalogClient
from infrastructure.extensions.manifest_reader import (
    compatible,
    current_platform,
    valid_setting,
    version_key,
)

# An analyzer the core has never heard of: it reports every line with "FIXME".
MARKS = '''#!/usr/bin/python3 -IS
import json, sys
request = json.load(sys.stdin)
found = []
for path in request["paths"]:
    with open(request["root"] + "/" + path, encoding="utf-8") as source:
        for number, text in enumerate(source, 1):
            if "FIXME" in text:
                found.append({"rule": "MARK1", "path": path, "line": number,
                              "severity": "error" if "FIXME!" in text else "warning",
                              "message": text.strip()})
print(json.dumps({"protocol": 1, "findings": found}))
'''


def package(
    folder: Path, *, ident: str = "marks", version: str = "1.0.0", source: str = MARKS,
    platform: str | None = None, scope: str = "file", timeout_s: int = 20,
    kind: str = "lint", trigger: str = "on_change",
) -> Path:
    """Write and pack a one-check extension."""
    tree = folder / f"{ident}-{version}"
    (tree / "bin").mkdir(parents=True, exist_ok=True)
    entry = tree / "bin" / "run"
    _ = entry.write_text(source, encoding="utf-8")
    entry.chmod(0o755)
    _ = (tree / "extension.toml").write_text(f'''
id = "{ident}"
title = "Marks"
publisher = "Tests"
version = "{version}"
api = 1
platform = "{platform or current_platform()}"
entry = "bin/run"
[[checks]]
id = "scan"
title = "Scan"
kind = "{kind}"
scope = "{scope}"
trigger = "{trigger}"
files = ["**/*.py"]
inputs = ["marks.toml"]
timeout_s = {timeout_s}
[[checks.settings]]
name = "level"
title = "Level"
type = "choice"
choices = ["low", "high"]
default = "low"
''', encoding="utf-8")
    archive = folder / f"{ident}-{version}.zip"
    pack(tree, archive)
    return archive


@final
class _Quiet(SimpleHTTPRequestHandler):
    @override
    def log_message(self, format: str, *args: object) -> None:
        return


@final
class CatalogRig:
    def __init__(self, base: Path) -> None:
        self.base = base
        self.keys = base / "keys"
        self.out = base / "catalog"
        self.url = ""
        create_keys(self.keys)

    def publish(self, *archives: Path, lifetime: timedelta | None = None) -> None:
        build(self.keys, self.out, archives, lifetime=lifetime)

    def client(self, cache: str = "cache") -> CatalogClient:
        return CatalogClient(self.url, self.out / "metadata" / "1.root.json", self.base / cache)

    def packages(self) -> Iterable[Path]:
        return self.out.glob("targets/*.zip")

    @contextmanager
    def serve(self) -> Generator[None]:
        self.out.mkdir(exist_ok=True)
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0), partial(_Quiet, directory=str(self.out)))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.url = f"http://127.0.0.1:{server.server_port}"
        try:
            yield
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


def fits(release: CatalogRelease) -> bool:
    return compatible(release.manifest)


def accepts(field: SettingField, value: object) -> bool:
    return valid_setting(field, value)


def encode(values: dict[str, str | int | bool]) -> str:
    return msgspec.json.encode(values, order="sorted").decode()


versions = version_key
