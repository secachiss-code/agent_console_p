from __future__ import annotations

from enum import StrEnum


class ErrorCategory(StrEnum):
    DOMAIN = "domain"
    VALIDATION = "validation"
    SECURITY = "security"
    INFRA = "infra"
