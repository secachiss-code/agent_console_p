from collections.abc import Callable
from typing import Never, TypeGuard


def parse_table(value: object, label: str, malformed: Callable[[str], Never]) -> dict[str, object]:
    if not _mapping(value):
        malformed(f"{label} is not a table")
    table: dict[str, object] = {}
    for key, item in value.items():
        if not isinstance(key, str):
            malformed(f"{label} has a non-string key")
        table[key] = item
    return table


def _mapping(value: object) -> TypeGuard[dict[object, object]]:
    return isinstance(value, dict)
