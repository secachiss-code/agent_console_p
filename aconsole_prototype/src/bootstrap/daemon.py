from __future__ import annotations

import os
from pathlib import Path

from bootstrap.app_container import AppContainer


def main() -> None:
    runtime = os.environ.get("ACONSOLE_RUNTIME_PROFILE")
    container = AppContainer.boot(runtime_profile=Path(runtime) if runtime else None)
    settings_path = os.environ.get("ACONSOLE_SETTINGS_DB")
    if settings_path:
        with container.settings(Path(settings_path)):
            _report_started(container)
    else:
        _report_started(container)


def _report_started(container: AppContainer) -> None:
    print(f"aconsoled e0 modules={len(container.loaded_modules)}")
