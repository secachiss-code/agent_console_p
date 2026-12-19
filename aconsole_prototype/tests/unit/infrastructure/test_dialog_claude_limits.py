"""Claude quota windows from the stream of a structured conversation."""

from __future__ import annotations

import json
import shlex
from pathlib import Path

import msgspec

from contracts.cli_limits_dto import CliQuotaWindow
from infrastructure.agents.dialog_claude_limits import save_limits, statusline_file


def test_windows_go_to_the_statusline_file(tmp_path: Path) -> None:
    target = tmp_path / "limits.json"
    command = shlex.join(("/usr/bin/python3", "-I", "-c", "script", str(target)))
    args = ("--mcp-config", "{}", "--settings", json.dumps({"statusLine": {"command": command}}))
    assert statusline_file(args) == target
    save_limits(
        target,
        {
            "status": "allowed",
            "unifiedWindows": {
                "five_hour": {"utilization": 0.13, "resetsAt": 1797711600},
                "seven_day": {"utilization": 0.1, "resetsAt": 1798221600},
            },
        },
    )
    windows = msgspec.json.decode(target.read_bytes(), type=tuple[CliQuotaWindow, ...])
    assert windows == (
        CliQuotaWindow("5h", 13.0, 1797711600),
        CliQuotaWindow("7d", 10.0, 1798221600),
    )


def test_no_settings_no_file(tmp_path: Path) -> None:
    assert statusline_file(("-p",)) is None
    target = tmp_path / "limits.json"
    save_limits(target, {"status": "allowed", "unifiedWindows": {}})
    assert not target.exists()
