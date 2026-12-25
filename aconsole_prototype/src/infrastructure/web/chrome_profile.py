"""Chrome or Chromium with a permanent profile of its own.

The browser is started like a person would start it: no debugging port and no
automation. A second start with the same profile hands the address to the
running browser. It outlives the daemon, so a report in progress is not lost.
The profile holds sign-ins; it stays out of the repository and the project data.
"""

from __future__ import annotations

import asyncio
import os
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import final

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

_NAMES = ("google-chrome-stable", "google-chrome", "chromium", "chromium-browser")
_EARLY_EXIT_S = 0.7


@final
class ChromeProfile:
    def __init__(self, environment: Mapping[str, str] | None = None) -> None:
        self._env: Mapping[str, str] = os.environ if environment is None else environment
        data = self._env.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
        self.folder: Path = Path(data) / "aconsole" / "browser"
        self._started: list[asyncio.subprocess.Process] = []

    def obstacle(self) -> str:
        if self._executable() is None:
            return ("Chrome или Chromium не найден. Установите его или укажите путь "
                    "в ACONSOLE_WEB_BROWSER")
        if not (self._env.get("DISPLAY") or self._env.get("WAYLAND_DISPLAY")):
            return "AConsole запущен без графического сеанса"
        return ""

    async def open(self, url: str) -> None:
        if problem := self.obstacle():
            raise _failed(problem)
        await self._start(url)

    async def _start(self, url: str) -> None:
        executable = self._executable()
        if executable is None:
            raise _failed(self.obstacle())
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.folder.chmod(0o700)
        try:
            child = await asyncio.create_subprocess_exec(
                executable, f"--user-data-dir={self.folder}", "--no-first-run",
                "--no-default-browser-check", url,
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                env=dict(self._env), cwd=self.folder, start_new_session=True)
        except OSError as error:
            raise _failed(f"Браузер не запустился: {error.strerror}") from error
        self._started = [item for item in self._started if item.returncode is None]
        try:
            code = await asyncio.wait_for(child.wait(), _EARLY_EXIT_S)
        except TimeoutError:
            self._started.append(child)
            return
        if code != 0:
            raise _failed(f"Браузер завершился с кодом {code}")

    def _executable(self) -> str | None:
        chosen = self._env.get("ACONSOLE_WEB_BROWSER")
        path = self._env.get("PATH")
        if chosen:
            return shutil.which(chosen, path=path)
        return next((found for name in _NAMES if (found := shutil.which(name, path=path))), None)


def _failed(message: str) -> AconsoleError:
    return AconsoleError(ErrorCode.INVALID_PARAMS, ErrorCategory.INFRA, message)
