"""Receipt returned by the durable step writer."""

from dataclasses import dataclass

from domain.enums.domain_enums import L2StepCursor


@dataclass(frozen=True, slots=True)
class StepReceipt:
    """The committed block pointer returned for one request id."""

    attempt_id: str
    request_id: str
    seq: int
    step: L2StepCursor
    block_id: str
    block_hash: str
    receipt_hash: str | None
    cursor: L2StepCursor | None
    replayed: bool = False

    @property
    def created(self) -> bool:
        """True only for the first commit of this request id."""
        return not self.replayed
