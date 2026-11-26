from __future__ import annotations

from dataclasses import dataclass

from bootstrap.echelon import Echelon


@dataclass(frozen=True, slots=True)
class EchelonSpec:
    echelon: Echelon
    import_modules: tuple[str, ...]
    subsystems: tuple[str, ...]
