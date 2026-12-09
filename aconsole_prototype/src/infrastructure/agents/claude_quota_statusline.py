"""Session-local Claude status command. Persist only the quota fields from stdin."""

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
    with NamedTemporaryFile(mode="w", dir=output.parent, delete=False, encoding="utf-8") as stream:
        json.dump(windows, stream)
    try:
        os.replace(stream.name, output)
    finally:
        Path(stream.name).unlink(missing_ok=True)
    print(" · ".join(f"{w['label']}: {w['used_percent']:g}% used" for w in windows))


if __name__ == "__main__":
    main()
