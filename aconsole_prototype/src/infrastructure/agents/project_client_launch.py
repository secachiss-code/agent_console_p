"""Offer the project methods and skills to one CLI launch through its own options.

Nothing is written to the project. Claude Code takes the MCP server and a
plugin with the skills for this run only, OpenCode reads both from the
configuration of the tab's private server. Codex finds skills only in its home
folder, so the two AConsole skills are kept there; they tell the model to carry
on without AConsole when the methods are absent.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from contracts.project_tools import MCP_SERVER
from infrastructure.agents.usage_log_locator import codex_home

_PLUGIN = Path(__file__).with_name("aconsole_plugin")
_SCRIPT = Path(__file__).with_name("project_client_script.py")
CLIENT = "aconsole"
SOCKET = "project.sock"


def install_client(folder: Path) -> None:
    """Put the command and the skills next to the launch's socket."""
    command = folder / CLIENT
    _ = shutil.copyfile(_SCRIPT, command)
    command.chmod(0o500)
    _ = shutil.copytree(_PLUGIN, folder / "plugin")


def claude_args(folder: Path) -> tuple[str, ...]:
    server = {"type": "stdio", "command": str(folder / CLIENT), "args": ["mcp"]}
    return ("--mcp-config", json.dumps({"mcpServers": {MCP_SERVER: server}}),
            "--plugin-dir", str(folder / "plugin"))


def codex_args(folder: Path, executable: Path) -> tuple[str, ...]:
    _install_codex_skills(codex_home(executable) / "skills")
    prefix = f"mcp_servers.{MCP_SERVER}"
    return ("-c", f"{prefix}.command={json.dumps(str(folder / CLIENT))}",
            "-c", f'{prefix}.args=["mcp"]',
            # The methods read, and AConsole itself decides on a question to a web model.
            "-c", f'{prefix}.default_tools_approval_mode="approve"',
            "-c", f"{prefix}.tool_timeout_sec=90")


def opencode_config(folder: Path) -> dict[str, object]:
    return {"mcp": {MCP_SERVER: {"type": "local", "command": [str(folder / CLIENT), "mcp"]}},
            "skills": {"paths": [str(folder / "plugin" / "skills")]}}


def _install_codex_skills(target: Path) -> None:
    for source in (_PLUGIN / "skills").iterdir():
        text = (source / "SKILL.md").read_bytes()
        saved = target / source.name / "SKILL.md"
        if not saved.is_file() or saved.read_bytes() != text:
            saved.parent.mkdir(parents=True, exist_ok=True)
            _ = saved.write_bytes(text)
