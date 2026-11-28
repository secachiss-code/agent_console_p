"""Consume one confirm token for a confirmed session and the action digest.

The binding and the TTL are checked before ``consume_once``. A foreign
session, a different digest, or an expired token raises
``CONFIRM_TOKEN_INVALID`` and does not call the update. Two callers that
both pass that check share one conditional update: only the call that
changes the row succeeds. S09 runs this before restoring a checkpoint.
"""

from __future__ import annotations

from typing import Literal, NoReturn, final

from application.interfaces.outbound.confirm_token_protocol import (
    ConfirmedSession,
    ConsumedConfirmation,
    IConfirmTokenStore,
    StoredConfirmToken,
    WallClock,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

type _Reason = Literal["missing", "digest", "session", "expired", "reused", "binding"]

_EXPIRED_HINT = "Request a new preview and confirm the action within 120 seconds"
_MESSAGES: dict[_Reason, str] = {
    "missing": "Confirmation token is not recorded",
    "digest": "Confirmation token does not match the action",
    "session": "Confirmation token does not match the session",
    "expired": "Confirmation token has expired",
    "reused": "Confirmation token was already used",
    "binding": "Confirmation token binding changed before it was consumed",
}


@final
class ConsumeConfirmToken:
    """Check the stored binding, then consume it once."""

    def __init__(self, tokens: IConfirmTokenStore, clock: WallClock) -> None:
        self._tokens = tokens
        self._clock = clock

    def execute(
        self,
        session: ConfirmedSession,
        token_id: str,
        action_digest: str,
    ) -> ConsumedConfirmation:
        """Consume ``token_id`` for this session and the actual action digest."""
        record = _require_open(
            self._tokens.load(token_id),
            session.session_id,
            action_digest,
            self._clock.epoch_ms(),
        )
        consumed_at = self._tokens.consume_once(
            token_id,
            action_digest,
            session.session_id,
            record.expires_at,
        )
        if consumed_at is None:
            _reject_lost(self._tokens.load(token_id), self._clock.epoch_ms())
        return ConsumedConfirmation(
            token_id=token_id,
            session_id=session.session_id,
            action_digest=action_digest,
            consumed_at=consumed_at,
        )


def _require_open(
    record: StoredConfirmToken | None,
    session_id: str,
    action_digest: str,
    now_ms: int,
) -> StoredConfirmToken:
    if record is None:
        _reject("missing")
    if record.action_digest != action_digest:
        _reject("digest")
    if record.session_id != session_id:
        _reject("session")
    if record.expires_at <= now_ms:
        _reject("expired")
    if record.consumed_at is not None:
        _reject("reused")
    return record


def _reject_lost(record: StoredConfirmToken | None, now_ms: int) -> NoReturn:
    if record is not None and record.consumed_at is not None:
        _reject("reused")
    if record is not None and record.expires_at <= now_ms:
        _reject("expired")
    _reject("binding")


def _reject(reason: _Reason) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.CONFIRM_TOKEN_INVALID,
        category=ErrorCategory.SECURITY,
        message=_MESSAGES[reason],
        hint=_EXPIRED_HINT if reason == "expired" else None,
        details={"reason": reason},
    )
