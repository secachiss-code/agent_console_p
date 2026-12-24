from __future__ import annotations

from pathlib import Path

import msgspec

from bootstrap import __version__

_SRC = Path(__file__).resolve().parents[3] / "src"
_CLIENT = _SRC / "presentation" / "client"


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
    assert manifest.version == __version__ == "0.2.37"
    codex = _SRC / "infrastructure" / "agents" / "codex_account_limits.py"
    assert f'"version": "{__version__}"' in codex.read_text(encoding="utf-8")
    assert manifest.type == "module"
    assert manifest.scripts == {
        "dev": "vite",
        "build": "vite build",
        "typecheck": "tsc --noEmit --strict && tsc --noEmit -p tsconfig.smoke.json",
        "test": "vitest run",
        "test:e2e": "playwright test",
    }
    assert manifest.dependencies == {"@xterm/xterm": "5.5.0"}
    assert manifest.devDependencies == {
        "typescript": "5.9.3",
        "vite": "6.4.1",
        "vitest": "5.1.2",
        "@playwright/test": "1.65.1",
        "happy-dom": "21.0.4",
    }
