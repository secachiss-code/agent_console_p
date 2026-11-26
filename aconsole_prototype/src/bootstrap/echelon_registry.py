from __future__ import annotations

import importlib

from bootstrap.echelon import Echelon
from bootstrap.echelon_spec import EchelonSpec


class EchelonRegistry:
    """Lazy echelon map. Phase 1 only imports the E0 pure kernel."""

    def spec(self, echelon: Echelon) -> EchelonSpec:
        return _SPECS[echelon]

    def load(self, echelon: Echelon) -> tuple[str, ...]:
        spec = self.spec(echelon)
        if echelon != Echelon.E0:
            return ()
        for module_name in spec.import_modules:
            _ = importlib.import_module(module_name)
        return spec.import_modules


_SPECS: dict[Echelon, EchelonSpec] = {
    Echelon.E0: EchelonSpec(
        echelon=Echelon.E0,
        import_modules=(
            "core.errors.error_category",
            "core.errors.error_code",
            "core.errors.aconsole_error",
            "core.tools.id_generator",
            "core.tools.path_sanitizer",
            "core.tools.json_serializer",
            "application.interfaces.outbound.ports_protocol",
            "presentation.interfaces.mvp_protocol",
        ),
        subsystems=("settings.db", "event_ring", "websocket_gateway", "sidebar_presenter"),
    ),
    Echelon.E1: EchelonSpec(
        echelon=Echelon.E1,
        import_modules=(),
        subsystems=("state.db", "sqlite_writer", "sqlite_read_pool", "cache.db", "trusted_git"),
    ),
    Echelon.E2: EchelonSpec(
        echelon=Echelon.E2,
        import_modules=(),
        subsystems=("alembic", "cli_adapter", "pty_manager", "mcp_router", "obscura_bridge"),
    ),
    Echelon.E3: EchelonSpec(
        echelon=Echelon.E3,
        import_modules=(),
        subsystems=(
            "profiling",
            "tracemalloc",
            "png_validator",
            "ci_parity",
            "devtools_extractors",
        ),
    ),
}
