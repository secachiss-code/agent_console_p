"""Load the deployment-owned runtime profile for the three execution targets."""

from __future__ import annotations

import hashlib
import os
import stat
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

from infrastructure.runtime.execution_target import (
    ExecutionTarget,
    MountSpec,
    TargetKind,
    build_target,
)
from infrastructure.runtime.isolated_launcher import IsolatedLauncher

_REQUIRED = frozenset({
    "userns", "pidns", "ipcns", "utsns", "netns", "disable-userns",
    "bind-fd", "ro-bind-fd", "control-socket",
})


@dataclass(frozen=True, slots=True)
class RuntimeProfile:
    backend_binary: Path
    image: Path
    mounts: tuple[MountSpec, ...]
    programs: frozenset[str]

    def target(
        self, kind: TargetKind, worktree: Path, *,
        env: tuple[tuple[str, str], ...] = (),
    ) -> ExecutionTarget:
        return build_target(
            kind, worktree, runtime_mounts=self.mounts, allowed_programs=self.programs,
            profile_env=env,
        )

    def launcher(self) -> IsolatedLauncher:
        return IsolatedLauncher(self.backend_binary)


def _list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _strings(value: object) -> TypeGuard[list[str]]:
    return _list(value) and all(isinstance(item, str) for item in value)


def _trusted(path: Path) -> Path:
    if not path.is_absolute():
        raise ValueError("deployment paths must be absolute")
    path = path.resolve(strict=True)
    for item in (path, *path.parents):
        info = item.stat()
        if info.st_uid != 0 or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise ValueError("runtime paths must be controlled by the deployment owner")
    return path


def _text(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError("missing runtime configuration")
    return value


def runtime_image_digest(image: Path) -> str:
    """Hash the layout, permissions, links, and file contents of a runtime image."""
    digest = hashlib.sha256()
    for directory, subdirs, files in os.walk(image, followlinks=False):
        subdirs.sort()
        for name in sorted((*subdirs, *files)):
            entry = Path(directory) / name
            info = entry.lstat()
            symlink = stat.S_ISLNK(info.st_mode)
            if info.st_uid != 0 or (not symlink and info.st_mode & 0o022):
                raise ValueError("runtime image contains a mutable entry")
            relative = os.fsencode(entry.relative_to(image))
            digest.update(len(relative).to_bytes(4, "big"))
            digest.update(relative)
            digest.update(info.st_mode.to_bytes(4, "big"))
            if symlink:
                target = os.fsencode(os.readlink(entry))
                digest.update(len(target).to_bytes(4, "big"))
                digest.update(target)
            elif stat.S_ISREG(info.st_mode):
                with entry.open("rb") as stream:
                    digest.update(hashlib.file_digest(stream, "sha256").digest())
            elif not stat.S_ISDIR(info.st_mode):
                raise ValueError("runtime image contains a special file")
    return digest.hexdigest()


def load_runtime(path: Path) -> RuntimeProfile:
    with _trusted(path).open("rb") as stream:
        data = tomllib.load(stream)
    features: object = data.get("required_features")
    programs: object = data.get("programs")
    paths: object = data.get("mount_paths")
    if data.get("version") != 1 or data.get("backend") != "bubblewrap":
        raise ValueError("unsupported runtime profile")
    if not _strings(features) or not _REQUIRED.issubset(features):
        raise ValueError("incomplete runtime features")
    if not _strings(programs) or not programs or not _strings(paths):
        raise ValueError("runtime must declare programs and mount paths")

    backend = _trusted(Path(_text(data.get("backend_binary"))))
    image = _trusted(Path(_text(data.get("image"))))
    if not backend.is_file() or not os.access(backend, os.X_OK) or not image.is_dir():
        raise ValueError("runtime binaries are unavailable")
    if runtime_image_digest(image) != data.get("image_sha256"):
        raise ValueError("runtime image digest mismatch")
    helper = _trusted(image / "opt/aconsole/isolated_helper.py")
    with helper.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != data.get("helper_sha256"):
            raise ValueError("runtime helper digest mismatch")
    sources: list[MountSpec] = []
    for name in paths:
        guest = Path(name)
        if not guest.is_absolute() or str(guest) != name or ".." in guest.parts:
            raise ValueError("invalid guest mount path")
        source = _trusted(image / name.lstrip("/"))
        if not source.is_relative_to(image):
            raise ValueError("runtime mount escapes the image")
        sources.append(MountSpec(source, name, "ro"))
    for executable in (*programs, "/usr/bin/python3", "/opt/aconsole/isolated_helper.py"):
        if not executable.startswith("/") or not any(
            Path(executable).is_relative_to(Path(mount.destination)) for mount in sources
        ):
            raise ValueError("executable is outside the runtime mount plan")
    return RuntimeProfile(backend, image, tuple(sources), frozenset(programs))
