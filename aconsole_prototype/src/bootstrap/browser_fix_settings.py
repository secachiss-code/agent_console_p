"""``fix.settings``: how many fixes CLI agents make at once."""

from __future__ import annotations

from typing import final

from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_errors import invalid
from bootstrap.fix_slots import AUTO_EXTRA
from bootstrap.settings_lease import SettingsLease
from contracts import fix_batch_dto as batch_dto
from contracts import fix_command_dto as command
from infrastructure.persistence.fix_settings_store import (
    MODEL_MAX,
    model_parallel,
    set_model_parallel,
)
from presentation.transport.rpc_router import RpcRouter


@final
class FixSettingsRpc:
    def __init__(self, settings: SettingsLease) -> None:
        self._settings = settings

    def register(self, router: RpcRouter) -> None:
        router.register("fix.settings", command.FixSettingsParams, self.settings)

    async def settings(self, principal: Principal, raw: object) -> batch_dto.FixSettings:
        del principal
        if not isinstance(raw, command.FixSettingsParams):
            raise invalid("Invalid fix settings.")
        if raw.model_parallel is not None:
            if not 1 <= raw.model_parallel <= MODEL_MAX:
                raise invalid(f"От 1 до {MODEL_MAX} исправлений агентом одновременно.")
            set_model_parallel(self._settings.connection, raw.model_parallel)
        return batch_dto.FixSettings(model_parallel=model_parallel(self._settings.connection),
                                     model_max=MODEL_MAX, auto_extra=AUTO_EXTRA)
