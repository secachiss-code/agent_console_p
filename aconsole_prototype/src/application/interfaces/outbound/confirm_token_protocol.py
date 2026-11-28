"""Persist port for a one-shot confirm token.

D07 stores approvals and session rules. It does not store a consumption
mark, and revision 0005 stays reserved for the index schema. The store
inserts the binding into ``confirm_tokens``. ``consume_once`` is the only
write that sets ``consumed_at``. S09 calls ``ConsumeConfirmToken.execute``
before restoring a checkpoint; that call reaches ``consume_once`` only
after the binding and the TTL match.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, final


class WallClock(Protocol):
    """Controlled wall time in UTC epoch milliseconds. Callers share one clock."""

    def epoch_ms(self) -> int: ...


class ConfirmedSession(Protocol):
    """Session the caller already authenticated. The token must name this id."""

    @property
    def session_id(self) -> str: ...


@final
@dataclass(frozen=True, slots=True)
class StoredConfirmToken:
    """Binding stored for one token. ``consumed_at`` is empty until one consume."""

    token_id: str
    session_id: str
    action_digest: str
    expires_at: int
    consumed_at: int | None


@final
@dataclass(frozen=True, slots=True)
class ConsumedConfirmation:
    """The one successful consume. ``consumed_at`` is the value written."""

    token_id: str
    session_id: str
    action_digest: str
    consumed_at: int


class IConfirmTokenStore(Protocol):
    """Load a token, or consume it in one conditional update."""

    def load(self, token_id: str) -> StoredConfirmToken | None:
        """Return the stored binding. This read does not consume the token."""
        ...

    def consume_once(
        self,
        token_id: str,
        action_digest: str,
        session_id: str,
        expires_at: int,
    ) -> int | None:
        """Set ``consumed_at`` when the binding is still open and unexpired.

        One changed row returns the written timestamp. Zero changed rows
        return ``None`` and leave the stored row untouched.
        """
        ...
