"""Build, sign and refresh the extension catalog.

    extension_catalog.py keys   KEYS                    create signing keys once
    extension_catalog.py build  KEYS OUT PACKAGE...     publish package archives
    extension_catalog.py renew  KEYS OUT                extend the short-lived metadata
    extension_catalog.py pack   SOURCE ARCHIVE [--platform P] [--add FILE=NAME]

``OUT`` is the document root of the HTTPS hosting: ``metadata/`` and
``targets/``. ``OUT/metadata/1.root.json`` is the root of trust a delivery of
AConsole is configured with. Keys never belong in ``OUT`` or in git.
"""

# tuf documents these names in tuf.api.metadata but does not list them in __all__.
# pyright: reportPrivateImportUsage=false
from __future__ import annotations

import argparse
import hashlib
import sys
import zipfile
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import msgspec
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from securesystemslib.signer import CryptoSigner
from tuf.api.metadata import (
    Key,
    Metadata,
    MetaFile,
    Root,
    Snapshot,
    TargetFile,
    Targets,
    Timestamp,
)

from contracts.extension_dto import CatalogIndex, CatalogRelease
from infrastructure.extensions.manifest_reader import check_manifest, read_manifest

ROLES = ("root", "targets", "snapshot", "timestamp")
_DAYS = {"root": 365, "targets": 90, "snapshot": 14, "timestamp": 14}
_EPOCH = (2026, 1, 1, 0, 0, 0)


def create_keys(folder: Path) -> None:
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    for role in ROLES:
        path = folder / f"{role}.pem"
        if path.exists():
            raise SystemExit(f"{path} already exists; keys are never overwritten")
        path.touch(mode=0o600)
        _ = path.write_bytes(CryptoSigner.generate_ed25519().private_bytes)


def pack(source: Path, archive: Path, *, platform: str | None = None,
         added: Iterable[tuple[Path, str]] = ()) -> None:
    """Write a reproducible archive of ``source`` with its manifest for ``platform``."""
    files = {path.relative_to(source).as_posix(): (path.read_bytes(), path.stat().st_mode)
             for path in sorted(source.rglob("*"))
             if path.is_file() and "__pycache__" not in path.parts}
    files.update({name: (path.read_bytes(), 0o755) for path, name in added})
    text, mode = files["extension.toml"]
    if platform is not None:
        old = read_manifest(text).platform
        text = text.replace(f'platform = "{old}"'.encode(), f'platform = "{platform}"'.encode())
        files["extension.toml"] = text, mode
    check_manifest(read_manifest(text))
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as output:
        for name, (body, mode) in sorted(files.items()):
            info = zipfile.ZipInfo(name, _EPOCH)
            info.external_attr = (0o100000 | (0o755 if mode & 0o100 else 0o644)) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            output.writestr(info, body)


def build(keys: Path, out: Path, packages: Iterable[Path], *, lifetime: timedelta | None = None,
          ) -> None:
    """Publish ``packages`` next to the ones already in the catalog."""
    signers = {role: _signer(keys / f"{role}.pem") for role in ROLES}
    metadata, targets = out / "metadata", out / "targets"
    metadata.mkdir(parents=True, exist_ok=True)
    targets.mkdir(exist_ok=True)
    now = datetime.now(UTC).replace(microsecond=0)
    ends = {role: now + (lifetime or timedelta(days=_DAYS[role])) for role in ROLES}
    if not (metadata / "1.root.json").exists():
        root = Metadata(Root(version=1, expires=ends["root"], consistent_snapshot=True))
        for role, signer in signers.items():
            key: Key = signer.public_key
            root.signed.add_key(key, role)
        _ = root.sign(signers["root"])
        root.to_file(str(metadata / "1.root.json"))

    listed = _latest_targets(metadata)
    releases = {item.target: item for item in _published(listed, targets)}
    for archive in packages:
        with zipfile.ZipFile(archive) as package:
            manifest = read_manifest(package.read("extension.toml"))
        name = f"{manifest.id}-{manifest.version}-{manifest.platform}.zip"
        body = archive.read_bytes()
        if name in listed and listed[name].hashes["sha256"] != hashlib.sha256(body).hexdigest():
            raise SystemExit(f"{name} is already published with other contents; raise the version")
        listed[name] = _add(targets, name, body)
        releases[name] = CatalogRelease(target=name, manifest=manifest)
    index = msgspec.json.encode(CatalogIndex(format=1, releases=tuple(
        releases[name] for name in sorted(releases))))
    listed["catalog.json"] = _add(targets, "catalog.json", index)

    version = _version(metadata) + 1
    top = Metadata(Targets(version=version, expires=ends["targets"], targets=listed))
    _ = top.sign(signers["targets"])
    top.to_file(str(metadata / f"{version}.targets.json"))
    _sign_index(metadata, signers, version, ends)


def renew(keys: Path, out: Path) -> None:
    build(keys, out, ())


def _sign_index(metadata: Path, signers: dict[str, CryptoSigner], version: int,
                ends: dict[str, datetime]) -> None:
    snapshot = Metadata(Snapshot(version=version, expires=ends["snapshot"],
                                 meta={"targets.json": MetaFile(version)}))
    _ = snapshot.sign(signers["snapshot"])
    snapshot.to_file(str(metadata / f"{version}.snapshot.json"))
    timestamp = Metadata(Timestamp(version=version, expires=ends["timestamp"],
                                   snapshot_meta=MetaFile(version)))
    _ = timestamp.sign(signers["timestamp"])
    timestamp.to_file(str(metadata / "timestamp.json"))


def _add(targets: Path, name: str, body: bytes) -> TargetFile:
    info = TargetFile.from_data(name, body, ["sha256"])
    _ = (targets / f"{info.hashes['sha256']}.{name}").write_bytes(body)
    return info


def _published(listed: dict[str, TargetFile], targets: Path) -> tuple[CatalogRelease, ...]:
    info = listed.get("catalog.json")
    if info is None:
        return ()
    raw = (targets / f"{info.hashes['sha256']}.catalog.json").read_bytes()
    return msgspec.json.decode(raw, type=CatalogIndex).releases


def _latest_targets(metadata: Path) -> dict[str, TargetFile]:
    version = _version(metadata)
    if version == 0:
        return {}
    return dict(Metadata[Targets].from_file(
        str(metadata / f"{version}.targets.json")).signed.targets)


def _version(metadata: Path) -> int:
    return max((int(path.name.split(".")[0]) for path in metadata.glob("*.targets.json")),
               default=0)


def _signer(path: Path) -> CryptoSigner:
    key = load_pem_private_key(path.read_bytes(), None)
    return CryptoSigner(key)


def main(argv: list[str]) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("command", choices=("keys", "build", "renew", "pack"))
    _ = parser.add_argument("paths", nargs="+", type=Path)
    _ = parser.add_argument("--platform")
    _ = parser.add_argument("--add", action="append", default=[], metavar="FILE=NAME")
    options = parser.parse_args(argv, namespace=_Options())
    match options.command, options.paths:
        case "keys", [keys]:
            create_keys(keys)
        case "build", [keys, out, *packages] if packages:
            build(keys, out, packages)
        case "renew", [keys, out]:
            renew(keys, out)
        case "pack", [source, archive]:
            pairs = [item.rsplit("=", 1) for item in options.add]
            pack(source, archive, platform=options.platform,
                 added=[(Path(file), name) for file, name in pairs])
        case _:
            parser.error("wrong number of paths")


class _Options(argparse.Namespace):
    command: str = ""
    paths: list[Path] = []
    platform: str | None = None
    add: list[str] = []


if __name__ == "__main__":
    main(sys.argv[1:])
