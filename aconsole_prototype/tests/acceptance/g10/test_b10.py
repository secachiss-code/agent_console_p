from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import msgspec
import pytest

_CLIENT = Path(__file__).resolve().parents[3] / "src" / "presentation" / "client"
_NODE_VERSION = re.compile(r"v\d+\.\d+\.\d+")
_NPM_VERSION = re.compile(r"\d+\.\d+\.\d+")
_RUNTIME = {"@xterm/xterm": "5.5.0"}
_DEV = {
    "typescript": "5.9.3",
    "vite": "6.4.1",
    "vitest": "5.1.2",
    "@playwright/test": "1.65.1",
    "happy-dom": "21.0.4",
}
_COMMANDS = (
    ("vitest", "vitest"),
    ("playwright", "@playwright/test"),
)


class _Manifest(msgspec.Struct):
    name: str
    version: str
    dependencies: dict[str, str]
    devDependencies: dict[str, str]


class _LockedPackage(msgspec.Struct, omit_defaults=True):
    name: str = ""
    version: str = ""
    dependencies: dict[str, str] = msgspec.field(default_factory=dict)
    devDependencies: dict[str, str] = msgspec.field(default_factory=dict)


class _Lockfile(msgspec.Struct):
    name: str
    version: str
    lockfileVersion: int
    packages: dict[str, _LockedPackage]


class _Installed(msgspec.Struct):
    version: str


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run(
    args: list[str],
    cwd: Path,
    env: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


def _installed_version(root: Path, name: str) -> str:
    package = root / "node_modules" / name / "package.json"
    return msgspec.json.decode(package.read_bytes(), type=_Installed).version


@pytest.mark.thread_unsafe
def test_npm_ci_reproduces_the_lockfile_and_exposes_runners() -> None:
    env = os.environ.copy()
    env["PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD"] = "1"

    node = _run(["node", "--version"], _CLIENT, env)
    npm = _run(["npm", "--version"], _CLIENT, env)
    assert node.returncode == 0, node.stderr
    assert npm.returncode == 0, npm.stderr
    node_version = node.stdout.strip()
    npm_version = npm.stdout.strip()
    assert _NODE_VERSION.fullmatch(node_version), node_version
    assert _NPM_VERSION.fullmatch(npm_version), npm_version

    manifest = msgspec.json.decode((_CLIENT / "package.json").read_bytes(), type=_Manifest)
    lock = msgspec.json.decode((_CLIENT / "package-lock.json").read_bytes(), type=_Lockfile)
    assert lock.name == manifest.name == "aconsole-presentation"
    assert lock.version == manifest.version == "0.2.39"
    assert lock.lockfileVersion == 3
    root = lock.packages[""]
    assert root.name == "aconsole-presentation"
    assert root.dependencies == manifest.dependencies == _RUNTIME
    assert root.devDependencies == manifest.devDependencies == _DEV
    for name, version in {**_RUNTIME, **_DEV}.items():
        assert lock.packages[f"node_modules/{name}"].version == version

    lock_path = _CLIENT / "package-lock.json"
    before = _sha256(lock_path)
    with tempfile.TemporaryDirectory(prefix="aconsole-b10-") as temporary:
        work = Path(temporary)
        _ = shutil.copyfile(_CLIENT / "package.json", work / "package.json")
        _ = shutil.copyfile(lock_path, work / "package-lock.json")
        assert _sha256(work / "package-lock.json") == before
        installed = _run(["npm", "ci"], work, env)
        after = _sha256(work / "package-lock.json")
        evidence = {
            "node": node_version,
            "npm": npm_version,
            "npm_ci": installed.returncode,
            "lock_sha256_before": before,
            "lock_sha256_after": after,
        }
        assert installed.returncode == 0, (evidence, installed.stderr)
        assert before == after, evidence
        for command, package in _COMMANDS:
            binary = work / "node_modules" / ".bin" / command
            assert binary.is_file(), command
            ran = _run([str(binary), "--version"], work, env)
            assert ran.returncode == 0, ran.stderr
            assert _DEV[package] in ran.stdout, ran.stdout
        for name, version in {**_RUNTIME, **_DEV}.items():
            assert _installed_version(work, name) == version
    assert _sha256(lock_path) == before
