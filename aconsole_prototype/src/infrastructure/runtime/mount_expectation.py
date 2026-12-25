import os
from pathlib import Path

from infrastructure.runtime.execution_target import ExecutionTarget
from infrastructure.security.effective_environment_dto import (
    EffectiveEnvironment,
    EffectiveExpectation,
    MountPermit,
)

_DEVICE_NAMES = ("null", "zero", "full", "random", "urandom", "tty")
_SYNTHETIC = {
    "/": "tmpfs", "/dev": "tmpfs", "/proc": "proc",
    os.path.join(os.sep, "tmp"): "tmpfs",
    "/home/aconsole": "tmpfs",
}


def expected_environment(
    target: ExecutionTarget, sources: dict[str, tuple[int, int]],
    observed: EffectiveEnvironment, scratch: Path,
) -> EffectiveExpectation:
    stat = os.stat("/proc/self/ns/net")
    control = scratch.stat()
    permits = {path: MountPermit(False, frozenset({fs}), None)
               for path, fs in _SYNTHETIC.items()}
    declared = {mount.destination: mount.access == "ro" for mount in target.bind_mounts}
    declared["/control"] = True
    sources["/control"] = (control.st_dev, control.st_ino)
    facts = {fact.destination: fact for fact in observed.mounts}
    for device in _DEVICE_NAMES:
        path = f"/dev/{device}"
        if path in facts:
            device_stat = os.stat(path)
            permits[path] = MountPermit(
                False, frozenset({"devtmpfs", "tmpfs"}),
                (device_stat.st_dev, device_stat.st_ino),
            )
    if "/dev/pts" in facts:
        permits["/dev/pts"] = MountPermit(False, frozenset({"devpts"}), None)
    filesystems = {path: fact.fs_type for path, fact in facts.items()}
    for path, readonly in declared.items():
        permits[path] = MountPermit(readonly, frozenset({filesystems.get(path, "")}), sources[path])
    return EffectiveExpectation(permits, target.env, target.cwd, (stat.st_dev, stat.st_ino))
