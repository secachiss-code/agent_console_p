"""Resolve a project id to the ``state.db`` of its registered root."""

from __future__ import annotations

from collections.abc import Callable, Set
from pathlib import Path
from typing import Protocol

STATE_DB_NAME = "state.db"

type StatePathResolver = Callable[[str], Path | str]


class _AccessView(Protocol):
    @property
    def project_ids(self) -> Set[str]: ...


class _FoundProject(Protocol):
    @property
    def root_path(self) -> str: ...


class _ProjectFinder(Protocol):
    def find(self, access: _AccessView, project_id: str) -> _FoundProject: ...


def state_path_resolver(
    finder: _ProjectFinder,
    access: _AccessView,
) -> StatePathResolver:
    """Build a D23-backed resolver for the registry constructor.

    D23 returns the stored root after checking that ``access`` contains the
    project id. The canonical state database lives at ``root/state.db``.
    """

    def resolve(project_id: str) -> Path:
        found = finder.find(access, project_id)
        return Path(found.root_path) / STATE_DB_NAME

    return resolve
