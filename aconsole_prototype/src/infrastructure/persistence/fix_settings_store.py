"""How many fixes a CLI agent makes at once: one value for the whole application.

Only the agent spends the limits of a CLI account, so only its runs are
counted; the analyzers' own safe fixes run beside them under a fixed cap.
"""

from __future__ import annotations

from infrastructure.persistence.project_registry_store import ProjectRegistryQuery
from infrastructure.persistence.system_settings_store import read_value, write_value

_KEY = "fix_model_parallel"
MODEL_DEFAULT = 2
MODEL_MAX = 8


def model_parallel(settings: ProjectRegistryQuery) -> int:
    raw = read_value(settings, _KEY)
    try:
        value = int(raw) if raw is not None else MODEL_DEFAULT
    except ValueError:
        value = MODEL_DEFAULT
    return max(1, min(MODEL_MAX, value))


def set_model_parallel(settings: ProjectRegistryQuery, value: int) -> None:
    write_value(settings, _KEY, str(max(1, min(MODEL_MAX, value))))
