"""Pin the Python packages AConsole was tested with, its own and their dependencies.

``requirements.lock`` is written from the installed environment, so it names the
versions that passed the checks on CPython 3.15t. ``--check`` fails when the
environment and the file differ. Nothing is downloaded or sent anywhere.
"""

from __future__ import annotations

import sys
import tomllib
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from typing import cast

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

_APP = Path(__file__).resolve().parents[1]
_LOCK = _APP / "requirements.lock"
_HEAD = """# Written by scripts/lock_requirements.py from the tested CPython 3.15t environment.
# Install: .venv/bin/python -m pip install -r aconsole_prototype/requirements.lock
# The tree-sitter grammars of this environment were built from source for 3.15t.
"""


def direct() -> list[Requirement]:
    """The runtime, development and build requirements of the project."""
    document = tomllib.loads((_APP / "pyproject.toml").read_text(encoding="utf-8"))
    project = cast("dict[str, object]", document["project"])
    extras = cast("dict[str, list[str]]", project["optional-dependencies"])
    build = cast("dict[str, list[str]]", document["build-system"])
    names = [*cast("list[str]", project["dependencies"]), *build["requires"],
             *(name for group in extras.values() for name in group)]
    return [Requirement(name) for name in names]


def closure(wanted: list[Requirement]) -> dict[str, str]:
    """Installed version by package name, for ``wanted`` and all they need."""
    found: dict[str, str] = {}
    queue = list(wanted)
    while queue:
        item = queue.pop()
        name = canonicalize_name(item.name)
        if name in found or (item.marker is not None and not item.marker.evaluate({"extra": ""})):
            continue
        package = distribution(name)
        if package.version not in item.specifier:
            raise ValueError(f"{name} {package.version} does not satisfy {item}")
        found[name] = package.version
        queue.extend(Requirement(line) for line in package.requires or ())
    return found


def main(arguments: list[str]) -> int:
    try:
        pins = closure(direct())
    except (PackageNotFoundError, ValueError) as error:
        print(f"lock: {error}", file=sys.stderr)
        return 1
    text = _HEAD + "".join(f"{name}=={version}\n" for name, version in sorted(pins.items()))
    if arguments != ["--check"]:
        _ = _LOCK.write_text(text, encoding="utf-8")
        return 0
    if not _LOCK.is_file() or _LOCK.read_text(encoding="utf-8") != text:
        print("lock: requirements.lock differs from the environment; "
              + "run scripts/lock_requirements.py", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
