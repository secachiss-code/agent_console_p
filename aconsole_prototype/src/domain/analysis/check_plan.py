"""The wanted reports of one inventory, ready to be taken in batches."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from itertools import islice
from typing import final

from domain.analysis.analysis_dto import FileRecord, Target
from domain.analysis.analysis_enums import TargetState

type CheckKey = tuple[str, str]


@final
class CheckPlan:
    """Finishing a batch changes only its own targets, so a plan serves a whole revision."""

    def __init__(
        self, targets: Iterable[Target] = (),
        inputs: Mapping[CheckKey, tuple[FileRecord, ...]] | None = None,
    ) -> None:
        self.inputs = inputs or {}
        self._targets: dict[CheckKey, dict[str, Target]] = {}
        self._pending: dict[CheckKey, dict[str, None]] = {}
        for target in targets:
            self._put(target)

    def waiting(self, key: CheckKey, limit: int | None = None) -> list[Target]:
        """The first targets of a check that still need a result."""
        targets = self._targets.get(key, {})
        return [targets[scope] for scope in islice(self._pending.get(key, ()), limit)]

    def every(self, key: CheckKey) -> list[Target]:
        return list(self._targets.get(key, {}).values())

    def finish(self, targets: Iterable[Target], state: TargetState, run_id: str) -> None:
        """Record a result. A target that wants other inputs by now keeps waiting."""
        for target in targets:
            key = (target.extension_id, target.check_id)
            current = self._targets.get(key, {}).get(target.scope)
            if current is not None and current.input_key == target.input_key:
                self._put(replace(current, state=state, run_id=run_id))

    def retry(self, key: CheckKey) -> None:
        for target in self.every(key):
            if target.state is TargetState.FAILED:
                self._put(replace(target, state=TargetState.PENDING))

    def _put(self, target: Target) -> None:
        key = (target.extension_id, target.check_id)
        self._targets.setdefault(key, {})[target.scope] = target
        pending = self._pending.setdefault(key, {})
        if target.state is TargetState.PENDING:
            pending[target.scope] = None
        else:
            _ = pending.pop(target.scope, None)
