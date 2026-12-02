"""Value types for the K09 provider message delta.

A provider message carries the cursor token assigned by its own provider, so
one delta is always scoped to one session and one provider. ``proposed_next``
is the position a consumer may acknowledge after it has delivered every
message in ``messages``. ``confirmed_cursor`` is the saved position observed at
read time; it does not move until an ACK succeeds.
"""

from __future__ import annotations

from dataclasses import dataclass

from application.use_cases.route_model_profile_dto import ProviderCursor


@dataclass(frozen=True, slots=True)
class ProviderMessage:
    """One ordered message read from a provider transcript."""

    message_id: str
    session_id: str
    provider_id: str
    role: str
    text: str
    cursor: str
    sequence: int = 0

    def __post_init__(self) -> None:
        if not self.message_id:
            raise ValueError("message_id must be a non-empty string")
        if not self.session_id:
            raise ValueError("session_id must be a non-empty string")
        if not self.provider_id:
            raise ValueError("provider_id must be a non-empty string")
        if not self.cursor:
            raise ValueError("cursor must be a non-empty string")
        if self.sequence < 0:
            raise ValueError("sequence must not be negative")

    @property
    def body(self) -> str:
        """Alias for the message text used by transcript readers."""
        return self.text


@dataclass(frozen=True, slots=True)
class ProviderDelta:
    """Ordered messages after one confirmed provider cursor."""

    session_id: str
    provider_id: str
    messages: tuple[ProviderMessage, ...] = ()
    proposed_next: ProviderCursor | None = None
    confirmed_cursor: ProviderCursor | None = None

    def __post_init__(self) -> None:
        messages = tuple(self.messages)
        object.__setattr__(self, "messages", messages)
        for message in messages:
            if message.session_id != self.session_id:
                raise ValueError("delta message belongs to another session")
            if message.provider_id != self.provider_id:
                raise ValueError("delta message belongs to another provider")
        for name, cursor in (
            ("proposed_next", self.proposed_next),
            ("confirmed_cursor", self.confirmed_cursor),
        ):
            if cursor is not None and cursor.provider_id != self.provider_id:
                raise ValueError(f"{name} belongs to another provider")

    @property
    def empty(self) -> bool:
        """Whether no message remains after the confirmed cursor."""
        return not self.messages

    @property
    def next_cursor(self) -> ProviderCursor | None:
        """Alias for ``proposed_next`` used by delivery callers."""
        return self.proposed_next

    @property
    def count(self) -> int:
        """Number of messages in this delta."""
        return len(self.messages)

    @property
    def last_message(self) -> ProviderMessage | None:
        """The final ordered message, or ``None`` for an empty delta."""
        return self.messages[-1] if self.messages else None


__all__ = ["ProviderDelta", "ProviderMessage"]
