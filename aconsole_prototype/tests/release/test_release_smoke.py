"""Release smoke: the built wheel and bundle, installed and used in a browser.

The gate starts from the artifacts produced by ``scripts/build.sh``. The wheel
is installed into a fresh environment outside the checkout, the installed
daemon serves the built bundle, and a browser walks from the project choice to
a session, its terminal and every work panel.
"""

from __future__ import annotations

import hashlib
import http.client
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sysconfig
import time
import tomllib
import venv
import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import cast

import msgspec
import pytest

from infrastructure.persistence.migrations.state import upgrade

_APP = Path(__file__).resolve().parents[2]
_PACK = _APP / "pack"
_CLIENT = _APP / "src" / "presentation" / "client"
_VERSION = cast("str", tomllib.loads(
    (_APP / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"])
_WHEEL = f"aconsole-{_VERSION}-py3-none-any.whl"
_PACKAGES = (
    "application",
    "bootstrap",
    "contracts",
    "core",
    "domain",
    "infrastructure",
    "presentation",
)
_REFERENCE = re.compile(r'(?:src|href)="(/[^"]+)"')


class _WheelArtifact(msgspec.Struct):
    file: str
    sha256: str


class _BundleArtifact(msgspec.Struct):
    directory: str
    sha256: str
    files: dict[str, str]


class _BuildMetadata(msgspec.Struct):
    build_id: str
    version: str
    wheel: _WheelArtifact
    presentation: _BundleArtifact


class _BundleMetadata(msgspec.Struct):
    build_id: str
    version: str


class _Health(msgspec.Struct):
    status: str
    ready: bool


class _Response(msgspec.Struct):
    status: int
    headers: dict[str, str]
    body: bytes


class _Probe(msgspec.Struct):
    version: str
    packages: dict[str, str]


class _BrowserResult(msgspec.Struct):
    connection: str
    sessions: int
    panels: list[str]
    errors: list[str]
    build_id: str


@pytest.mark.thread_unsafe
def test_g10_release_smoke(tmp_path: Path) -> None:
    metadata = _read_metadata()
    _assert_artifacts(metadata)
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    directory = _install_candidate(runtime, _PACK / metadata.wheel.file)
    _probe_installed(directory, metadata)
    _installed_daemon(runtime, directory, metadata)
    _installed_browser(runtime, directory, metadata)


def _read_metadata() -> _BuildMetadata:
    metadata = msgspec.json.decode(
        (_PACK / "build.json").read_bytes(),
        type=_BuildMetadata,
    )
    assert metadata.version == _VERSION
    assert re.fullmatch(r"[0-9a-f]{64}", metadata.build_id)
    assert metadata.wheel.file == _WHEEL
    assert (metadata.wheel.sha256) == _sha256(_PACK / _WHEEL)
    bundle = _PACK / metadata.presentation.directory
    digest, hashes = _bundle_digest(bundle)
    assert metadata.presentation.sha256 == digest
    assert metadata.presentation.files == hashes
    assert (_PACK / "BUILD_ID").read_text(encoding="utf-8").strip() == metadata.build_id
    assert (bundle / "BUILD_ID").read_text(encoding="utf-8").strip() == metadata.build_id
    bundle_metadata = msgspec.json.decode(
        (bundle / "build.json").read_bytes(),
        type=_BundleMetadata,
    )
    assert bundle_metadata.build_id == metadata.build_id
    assert bundle_metadata.version == _VERSION
    return metadata


def _assert_artifacts(metadata: _BuildMetadata) -> None:
    sums = _read_sums(_PACK / "SHA256SUMS")
    bundle = _PACK / metadata.presentation.directory
    assert (bundle / "index.html").is_file()
    assert any(name.endswith(".js") for name in sums)
    assert any(name.endswith(".css") for name in sums)
    for name, digest in sums.items():
        assert not name.startswith("/") and ".." not in name.split("/")
        path = _APP / name
        assert path.is_file(), name
        assert _sha256(path) == digest, name
    _assert_wheel(_PACK / metadata.wheel.file)


def _assert_wheel(wheel: Path) -> None:
    dist_info = f"aconsole-{_VERSION}.dist-info"
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        for package in _PACKAGES:
            assert f"{package}/__init__.py" in names, package
        assert "bootstrap/daemon.py" in names
        assert not any(name.startswith("presentation/client/") for name in names)
        text = archive.read(f"{dist_info}/METADATA").decode("utf-8")
        names = archive.namelist()
        migrations = "infrastructure/persistence/migrations/"
        assert any(name.startswith(migrations + "settings/versions/0001_") for name in names)
        assert any(name.startswith(migrations + "state/versions/0010_") for name in names)
        assert "Requires-Dist: alembic\n" in text
        assert "Requires-Dist: sqlalchemy\n" in text
        assert "Name: aconsole" in text
        assert f"Version: {_VERSION}" in text
        entry_points = archive.read(f"{dist_info}/entry_points.txt").decode("utf-8")
        assert "aconsoled = bootstrap.daemon:main" in entry_points


def _install_candidate(runtime: Path, wheel: Path) -> Path:
    directory = runtime / "venv"
    venv.EnvBuilder(with_pip=True, system_site_packages=True, clear=True).create(directory)
    work = runtime / "work"
    work.mkdir()
    env = os.environ.copy()
    env["PYTHONNOUSERSITE"] = "1"
    installed = _run(
        [
            str(directory / "bin" / "python"),
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--no-index",
            str(wheel),
        ],
        cwd=work,
        env=env,
    )
    assert installed.returncode == 0, (installed.stdout, installed.stderr)
    return directory


def _probe_installed(directory: Path, metadata: _BuildMetadata) -> None:
    work = directory.parent / "work"
    script = (
        "import importlib.metadata, importlib.util, json, sys\n"
        f"names = {list(_PACKAGES)!r}\n"
        "result = {'version': importlib.metadata.version('aconsole'),\n"
        "          'packages': {name: importlib.util.find_spec(name).origin\n"
        "                       for name in names}}\n"
        "print(json.dumps(result, sort_keys=True))\n"
    )
    completed = _run(
        [str(directory / "bin" / "python"), "-I", "-c", script],
        cwd=work,
        env=_runtime_env(directory, directory.parent / "home"),
    )
    assert completed.returncode == 0, (completed.stdout, completed.stderr)
    decoded = msgspec.json.decode(completed.stdout.encode(), type=_Probe)
    assert decoded.version == metadata.version
    for package in _PACKAGES:
        origin = decoded.packages[package]
        assert origin
        assert Path(origin).is_relative_to(directory), (package, origin)
        assert not Path(origin).is_relative_to(_APP), (package, origin)


def _installed_daemon(
    runtime: Path,
    directory: Path,
    metadata: _BuildMetadata,
) -> None:
    home = runtime / "home"
    work = runtime / "work"
    bundle = runtime / "bundle"
    _ = shutil.copytree(_PACK / metadata.presentation.directory, bundle)
    settings = runtime / "settings.db"
    port = _free_port()
    process = subprocess.Popen(
        [str(directory / "bin" / "aconsoled")],
        cwd=work,
        env=_daemon_env(directory, home, settings, port, bundle),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        health = _wait_health(process, port)
        assert health.status == "ok"
        assert health.ready is True
        response = _http_get(port, "/")
        assert response.status == 200
        assert response.body == (bundle / "index.html").read_bytes()
        html = response.body.decode("utf-8")
        references = _references(html)
        assert any(item.endswith(".js") for item in references), html
        assert any(item.endswith(".css") for item in references), html
        for reference in references:
            asset = _http_get(port, reference)
            assert asset.status == 200, reference
            assert asset.body == (bundle / reference.lstrip("/")).read_bytes()
        build = msgspec.json.decode(
            _http_get(port, "/build.json").body,
            type=_BundleMetadata,
        )
        assert build.build_id == metadata.build_id
        assert _http_get(port, "/missing.js").status == 404
        code, stdout, stderr = _stop(process)
        assert code == 0, (code, stdout, stderr)
        assert not _can_connect(port)
    finally:
        if process.poll() is None:
            _ = process.kill()
            _ = process.communicate(timeout=5)


def _installed_browser(
    runtime: Path,
    directory: Path,
    metadata: _BuildMetadata,
) -> None:
    bundle = runtime / "bundle"
    port = _free_port()
    settings = runtime / "browser-settings.db"
    project = _git_repo(runtime / "browser-project")
    _ = (project / "tracked.txt").write_text("workspace needle\n", encoding="utf-8")
    _seed_browser_panels(project)
    env = _daemon_env(directory, runtime / "home", settings, port, bundle)
    agent_bins = runtime / "available-agents"
    agent_bins.mkdir()
    agent = agent_bins / "gemini"
    _ = agent.write_text(
        """#!/bin/sh
[ -t 0 ] && [ -t 1 ] || exit 1
printf "PTY ready in %s\\n" "$PWD"
while IFS= read -r line; do printf "PTY reply: %s\\n" "$line"; done
""",
        encoding="utf-8",
    )
    agent.chmod(0o700)
    (agent_bins / "codex").symlink_to("/usr/bin/true")
    env["ACONSOLE_LOCAL_AGENTS"] = "1"
    env["ACONSOLE_AGENT_SEARCH_PATH"] = str(agent_bins)
    _ = env.pop("ACONSOLE_PROJECT_ROOT", None)
    server = subprocess.Popen(
        [str(directory / "bin" / "aconsoled")],
        cwd=runtime / "work",
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert _wait_health(server, port).ready
        script = _browser_script()
        completed = _run(
            [shutil.which("node") or "node", str(script)],
            cwd=_CLIENT,
            env={
                **os.environ,
                "SMOKE_URL": f"http://127.0.0.1:{port}/",
                "SMOKE_SCREENSHOTS": os.environ.get("G10_BROWSER_SCREENSHOTS", ""),
                "SMOKE_PROJECT": str(project),
            },
        )
        assert completed.returncode == 0, (completed.stdout, completed.stderr)
        result = msgspec.json.decode(completed.stdout.encode(), type=_BrowserResult)
        assert result.connection == "Готово", result
        assert result.sessions == 1, result
        assert result.panels == ["terminal", "plan", "diff", "concepts", "tokens", "index", "web"]
        assert result.errors == [], result
        assert result.build_id == metadata.build_id, result
    finally:
        if server.poll() is None:
            server.send_signal(signal.SIGTERM)
        try:
            code, _stdout, stderr = _communicate(server)
        except subprocess.TimeoutExpired:
            server.kill()
            code, _stdout, stderr = _communicate(server)
        assert code == 0, (code, stderr)


def _seed_browser_panels(project: Path) -> None:
    state = project / "state.db"
    upgrade(state)
    project_id = "prj_" + hashlib.sha256(bytes(project.resolve())).hexdigest()[:24]
    db = sqlite3.connect(state)
    try:
        _ = db.execute("""INSERT INTO plan_topologies
            (plan_id, project_id, title, phase, created_at_epoch_ms, updated_at_epoch_ms)
            VALUES ('browser-plan', ?, 'Browser plan', 'draft', 1, 1)""", (project_id,))
        _ = db.execute("""INSERT INTO plan_nodes
            (node_id, plan_id, node_key, level, title, status,
             created_at_epoch_ms, updated_at_epoch_ms)
            VALUES ('browser-node', 'browser-plan', 'L0-1', 0, 'Review browser workspace',
                    'pending', 1, 1)""")
        _ = db.execute("""INSERT INTO concept_documents
            (slug, project_id, title, status, created_at_epoch_ms, updated_at_epoch_ms)
            VALUES ('browser-concept', ?, 'Browser concept', 'draft', 1, 1)""", (project_id,))
        _ = db.execute("""INSERT INTO concept_revisions
            (revision_id, concept_slug, revision_num, research_mode, summary,
             markdown_content, author_role, created_at_epoch_ms)
            VALUES ('browser-revision', 'browser-concept', 1, 'manual', 'Summary',
                    'Persisted browser concept body', 'human', 1)""")
        _ = db.execute("""INSERT INTO token_usage_events
            (event_id, event_fingerprint, project_id, tab_id, agent_kind, model_name,
             source, fresh_input_tokens, recorded_at_epoch_ms)
            VALUES ('browser-event', 'browser-fingerprint', ?, 'tab', 'codex', 'model',
                    'hook', 1234, 1)""", (project_id,))
        db.commit()
    finally:
        db.close()


def _browser_script() -> Path:
    """The browser journey is TypeScript; Node 22.18+ runs it with its types stripped."""
    return _CLIENT / "tests" / "smoke" / "release_smoke.ts"


def _git(repo: Path, *arguments: str) -> str:
    completed = subprocess.run(
        ["git", *arguments],
        cwd=repo,
        env=_git_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    return completed.stdout.strip()


def _git_repo(root: Path) -> Path:
    root.mkdir()
    _ = _git(root, "init", "-q")
    _ = (root / "tracked.txt").write_text("before\n", encoding="utf-8")
    _ = _git(root, "add", "tracked.txt")
    _ = _git(root, "commit", "-q", "-m", "base")
    return root


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "GIT_AUTHOR_NAME": "AConsole G10",
            "GIT_AUTHOR_EMAIL": "g10@example.invalid",
            "GIT_COMMITTER_NAME": "AConsole G10",
            "GIT_COMMITTER_EMAIL": "g10@example.invalid",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
        }
    )
    return env


def _read_sums(path: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line == "":
            continue
        digest, separator, name = line.partition("  ")
        assert separator == "  ", line
        assert re.fullmatch(r"[0-9a-f]{64}", digest), line
        entries[name] = digest
    return entries


def _references(html: str) -> list[str]:
    found: list[str] = []
    for match in _REFERENCE.finditer(html):
        path = match.group(1).split("?", 1)[0]
        if path != "/":
            found.append(path)
    return found


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _bundle_digest(bundle: Path) -> tuple[str, dict[str, str]]:
    files = [
        path
        for path in bundle.rglob("*")
        if path.is_file() and path.relative_to(bundle).as_posix() not in {"build.json", "BUILD_ID"}
    ]
    files.sort(key=lambda path: path.relative_to(bundle).as_posix())
    digest = hashlib.sha256()
    hashes: dict[str, str] = {}
    for path in files:
        relative = path.relative_to(bundle).as_posix()
        file_hash = _sha256(path)
        hashes[relative] = file_hash
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(bytes.fromhex(file_hash))
    return (digest.hexdigest(), hashes)


def _runtime_env(directory: Path, home: Path) -> dict[str, str]:
    return {
        "PATH": f"{directory / 'bin'}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        "HOME": str(home),
        "TMPDIR": str(home / "tmp"),
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
        "PYTHONPATH": sysconfig.get_path("purelib"),
        "PYTHONNOUSERSITE": "1",
        "PYTHONSAFEPATH": "1",
        "PYTHON_GIL": "1",
    }


def _daemon_env(
    directory: Path,
    home: Path,
    settings: Path,
    port: int,
    bundle: Path,
) -> dict[str, str]:
    (home / "tmp").mkdir(parents=True, exist_ok=True)
    env = _runtime_env(directory, home)
    extra = directory.parent / "extra"
    extra.mkdir(exist_ok=True)
    _ = (extra / "keyring.py").write_text(
        "def get_password(service, account):\n"
        + "    del service, account\n"
        + "    return 'g10-settings-key'\n",
        encoding="utf-8",
    )
    env["PYTHONPATH"] = f"{extra}:{env['PYTHONPATH']}"
    env.update(
        {
            "ACONSOLE_SETTINGS_DB": str(settings),
            "ACONSOLE_HOST": "127.0.0.1",
            "ACONSOLE_PORT": str(port),
            "ACONSOLE_CLIENT_DIR": str(bundle),
        },
    )
    return env


def _run(
    args: list[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        env=dict(env),
        capture_output=True,
        text=True,
        check=False,
        timeout=600.0,
    )


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        address = cast("tuple[str, int]", sock.getsockname())
        return address[1]


def _can_connect(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1.0):
            return True
    except OSError:
        return False


def _http_get(port: int, target: str) -> _Response:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", target)
        response = connection.getresponse()
        body = response.read()
        headers = {name.lower(): value for name, value in response.getheaders()}
        return _Response(response.status, headers, body)
    finally:
        connection.close()


def _wait_health(process: subprocess.Popen[str], port: int) -> _Health:
    deadline = time.monotonic() + 30.0
    last = "no response"
    while time.monotonic() < deadline:
        code = process.poll()
        if code is not None:
            _code, stdout, stderr = _communicate(process)
            raise AssertionError(f"daemon exited {_code}\n{stdout}\n{stderr}")
        try:
            response = _http_get(port, "/health")
        except OSError as error:
            last = str(error)
        else:
            if response.status == 200:
                return msgspec.json.decode(response.body, type=_Health)
            last = f"HTTP {response.status}"
        time.sleep(0.05)
    raise AssertionError(f"daemon did not become ready: {last}")


def _stop(process: subprocess.Popen[str]) -> tuple[int, str, str]:
    if process.poll() is None:
        process.send_signal(signal.SIGTERM)
    return _communicate(process)


def _communicate(process: subprocess.Popen[str]) -> tuple[int, str, str]:
    try:
        stdout, stderr = process.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        process.kill()
        stdout, stderr = process.communicate(timeout=5)
    code = process.returncode
    assert code is not None
    return (code, stdout or "", stderr or "")
