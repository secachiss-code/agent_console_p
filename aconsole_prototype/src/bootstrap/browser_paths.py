"""Check the paths a person enters in the browser."""

from __future__ import annotations

from pathlib import Path

from bootstrap.browser_errors import invalid


def folder(text: str) -> Path:
    path = existing_path(text)
    if not path.is_dir():
        raise invalid("The project path must be a folder.")
    return path


def existing_path(text: str) -> Path:
    try:
        path = Path(text.strip()).expanduser()
        if not path.is_absolute():
            raise ValueError
        return path.resolve(strict=True)
    except (OSError, ValueError) as error:
        raise invalid(
            "Enter an existing absolute path on the machine running AConsole.") from error
