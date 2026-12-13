"""Build the starter packages and their index for both supported worker platforms."""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import tempfile
import zipfile
from pathlib import Path

import msgspec

from contracts.extension_dto import CatalogIndex, CatalogRelease
from extension_artifacts import Artifact, fetch, load, pyright, python_runtime, python_tools
from extension_catalog import pack
from infrastructure.extensions.bundle_index import BundleIndex
from infrastructure.extensions.manifest_reader import read_manifest
from infrastructure.extensions.package_archive import MANIFEST

_APP = Path(__file__).resolve().parents[1]
_FILES = "https://files.pythonhosted.org/packages"
_RUFF = {
    "linux-x86_64": (
        f"{_FILES}/a5/81/c26f110ed57b624e7f4037de497091a4e298166c4c545fd63665fd5f3a30/"
        + "ruff-0.17.7-py3-none-musllinux_1_2_x86_64.whl",
        "92210232f44599ec0eebe5ab3464064f73a4c0472ecc40b7e6d5c7cc2a7542fe"),
    "linux-aarch64": (
        f"{_FILES}/c3/19/a2d8296cc45e6544333f93338daffc3dede0b9a1bebadeb1abddb7467dc7/"
        + "ruff-0.17.7-py3-none-musllinux_1_2_aarch64.whl",
        "9277cff36ca5b733e9a20d5ab6c72728477f11215d44c68fec033bd9bf42a4e4"),
}


def ruff_binary(platform: str, cache: Path) -> bytes:
    url, expected = _RUFF[platform]
    wheel = fetch(Artifact(url, f"sha256-{expected}"), cache)
    with zipfile.ZipFile(io.BytesIO(wheel)) as archive:
        name = next(name for name in archive.namelist() if name.endswith(".data/scripts/ruff"))
        return archive.read(name)


def _build(work: Path, out: Path, cache: Path) -> None:
    sources = _APP / "extensions"
    artifacts = load()
    vendors = work / "vendor"
    python_tools(artifacts, cache, vendors)
    for name in ("vulture", "pre-commit"):
        base = work / name
        _ = shutil.copytree(sources / name, base)
        _ = shutil.copytree(vendors / name, base / "vendor")
    for platform in _RUFF:
        with tempfile.NamedTemporaryFile() as binary:
            _ = binary.write(ruff_binary(platform, cache))
            binary.flush()
            pack(sources / "ruff", out / f"ruff-{platform}.zip", platform=platform,
                 added=((Path(binary.name), "bin/ruff"),))
        platform_sources = work / platform
        _ = shutil.copytree(sources / "pyright", platform_sources)
        pyright(artifacts, cache, platform, platform_sources)
        interpreter = work / "vulture" / "vendor" / "python"
        shutil.rmtree(interpreter, ignore_errors=True)
        python_runtime(artifacts, cache, platform, interpreter.parent)
        for name, source in (
            ("python-profiler", sources / "python-profiler"),
            ("vulture", work / "vulture"),
            ("pre-commit", work / "pre-commit"),
            ("pyright", platform_sources),
        ):
            pack(source, out / f"{name}-{platform}.zip", platform=platform)
        shutil.rmtree(platform_sources)


def _index(archives: list[Path]) -> bytes:
    releases: list[CatalogRelease] = []
    checksums: dict[str, str] = {}
    for archive in archives:
        with zipfile.ZipFile(archive) as package:
            releases.append(CatalogRelease(
                target=archive.name, manifest=read_manifest(package.read(MANIFEST))))
        with archive.open("rb") as stream:
            checksums[archive.name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return msgspec.json.encode(BundleIndex(
        catalog=CatalogIndex(format=1, releases=tuple(releases)), sha256=checksums))


def main() -> None:
    pack_dir = _APP / "pack"
    out = pack_dir / "extensions"
    cache_path = os.environ.get("ACONSOLE_EXTENSION_DOWNLOAD_CACHE")
    cache = Path(cache_path) if cache_path else pack_dir / "extension-downloads"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".extensions-", dir=pack_dir) as staging:
        work = Path(staging)
        archives_dir = work / "archives"
        archives_dir.mkdir()
        _build(work, archives_dir, cache)
        archives = sorted(archives_dir.glob("*.zip"))
        index = archives_dir / "bundle.json"
        _ = index.write_bytes(_index(archives))
        for item in [*archives, index]:
            print(item.replace(out / item.name))


if __name__ == "__main__":
    main()
