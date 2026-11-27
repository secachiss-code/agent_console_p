from __future__ import annotations

from pathlib import Path

import msgspec

_CLIENT = Path(__file__).resolve().parents[3] / "src" / "presentation" / "client"


class _Manifest(msgspec.Struct):
    name: str
    private: bool
    version: str
    type: str
    scripts: dict[str, str]
    dependencies: dict[str, str]
    devDependencies: dict[str, str]


def test_browser_test_commands_are_declared_in_the_manifest() -> None:
    manifest = msgspec.json.decode((_CLIENT / "package.json").read_bytes(), type=_Manifest)
    assert manifest.name == "aconsole-presentation"
    assert manifest.private is True
    assert manifest.version == "0.2.0"
    assert manifest.type == "module"
    assert manifest.scripts == {
        "dev": "vite",
        "build": "vite build",
        "typecheck": "tsc --noEmit --strict",
        "test": "vitest run",
        "test:e2e": "playwright test",
    }
    assert manifest.dependencies == {"@xterm/xterm": "5.5.0"}
    assert manifest.devDependencies == {
        "typescript": "5.9.3",
        "vite": "6.4.1",
        "vitest": "5.1.2",
        "@playwright/test": "1.65.1",
    }
