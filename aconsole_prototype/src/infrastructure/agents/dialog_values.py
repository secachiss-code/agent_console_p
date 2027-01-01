"""Read loosely typed JSON of the CLIs without trusting its shape."""

from __future__ import annotations

import json
from uuid import uuid4

from core.tools.json_text_parser import JsonValue


def obj(value: JsonValue) -> dict[str, JsonValue]:
    return value if isinstance(value, dict) else {}


def text(value: JsonValue) -> str:
    return value if isinstance(value, str) else ""


def items(value: JsonValue) -> list[JsonValue]:
    return value if isinstance(value, list) else []


def detail(value: JsonValue) -> str:
    return (value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))[:16000]


def new_id() -> str:
    return uuid4().hex
