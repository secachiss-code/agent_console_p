"""Find the language of a file by its extension, a known name, or the shebang line."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

from domain.analysis.code_facts_dto import Verdict
from infrastructure.index.file_scanner import TEXT_LANGUAGES

PARSED: dict[str, str] = {".py": "python", ".rs": "rust", ".ts": "typescript",
                          ".tsx": "typescript", ".cs": "csharp"}
KNOWN_NAMES: dict[str, str] = {
    "Dockerfile": "dockerfile", "Containerfile": "dockerfile", "Makefile": "make",
    "GNUmakefile": "make", "justfile": "just", "Justfile": "just", "Jenkinsfile": "groovy",
    "CMakeLists.txt": "cmake", "Gemfile": "ruby", "Rakefile": "ruby", "Vagrantfile": "ruby",
    "BUILD": "starlark", "WORKSPACE": "starlark", ".gitignore": "config",
    ".editorconfig": "config", ".gitattributes": "config",
}
_SHEBANG = re.compile(rb"^#!\s*(?:\S*/)?(?:env\s+(?:-\S+\s+)*)?([a-z]+)")
_INTERPRETERS = {"python": "python", "bash": "shell", "sh": "shell", "zsh": "shell",
                 "dash": "shell", "node": "javascript", "deno": "typescript", "bun": "typescript",
                 "ruby": "ruby", "perl": "perl", "pwsh": "powershell", "lua": "lua"}


def detect_language(path: str, head: bytes = b"") -> Verdict:
    """``head`` is the start of the file; it decides only when the name does not."""
    pure = PurePosixPath(path)
    if pure.suffix in PARSED:
        return Verdict(PARSED[pure.suffix], "extension", pure.suffix)
    if pure.name in KNOWN_NAMES:
        return Verdict(KNOWN_NAMES[pure.name], "name", pure.name)
    found = TEXT_LANGUAGES.get(pure.suffix.lower())
    if found:
        return Verdict(found, "extension", pure.suffix.lower())
    shebang = _SHEBANG.match(head[:200])
    if shebang is not None:
        tool = shebang.group(1).decode()
        if tool in _INTERPRETERS:
            return Verdict(_INTERPRETERS[tool], "shebang", head.split(b"\n", 1)[0].decode(
                "utf-8", "replace")[:80])
    return Verdict("", "unknown")


def known_name(name: str) -> bool:
    return name in KNOWN_NAMES
