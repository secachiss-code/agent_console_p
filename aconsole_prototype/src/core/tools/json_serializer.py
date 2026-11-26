from __future__ import annotations

import json
import math

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_text_parser import JsonTextParser, JsonValue


class JsonSerializer:
    """Deterministic JSON codec. Callers never see an untyped decode result."""

    @staticmethod
    def dumps(value: JsonValue) -> str:
        _reject_non_finite(value)
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    @staticmethod
    def loads(payload: str) -> JsonValue:
        return JsonTextParser(payload).parse()


def _reject_non_finite(value: JsonValue) -> None:
    if isinstance(value, float):
        if not math.isfinite(value):
            _bad("non-finite float")
        return
    if isinstance(value, list):
        for item in value:
            _reject_non_finite(item)
        return
    if isinstance(value, dict):
        for item in value.values():
            _reject_non_finite(item)


def _bad(message: str) -> None:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
    )
