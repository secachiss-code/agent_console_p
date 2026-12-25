"""Trusted guest entry point. Only the control peer can authorize exec."""

import json
import os
import socket
import sys
from pathlib import Path
from typing import TypeGuard

_LIMIT = 65536


def _path(value: str) -> str:
    return (value.replace(r"\040", " ").replace(r"\011", "\t")
            .replace(r"\012", "\n").replace(r"\134", "\\"))


def mount_facts() -> list[tuple[str, str, bool, tuple[int, int]]]:
    facts: list[tuple[str, str, bool, tuple[int, int]]] = []
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        head, tail = line.split(" - ", 1)
        fields = head.split()
        destination = _path(fields[4])
        info = os.stat(destination)
        facts.append((destination, tail.split()[0], "ro" in fields[5].split(","),
                      (info.st_dev, info.st_ino)))
    return facts


def _list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _strings(value: object) -> tuple[str, ...]:
    if not _list(value) or not all(isinstance(item, str) for item in value):
        raise ValueError("invalid launch payload")
    return tuple(item for item in value if isinstance(item, str))


def main() -> None:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.connect("/control/launch.sock")
        with connection.makefile("rwb") as stream:
            raw = stream.readline(_LIMIT + 1)
            if not raw.endswith(b"\n") or len(raw) > _LIMIT:
                raise ValueError("invalid launch request")
            decoded: object = json.loads(raw)  # pyright: ignore[reportAny]
            if not _list(decoded) or len(decoded) != 3:
                raise ValueError("invalid launch request")
            argv_raw, keys_raw, values_raw = decoded
            argv = _strings(argv_raw)
            env = dict(zip(_strings(keys_raw), _strings(values_raw), strict=True))
            os.environ.clear()
            os.environ.update(env)
            network = os.stat("/proc/self/ns/net")
            facts = (mount_facts(), sorted(os.environ.items()),
                     (network.st_dev, network.st_ino), os.getcwd())
            _ = stream.write(json.dumps(facts).encode() + b"\n")
            stream.flush()
            if stream.readline(4) != b"go\n":
                raise SystemExit(125)
    os.execve(argv[0], argv, env)  # noqa: S606 - direct exec without a shell by design


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("isolated launch failed", file=sys.stderr)
        raise SystemExit(125) from None
