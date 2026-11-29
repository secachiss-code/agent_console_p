from __future__ import annotations

import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from bootstrap.wire_core import wire_core

if TYPE_CHECKING:
    from infrastructure.runtime.execution_services import ExecutionServices


@dataclass(frozen=True, slots=True)
class AppContainer:
    loaded_modules: tuple[str, ...]

    execution: ExecutionServices | None = None

    @staticmethod
    def boot(*, runtime_profile: Path | None = None) -> AppContainer:
        modules = wire_core()
        if runtime_profile is None:
            return AppContainer(loaded_modules=modules)

        from infrastructure.runtime.execution_services import ExecutionServices
        from infrastructure.runtime.runtime_profile import load_runtime

        return AppContainer(loaded_modules=modules, execution=ExecutionServices(
            load_runtime(runtime_profile),
        ))

    @contextmanager
    def settings(self, path: Path) -> Generator[sqlite3.Connection]:
        from infrastructure.persistence.migrations.settings import migrated_settings

        with migrated_settings(path) as connection:
            yield connection
