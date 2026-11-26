from __future__ import annotations

from enum import StrEnum


class FindingCategory(StrEnum):
    SYNTAX = "syntax"
    TYPING = "typing"
    SECURITY = "security"
    ARCH = "arch"
    COMPLEXITY = "complexity"
    LINT = "lint"


class FindingSeverity(StrEnum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"
