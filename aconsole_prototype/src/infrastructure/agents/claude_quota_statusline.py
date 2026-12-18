"""Session-local Claude status command. Persist quota windows and the transcript path."""

import json
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TypedDict, TypeGuard


class _Window(TypedDict):
    label: str
    used_percent: int | float
    resets_at: int | None


def _object(raw: object) -> TypeGuard[dict[str, object]]:
    return isinstance(raw, dict)


def main() -> None:
    data: object = json.load(sys.stdin)  # pyright: ignore[reportAny]
    raw_limits = data.get("rate_limits") if _object(data) else None
    limits = raw_limits if _object(raw_limits) else {}
    windows: list[_Window] = []
    for key, label in (("five_hour", "5h"), ("seven_day", "7d"), ("spend_limit", "Spend")):
        window = limits.get(key)
        if not _object(window):
            continue
        used = window.get("used_percentage")
        if isinstance(used, bool) or not isinstance(used, (int, float)) or not 0 <= used <= 100:
            continue
        reset = window.get("resets_at")
        windows.append({"label": label, "used_percent": used,
                        "resets_at": reset if type(reset) is int else None})
    output = Path(sys.argv[1])
    # A redraw without ``rate_limits`` (before the first reply, API-key login) keeps the last ones.
    if windows:
        _write(output, windows)
    if _object(data) and isinstance(data.get("transcript_path"), str):
        session = data.get("session_id")
        # One file per session: ``/clear`` and ``/resume`` change it within one process.
        if isinstance(session, str) and session.replace("-", "").isalnum():
            _write(output.with_name(f"session-{session}.json"),
                   {"transcript_path": data.get("transcript_path"), "session_id": session})
    print(" · ".join(f"{w['label']}: {w['used_percent']:g}% used" for w in windows))


def _write(output: Path, value: object) -> None:
    with NamedTemporaryFile(mode="w", dir=output.parent, delete=False, encoding="utf-8") as stream:
        json.dump(value, stream)
    try:
        os.replace(stream.name, output)
    finally:
        Path(stream.name).unlink(missing_ok=True)


if __name__ == "__main__":
    main()
