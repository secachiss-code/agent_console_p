"""The folder from which a person installs the browser companion.

Chrome reads an unpacked extension from its folder again and again, so it must
not be the build output that the next build deletes. The copy also names the
address of this daemon: the companion talks to no other local page.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
from collections.abc import Mapping
from pathlib import Path
from typing import final
from urllib.parse import urlsplit

from contracts.web_dto import WebCompanion

_MANIFEST = "manifest.json"
_FILES = ("background.js", "bridge.js", "site.js", "overlay.js", "popup.js", "popup.html",
          _MANIFEST)


@final
class CompanionFolder:
    def __init__(self, client: Path | None, environment: Mapping[str, str] | None = None) -> None:
        env = os.environ if environment is None else environment
        data = env.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
        self._source = client / "companion" if client is not None else None
        self._folder = Path(data) / "aconsole" / "companion"
        self._lock = asyncio.Lock()

    async def prepare(self, address: str) -> WebCompanion | None:
        """Bring the folder up to the current build; ``None`` when the build has none.

        A build may replace the client while the daemon runs, so this is never remembered.
        """
        if not address or self._source is None:
            return None
        async with self._lock:
            return await asyncio.to_thread(self._copy, self._source, address)

    def _copy(self, source: Path, address: str) -> WebCompanion | None:
        try:
            files = {name: (source / name).read_bytes() for name in _FILES}
            files[_MANIFEST] = (
                files[_MANIFEST].replace(b"@ACONSOLE@", address.encode())
                .replace(b"@LOCALHOST@", f"http://localhost:{urlsplit(address).port}".encode()))
            digest = hashlib.sha256(b"\0".join(files.values())).hexdigest()[:10]
            files[_MANIFEST] = files[_MANIFEST].replace(b"@BUILD@", digest.encode())
            self._folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            for name, content in files.items():
                _write(self._folder / name, content)
        except OSError:
            return None
        return WebCompanion(folder=str(self._folder), version=digest)


def _write(path: Path, content: bytes) -> None:
    if path.is_file() and path.read_bytes() == content:
        return
    fresh = path.with_suffix(".new")
    _ = fresh.write_bytes(content)
    _ = fresh.replace(path)
