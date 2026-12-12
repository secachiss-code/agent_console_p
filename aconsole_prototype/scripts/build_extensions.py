"""Build the starter packages for every published platform into ``pack/extensions``.

The only download is the static ruff binary: the wheel is pinned by hash, so a
changed file on the index stops the build.
"""

from __future__ import annotations

import hashlib
import io
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from extension_catalog import pack

_APP = Path(__file__).resolve().parents[1]
_FILES = "https://files.pythonhosted.org/packages"
_RUFF = {
    "linux-x86_64": (
        f"{_FILES}/a5/81/c26f110ed57b624e7f4037de497091a4e298166c4c545fd63665fd5f3a30/"
        + "ruff-0.17.7-py3-none-musllinux_1_2_x86_64.whl",
        "92210232f44599ec0eebe5ab3464064f73a4c0472ecc40b7e6d5c7cc2a7542fe"),
    "linux-aarch64": (
        f"{_FILES}/c3/19/a2d8296cc45e6544333f93338daffc3dede0b9a1bebadeb1abddb7467dc7/"
        + "ruff-0.17.7-py3-none-musllinux_1_2_aarch64.whl",
        "9277cff36ca5b733e9a20d5ab6c72728477f11215d44c68fec033bd9bf42a4e4"),
}


def ruff_binary(platform: str) -> bytes:
    url, expected = _RUFF[platform]
    with urllib.request.urlopen(url, timeout=120) as response:  # pyright: ignore[reportAny]
        wheel: bytes = response.read()  # pyright: ignore[reportAny]
    if hashlib.sha256(wheel).hexdigest() != expected:
        raise SystemExit(f"{url} does not match the pinned hash")
    with zipfile.ZipFile(io.BytesIO(wheel)) as archive:
        name = next(name for name in archive.namelist() if name.endswith(".data/scripts/ruff"))
        return archive.read(name)


def main() -> None:
    out = _APP / "pack" / "extensions"
    out.mkdir(parents=True, exist_ok=True)
    for platform in _RUFF:
        with tempfile.NamedTemporaryFile() as binary:
            _ = binary.write(ruff_binary(platform))
            binary.flush()
            pack(_APP / "extensions" / "ruff", out / f"ruff-{platform}.zip", platform=platform,
                 added=((Path(binary.name), "bin/ruff"),))
        pack(_APP / "extensions" / "python-profiler", out / f"python-profiler-{platform}.zip",
             platform=platform)
    for archive in sorted(out.glob("*.zip")):
        print(archive)


if __name__ == "__main__":
    main()
