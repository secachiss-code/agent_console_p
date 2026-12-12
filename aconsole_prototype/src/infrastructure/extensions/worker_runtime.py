"""The guest environment in which packages run.

Worker contract v1: a read-only ``/usr`` with ``/usr/bin/python3``, the package
at ``/ext``, the input snapshot at ``/work``, a private ``/tmp`` and home, and
no network. A deployment with a runtime profile supplies its own image. A
local installation takes ``/usr`` of the operating system; nothing else of the
machine, not even ``/etc``, is visible.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import infrastructure.runtime.isolated_helper as helper
from infrastructure.extensions.extension_error import refused
from infrastructure.runtime.execution_target import MountSpec
from infrastructure.runtime.runtime_profile import RuntimeProfile

# Inside a toolbox container the system files of the host are the plain ones.
_SYSTEMS = (Path("/run/host/usr"), Path("/usr"))
_HELPER = "isolated_helper.py"


def system_runtime(support: Path) -> RuntimeProfile:
    """Describe the local system as a worker; raise with a reason when it cannot be one."""
    usr = next((path for path in _SYSTEMS if (path / "bin/python3").exists()), None)
    backend = next((path / "bin/bwrap" for path in _SYSTEMS
                    if os.access(path / "bin/bwrap", os.X_OK)), None)
    if backend is None:
        raise refused("Isolation is unavailable: bubblewrap is not installed",
                      "Install the bubblewrap package of your system")
    if usr is None:
        raise refused("The worker environment is unavailable: /usr/bin/python3 is missing",
                      "Install Python 3 in your system")
    support.mkdir(parents=True, exist_ok=True)
    _ = shutil.copyfile(helper.__file__, support / _HELPER)
    mounts = [MountSpec(usr, "/usr", "ro"), MountSpec(support, "/opt/aconsole", "ro")]
    for name in ("lib", "lib64"):
        if (usr / name).is_dir():
            mounts.append(MountSpec((usr / name).resolve(), f"/{name}", "ro"))
    return RuntimeProfile(backend, usr, tuple(mounts), frozenset({"/usr/bin/python3"}))
