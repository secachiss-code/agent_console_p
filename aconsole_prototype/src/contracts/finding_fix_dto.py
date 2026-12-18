"""Browser commands and answers of «Исправить»: one finding or a filtered list at a time."""

from __future__ import annotations

import msgspec


class FixTarget(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Names one current finding the way the findings list shows it."""

    extension_id: str
    check_id: str
    rule: str
    path: str
    line: int
    message: str
    severity: str = "warning"


class FixChoice(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """The filters of the list «Исправить выбранные» takes its findings from."""

    path: str = ""
    rule: str = ""
    severity: str = ""
    extension: str = ""
    since_start: bool = False


class FixStartParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """``method``: ``auto`` uses the extension's safe fix, ``model`` a CLI session, ``smart``
    the safe fix first and the model for the rest."""

    session_id: str | None = None
    findings: tuple[FixTarget, ...] = ()
    choice: FixChoice | None = None
    method: str = "smart"
    profile_id: str = ""
    model: str = ""
    limit: int = 500


class FixRefParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    fix_id: str


class FixQueueParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """``action``: ``pause``, ``resume``, ``stop`` or ``retry`` (the failed ones again)."""

    action: str = ""
    limit: int = 200


class FixItem(msgspec.Struct, frozen=True, kw_only=True):
    """``state``: queued, running, applied, review, failed, skipped, cancelled, discarded."""

    fix_id: str
    state: str
    method: str
    target: FixTarget
    profile_id: str = ""
    model: str = ""
    created_at_ms: int = 0
    finished_at_ms: int = 0
    step: str = ""
    """What the running fix does now, or how a finished one ended, in words."""
    stage: str = ""
    """The stage reached: check, safe, copy, model, verify, apply; a finished fix keeps the
    stage it ended at."""
    started_at_ms: int = 0
    stage_at_ms: int = 0
    """When the present stage began; zero once the fix ended."""
    stages: dict[str, int] = msgspec.field(default_factory=dict)
    """Milliseconds spent in every stage passed."""
    activity: tuple[str, ...] = ()
    """The last things the agent did, newest last, such as «читает a.py»."""
    reason: str = ""
    files: tuple[str, ...] = ()
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cached: int = 0
    cost_usd: float = 0.0
    verified: bool = False
    """The analyzer ran again on the changed copy and the finding was gone."""


class TrendPoint(msgspec.Struct, frozen=True, kw_only=True):
    """The findings of the project at one moment of fixing."""

    at_ms: int
    errors: int
    warnings: int


class FixQueue(msgspec.Struct, frozen=True, kw_only=True):
    """``state``: idle, running or paused; ``counts`` by item state over the whole history."""

    state: str
    counts: dict[str, int]
    items: tuple[FixItem, ...]
    total: int
    added: int = 0
    """How many fixes the request queued."""
    batch_total: int = 0
    """Fixes of the present batch: everything asked for since the queue was last empty."""
    batch_done: int = 0
    trend: tuple[TrendPoint, ...] = ()
    """Errors and warnings of the project, measured before and after fixes."""


class FixDetail(msgspec.Struct, frozen=True, kw_only=True):
    item: FixItem
    diff: str
    answer: str = ""
    """The last words of the model, when a model made the fix."""
