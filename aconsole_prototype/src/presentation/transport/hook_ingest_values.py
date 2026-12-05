"""Small typed-value helpers shared by the hook payload extractors."""

from __future__ import annotations

from typing import NoReturn

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


def first(values: dict[str, object], names: tuple[str, ...]) -> object | None:
    for name in names:
        if name in values:
            return values[name]
    return None


def first_text(values: dict[str, object], names: tuple[str, ...]) -> str:
    found = first(values, names)
    if found is None:
        return ""
    return text(found, names[0])


def first_int(values: dict[str, object], names: tuple[str, ...]) -> int | None:
    found = first(values, names)
    if found is None:
        return None
    return integer(found, names[0])


def first_bool(values: dict[str, object], names: tuple[str, ...]) -> bool:
    found = first(values, names)
    return found if isinstance(found, bool) else False


def as_object(value: object, field: str) -> dict[str, object]:
    if not isinstance(value, dict):
        invalid(f"Hook field '{field}' must be an object", field)
    result: dict[str, object] = {}
    for key, item in value.items():  # pyright: ignore[reportUnknownVariableType]
        if not isinstance(key, str):
            invalid(f"Hook field '{field}' has a non-text key", field)
        result[key] = item
    return result


def text(value: object, field: str) -> str:
    if not isinstance(value, str):
        invalid(f"Hook field '{field}' must be text", field)
    return value


def integer(value: object, field: str) -> int:
    if isinstance(value, bool):
        invalid(f"Hook field '{field}' must be an integer", field)
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    invalid(f"Hook field '{field}' must be an integer", field)


def optional_float(value: object | None, field: str) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    invalid(f"Hook field '{field}' must be a number", field)


def strings(value: object | None) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        invalid("Hook field 'risk_tags' must be a list", "risk_tags")
    return tuple(
        item
        for item in value  # pyright: ignore[reportUnknownVariableType]
        if isinstance(item, str)
    )


def invalid(message: str, field: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INGEST_PAYLOAD_INVALID,
        category=ErrorCategory.VALIDATION,
        message=message,
        hint="Send one bounded JSON object with a stable provider event id",
        details={"check": "payload", "field": field},
    )


__all__: list[str] = []
