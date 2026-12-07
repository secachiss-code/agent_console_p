"""Record one build ID and the checksums of the wheel and presentation bundle.

``scripts/build.sh`` calls this module after both products exist. The build ID
is derived from the version, the wheel digest, and the bundle digest, so the
two separately installable products always carry the same identifier. The
module also writes ``pack/SHA256SUMS`` in the format consumed by
``sha256sum --check``.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

_SUM_FILE = "SHA256SUMS"
_BUILD_FILE = "build.json"
_BUNDLE = "presentation"
_BUNDLE_METADATA = frozenset(("build.json", "BUILD_ID"))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _bundle_files(bundle: Path) -> list[Path]:
    files: list[Path] = []
    for path in bundle.rglob("*"):
        if not path.is_file():
            continue
        if path.relative_to(bundle).as_posix() in _BUNDLE_METADATA:
            continue
        files.append(path)
    return sorted(files, key=lambda path: path.relative_to(bundle).as_posix())


def _bundle_digest(files: list[Path], bundle: Path) -> str:
    digest = hashlib.sha256()
    for path in files:
        relative = path.relative_to(bundle).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(bytes.fromhex(_sha256(path)))
    return digest.hexdigest()


def _build_id(version: str, wheel_sha256: str, bundle_sha256: str) -> str:
    digest = hashlib.sha256()
    for value in (version, wheel_sha256, bundle_sha256):
        digest.update(value.encode("utf-8"))
        digest.update(b"\0")
    return digest.hexdigest()


def _write_json(path: Path, value: dict[str, object]) -> None:
    text = json.dumps(value, indent=2, sort_keys=True) + "\n"
    _ = path.write_text(text, encoding="utf-8")


def _sums(pack: Path, wheel: Path, bundle: Path) -> str:
    entries: list[tuple[str, Path]] = []
    root = pack.parent
    entries.append((wheel.relative_to(root).as_posix(), wheel))
    for path in bundle.rglob("*"):
        if path.is_file():
            entries.append((path.relative_to(root).as_posix(), path))
    entries.sort(key=lambda entry: entry[0])
    lines = [f"{_sha256(path)}  {name}" for name, path in entries]
    return "\n".join(lines) + "\n"


def _arguments() -> tuple[Path, str]:
    values: dict[str, str] = {}
    argv = sys.argv[1:]
    index = 0
    while index < len(argv):
        name = argv[index]
        if name not in {"--pack", "--version"} or index + 1 >= len(argv):
            raise SystemExit(
                "usage: build_metadata.py --pack DIR --version VERSION",
            )
        values[name] = argv[index + 1]
        index += 2
    if set(values) != {"--pack", "--version"}:
        raise SystemExit(
            "usage: build_metadata.py --pack DIR --version VERSION",
        )
    return (Path(values["--pack"]), values["--version"])


def main() -> int:
    pack_value, version = _arguments()
    pack = pack_value.resolve()
    wheels = sorted(pack.glob("*.whl"))
    if len(wheels) != 1:
        raise SystemExit(f"expected one wheel in {pack}, found {len(wheels)}")
    wheel = wheels[0]
    if not wheel.name.startswith(f"aconsole-{version}-"):
        raise SystemExit(f"wheel {wheel.name} does not match version {version}")
    bundle = pack / _BUNDLE
    if not (bundle / "index.html").is_file():
        raise SystemExit(f"bundle is missing index.html: {bundle}")
    files = _bundle_files(bundle)
    if not files:
        raise SystemExit(f"bundle has no assets: {bundle}")

    wheel_sha256 = _sha256(wheel)
    bundle_sha256 = _bundle_digest(files, bundle)
    build_id = _build_id(version, wheel_sha256, bundle_sha256)
    file_hashes = {path.relative_to(bundle).as_posix(): _sha256(path) for path in files}
    metadata: dict[str, object] = {
        "build_id": build_id,
        "version": version,
        "wheel": {
            "file": wheel.name,
            "sha256": wheel_sha256,
        },
        "presentation": {
            "directory": _BUNDLE,
            "sha256": bundle_sha256,
            "files": file_hashes,
        },
    }
    _write_json(pack / _BUILD_FILE, metadata)
    _write_json(
        bundle / "build.json",
        {"build_id": build_id, "version": version},
    )
    _ = (bundle / "BUILD_ID").write_text(f"{build_id}\n", encoding="utf-8")
    _ = (pack / "BUILD_ID").write_text(f"{build_id}\n", encoding="utf-8")
    _ = (pack / _SUM_FILE).write_text(_sums(pack, wheel, bundle), encoding="utf-8")

    print(f"build_id={build_id}")
    print(f"wheel_sha256={wheel_sha256}")
    print(f"presentation_sha256={bundle_sha256}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
