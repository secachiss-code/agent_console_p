"""P14: build the selected CLI environment from the profile allowlist.

The helper test starts a real process with the built environment. Fake inputs
prove that a foreign profile secret and a profile key outside the execution
target never cross the boundary, while the authorized tab label replaces any
caller-supplied one and the parent mapping stays untouched.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

from infrastructure.agents.agent_environment import build_env
from infrastructure.agents.agent_profile_dto import AgentProfile

_TAB = "tab_p14_authorized"
_FOREIGN_SECRET = "ANTHROPIC_API_KEY"
_TARGET_SECRET = "OPENAI_API_KEY"
_BASE = {"HOME": "/home/aconsole", "PATH": "/usr/bin"}


def test_only_allowlisted_target_keys_and_the_authorized_tab_survive() -> None:
    profile = _profile({"TERM", "COLORTERM", _TARGET_SECRET})
    values = {
        "HOME": "/root",
        "PATH": "/usr/local/bin",
        "TERM": "xterm-256color",
        "COLORTERM": "truecolor",
        "ACONSOLE_TAB_ID": "tab_spoofed",
        _TARGET_SECRET: "sk-profile-but-not-execution-target",
        _FOREIGN_SECRET: "sk-another-profile",
        "UNRELATED": "daemon-only",
    }
    original = dict(values)

    env = build_env(profile, _TAB, values)

    assert env == (
        ("ACONSOLE_TAB_ID", _TAB),
        ("COLORTERM", "truecolor"),
        ("HOME", "/home/aconsole"),
        ("PATH", "/usr/bin"),
        ("TERM", "xterm-256color"),
    )
    assert env == tuple(sorted(env))
    assert _FOREIGN_SECRET not in dict(env)
    assert _TARGET_SECRET not in dict(env)
    assert values == original
    assert build_env(profile, _TAB, values) == env


def test_helper_process_sees_allowed_values_label_and_no_secret(tmp_path: Path) -> None:
    profile = _profile({"TERM"})
    values = {
        "TERM": "screen-256color",
        "COLORTERM": "truecolor",
        _FOREIGN_SECRET: "sk-another-profile",
        _TARGET_SECRET: "sk-profile-but-not-execution-target",
        "UNRELATED": "daemon-only",
    }
    env = dict(build_env(profile, _TAB, values))
    helper = _helper(tmp_path)

    completed = subprocess.run(
        (sys.executable, "-I", "-S", str(helper)),
        cwd=tmp_path,
        env=env,
        capture_output=True,
        check=False,
        text=True,
        timeout=10,
    )

    assert completed.returncode == 0, completed.stderr
    seen = cast("dict[str, str | None]", json.loads(completed.stdout))
    assert seen["ACONSOLE_TAB_ID"] == _TAB
    assert seen["TERM"] == "screen-256color"
    assert seen["HOME"] == _BASE["HOME"]
    assert seen["PATH"] == _BASE["PATH"]
    assert seen["COLORTERM"] is None
    assert seen[_FOREIGN_SECRET] is None
    assert seen[_TARGET_SECRET] is None
    assert seen["UNRELATED"] is None


def test_profile_without_allowlist_still_gets_base_and_tab() -> None:
    values = {"HOME": "/root", "PATH": "/usr/local/bin", _FOREIGN_SECRET: "sk-secret"}

    env = build_env(_profile(set()), _TAB, values)

    assert env == (("ACONSOLE_TAB_ID", _TAB), ("HOME", "/home/aconsole"), ("PATH", "/usr/bin"))


@pytest.mark.parametrize("tab_id", ["", "   ", "tab\x00bad"])
def test_missing_or_unescaped_tab_is_refused(tab_id: str) -> None:
    with pytest.raises(ValueError, match="authorized tab"):
        _ = build_env(_profile({"TERM"}), tab_id, {"TERM": "screen"})


def test_nul_terminal_value_is_refused() -> None:
    with pytest.raises(ValueError, match="TERM"):
        _ = build_env(_profile({"TERM"}), _TAB, {"TERM": "screen\x00injected"})


def _profile(allowed_env: set[str] | frozenset[str]) -> AgentProfile:
    return AgentProfile(
        profile_id="p14-helper",
        argv=(sys.executable,),
        allowed_env=frozenset(allowed_env),
    )


def _helper(tmp_path: Path) -> Path:
    keys = (
        "HOME",
        "PATH",
        "TERM",
        "COLORTERM",
        "ACONSOLE_TAB_ID",
        _FOREIGN_SECRET,
        _TARGET_SECRET,
        "UNRELATED",
    )
    body = (
        "import json\n"
        "import os\n"
        f"keys = {keys!r}\n"
        "print(json.dumps({key: os.environ.get(key) for key in keys}))\n"
    )
    path = tmp_path / "p14_environment_helper.py"
    _ = path.write_text(body, encoding="ascii")
    return path
