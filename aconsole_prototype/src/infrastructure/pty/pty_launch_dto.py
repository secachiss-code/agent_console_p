from dataclasses import dataclass

from infrastructure.runtime.execution_target import ExecutionTarget
from infrastructure.runtime.isolated_launcher import ChildLauncher


@dataclass(frozen=True, slots=True)
class IsolatedPtyLaunch:
    launcher: ChildLauncher
    target: ExecutionTarget
    argv: tuple[str, ...]
    deadline: float
