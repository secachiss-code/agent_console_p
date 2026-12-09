"""Free-threading status of the daemon process.

AConsole targets CPython 3.15t and runs with the GIL disabled. A C extension
that does not declare ``Py_mod_gil`` turns the GIL back on when it is
imported, unless the process was started with ``PYTHON_GIL=0`` or
``-X gil=0``. ``GIL_TOLERATED`` lists the extensions that still do so, each
with the confinement that makes running them without the GIL acceptable:

- ``sqlcipher3._sqlite3`` — every settings connection is created, used and
  closed on one owner thread (``SettingsLease`` checks it on each access);
- ``tree_sitter_rust._binding``, ``tree_sitter_typescript._binding`` — the
  module only exports ``language()``, called once at import; parsing goes
  through ``infrastructure.index.tree_sitter_gate.parse_lock``.

Any other extension that re-enables the GIL is a regression; see
``tests/unit/bootstrap/test_free_threading.py``.
"""

from __future__ import annotations

import sys
import sysconfig

GIL_TOLERATED: frozenset[str] = frozenset(
    {
        "sqlcipher3._sqlite3",
        "tree_sitter_rust._binding",
        "tree_sitter_typescript._binding",
    },
)


def free_threaded_build() -> bool:
    """Return whether the interpreter was built with ``Py_GIL_DISABLED``."""
    flag: object = sysconfig.get_config_var("Py_GIL_DISABLED")  # pyright: ignore[reportAny]
    return flag == 1


def gil_enabled() -> bool:
    """Return whether the GIL is currently enabled in this process."""
    probe = getattr(sys, "_is_gil_enabled", None)
    return True if probe is None else bool(probe())  # pyright: ignore[reportAny]


def runtime_status() -> dict[str, bool]:
    """Describe the interpreter mode for ``/health`` and the start line."""
    return {"free_threaded_build": free_threaded_build(), "gil_enabled": gil_enabled()}


def start_note() -> str:
    """Return the suffix printed after the listening address."""
    if not free_threaded_build():
        return "GIL: interpreter without free-threading"
    return "GIL: on" if gil_enabled() else "GIL: off"
