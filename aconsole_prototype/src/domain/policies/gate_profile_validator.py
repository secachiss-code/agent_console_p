from __future__ import annotations

from collections.abc import Mapping, Sequence

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


class GateProfileValidator:
    """L0 gate profiles must name five argv lists: format, fix, lint, types, tests."""

    REQUIRED_KEYS: tuple[str, ...] = ("format", "fix", "lint", "types", "tests")

    @classmethod
    def require_complete(
        cls,
        node_key: str,
        gate_profile: Mapping[str, Sequence[str]] | None,
    ) -> None:
        if not gate_profile:
            raise AconsoleError(
                code=ErrorCode.INVALID_PARAMS,
                category=ErrorCategory.VALIDATION,
                message=f"L0 direction '{node_key}' must define gate_profile",
            )
        for key in cls.REQUIRED_KEYS:
            argv = gate_profile.get(key)
            if not argv:
                raise AconsoleError(
                    code=ErrorCode.INVALID_PARAMS,
                    category=ErrorCategory.VALIDATION,
                    message=f"L0 direction '{node_key}' gate_profile missing '{key}' argv",
                )
