from __future__ import annotations

import hashlib
from dataclasses import dataclass

from domain.enums.domain_enums import L2StepCursor


@dataclass(frozen=True, slots=True)
class StateBlock:
    seq: int
    step: L2StepCursor
    prev_block_hash: str
    contract_sha256: str
    delta_sha256: str
    receipt_hash: str | None = None

    def block_hash(self) -> str:
        payload = (
            f"{self.seq}|{self.step.value}|{self.prev_block_hash}|"
            f"{self.contract_sha256}|{self.delta_sha256}|{self.receipt_hash or ''}"
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()
