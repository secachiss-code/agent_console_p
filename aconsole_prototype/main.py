"""Process entry for the AConsole daemon."""

from __future__ import annotations

import signal
import sys
from pathlib import Path
from types import FrameType

_APP = Path(__file__).resolve().parent
sys.path.insert(0, str(_APP / "scripts"))
sys.path.insert(0, str(_APP / "src"))

from bootstrap.daemon import main as run_daemon  # noqa: E402
from clear_cache import run as clear_runtime_cache  # noqa: E402

_cache_stopped = False


def _clear(mode: str) -> None:
    global _cache_stopped
    if mode == "stop":
        if _cache_stopped:
            return
        _cache_stopped = True
    _ = clear_runtime_cache(mode)


def _handle_stop(signum: int, _frame: FrameType | None) -> None:
    _clear("stop")
    raise SystemExit(128 + signum)


def main() -> None:
    _clear("start")
    _ = signal.signal(signal.SIGINT, _handle_stop)
    _ = signal.signal(signal.SIGTERM, _handle_stop)
    try:
        _ = run_daemon()
    finally:
        _clear("stop")


if __name__ == "__main__":
    main()
