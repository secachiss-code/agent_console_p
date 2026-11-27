from __future__ import annotations

from collections.abc import Mapping, Sequence

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.policies.gate_profile_validator import GateProfileValidator


class ScopePolicy:
    """Lexical component checks for L0/L1 file scopes.

    Components are classified before a '.' segment is dropped. A '..' component
    is SCOPE_VIOLATION. PathSanitizer.within_root resolves symlinks.
    """

    @staticmethod
    def normalize_prefix(pattern: str) -> tuple[str, ...]:
        """Split a relative scope path into canonical components."""
        components: list[str] = []
        for component in pattern.strip().split("/"):
            if component == "..":
                raise AconsoleError(
                    code=ErrorCode.SCOPE_VIOLATION,
                    category=ErrorCategory.DOMAIN,
                    message=f"Path '{pattern}' contains a parent component",
                )
            if component == "" or component == ".":
                continue
            components.append(component)
        return tuple(components)

    @classmethod
    def scope_contains(cls, parent_paths: Sequence[str], child_paths: Sequence[str]) -> bool:
        """Every L1 path sits inside the parent L0 perimeter."""
        if not parent_paths or not child_paths:
            return False
        parents = [cls.normalize_prefix(path) for path in parent_paths]
        for child in child_paths:
            child_components = cls.normalize_prefix(child)
            if not any(child_components[: len(parent)] == parent for parent in parents):
                return False
        return True

    @classmethod
    def paths_overlap(cls, paths_a: Sequence[str], paths_b: Sequence[str]) -> bool:
        """True when either perimeter is a component prefix of the other."""
        left_paths = [cls.normalize_prefix(path) for path in paths_a]
        right_paths = [cls.normalize_prefix(path) for path in paths_b]
        for left in left_paths:
            for right in right_paths:
                if right[: len(left)] == left or left[: len(right)] == right:
                    return True
        return False

    @classmethod
    def validate_node_contract(
        cls,
        node_key: str,
        level: int,
        paths: Sequence[str],
        parent_paths: Sequence[str] | None,
        invariants: str | None,
        gate_profile: Mapping[str, Sequence[str]] | None,
    ) -> None:
        if not paths:
            raise AconsoleError(
                code=ErrorCode.INVALID_PARAMS,
                category=ErrorCategory.VALIDATION,
                message=f"Node '{node_key}' must declare non-empty paths",
            )
        if level == 0:
            GateProfileValidator.require_complete(node_key, gate_profile)
            return
        if level == 1:
            if invariants or gate_profile:
                raise AconsoleError(
                    code=ErrorCode.INVALID_PARAMS,
                    category=ErrorCategory.VALIDATION,
                    message=f"L1 node '{node_key}' cannot override L0 invariants or gate_profile",
                )
            if parent_paths is not None and not cls.scope_contains(parent_paths, paths):
                raise AconsoleError(
                    code=ErrorCode.SCOPE_VIOLATION,
                    category=ErrorCategory.DOMAIN,
                    message=f"L1 node '{node_key}' paths escape parent L0 perimeter",
                )
