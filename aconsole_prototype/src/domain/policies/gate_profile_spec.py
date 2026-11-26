from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class GateProfileSpec:
    format_argv: tuple[str, ...]
    fix_argv: tuple[str, ...]
    lint_argv: tuple[str, ...]
    types_argv: tuple[str, ...]
    tests_argv: tuple[str, ...]

    def as_mapping(self) -> dict[str, tuple[str, ...]]:
        return {
            "format": self.format_argv,
            "fix": self.fix_argv,
            "lint": self.lint_argv,
            "types": self.types_argv,
            "tests": self.tests_argv,
        }
