"""Browser commands of «Исправить»: preview, start a batch, follow it, decide, retry."""

from __future__ import annotations

from typing import final

import msgspec

from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_errors import invalid as _invalid
from bootstrap.browser_fix_choice import chosen_targets, preview, targets_version
from bootstrap.browser_projects import BrowserProjects
from bootstrap.browser_sessions import require_session
from bootstrap.finding_fixes import FindingFixes
from bootstrap.fix_apply import POLICIES
from bootstrap.fix_catalog import FixCatalog
from bootstrap.project_analysis import ProjectAnalysis
from bootstrap.settings_lease import SettingsLease
from contracts import finding_fix_dto as dto
from contracts import fix_batch_dto as batch_dto
from contracts import fix_command_dto as command
from presentation.transport.rpc_router import RpcRouter

_METHODS = ("auto", "model", "smart")
MAX_QUEUE = 2000


@final
class FixRpc:
    def __init__(self, projects: BrowserProjects, settings: SettingsLease) -> None:
        self._projects = projects
        self._catalog = FixCatalog(settings)

    def register(self, router: RpcRouter) -> None:
        router.register("fix.start", dto.FixStartParams, self.start)
        router.register("fix.queue", dto.FixQueueParams, self.queue)
        router.register("fix.detail", dto.FixRefParams, self.detail)
        router.register("fix.apply", dto.FixRefParams, self.apply)
        router.register("fix.discard", dto.FixRefParams, self.discard)
        router.register("fix.preview", command.FixPreviewParams, self.preview)
        router.register("fix.profiles", command.FixProfilesParams, self.profiles)
        router.register("fix.models", command.FixModelsParams, self.models)
        router.register("fix.batch", command.FixBatchParams, self.batch)
        router.register("fix.events", command.FixEventsParams, self.events)
        router.register("fix.control", command.FixControlParams, self.control)

    async def start(self, principal: Principal, raw: object) -> dto.FixQueue:
        if not isinstance(raw, dto.FixStartParams) or raw.method not in _METHODS \
                or raw.apply not in POLICIES:
            raise _invalid("Choose how to fix: auto, model or smart, and how changes apply.")
        if raw.method == "model" and not raw.profile_id:
            raise _invalid("Choose the CLI that makes the fix.")
        if not 1 <= raw.limit <= MAX_QUEUE:
            raise _invalid(f"At most {MAX_QUEUE} findings can be queued at once.")
        if raw.profile_id and raw.profile_id not in {
                item.profile_id for item in self._catalog.profiles().items}:
            raise _invalid("This CLI profile is not registered.")
        analysis, fixes = await self._open(principal, raw.session_id)
        known = fixes.find_request(raw.request_id)
        if known is not None:  # The same start again, after a lost answer.
            return msgspec.structs.replace(fixes.view(200), added=known.total,
                                           batch_id=known.batch_id)
        targets = raw.findings
        if raw.choice is not None:
            targets = await chosen_targets(analysis, raw.session_id, raw.choice, raw.limit)
        if not targets:
            raise _invalid("No findings to fix.")
        if raw.expected and raw.expected != len(targets) or raw.expected_version \
                and raw.expected_version != targets_version(targets):
            raise _invalid(f"Состав выбора изменился (сейчас {len(targets)}). "
                           + "Посмотрите обновлённый предпросмотр и запустите ещё раз.")
        batch_id, added, duplicates = fixes.add(
            targets, raw.method, raw.profile_id, raw.model, apply=raw.apply,
            request_id=raw.request_id, title=raw.title, session_id=raw.session_id or "",
            scope=_scope(raw.choice))
        return msgspec.structs.replace(fixes.view(200), added=added, batch_id=batch_id,
                                       duplicates=duplicates)

    async def preview(self, principal: Principal, raw: object) -> batch_dto.FixPreview:
        if not isinstance(raw, command.FixPreviewParams):
            raise _invalid("Invalid preview.")
        analysis, fixes = await self._open(principal, raw.session_id)
        return await preview(analysis, fixes, raw, MAX_QUEUE)

    async def profiles(self, principal: Principal, raw: object) -> batch_dto.FixProfiles:
        del principal, raw
        return self._catalog.profiles()

    async def models(self, principal: Principal, raw: object) -> batch_dto.FixModels:
        if not isinstance(raw, command.FixModelsParams):
            raise _invalid("Invalid profile.")
        space = self._projects.entry(principal).workspace
        return await self._catalog.models(raw.profile_id, space.services.root(),
                                          refresh=raw.refresh)

    async def queue(self, principal: Principal, raw: object) -> dto.FixQueue:
        if not isinstance(raw, dto.FixQueueParams) or raw.action not in (
                "", "pause", "resume", "stop", "retry") or not 1 <= raw.limit <= 1000:
            raise _invalid("Invalid fix queue request.")
        _, fixes = await self._open(principal, None)
        if raw.action:
            fixes.control(raw.action, raw.batch_id)
        return fixes.view(raw.limit)

    async def batch(
        self, principal: Principal, raw: object,
    ) -> batch_dto.FixBatches | batch_dto.FixBatchView:
        """Without ``batch_id``: the batches; with it: one batch and a page of its fixes."""
        if not isinstance(raw, command.FixBatchParams) or not 0 <= raw.offset \
                or not 1 <= raw.limit <= 200:
            raise _invalid("Invalid batch request.")
        _, fixes = await self._open(principal, None)
        if not raw.batch_id:
            return fixes.batches()
        try:
            return fixes.batch(raw.batch_id, raw.offset, raw.limit, raw.states)
        except ValueError as error:
            raise _invalid(str(error)) from error

    async def events(self, principal: Principal, raw: object) -> batch_dto.FixEventsPage:
        if not isinstance(raw, command.FixEventsParams) or raw.after < 0 \
                or not 1 <= raw.limit <= 1000:
            raise _invalid("Invalid events request.")
        _, fixes = await self._open(principal, None)
        try:
            return fixes.events_page(raw.fix_id, raw.attempt_id, raw.after, raw.limit)
        except ValueError as error:
            raise _invalid(str(error)) from error

    async def control(self, principal: Principal, raw: object) -> dto.FixQueue:
        if not isinstance(raw, command.FixControlParams):
            raise _invalid("Invalid control.")
        _, fixes = await self._open(principal, None)
        try:
            if raw.action in ("pause", "resume", "stop"):
                if not raw.batch_id:
                    raise ValueError("Name the batch")
                fixes.control(raw.action, raw.batch_id)
            elif raw.action == "retry":
                _ = fixes.retry(raw.fix_id, raw.profile_id, raw.model)
            elif raw.action == "recheck":
                _ = await fixes.recheck(raw.fix_id)
            else:
                raise ValueError("Unknown action")
        except ValueError as error:
            raise _invalid(str(error)) from error
        return fixes.view(200)

    async def detail(self, principal: Principal, raw: object) -> dto.FixDetail:
        if not isinstance(raw, dto.FixRefParams):
            raise _invalid("Invalid fix.")
        _, fixes = await self._open(principal, None)
        item = fixes.history.items.get(raw.fix_id)
        if item is None:
            raise _invalid("Unknown fix.")
        return dto.FixDetail(item=item, diff=fixes.history.text(item.fix_id, "diff"),
                             answer=fixes.history.text(item.fix_id, "answer"))

    async def apply(self, principal: Principal, raw: object) -> dto.FixQueue:
        if not isinstance(raw, dto.FixRefParams):
            raise _invalid("Invalid fix.")
        _, fixes = await self._open(principal, None)
        try:
            _ = await fixes.apply(raw.fix_id)
        except ValueError as error:
            raise _invalid(str(error)) from error
        return fixes.view(200)

    async def discard(self, principal: Principal, raw: object) -> dto.FixQueue:
        if not isinstance(raw, dto.FixRefParams):
            raise _invalid("Invalid fix.")
        _, fixes = await self._open(principal, None)
        try:
            _ = fixes.discard(raw.fix_id)
        except ValueError as error:
            raise _invalid(str(error)) from error
        return fixes.view(200)

    async def _open(
        self, principal: Principal, session_id: str | None,
    ) -> tuple[ProjectAnalysis, FindingFixes]:
        space = self._projects.entry(principal).workspace
        resources = await space.projects.activate(space.project_id, principal)
        if session_id is not None:
            _ = require_session(resources, session_id)
        analysis = space.services.analysis(resources)
        analysis.start()
        return analysis, space.services.fixes(resources)


def _scope(choice: dto.FixChoice | None) -> str:
    if choice is None:
        return "отмеченные замечания"
    roles = {"source": "исходники", "test": "тесты", "ci": "CI/CD"}
    parts = [f"{name}: {value}" for name, value in (
        ("путь", choice.path), ("правило", choice.rule), ("важность", choice.severity),
        ("анализатор", choice.extension), ("проверка", choice.check_id),
        ("поиск", choice.search), ("назначение", roles.get(choice.role, ""))) if value]
    return ", ".join(parts + ["с начала сессии"] * choice.since_start) or "все замечания"
