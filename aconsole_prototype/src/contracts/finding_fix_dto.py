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
    check_id: str = ""
    search: str = ""
    role: str = ""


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
    apply: str = "review_model"
    """``review_model``: a safe fix of one file applies after its check, a model's change waits;
    ``auto_single``: every checked change of one file applies; ``always_review``: all wait."""
    request_id: str = ""
    """The same id twice starts one batch: a lost answer can be asked for again."""
    title: str = ""
    expected: int = 0
    """How many findings the preview showed; another count refuses the start."""
    expected_version: str = ""
    """The preview's ``version``: the same count with other findings refuses the start too."""


class FixRefParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    fix_id: str


class FixQueueParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """``action``: ``pause``, ``resume``, ``stop`` or ``retry`` (the failed ones again);
    ``batch_id`` limits the action to one batch."""

    action: str = ""
    limit: int = 200
    batch_id: str = ""


class FixVerify(msgspec.Struct, frozen=True, kw_only=True):
    """What the analyzer counted in the checked files before the change and on the copy."""

    rule_before: int
    rule_after: int
    errors_before: int
    errors_after: int
    confirmed: str = ""
    """After the change reached the project: ``yes``, ``no`` (still reported) or empty."""


class FixPrompt(msgspec.Struct, frozen=True, kw_only=True):
    """The text a model got: a stable start shared by the batch and the task of this fix."""

    stable_hash: str
    stable_bytes: int
    tail_hash: str
    tail_bytes: int
    policy: str = ""
    """How the project's caching policy reached the launch, in words."""
    local_hits: int = 0
    local_misses: int = 0


class FixItem(msgspec.Struct, frozen=True, kw_only=True):
    """``state``: queued, running, review, applied_pending_check, applied, applied_unconfirmed,
    failed, conflict, skipped, cancelled, discarded. A record of version 1 (before batches)
    that says ``applied`` was applied, but never confirmed by a new check."""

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
    record: int = 1
    batch_id: str = ""
    attempt: int = 1
    attempt_id: str = ""
    tried: tuple[str, ...] = ()
    """The ways really tried, in order: ``safe`` and ``model``; ``method`` is the chosen one."""
    apply: str = ""
    provider_session: str = ""
    """The id the CLI gave its own session; empty while unknown."""
    model_reported: str = ""
    """The model the CLI said it used; empty while unknown."""
    usage: str = ""
    """Where the tokens come from: ``canonical`` (the provider's log), ``cli`` (the CLI's own
    totals, preliminary) or empty (no model ran)."""
    tokens_write: int = 0
    exit_code: int | None = None
    events: int = 0
    """Events kept for this attempt; ``fix.events`` reads them."""
    check: FixVerify | None = None
    prompt: FixPrompt | None = None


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
    batch_id: str = ""
    """The batch the request started or found again."""
    duplicates: int = 0
    """Findings of the request already waiting in the queue."""


class FixDetail(msgspec.Struct, frozen=True, kw_only=True):
    item: FixItem
    diff: str
    answer: str = ""
    """The last words of the model, when a model made the fix."""
