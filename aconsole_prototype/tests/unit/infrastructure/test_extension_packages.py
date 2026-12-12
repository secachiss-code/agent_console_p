from __future__ import annotations

import asyncio
import stat
import zipfile
from datetime import timedelta
from pathlib import Path
from typing import final

import pytest
from extension_rig import (  # pyright: ignore[reportImplicitRelativeImport]
    CatalogRig,
    accepts,
    encode,
    fits,
    package,
    versions,
)

from application.interfaces.outbound.extension_store_protocol import ProjectCheck
from application.use_cases.manage_extensions import ManageExtensions
from core.errors.aconsole_error import AconsoleError
from infrastructure.extensions.catalog_client import CatalogClient
from infrastructure.extensions.package_archive import unpack
from infrastructure.extensions.package_storage import PackageStorage
from infrastructure.persistence.extension_registry_store import ExtensionRegistryStore
from infrastructure.persistence.migrations.settings.upgrade import upgrade
from infrastructure.persistence.settings_connection import open_settings_connection

pytestmark = pytest.mark.thread_unsafe


@final
class _Daemon:
    """The extension services of one daemon over the same data folder."""

    def __init__(self, rig: CatalogRig) -> None:
        path = rig.base / "settings.db"
        upgrade(path, "key")
        self.connection = open_settings_connection(path, "key")
        self.storage = PackageStorage(rig.base / "extensions")
        self.registry = ExtensionRegistryStore(lambda: self.connection)
        self.manage = ManageExtensions(
            rig.client(), self.storage, self.registry, compatible=fits, version=versions,
            accepts=accepts, encode=encode)

    async def install(self, ident: str = "marks") -> str:
        self.manage.install(ident)
        await self.manage.wait(ident)
        return self.registry.operations()[ident].error

    def version(self, ident: str = "marks") -> str:
        return self.registry.installed()[ident].manifest.version


def test_install_update_and_removal_keep_the_package_in_use(tmp_path: Path) -> None:
    rig = CatalogRig(tmp_path)
    rig.publish(package(tmp_path), package(tmp_path, ident="foreign", platform="linux-none"))

    async def scenario() -> None:
        daemon = _Daemon(rig)
        assert await daemon.install() == ""
        assert "no version for this system" in await daemon.install("foreign")
        first = daemon.registry.installed()["marks"].package_sha256
        daemon.manage.configure(ProjectCheck("prj", "marks", "scan", True, {"level": "high"}))
        assert daemon.manage.enabled("prj")[0].settings_json == '{"level":"high"}'
        with pytest.raises(AconsoleError):
            daemon.manage.configure(ProjectCheck("prj", "marks", "scan", True, {"level": "x"}))

        rig.publish(package(tmp_path, version="1.10.0"), package(tmp_path, version="1.9.0"))
        with daemon.storage.hold(first) as used:
            assert await daemon.install() == ""
            assert daemon.version() == "1.10.0"
            assert (used / "extension.toml").is_file()
        assert not daemon.storage.path(first).exists()

        daemon.manage.uninstall("marks")
        await daemon.manage.wait("marks")
        assert daemon.manage.enabled("prj") == ()
        assert not daemon.registry.checks("prj")[0].enabled
        daemon.connection.close()

    with rig.serve():
        asyncio.run(scenario())


def test_failed_update_leaves_the_working_version(tmp_path: Path) -> None:
    rig = CatalogRig(tmp_path)
    rig.publish(package(tmp_path))

    async def scenario() -> None:
        daemon = _Daemon(rig)
        assert await daemon.install() == ""
        rig.publish(package(tmp_path, version="2.0.0"))
        for archive in rig.packages():
            if "2.0.0" in archive.name:
                body = bytearray(archive.read_bytes())
                body[40] ^= 0xFF
                _ = archive.write_bytes(body)
        assert "does not match the signed catalog" in await daemon.install()
        assert daemon.version() == "1.0.0"
        assert daemon.storage.path(daemon.registry.installed()["marks"].package_sha256).is_dir()
        daemon.connection.close()

    with rig.serve():
        asyncio.run(scenario())


def test_expired_metadata_stops_installing_but_the_cached_list_stays(tmp_path: Path) -> None:
    rig = CatalogRig(tmp_path)
    rig.publish(package(tmp_path))

    async def scenario() -> None:
        daemon = _Daemon(rig)
        await daemon.manage.refresh()
        rig.publish(lifetime=timedelta(seconds=-1))
        assert "cannot be trusted" in await daemon.install()
        assert daemon.manage.newest("marks") is not None
        assert daemon.registry.installed() == {}
        daemon.connection.close()

    with rig.serve():
        asyncio.run(scenario())


def test_foreign_signature_and_offline_are_refused(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    rig, other = CatalogRig(tmp_path / "a"), CatalogRig(tmp_path / "b")
    rig.publish(package(tmp_path))
    other.publish(package(tmp_path))
    with rig.serve():
        trusted = other.out / "metadata" / "1.root.json"
        with pytest.raises(AconsoleError, match="cannot be trusted"):
            _ = CatalogClient(rig.url, trusted, tmp_path / "cache").refresh()
        client = rig.client()
        _ = client.refresh()
    with pytest.raises(AconsoleError, match="unreachable"):
        _ = client.refresh()
    cached = client.cached()
    assert cached is not None and cached[0].releases[0].manifest.id == "marks"
    with pytest.raises(AconsoleError, match="HTTPS"):
        _ = CatalogClient("http://example.org", trusted, tmp_path / "cache")


@pytest.mark.parametrize(("name", "mode", "reason"), [
    ("../out", 0o100644, "leaves its folder"),
    ("/etc/x", 0o100644, "leaves its folder"),
    ("link", stat.S_IFLNK | 0o777, "a link or a device"),
    ("bin/run", 0o100755, "repeats"),
    ("bin/run/x", 0o100644, "conflicting names"),
])
def test_archive_with_an_unsafe_member_is_refused(
    tmp_path: Path, name: str, mode: int, reason: str,
) -> None:
    archive = package(tmp_path)
    with zipfile.ZipFile(archive, "a") as output:
        info = zipfile.ZipInfo(name)
        info.external_attr = mode << 16
        output.writestr(info, b"x")
    target = tmp_path / "target"
    target.mkdir()
    with pytest.raises((AconsoleError, OSError), match=reason):
        _ = unpack(archive, target)
    assert not (tmp_path / "out").exists()


def test_damaged_archive_is_refused(tmp_path: Path) -> None:
    archive = package(tmp_path)
    _ = archive.write_bytes(archive.read_bytes()[:-60])
    (tmp_path / "target").mkdir()
    with pytest.raises(AconsoleError, match="damaged"):
        _ = unpack(archive, tmp_path / "target")


def test_interrupted_operation_is_reported_after_a_restart(tmp_path: Path) -> None:
    rig = CatalogRig(tmp_path)
    rig.publish(package(tmp_path))
    with rig.serve():
        daemon = _Daemon(rig)
        daemon.registry.record("marks", "install", "running")
        daemon.connection.close()
        again = _Daemon(rig)
    assert again.registry.operations()["marks"].state == "failed"
    again.connection.close()
