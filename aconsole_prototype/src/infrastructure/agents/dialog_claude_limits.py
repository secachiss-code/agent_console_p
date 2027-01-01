"""Claude quota windows of a structured conversation.

``claude -p`` never runs the statusline that collects the windows in a terminal, but
its stream reports them in ``rate_limit_event``. They go to the file the statusline
would write, so the limits panel reads them the same way.
"""

from __future__ import annotations

import json
import os
import shlex
from pathlib import Path
from tempfile import NamedTemporaryFile

from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_values import obj, text

_WINDOWS = (("five_hour", "5h"), ("seven_day", "7d"), ("spend_limit", "Spend"))


def statusline_file(args: tuple[str, ...]) -> Path | None:
    """The limits file named by the statusline command of a ``--settings`` document."""
    for index, value in enumerate(args[:-1]):
        if value != "--settings":
            continue
        try:
            settings = obj(JsonSerializer.loads(args[index + 1]))
        except AconsoleError:
            continue
        command = text(obj(settings.get("statusLine")).get("command"))
        if command:
            try:
                return Path(shlex.split(command)[-1])
            except ValueError:
                return None
    return None


def save_limits(target: Path, info: dict[str, JsonValue]) -> None:
    windows: list[dict[str, JsonValue]] = []
    unified = obj(info.get("unifiedWindows"))
    for key, label in _WINDOWS:
        window = obj(unified.get(key))
        used = window.get("utilization")
        if isinstance(used, bool) or not isinstance(used, (int, float)) or not 0 <= used <= 1:
            continue
        reset = window.get("resetsAt")
        windows.append(
            {
                "label": label,
                "used_percent": round(used * 100, 1),
                "resets_at": reset if type(reset) is int else None,
            }
        )
    if not windows or not text(info.get("status")):
        return
    with NamedTemporaryFile("w", dir=target.parent, delete=False, encoding="utf-8") as stream:
        json.dump(windows, stream)
    try:
        os.replace(stream.name, target)
    finally:
        Path(stream.name).unlink(missing_ok=True)
