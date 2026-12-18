"""Batches of fixes, events of one attempt, CLI models and the preview of a start."""

from __future__ import annotations

import msgspec

from contracts.finding_fix_dto import FixChoice, FixItem


class FixBatch(msgspec.Struct, frozen=True, kw_only=True):
    """One start of «Исправить»: its scope is fixed when it starts and never grows."""

    batch_id: str
    title: str
    created_at_ms: int
    method: str
    profile_id: str = ""
    model: str = ""
    apply: str = "review_model"
    total: int = 0
    session_id: str = ""
    request_id: str = ""
    paused: bool = False
    stopped: bool = False
    finished_at_ms: int = 0
    scope: str = ""
    """The filter or group the findings were chosen by, in words."""


class FixTokens(msgspec.Struct, frozen=True, kw_only=True):
    """``coverage``: canonical (every model run read from the provider's log), partial, cli
    (only the CLI's own totals), none (no model ran)."""

    fresh_in: int = 0
    cache_read: int = 0
    cache_write: int = 0
    output: int = 0
    cost_usd: float = 0.0
    requests: int = 0
    runs: int = 0
    canonical_runs: int = 0
    coverage: str = "none"


class FixBatchView(msgspec.Struct, frozen=True, kw_only=True):
    batch: FixBatch
    state: str
    """running, paused, review (only decisions left), done or stopped."""
    counts: dict[str, int]
    processed: int
    """Fixes that reached an end or a decision; the batch's total never changes."""
    confirmed: int
    current: FixItem | None = None
    items: tuple[FixItem, ...] = ()
    next_offset: int | None = None
    tokens: FixTokens = msgspec.field(default_factory=FixTokens)


class FixBatches(msgspec.Struct, frozen=True, kw_only=True):
    items: tuple[FixBatchView, ...]
    busy_profiles: tuple[str, ...] = ()
    """CLI profiles an agent of a fix works with now: their sessions are frozen."""


class FixEvent(msgspec.Struct, frozen=True, kw_only=True):
    """``kind``: stage, activity, out, err, state, exit, note."""

    seq: int
    at_ms: int
    kind: str
    text: str
    stage: str = ""


class FixEventsPage(msgspec.Struct, frozen=True, kw_only=True):
    attempt_id: str
    items: tuple[FixEvent, ...]
    next_seq: int
    more: bool = False
    truncated: bool = False
    """The log reached its limit; later output was not kept."""
    running: bool = False


class FixProfile(msgspec.Struct, frozen=True, kw_only=True):
    profile_id: str
    kind: str
    """claude, codex, opencode, or empty when the CLI is not one of them."""
    found: bool
    """The executable exists."""


class FixProfiles(msgspec.Struct, frozen=True, kw_only=True):
    items: tuple[FixProfile, ...]


class FixModel(msgspec.Struct, frozen=True, kw_only=True):
    model_id: str
    title: str = ""
    provider: str = ""
    default: bool = False


class FixModels(msgspec.Struct, frozen=True, kw_only=True):
    """``state``: ok, empty, no_cli, no_provider, unavailable, aliases (names the CLI accepts,
    not a list of what the account can use)."""

    profile_id: str
    kind: str
    state: str
    items: tuple[FixModel, ...] = ()
    reason: str = ""
    fetched_at_ms: int = 0


class FixPreview(msgspec.Struct, frozen=True, kw_only=True):
    total: int
    """Findings the filter chooses now."""
    queueable: int
    """Of them, the ones a start would take: within the limit and not already waiting."""
    duplicates: int
    limit: int
    over_limit: bool
    auto: bool
    """Some check of the chosen findings fixes on its own."""
    version: str
    """Changes when the chosen findings do."""
    choice: FixChoice | None = None


class FixSettings(msgspec.Struct, frozen=True, kw_only=True):
    """``model_parallel``: CLI agents fixing at once, for the whole application; safe fixes
    of the analyzers spend no limits and run up to ``auto_extra`` more beside them."""

    model_parallel: int
    model_max: int
    auto_extra: int
