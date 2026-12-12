"""Browser commands of the extension page."""

from __future__ import annotations

from typing import final

from application.interfaces.outbound.extension_store_protocol import (
    ExtensionOperation,
    InstalledExtension,
    ProjectCheck,
)
from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_errors import invalid as _invalid
from bootstrap.browser_projects import BrowserProjects
from bootstrap.extension_services import ExtensionServices
from bootstrap.settings_lease import SettingsLease
from contracts import analysis_command_dto as dto
from contracts.extension_dto import CatalogRelease, CheckManifest, ExtensionManifest
from infrastructure.extensions.manifest_reader import current_platform, version_key
from infrastructure.persistence.browser_setup_store import list_projects
from presentation.transport.rpc_router import RpcRouter


@final
class ExtensionRpc:
    def __init__(
        self, services: ExtensionServices, projects: BrowserProjects, settings: SettingsLease,
    ) -> None:
        self._services = services
        self._manage = services.manage
        self._projects = projects
        self._settings = settings

    def register(self, router: RpcRouter) -> None:
        router.register("extension.list", None, self.list)
        router.register("extension.refresh", None, self.refresh)
        router.register("extension.install", dto.ExtensionParams, self.install)
        router.register("extension.uninstall", dto.ExtensionParams, self.uninstall)
        router.register("extension.configure", dto.ExtensionConfigureParams, self.configure)

    def list(self, principal: Principal, _raw: object) -> dto.ExtensionList:
        self._projects.authorize(principal)
        cached = self._manage.catalog.cached() if self._manage.catalog is not None else None
        published: dict[str, list[CatalogRelease]] = {}
        for release in cached[0].releases if cached else ():
            published.setdefault(release.manifest.id, []).append(release)
        registry = self._manage.registry
        installed, operations, checks = (
            registry.installed(), registry.operations(), registry.checks())
        names = {project: name for project, name, _, _ in list_projects(self._settings.connection)}
        views = [self._view(
            ident, published.get(ident, []), installed.get(ident), operations.get(ident),
            [check for check in checks if check.extension_id == ident], names,
            principal.project_id) for ident in sorted({*published, *installed})]
        return dto.ExtensionList(
            extensions=tuple(views), catalog_configured=self._manage.catalog is not None,
            catalog_received_at_ms=cached[1] if cached else None, platform=current_platform(),
            obstacle=self._services.obstacle(), catalog_bundled=self._services.catalog_bundled)

    async def refresh(self, principal: Principal, raw: object) -> dto.ExtensionList:
        self._projects.authorize(principal)
        await self._manage.refresh()
        return self.list(principal, raw)

    def install(self, principal: Principal, raw: object) -> dto.ExtensionList:
        self._projects.authorize(principal)
        if not isinstance(raw, dto.ExtensionParams):
            raise _invalid("Invalid extension.")
        self._manage.install(raw.extension_id)
        return self.list(principal, raw)

    def uninstall(self, principal: Principal, raw: object) -> dto.ExtensionList:
        self._projects.authorize(principal)
        if not isinstance(raw, dto.ExtensionParams):
            raise _invalid("Invalid extension.")
        self._manage.uninstall(raw.extension_id)
        return self.list(principal, raw)

    def configure(self, principal: Principal, raw: object) -> dto.ExtensionList:
        self._projects.authorize(principal)
        if not isinstance(raw, dto.ExtensionConfigureParams) or self._projects.workspace is None:
            raise _invalid("Open a project folder first.")
        self._manage.configure(ProjectCheck(
            principal.project_id, raw.extension_id, raw.check_id, raw.enabled, raw.settings))
        return self.list(principal, raw)

    def _view(
        self, ident: str, published: list[CatalogRelease], installed: InstalledExtension | None,
        operation: ExtensionOperation | None, checks: list[ProjectCheck], names: dict[str, str],
        project: str,
    ) -> dto.ExtensionView:
        newest = self._manage.newest(ident)
        manifest = installed.manifest if installed else newest.manifest if newest \
            else max(published, key=lambda item: version_key(item.manifest.version)).manifest
        mine = {check.check_id: check for check in checks if check.project_id == project}
        version = installed.manifest.version if installed else None
        available = newest.manifest.version if newest else None
        return dto.ExtensionView(
            extension_id=ident, title=manifest.title, publisher=manifest.publisher,
            description=manifest.description, languages=manifest.languages,
            installed_version=version, available_version=available,
            update_available=version is not None and available is not None
            and version_key(available) > version_key(version),
            platforms=tuple(sorted({item.manifest.platform for item in published}
                                   or {manifest.platform})),
            checks=_checks(manifest, mine),
            projects=tuple(sorted({names[check.project_id] for check in checks
                                   if check.enabled and check.project_id in names})),
            operation=operation.kind if operation and operation.state == "running" else "",
            error=operation.error if operation and operation.state == "failed" else "")


def _checks(
    manifest: ExtensionManifest, choices: dict[str, ProjectCheck],
) -> tuple[dto.CheckView, ...]:
    def view(check: CheckManifest) -> dto.CheckView:
        choice = choices.get(check.id)
        saved = choice.settings if choice else {}
        return dto.CheckView(
            check_id=check.id, title=check.title, kind=check.kind.value, scope=check.scope.value,
            trigger=check.trigger.value, files=check.files, inputs=check.inputs,
            enabled=choice is not None and choice.enabled,
            settings=tuple(dto.SettingView(
                name=field.name, title=field.title, type=field.type.value, choices=field.choices,
                required=field.required, value=saved.get(field.name, field.default))
                for field in check.settings))

    return tuple(view(check) for check in manifest.checks)
