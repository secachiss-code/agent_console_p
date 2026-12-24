"""Decide what a file is for: source, tests, CI/CD, docs, configuration and so on.

Order of precedence: a person's override for the project, then the folders the
test tool is configured with, then naming conventions of paths and folders.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath

from domain.analysis.code_facts_dto import NO_HINTS, RoleHints, Verdict

_TEST_DIRS = frozenset({"tests", "test", "__tests__", "spec", "specs", "e2e", "testing",
                        "fixtures", "__fixtures__", "__mocks__", "testdata", "test-data"})
_TEST_NAME = re.compile(
    r"^(test_.+\.py|.+_test\.(py|go|rs)|.+\.(test|spec|e2e)\.[a-z]+|conftest\.py"
    + r"|.+Tests?\.cs|setupTests\.[jt]s|vitest\.config\..+|playwright\.config\..+"
    + r"|jest\.config\..+|pytest\.ini|tox\.ini|noxfile\.py)$")
_CI_DIRS = (".github/workflows/", ".gitlab/", ".circleci/", ".buildkite/", ".woodpecker/",
            ".aconsole/ci", "ci/", ".ci/")
_CI_NAMES = frozenset({".gitlab-ci.yml", "Jenkinsfile", "azure-pipelines.yml", ".travis.yml",
                       "bitbucket-pipelines.yml", ".drone.yml", "appveyor.yml",
                       ".pre-commit-config.yaml", "Dockerfile", "Containerfile",
                       "docker-compose.yml", "compose.yaml", "Makefile", "justfile",
                       "Justfile", "noxfile.py"})
_CI_SCRIPT = re.compile(r"^scripts/(ci|build|release|deploy|check)[^/]*$")
_DOC_SUFFIXES = frozenset({".md", ".rst", ".txt", ".adoc"})
_DOC_DIRS = frozenset({"docs", "doc", "documentation"})
_CONFIG_SUFFIXES = frozenset({".toml", ".ini", ".cfg", ".yaml", ".yml", ".json", ".xml"})
_DEPENDENCY_NAMES = frozenset({"package-lock.json", "pnpm-lock.yaml", "yarn.lock", "uv.lock",
                               "poetry.lock", "Cargo.lock", "Pipfile.lock", "go.sum",
                               "requirements.txt", "packages.lock.json"})
_DEPENDENCY_DIRS = frozenset({"vendor", "third_party", "node_modules", "site-packages"})
_GENERATED = re.compile(r"(\.min\.[a-z]+|_pb2\.pyi?|\.g\.cs|\.designer\.cs|\.generated\.[a-z]+"
                        + r"|\.d\.ts)$", re.IGNORECASE)
_GENERATED_DIRS = frozenset({"generated", "__generated__", "gen"})


def classify_role(path: str, hints: RoleHints = NO_HINTS) -> Verdict:
    """Return the role of the project-relative POSIX ``path`` and why."""
    override = _override(path, hints.overrides)
    if override is not None:
        return override
    for root in hints.test_roots:
        if _under(path, root):
            return Verdict("test", "tool", f"testpaths: {root}")
    return _convention(path)


def _override(path: str, overrides: tuple[tuple[str, str], ...]) -> Verdict | None:
    best: tuple[str, str] | None = None
    for pattern, role in overrides:
        if (pattern == path or (pattern.endswith("/") and path.startswith(pattern))) \
                and (best is None or len(pattern) > len(best[0])):
            best = (pattern, role)
    return None if best is None else Verdict(best[1], "override", best[0])


def _under(path: str, root: str) -> bool:
    root = root.strip("/")
    return bool(root) and (path == root or path.startswith(root + "/"))


def _convention(path: str) -> Verdict:
    pure = PurePosixPath(path)
    name, folders = pure.name, pure.parts[:-1]
    lowered = {part.lower() for part in folders}
    if lowered & _DEPENDENCY_DIRS or name in _DEPENDENCY_NAMES:
        return Verdict("dependency", "name", name if name in _DEPENDENCY_NAMES else "vendor")
    if _GENERATED.search(name) or lowered & _GENERATED_DIRS:
        return Verdict("generated", "name", "generated name or folder")
    if any(path.startswith(prefix) for prefix in _CI_DIRS) or name in _CI_NAMES \
            or _CI_SCRIPT.match(path):
        return Verdict("ci", "path", _first(path, _CI_DIRS) or name)
    if _TEST_NAME.match(name):
        return Verdict("test", "name", name)
    test_dir = next((part for part in folders if part.lower() in _TEST_DIRS), None)
    if test_dir is not None:
        return Verdict("test", "folder", f"{test_dir}/")
    suffix = pure.suffix.lower()
    if suffix in _DOC_SUFFIXES or lowered & _DOC_DIRS:
        return Verdict("docs", "extension" if suffix in _DOC_SUFFIXES else "folder", suffix)
    if suffix in _CONFIG_SUFFIXES or name.startswith("."):
        return Verdict("config", "extension", suffix or name)
    if suffix in {".tsv", ".csv", ".svg"}:
        return Verdict("other", "extension", suffix)
    return Verdict("source", "default", "")


def _first(path: str, prefixes: tuple[str, ...]) -> str:
    return next((prefix for prefix in prefixes if path.startswith(prefix)), "")
