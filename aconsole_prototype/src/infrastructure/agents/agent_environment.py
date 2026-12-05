"""Build the environment of the selected CLI from its profile allowlist.

P14 never forwards the daemon environment wholesale. The execution target
supplies the guest HOME and PATH, and only terminal keys that both the profile
and ExecutionTarget admit cross the boundary. The authorized tab label is
always stamped from the server-side session, never from caller values.
"""

from __future__ import annotations

from collections.abc import Mapping

from infrastructure.agents.agent_profile_dto import AgentProfile

TAB_ID_KEY = "ACONSOLE_TAB_ID"
_TERMINAL_KEYS = frozenset({"TERM", "COLORTERM"})
_BASE_ENV: tuple[tuple[str, str], ...] = (
    ("HOME", "/home/aconsole"),
    ("PATH", "/usr/bin"),
)


def build_env(
    profile: AgentProfile,
    tab_id: str,
    values: Mapping[str, str],
) -> tuple[tuple[str, str], ...]:
    """Return the stable sorted base and allowlisted CLI environment."""
    tab = _authorized_tab(tab_id)
    env = dict(_BASE_ENV)
    for key in profile.allowed_env & _TERMINAL_KEYS:
        value = values.get(key)
        if value is None:
            continue
        if "\x00" in value:
            raise ValueError(f"environment value '{key}' contains NUL")
        env[key] = value
    env[TAB_ID_KEY] = tab
    return tuple(sorted(env.items()))


def _authorized_tab(tab_id: str) -> str:
    if not tab_id.strip() or "\x00" in tab_id:
        raise ValueError("environment needs an authorized tab id")
    return tab_id


__all__ = ["TAB_ID_KEY", "build_env"]
