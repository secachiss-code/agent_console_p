"""Construct a bubblewrap invocation using explicitly pinned bind sources."""

import os
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from pathlib import Path

from infrastructure.runtime.execution_target import ExecutionTarget

# Bubblewrap guest scratch mount; not a host temporary directory.
_GUEST_TMP = str(Path("/", "tmp"))


@contextmanager
def bwrap_command(
    binary: Path, target: ExecutionTarget, control: Path,
) -> Generator[tuple[tuple[str, ...], tuple[int, ...], dict[str, tuple[int, int]]]]:
    with ExitStack() as stack:
        args = [
            str(binary), "--unshare-user", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
            "--unshare-net", "--disable-userns", "--die-with-parent", "--cap-drop", "ALL",
            "--clearenv", "--proc", "/proc", "--dev", "/dev", "--tmpfs", _GUEST_TMP,
            "--tmpfs", "/home/aconsole", "--ro-bind", str(control), "/control",
        ]
        if target.kind == "analysis":
            args.extend(("--symlink", "usr/bin", "/bin"))
        fds: list[int] = []
        identities: dict[str, tuple[int, int]] = {}
        for mount in target.bind_mounts:
            fd = os.open(mount.source, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC)
            _ = stack.callback(os.close, fd)
            fds.append(fd)
            stat = os.fstat(fd)
            identities[mount.destination] = (stat.st_dev, stat.st_ino)
            option = "--ro-bind-fd" if mount.access == "ro" else "--bind-fd"
            args.extend((option, str(fd), mount.destination))
        args.extend(("--chdir", target.cwd, "--", "/usr/bin/python3", "-I", "-S",
                     "/opt/aconsole/isolated_helper.py"))
        yield tuple(args), tuple(fds), identities
