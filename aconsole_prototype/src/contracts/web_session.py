"""The work session in which AConsole itself talks to web models, without a CLI."""

from __future__ import annotations

from typing import Final

WEB_PROFILE: Final = "aconsole-web"
"""The built-in agent of such a session; it is not in the registry of CLI profiles."""
WEB_TITLE: Final = "Новый веб-диалог"
"""The title until the first question gives a better one."""
