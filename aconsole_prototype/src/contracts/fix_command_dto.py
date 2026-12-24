"""Browser commands of a batch of fixes, its events, the models of a CLI and the preview."""

from __future__ import annotations

import msgspec

from contracts.finding_fix_dto import FixChoice, FixTarget


class FixBatchParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """An empty ``batch_id`` lists the batches, newest first."""

    batch_id: str = ""
    offset: int = 0
    limit: int = 50
    states: tuple[str, ...] = ()
    """Only fixes in these states on the page; the counts stay those of the whole batch."""


class FixEventsParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    fix_id: str
    attempt_id: str = ""
    """Empty: the newest attempt of the fix."""
    after: int = 0
    limit: int = 200


class FixControlParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """``action``: pause, resume, stop (of ``batch_id``), retry (of ``fix_id``, optionally with
    another profile and model) or recheck (of an applied ``fix_id``)."""

    action: str
    batch_id: str = ""
    fix_id: str = ""
    profile_id: str | None = None
    model: str | None = None


class FixProfilesParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    pass


class FixModelsParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    profile_id: str
    refresh: bool = False


class FixPreviewParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    session_id: str | None = None
    findings: tuple[FixTarget, ...] = ()
    choice: FixChoice | None = None


class FixSettingsParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Without ``model_parallel`` the settings are only read."""

    model_parallel: int | None = None
