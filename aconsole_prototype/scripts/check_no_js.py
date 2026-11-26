from __future__ import annotations

import sys
from pathlib import Path

_BANNED = {".js", ".jsx", ".tsx"}


def main() -> int:
    root = Path(__file__).resolve().parents[1] / "src" / "presentation" / "client" / "src"
    if not root.is_dir():
        print(f"missing {root}")
        return 1
    found = sorted(
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and path.suffix in _BANNED
    )
    if found:
        print("JavaScript is not allowed under presentation/client/src:")
        print("\n".join(found))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
