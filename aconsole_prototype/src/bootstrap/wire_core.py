from __future__ import annotations

from bootstrap.echelon import Echelon
from bootstrap.echelon_registry import EchelonRegistry


def wire_core() -> tuple[str, ...]:
    return EchelonRegistry().load(Echelon.E0)
