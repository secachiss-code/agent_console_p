"""B06: build one wheel and one presentation bundle from a clean tree.

The test copies the application into a checkout without node_modules, pack,
or caches, installs the locked browser dependencies, and runs
``scripts/build.sh``. It then checks the single wheel, the bundle manifest,
the shared build ID, and every SHA-256 entry. A second case starts with no
node_modules at all and proves the build script performs the ``npm ci`` step.

The built wheel is installed into a fresh virtual environment. The daemon is
started from that environment after the candidate tree has been moved away,
with the bundle passed through ``ACONSOLE_CLIENT_DIR``. Only HTTP is used to
observe the installed product: the root document, its JS/CSS links, health,
and the bundle build ID.
"""

from __future__ import annotations

import hashlib
import http.client
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import sysconfig
import time
import venv
import zipfile
from dataclasses import dataclass
from pathlib import Path

import msgspec
import pytest

_APP = Path(__file__).resolve().parents[3]
_REPO = _APP.parent
_VERSION = "0.2.27"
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
_IGNORE = shutil.ignore_patterns(
    ".git",
    ".venv",
    "node_modules",
    "pack",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".import_linter_cache",
    ".hypothesis",
    "data",
    ".project",
)
_REFERENCE = re.compile(r'(?:src|href)="(/[^"]+)"')
_SETTINGS_KEY = "b06-fixture-key"
_PROBE = """
import importlib.metadata
import importlib.util
import json
import sysconfig

names = %s
result = {
    "version": importlib.metadata.version("aconsole"),
    "purelib": sysconfig.get_path("purelib"),
    "packages": {},
}
for name in names:
    spec = importlib.util.find_spec(name)
    origin = None if spec is None else spec.origin
    result["packages"][name] = origin
print(json.dumps(result, sort_keys=True))
"""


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


class _Probe(msgspec.Struct):
    version: str
    purelib: str
    packages: dict[str, str | None]


@dataclass(frozen=True, slots=True)
class _Response:
    status: int
    headers: dict[str, str]
    body: bytes


@pytest.mark.thread_unsafe
def test_clean_tree_build_installs_and_serves_the_bundle(tmp_path: Path) -> None:
    candidate = _clean_candidate(tmp_path)
    app = candidate / "aconsole_prototype"
    assert not (app / "pack").exists(), "candidate must start without pack/"
    env = _build_env()

    npm = _run(
        ["npm", "--prefix", "src/presentation/client", "ci"],
        cwd=app,
        env=env,
    )
    assert npm.returncode == 0, (npm.stdout, npm.stderr)
    build = _run(["bash", "scripts/build.sh"], cwd=app, env=env)
    assert build.returncode == 0, (build.stdout, build.stderr)
    assert "build_id=" in build.stdout

    wheel, bundle, metadata = _assert_artifacts(app)
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    work = runtime / "work"
    work.mkdir()
    home = runtime / "home"
    (home / "tmp").mkdir(parents=True)
    _fake_keyring(runtime)
    copied_bundle = runtime / "bundle"
    _ = shutil.copytree(bundle, copied_bundle)

    venv_dir = _create_venv(runtime)
    _install_wheel(venv_dir, wheel, work)
    _assert_installed(venv_dir, runtime, work, candidate)

    offline = tmp_path / "candidate.offline"
    _ = candidate.rename(offline)

    port = _free_port()
    settings = runtime / "settings.db"
    daemon_env = _daemon_env(venv_dir, runtime, home, settings, port, copied_bundle)
    process = subprocess.Popen(
        [str(venv_dir / "bin" / "aconsoled")],
        cwd=work,
        env=daemon_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        health = _wait_health(process, port, time.monotonic() + 30.0)
        assert health.status == "ok"
        assert health.ready is True
        _assert_served(port, copied_bundle, metadata.build_id)
    finally:
        code, stdout, stderr = _stop(process)
    assert code == 0, (code, stdout, stderr)
    assert not _can_connect(port)


@pytest.mark.thread_unsafe
def test_build_prepares_missing_client_dependencies(tmp_path: Path) -> None:
    candidate = _clean_candidate(tmp_path)
    app = candidate / "aconsole_prototype"
    assert not (app / "src" / "presentation" / "client" / "node_modules").exists()

    build = _run(["bash", "scripts/build.sh"], cwd=app, env=_build_env())
    assert build.returncode == 0, (build.stdout, build.stderr)

    assert (app / "src" / "presentation" / "client" / "node_modules" / ".bin" / "vite").is_file()
    wheel, bundle, metadata = _assert_artifacts(app)
    assert wheel.name == _WHEEL
    assert (bundle / "assets").is_dir()
    assert metadata.version == _VERSION


def _clean_candidate(root: Path) -> Path:
    candidate = root / "candidate"
    _ = shutil.copytree(
        _APP,
        candidate / "aconsole_prototype",
        ignore=_IGNORE,
    )
    _ = shutil.copyfile(_REPO / "LICENSE.md", candidate / "LICENSE.md")
    return candidate


def _build_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHON"] = sys.executable
    env["PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD"] = "1"
    env["npm_config_audit"] = "false"
    env["npm_config_fund"] = "false"
    _ = env.setdefault("ACONSOLE_EXTENSION_DOWNLOAD_CACHE", str(_APP / "pack/extension-downloads"))
    return env


def _run(
    args: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: float = 600.0,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _bundle_digest(bundle: Path) -> tuple[str, dict[str, str]]:
    files: list[Path] = []
    for path in bundle.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(bundle).as_posix()
        if relative in {"build.json", "BUILD_ID"}:
            continue
        files.append(path)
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


def _assert_artifacts(app: Path) -> tuple[Path, Path, _BuildMetadata]:
    pack = app / "pack"
    wheels = sorted(pack.glob("*.whl"))
    assert len(wheels) == 1, wheels
    wheel = wheels[0]
    assert wheel.name == _WHEEL
    bundle = pack / "presentation"
    index = bundle / "index.html"
    assert index.is_file()
    assert index.stat().st_size > 0

    metadata = msgspec.json.decode(
        (pack / "build.json").read_bytes(),
        type=_BuildMetadata,
    )
    assert metadata.version == _VERSION
    assert re.fullmatch(r"[0-9a-f]{64}", metadata.build_id)
    assert metadata.wheel.file == wheel.name
    assert metadata.wheel.sha256 == _sha256(wheel)
    assert metadata.presentation.directory == "presentation"
    assert metadata.presentation.sha256 == _bundle_digest(bundle)[0]
    assert metadata.presentation.files == _bundle_digest(bundle)[1]
    assert (pack / "BUILD_ID").read_text(encoding="utf-8").strip() == metadata.build_id
    assert (bundle / "BUILD_ID").read_text(encoding="utf-8").strip() == metadata.build_id

    bundle_metadata = msgspec.json.decode(
        (bundle / "build.json").read_bytes(),
        type=_BundleMetadata,
    )
    assert bundle_metadata.version == _VERSION
    assert bundle_metadata.build_id == metadata.build_id

    sums = _read_sums(pack / "SHA256SUMS")
    assert f"pack/{wheel.name}" in sums
    assert "pack/presentation/index.html" in sums
    assert any(
        name.startswith("pack/presentation/assets/") and name.endswith(".js") for name in sums
    )
    assert any(
        name.startswith("pack/presentation/assets/") and name.endswith(".css") for name in sums
    )
    for name, digest in sums.items():
        assert not name.startswith("/") and ".." not in name.split("/")
        path = app / name
        assert path.is_file(), name
        assert _sha256(path) == digest, name

    _assert_wheel(wheel)
    html = index.read_text(encoding="utf-8")
    references = _references(html)
    assert any(reference.endswith(".js") for reference in references), html
    assert any(reference.endswith(".css") for reference in references), html
    for reference in references:
        asset = bundle / reference.lstrip("/")
        assert asset.is_file(), reference
        assert f"pack/presentation/{reference.lstrip('/')}" in sums
    return (wheel, bundle, metadata)


def _assert_wheel(wheel: Path) -> None:
    dist_info = f"aconsole-{_VERSION}.dist-info"
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        for package in _PACKAGES:
            assert f"{package}/__init__.py" in names, package
        assert "bootstrap/daemon.py" in names
        assert "bootstrap/starter_extensions/bundle.json" in names
        assert "bootstrap/starter_extensions/pyright-linux-x86_64.zip" in names
        assert not any(name.startswith("presentation/client/") for name in names)
        assert not any("node_modules" in name for name in names)
        metadata = archive.read(f"{dist_info}/METADATA").decode("utf-8")
        assert "Name: aconsole" in metadata
        assert f"Version: {_VERSION}" in metadata
        entry_points = archive.read(f"{dist_info}/entry_points.txt").decode("utf-8")
        assert "aconsoled = bootstrap.daemon:main" in entry_points


def _create_venv(runtime: Path) -> Path:
    directory = runtime / "venv"
    builder = venv.EnvBuilder(with_pip=True, clear=True)
    _ = builder.create(directory)
    return directory


def _install_wheel(directory: Path, wheel: Path, work: Path) -> None:
    python = directory / "bin" / "python"
    env = os.environ.copy()
    env["PYTHONNOUSERSITE"] = "1"
    installed = _run(
        [
            str(python),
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


def _assert_installed(
    directory: Path,
    runtime: Path,
    work: Path,
    candidate: Path,
) -> None:
    python = directory / "bin" / "python"
    completed = _run(
        [str(python), "-I", "-c", _PROBE % (list(_PACKAGES),)],
        cwd=work,
        env=_runtime_env(directory, runtime / "home"),
    )
    assert completed.returncode == 0, (completed.stdout, completed.stderr)
    probe = msgspec.json.decode(completed.stdout.encode(), type=_Probe)
    assert probe.version == _VERSION
    purelib = Path(probe.purelib).resolve()
    assert purelib.is_relative_to(directory.resolve())
    for package in _PACKAGES:
        origin = probe.packages[package]
        assert origin is not None, package
        path = Path(origin).resolve()
        assert path.is_relative_to(purelib), (package, path)
        assert not path.is_relative_to(candidate), (package, path)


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
    runtime: Path,
    home: Path,
    settings: Path,
    port: int,
    bundle: Path,
) -> dict[str, str]:
    env = _runtime_env(directory, home)
    env["PYTHONPATH"] = f"{runtime / 'extra'}:{env['PYTHONPATH']}"
    env.update(
        {
            "ACONSOLE_SETTINGS_DB": str(settings),
            "ACONSOLE_HOST": "127.0.0.1",
            "ACONSOLE_PORT": str(port),
            "ACONSOLE_CLIENT_DIR": str(bundle),
        },
    )
    return env


def _fake_keyring(runtime: Path) -> None:
    extra = runtime / "extra"
    extra.mkdir()
    source = (
        "def get_password(service: str, account: str) -> str:\n"
        "    del service, account\n"
        f"    return {_SETTINGS_KEY!r}\n"
    )
    _ = (extra / "keyring.py").write_text(source, encoding="utf-8")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(
            sock.getsockname()[1],  # pyright: ignore[reportAny]
        )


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


def _wait_health(
    process: subprocess.Popen[str],
    port: int,
    deadline: float,
) -> _Health:
    last = "no response"
    while time.monotonic() < deadline:
        code = process.poll()
        if code is not None:
            stdout, stderr = process.communicate()
            raise AssertionError(f"daemon exited {code}\n{stdout}\n{stderr}")
        try:
            response = _http_get(port, "/health")
        except OSError as error:
            last = str(error)
        else:
            if response.status == 200:
                return msgspec.json.decode(response.body, type=_Health)
            last = f"HTTP {response.status}"
        time.sleep(0.05)
    _ = _stop(process)
    raise AssertionError(f"daemon did not become ready: {last}")


def _assert_served(port: int, bundle: Path, build_id: str) -> None:
    root = _http_get(port, "/")
    assert root.status == 200
    assert root.headers.get("content-type", "").startswith("text/html")
    assert root.body == (bundle / "index.html").read_bytes()
    assert _http_get(port, "/index.html").body == root.body

    html = root.body.decode("utf-8")
    references = _references(html)
    assert any(reference.endswith(".js") for reference in references), html
    assert any(reference.endswith(".css") for reference in references), html
    for reference in references:
        response = _http_get(port, reference)
        assert response.status == 200, reference
        asset = bundle / reference.lstrip("/")
        assert response.body == asset.read_bytes(), reference

    build = msgspec.json.decode(
        _http_get(port, "/build.json").body,
        type=_BundleMetadata,
    )
    assert build.build_id == build_id
    assert build.version == _VERSION
    assert _http_get(port, "/missing.js").status == 404
    assert _http_get(port, "/..%2FREADME.md").status == 404


def _stop(process: subprocess.Popen[str]) -> tuple[int, str, str]:
    if process.poll() is None:
        process.send_signal(signal.SIGTERM)
    try:
        stdout, stderr = process.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        process.kill()
        stdout, stderr = process.communicate(timeout=5)
    code = process.returncode
    assert code is not None
    return (code, stdout or "", stderr or "")
