"""Primitive validation shared by the D18 plan row mappers."""

from __future__ import annotations

import math
import sqlite3
import time
from collections.abc import Mapping

from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.enums.domain_enums import NodeStatus, TopologyPhase


def gate_profile(value: object) -> Mapping[str, tuple[str, ...]] | None:
    if value is None:
        return None
    parsed = json_value(value, "gate_profile_json")
    if not isinstance(parsed, dict):
        raise integrity("gate_profile_json", "must be a JSON object or NULL")
    result: dict[str, tuple[str, ...]] = {}
    for key, argv in parsed.items():
        if not isinstance(argv, list):
            raise integrity("gate_profile_json", "must map names to argument lists")
        result[key] = text_items(argv, "gate_profile_json")
    return result


def text_tuple(value: object, column: str) -> tuple[str, ...]:
    parsed = json_value(value, column)
    if not isinstance(parsed, list):
        raise integrity(column, "must be a JSON array")
    return text_items(parsed, column)


def text_items(items: list[JsonValue], column: str) -> tuple[str, ...]:
    values: list[str] = []
    for item in items:
        if not isinstance(item, str):
            raise integrity(column, "must contain only strings")
        values.append(item)
    return tuple(values)


def json_value(value: object, column: str) -> JsonValue:
    text = required_text(value, column)
    try:
        return JsonSerializer.loads(text)
    except AconsoleError:
        raise integrity(column, "is not valid JSON") from None


def shape(row: tuple[object, ...], columns: tuple[str, ...], table: str) -> None:
    if len(row) != len(columns):
        found = f"{len(row)} columns, expected {len(columns)}"
        raise sqlite3.IntegrityError(f"{table} row has an unexpected shape ({found})")


def required_text(value: object, column: str) -> str:
    if not isinstance(value, str):
        raise integrity(column, "must be text")
    return value


def optional_text(value: object, column: str) -> str | None:
    if value is None:
        return None
    return required_text(value, column)


def integer(value: object, column: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise integrity(column, "must be an integer")
    return value


def optional_integer(value: object, column: str) -> int | None:
    if value is None:
        return None
    return integer(value, column)


def number(value: object, column: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise integrity(column, "must be a number")
    result = float(value)
    if not math.isfinite(result):
        raise integrity(column, "must be finite")
    return result


def flag(value: object, column: str) -> bool:
    value_int = integer(value, column)
    if value_int not in (0, 1):
        raise integrity(column, "must be the integer 0 or 1")
    return value_int == 1


def int_flag(value: bool) -> int:
    return 1 if value else 0


def level(value: object) -> int:
    value_int = integer(value, "level")
    if value_int not in (0, 1):
        raise integrity("level", "must be 0 or 1")
    return value_int


def phase(value: object) -> TopologyPhase:
    text = required_text(value, "phase")
    try:
        return TopologyPhase(text)
    except ValueError:
        raise integrity("phase", f"has unknown value {text!r}") from None


def status(value: object) -> NodeStatus:
    text = required_text(value, "status")
    try:
        return NodeStatus(text)
    except ValueError:
        raise integrity("status", f"has unknown value {text!r}") from None


def integrity(column: str, problem: str) -> sqlite3.IntegrityError:
    return sqlite3.IntegrityError(f"plan graph.{column} {problem}")


def now_ms() -> int:
    return time.time_ns() // 1_000_000
