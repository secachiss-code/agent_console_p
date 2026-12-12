"""Unpack one extension archive, refusing everything but plain files and folders."""

from __future__ import annotations

import stat
import zipfile
from pathlib import Path, PurePosixPath

from contracts.extension_dto import ExtensionManifest
from infrastructure.extensions.extension_error import refused
from infrastructure.extensions.manifest_reader import read_manifest

MANIFEST = "extension.toml"
_MAX_FILES = 10_000  # Pyright includes the bundled typeshed stubs.
_MAX_BYTES = 512 * 1024 * 1024
_CHUNK = 1 << 20


def unpack(archive: Path, destination: Path) -> ExtensionManifest:
    """Fill the empty ``destination`` and return the checked manifest."""
    try:
        with zipfile.ZipFile(archive) as package:
            members = package.infolist()
            _check_members(members)
            left = _MAX_BYTES
            for member in members:
                target = destination / member.filename
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                left -= _extract(package, member, target, left)
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError) as error:
        raise refused(f"The package archive is damaged: {error}") from error
    except FileExistsError as error:
        raise refused("The package archive has conflicting names") from error
    source = destination / MANIFEST
    if not source.is_file():
        raise refused(f"The package has no {MANIFEST}")
    manifest = read_manifest(source.read_bytes())
    entry = destination / manifest.entry
    if not entry.is_file():
        raise refused("The package has no entry point")
    entry.chmod(0o555)
    return manifest


def _check_members(members: list[zipfile.ZipInfo]) -> None:
    if len(members) > _MAX_FILES or sum(item.file_size for item in members) > _MAX_BYTES:
        raise refused("The unpacked package is too large")
    seen: set[str] = set()
    for member in members:
        path = PurePosixPath(member.filename)
        kind = stat.S_IFMT(member.external_attr >> 16)
        if (path.is_absolute() or ".." in path.parts or not path.parts
                or "\\" in member.orig_filename or "\0" in member.orig_filename):
            raise refused(f"The package archive leaves its folder: {member.filename!r}")
        if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise refused(f"The package archive holds a link or a device: {member.filename!r}")
        if str(path) in seen:
            raise refused(f"The package archive repeats {member.filename!r}")
        seen.add(str(path))


def _extract(
    package: zipfile.ZipFile, member: zipfile.ZipInfo, target: Path, left: int,
) -> int:
    """Copy by the real size: the size in the header may lie."""
    written = 0
    with package.open(member) as source, target.open("xb") as output:
        while chunk := source.read(_CHUNK):
            written += len(chunk)
            if written > left:
                raise refused("The unpacked package is too large")
            _ = output.write(chunk)
    target.chmod(0o555 if member.external_attr >> 16 & 0o100 else 0o444)
    return written
