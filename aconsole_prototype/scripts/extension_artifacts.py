"""Fetch and unpack the hash-pinned upstream tools used in the starter packages."""

from __future__ import annotations

import base64
import hashlib
import io
import tarfile
import tempfile
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

import msgspec


class Artifact(msgspec.Struct, frozen=True):
    url: str
    integrity: str


_LOCK = Path(__file__).with_suffix(".json")
_PRE_COMMIT = (
    "pre-commit", "cfgv", "identify", "nodeenv", "virtualenv", "distlib", "filelock",
    "platformdirs", "python-discovery", "packaging",
)
_PYTHON_EXTRAS = frozenset((
    "site-packages", "ensurepip", "idlelib", "tkinter", "turtledemo", "turtle.py", "test",
    "pydoc_data", "__pycache__",
))


def load() -> dict[str, Artifact]:
    return msgspec.json.decode(_LOCK.read_bytes(), type=dict[str, Artifact])


def fetch(artifact: Artifact, cache: Path) -> bytes:
    algorithm, expected = artifact.integrity.split("-", 1)

    def verified(body: bytes) -> bool:
        digest = hashlib.new(algorithm, body)
        if algorithm == "sha256":
            return digest.hexdigest() == expected
        return base64.b64encode(digest.digest()).decode("ascii") == expected

    url = urlsplit(artifact.url)
    if url.scheme != "https":
        raise SystemExit(f"{artifact.url} is not an https URL")
    file = cache / PurePosixPath(url.path).name
    if file.is_file() and verified(body := file.read_bytes()):
        return body
    opener = urllib.request.build_opener()
    with opener.open(artifact.url, timeout=120) as response:  # pyright: ignore[reportAny]
        downloaded: bytes = response.read()  # pyright: ignore[reportAny]
    if not verified(downloaded):
        raise SystemExit(f"{artifact.url} does not match the pinned hash")
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=cache, delete=False) as staging:
        _ = staging.write(downloaded)
    _ = Path(staging.name).replace(file)
    return downloaded


def pyright(artifacts: dict[str, Artifact], cache: Path, platform: str, vendor: Path) -> None:
    _tar(fetch(artifacts["pyright"], cache), vendor / "pyright", _without_root)
    node = "node-x64" if platform == "linux-x86_64" else "node-arm64"
    _tar(fetch(artifacts[node], cache), vendor, _node_file)


def python_tools(artifacts: dict[str, Artifact], cache: Path, vendor: Path) -> None:
    _wheel(fetch(artifacts["vulture"], cache), vendor / "vulture")
    for name in _PRE_COMMIT:
        _wheel(fetch(artifacts[name], cache), vendor / "pre-commit")
    _tar(fetch(artifacts["pyyaml"], cache), vendor / "pre-commit", _yaml_file)


def python_runtime(
    artifacts: dict[str, Artifact], cache: Path, platform: str, vendor: Path,
) -> None:
    """The interpreter and the standard library, without GUI, packaging and test modules."""
    python = "python-x64" if platform == "linux-x86_64" else "python-arm64"
    _tar(fetch(artifacts[python], cache), vendor / "python", _python_file)


def _python_file(path: PurePosixPath) -> PurePosixPath | None:
    relative = _without_root(path)
    if relative == PurePosixPath("bin/python3.15"):
        return relative
    library = PurePosixPath("lib/python3.15")
    if not relative.is_relative_to(library):
        return None
    part = relative.relative_to(library).parts[0]
    return None if part in _PYTHON_EXTRAS or part.startswith("config-") else relative


def _node_file(path: PurePosixPath) -> PurePosixPath | None:
    relative = _without_root(path)
    if relative == PurePosixPath("bin/node"):
        return relative
    if relative == PurePosixPath("LICENSE"):
        return PurePosixPath("licenses/node/LICENSE")
    return None


def _yaml_file(path: PurePosixPath) -> PurePosixPath | None:
    relative = _without_root(path)
    if relative.is_relative_to("lib/yaml"):
        return relative.relative_to("lib")
    if relative == PurePosixPath("LICENSE"):
        return PurePosixPath("licenses/PyYAML/LICENSE")
    return None


def _without_root(path: PurePosixPath) -> PurePosixPath:
    return PurePosixPath(*path.parts[1:])


def _tar(
    body: bytes, folder: Path, select: Callable[[PurePosixPath], PurePosixPath | None],
) -> None:
    with tarfile.open(fileobj=io.BytesIO(body), mode="r:gz") as archive:
        for item in archive:
            if not item.isfile():
                continue
            name = select(PurePosixPath(item.name))
            if name is None:
                continue
            stream = archive.extractfile(item)
            if stream is None:
                raise ValueError(f"missing archive member: {item.name}")
            with stream:
                _write(folder, name, stream.read(), item.mode)


def _wheel(body: bytes, folder: Path) -> None:
    with zipfile.ZipFile(io.BytesIO(body)) as wheel:
        for member in wheel.infolist():
            if not member.is_dir():
                _write(folder, PurePosixPath(member.filename), wheel.read(member))


def _write(folder: Path, name: PurePosixPath, body: bytes, mode: int = 0o644) -> None:
    if name.is_absolute() or ".." in name.parts or not name.parts:
        raise ValueError(f"invalid archive member: {name}")
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_bytes(body)
    path.chmod(0o755 if mode & 0o100 else 0o644)
