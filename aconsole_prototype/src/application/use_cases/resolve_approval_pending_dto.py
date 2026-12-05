"""One pending approval card indexed by session, tab, and upstream event."""

from __future__ import annotations

from dataclasses import dataclass

from application.use_cases.resolve_approval_enums import APPROVAL_HOLD_MS


@dataclass(frozen=True, slots=True)
class ApprovalPending:
    """The open card carrying the nonce, action digest, and 540 s deadline."""

    approval_id: str
    nonce: str
    project_id: str = ""
    session_id: str = ""
    tab_id: str = ""
    event_id: str = ""
    input_sha256: str = ""
    created_at_epoch_ms: int = 0
    hold_ms: int = APPROVAL_HOLD_MS
    fallback_to_native: bool = True
    digest: str = ""

    def __post_init__(self) -> None:
        if not self.input_sha256 and self.digest:
            object.__setattr__(self, "input_sha256", self.digest)
        elif self.input_sha256 and not self.digest:
            object.__setattr__(self, "digest", self.input_sha256)

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.session_id, self.tab_id, self.event_id or self.approval_id)

    @property
    def event_key(self) -> tuple[str, str, str]:
        return self.key

    @property
    def expires_at(self) -> int:
        return self.deadline_epoch_ms

    @property
    def deadline_epoch_ms(self) -> int:
        return self.created_at_epoch_ms + self.hold_ms

    @property
    def expires_at_epoch_ms(self) -> int:
        return self.deadline_epoch_ms

    def is_expired_at(self, now_ms: int) -> bool:
        return now_ms >= self.deadline_epoch_ms


__all__ = ["ApprovalPending"]
