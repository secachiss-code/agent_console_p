from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import override

from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


def _empty_details() -> dict[str, object]:
    return {}


@dataclass(slots=True)
class AconsoleError(Exception):
    """Application error whose traceback can be maintained by the interpreter."""
    code: ErrorCode
    category: ErrorCategory
    message: str
    retryable: bool = False
    hint: str | None = None
    details: Mapping[str, object] = field(default_factory=_empty_details)

    @override
    def __str__(self) -> str:
        base = f"[{self.category.upper()}:{self.code.value}] {self.message}"
        if self.hint:
            base += f" (Hint: {self.hint})"
        return base
