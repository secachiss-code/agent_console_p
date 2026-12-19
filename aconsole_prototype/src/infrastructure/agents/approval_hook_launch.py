"""Install the approval hook into a Claude Code or Codex launch.

Both CLIs accept the same hook document. Claude takes it inside ``--settings``,
Codex as ``-c hooks.<Event>=[...]`` overrides. The command text never changes
between launches: Codex trusts a hook by the hash of its command, and the
per-launch URL and token travel in the environment instead.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path

HOOK_MARKER = "aconsole-approval-hook"
_PRE_TIMEOUT_S = 30
_PERMISSION_TIMEOUT_S = 900
_SESSION_TIMEOUT_S = 10
_PROMPT_TIMEOUT_S = 5
_KINDS = ("claude", "codex", "opencode")


def agent_kind(executable: Path, profile: str) -> str | None:
    """Return ``claude``, ``codex`` or ``opencode`` for a known CLI, else ``None``."""
    names = (executable.stem.lower(), profile.lower())
    for kind in _KINDS:
        if any(kind in name for name in names):
            return kind
    if "claude-code" in executable.parts:
        return "claude"
    return None


def hook_command(phase: str, agent: str) -> str:
    script = Path(__file__).with_name("approval_hook_script.py").read_text(encoding="utf-8")
    return shlex.join(("python3", "-I", "-c", script, phase, agent))


def claude_hooks() -> dict[str, object]:
    """The ``hooks`` part of a Claude ``--settings`` document."""
    return {
        "PreToolUse": [{"matcher": "*", "hooks": [{
            "type": "command", "command": hook_command("pre", "claude"),
            "timeout": _PRE_TIMEOUT_S}]}],
        "PermissionRequest": [{"matcher": "*", "hooks": [{
            "type": "command", "command": hook_command("permission", "claude"),
            "timeout": _PERMISSION_TIMEOUT_S}]}],
        "SessionStart": [{"hooks": [{
            "type": "command", "command": hook_command("session", "claude"),
            "timeout": _SESSION_TIMEOUT_S}]}],
        "UserPromptSubmit": [{"hooks": [{
            "type": "command", "command": hook_command("prompt", "claude"),
            "timeout": _PROMPT_TIMEOUT_S}]}],
    }


def codex_hook_args() -> tuple[str, ...]:
    """``-c`` overrides that add the hooks to one Codex session."""
    pre = _toml_hook("PreToolUse", hook_command("pre", "codex"),
                     _PERMISSION_TIMEOUT_S)
    permission = _toml_hook("PermissionRequest", hook_command("permission", "codex"),
                            _PERMISSION_TIMEOUT_S)
    started = _toml_hook("SessionStart", hook_command("session", "codex"), _SESSION_TIMEOUT_S)
    prompt = _toml_hook("UserPromptSubmit", hook_command("prompt", "codex"), _PROMPT_TIMEOUT_S)
    return ("-c", pre, "-c", permission, "-c", started, "-c", prompt)


def hook_environment(url: str, token: str) -> tuple[tuple[str, str], ...]:
    return (("ACONSOLE_HOOK_URL", url), ("ACONSOLE_HOOK_TOKEN", token))


def _toml_hook(event: str, command: str, timeout: int) -> str:
    # A JSON string with ASCII escapes is also a valid TOML basic string.
    quoted = json.dumps(command, ensure_ascii=True)
    return (f'hooks.{event}=[{{matcher="*",hooks=[{{type="command",command={quoted},'
            f"timeout={timeout}}}]}}]")
