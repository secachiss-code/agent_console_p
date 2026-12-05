"""Restore an L2 attempt chain and append one block idempotently.

``read_attempt`` rebuilds a :class:`NodeAttempt` from its ``node_attempts``
row and every ``node_step_blocks`` row of that attempt, ordered by ``seq``.
The cursor is not stored: it is derived from the committed blocks through
``NodeAttempt.get_cursor``, so a restart cannot serve a stale cursor. A gap or
a duplicated sequence makes the stored chain inconsistent and raises
``sqlite3.IntegrityError`` instead of guessing a cursor.

``append_step`` writes one block and the request replay row in the same
transaction. The replay key is ``(attempt.append_step, attempt_id,
request_id)`` and its outcome is the committed :class:`StepReceipt`; a repeat
with the same digest returns that receipt without adding a block, while a
different digest under the same request id is refused. Blocks are always
bound to one attempt, so chains of two attempts never mix.
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass, replace
from typing import NoReturn, TypeGuard, cast, final

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.entities.node_attempt import NodeAttempt
from domain.entities.state_block import StateBlock
from domain.enums.domain_enums import AttemptStatus, L2StepCursor
from infrastructure.persistence.plan_validation import now_ms
from infrastructure.persistence.replay_store import (
    ReplayRecord,
    insert_replay,
    load_replay,
)
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_OPERATION = "attempt.append_step"

_ATTEMPT_COLUMNS = (
    "attempt_id",
    "node_id",
    "attempt_no",
    "base_oid",
    "contract_sha256",
    "status",
)

_SELECT_ATTEMPT = " ".join(
    (
        f"SELECT {', '.join(_ATTEMPT_COLUMNS)} FROM node_attempts",
        "WHERE attempt_id = ?",
    )
)

_SELECT_BLOCKS = " ".join(
    (
        "SELECT block_id, attempt_id, seq, step, prev_block_hash,",
        "contract_sha256, delta_sha256, receipt_id",
        "FROM node_step_blocks WHERE attempt_id = ? ORDER BY seq ASC",
    )
)

_INSERT_BLOCK = " ".join(
    (
        "INSERT INTO node_step_blocks (",
        "block_id, attempt_id, seq, step, prev_block_hash,",
        "contract_sha256, delta_sha256, receipt_id, diff_stat,",
        "created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?)",
    )
)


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


def read_attempt(
    conn: sqlite3.Connection,
    attempt_id: str,
) -> NodeAttempt | None:
    """Load one attempt with its blocks in sequence and a derived cursor."""
    key = _argument_text(attempt_id, "attempt_id")
    row = _one(conn, _SELECT_ATTEMPT, (key,))
    if row is None:
        return None
    blocks = _load_blocks(conn, key)
    return _assemble_attempt(row, blocks)


def load_step_replay(
    conn: sqlite3.Connection,
    attempt_id: str,
    request_id: str,
) -> ReplayRecord | None:
    """Return the durable request row for one L2 submission, if present."""
    key = _argument_text(attempt_id, "attempt_id")
    request = _argument_text(request_id, "request_id")
    return load_replay(conn, _OPERATION, _scope_key(key), request)


def find_step_by_request(
    conn: sqlite3.Connection,
    attempt_id: str,
    request_id: str,
) -> StepReceipt | None:
    """Return the committed receipt for ``request_id`` as a replay."""
    record = load_step_replay(conn, attempt_id, request_id)
    if record is None:
        return None
    return replace(decode_receipt(record), replayed=True)


def append_step(
    conn: sqlite3.Connection,
    attempt_id: str,
    request_id: str,
    digest: str,
    block: StateBlock,
) -> StepReceipt:
    """Append one ordered block and store its request digest and receipt.

    The replay lookup runs before block validation, so an identical retry
    after a restart returns the first receipt even though the cursor has
    already moved past that step. A new request is committed together with
    its replay row; any failure rolls both back. The caller's transaction is
    reused when one is open, otherwise this call owns ``BEGIN IMMEDIATE`` and
    ``COMMIT``.
    """
    key = _argument_text(attempt_id, "attempt_id")
    request = _argument_text(request_id, "request_id")
    request_digest = _argument_text(digest, "digest")
    _ = _required_block(block)
    owned = not conn.in_transaction
    if owned:
        conn.execute("BEGIN IMMEDIATE").close()
    try:
        receipt = _append_or_replay(conn, key, request, request_digest, block)
    except BaseException:
        if owned and conn.in_transaction:
            conn.execute("ROLLBACK").close()
        raise
    if owned:
        try:
            conn.execute("COMMIT").close()
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK").close()
            raise
    return receipt


def _append_or_replay(
    conn: sqlite3.Connection,
    attempt_id: str,
    request_id: str,
    digest: str,
    block: StateBlock,
) -> StepReceipt:
    record = load_replay(conn, _OPERATION, _scope_key(attempt_id), request_id)
    if record is not None:
        if record.request_digest != digest:
            request_conflict(request_id)
        return replace(decode_receipt(record), replayed=True)

    attempt = read_attempt(conn, attempt_id)
    if attempt is None:
        _attempt_missing(attempt_id)
    _require_next_block(attempt, block)
    block_id = _block_id(attempt_id, block.seq)
    attempt.blocks.append(block)
    cursor = attempt.get_cursor()
    stamp = now_ms()
    _insert_block(conn, block_id, attempt_id, block, stamp)
    receipt = StepReceipt(
        attempt_id=attempt_id,
        request_id=request_id,
        seq=block.seq,
        step=block.step,
        block_id=block_id,
        block_hash=block.block_hash(),
        receipt_hash=block.receipt_hash,
        cursor=cursor,
    )
    insert_replay(
        conn,
        _OPERATION,
        _scope_key(attempt_id),
        request_id,
        digest,
        encode_receipt(receipt),
        stamp,
    )
    return receipt


def _load_blocks(
    conn: sqlite3.Connection,
    attempt_id: str,
) -> list[StateBlock]:
    cursor = conn.execute(_SELECT_BLOCKS, (attempt_id,))
    try:
        raw_rows: object = cursor.fetchall()
    finally:
        cursor.close()
    if not _is_rows(raw_rows):
        raise sqlite3.IntegrityError("node_step_blocks rows are not a tuple sequence")
    blocks = [_row_to_block(row, attempt_id) for row in raw_rows]
    blocks.sort(key=lambda item: item.seq)
    for expected, block in enumerate(blocks, start=1):
        if block.seq != expected:
            raise sqlite3.IntegrityError(
                f"attempt '{attempt_id}' chain: expected seq {expected}, found {block.seq}",
            )
    return blocks


def _assemble_attempt(
    row: tuple[object, ...],
    blocks: list[StateBlock],
) -> NodeAttempt:
    if len(row) != len(_ATTEMPT_COLUMNS):
        shape = f"{len(row)} columns, expected {len(_ATTEMPT_COLUMNS)}"
        raise sqlite3.IntegrityError(f"node_attempts row has an unexpected shape ({shape})")
    attempt = NodeAttempt(
        attempt_id=_required_text(row[0], "attempt_id"),
        node_id=_required_text(row[1], "node_id"),
        attempt_no=_required_integer(row[2], "attempt_no"),
        base_oid=_required_text(row[3], "base_oid"),
        contract_sha256=_required_text(row[4], "contract_sha256"),
        status=_attempt_status(row[5]),
        blocks=blocks,
    )
    return attempt


def _row_to_block(row: tuple[object, ...], attempt_id: str) -> StateBlock:
    if len(row) != 8:
        shape = f"{len(row)} columns, expected 8"
        raise sqlite3.IntegrityError(f"node_step_blocks row has an unexpected shape ({shape})")
    stored_attempt = _required_text(row[1], "attempt_id")
    if stored_attempt != attempt_id:
        raise sqlite3.IntegrityError(
            f"node_step_blocks row belongs to attempt '{stored_attempt}', not '{attempt_id}'",
        )
    return StateBlock(
        seq=_required_integer(row[2], "seq"),
        step=_step(row[3]),
        prev_block_hash=_required_text(row[4], "prev_block_hash"),
        contract_sha256=_required_text(row[5], "contract_sha256"),
        delta_sha256=_required_text(row[6], "delta_sha256"),
        receipt_hash=_optional_text(row[7], "receipt_id"),
    )


def _require_next_block(attempt: NodeAttempt, block: StateBlock) -> None:
    expected = attempt.get_cursor()
    if expected is None:
        _block_out_of_order(attempt.attempt_id, "the attempt cursor is closed", block)
    if expected != block.step:
        _block_out_of_order(
            attempt.attempt_id,
            f"expected step '{expected.value}'",
            block,
        )
    expected_seq = len(attempt.blocks) + 1
    if block.seq != expected_seq:
        _block_out_of_order(
            attempt.attempt_id,
            f"expected seq {expected_seq}",
            block,
        )
    previous = attempt.blocks[-1].block_hash() if attempt.blocks else attempt.base_oid
    if block.prev_block_hash != previous:
        _block_out_of_order(
            attempt.attempt_id,
            "prev_block_hash does not extend the stored chain",
            block,
        )
    if block.contract_sha256 != attempt.contract_sha256:
        _block_out_of_order(
            attempt.attempt_id,
            "contract_sha256 does not belong to this attempt",
            block,
        )


def _insert_block(
    conn: sqlite3.Connection,
    block_id: str,
    attempt_id: str,
    block: StateBlock,
    stamp: int,
) -> None:
    cursor = conn.execute(
        _INSERT_BLOCK,
        (
            block_id,
            attempt_id,
            block.seq,
            block.step.value,
            block.prev_block_hash,
            block.contract_sha256,
            block.delta_sha256,
            block.receipt_hash,
            stamp,
        ),
    )
    cursor.close()


def encode_receipt(receipt: StepReceipt) -> str:
    """Render one step receipt as canonical JSON UTF-8."""
    payload: dict[str, JsonValue] = {
        "attempt_id": receipt.attempt_id,
        "request_id": receipt.request_id,
        "seq": receipt.seq,
        "step": receipt.step.value,
        "block_id": receipt.block_id,
        "block_hash": receipt.block_hash,
        "receipt_hash": receipt.receipt_hash,
        "cursor": None if receipt.cursor is None else receipt.cursor.value,
    }
    return JsonSerializer.dumps(payload)


def decode_receipt(record: ReplayRecord) -> StepReceipt:
    """Parse and validate one stored step receipt."""
    raw = JsonSerializer.loads(record.outcome_json)
    if not isinstance(raw, dict):
        _bad_receipt()
    attempt_id = raw.get("attempt_id")
    request_id = raw.get("request_id")
    seq = raw.get("seq")
    step = raw.get("step")
    block_id = raw.get("block_id")
    block_hash = raw.get("block_hash")
    receipt_hash = raw.get("receipt_hash")
    cursor = raw.get("cursor")
    if not isinstance(attempt_id, str) or not attempt_id:
        _bad_receipt()
    if not isinstance(request_id, str) or not request_id:
        _bad_receipt()
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
        _bad_receipt()
    if not isinstance(step, str):
        _bad_receipt()
    if not isinstance(block_id, str) or not block_id:
        _bad_receipt()
    if not isinstance(block_hash, str) or not block_hash:
        _bad_receipt()
    if receipt_hash is not None and not isinstance(receipt_hash, str):
        _bad_receipt()
    if cursor is not None and not isinstance(cursor, str):
        _bad_receipt()
    return StepReceipt(
        attempt_id=attempt_id,
        request_id=request_id,
        seq=seq,
        step=_step(step),
        block_id=block_id,
        block_hash=block_hash,
        receipt_hash=receipt_hash,
        cursor=None if cursor is None else _step(cursor),
    )


def _scope_key(attempt_id: str) -> str:
    payload: list[JsonValue] = [attempt_id]
    return JsonSerializer.dumps(payload)


def _block_id(attempt_id: str, seq: int) -> str:
    raw = f"{attempt_id}:{seq}".encode()
    return "blk_" + hashlib.sha256(raw).hexdigest()[:32]


def request_conflict(request_id: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"request '{request_id}' was already used with a different payload",
        hint="Resend the original digest for this request id",
        details={"check": "request_digest", "request_id": request_id},
    )


def _attempt_missing(attempt_id: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"attempt '{attempt_id}' was not found",
        details={"check": "attempt_id", "attempt_id": attempt_id},
    )


def _block_out_of_order(
    attempt_id: str,
    problem: str,
    block: StateBlock,
) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.NODE_TRANSITION_INVALID,
        category=ErrorCategory.DOMAIN,
        message=f"Attempt '{attempt_id}' block seq {block.seq}: {problem}",
        hint="Follow the cursor and extend the previous block hash",
        details={
            "check": "attempt_chain",
            "attempt_id": attempt_id,
            "seq": block.seq,
            "step": block.step.value,
        },
    )


def _bad_receipt() -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message="step replay outcome is not readable",
        hint="Repair the operation_replays outcome_json row",
        details={"check": "replay_outcome"},
    )


def _required_block(block: object) -> StateBlock:
    if not isinstance(block, StateBlock):
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message="block must be a StateBlock",
        )
    return block


def _one(
    conn: sqlite3.Connection,
    sql: str,
    parameters: tuple[object, ...],
) -> tuple[object, ...] | None:
    cursor = conn.execute(sql, parameters)
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if raw is None:
        return None
    if not _is_row(raw):
        raise sqlite3.IntegrityError("attempt row is not a tuple")
    return raw


def _argument_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"{field} must be a non-empty string",
        )
    return value


def _required_text(value: object, column: str) -> str:
    if not isinstance(value, str) or not value:
        raise sqlite3.IntegrityError(f"attempt chain.{column} must be non-empty text")
    return value


def _optional_text(value: object, column: str) -> str | None:
    if value is None:
        return None
    return _required_text(value, column)


def _required_integer(value: object, column: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise sqlite3.IntegrityError(f"attempt chain.{column} must be an integer")
    return value


def _attempt_status(value: object) -> AttemptStatus:
    text = _required_text(value, "status")
    try:
        return AttemptStatus(text)
    except ValueError:
        raise sqlite3.IntegrityError(
            f"attempt chain.status has unknown value {text!r}",
        ) from None


def _step(value: object) -> L2StepCursor:
    text = _required_text(value, "step")
    try:
        return L2StepCursor(text)
    except ValueError:
        raise sqlite3.IntegrityError(
            f"attempt chain.step has unknown value {text!r}",
        ) from None


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _is_rows(value: object) -> TypeGuard[list[tuple[object, ...]]]:
    if not isinstance(value, list):
        return False
    for item in cast(list[object], value):
        if not isinstance(item, tuple):
            return False
    return True


@final
class AttemptRepository:
    """A D20 facade for direct callers and the serialized project writer."""

    def read(self, conn: sqlite3.Connection, attempt_id: str) -> NodeAttempt | None:
        return read_attempt(conn, attempt_id)

    def find_by_request(
        self,
        conn: sqlite3.Connection,
        attempt_id: str,
        request_id: str,
    ) -> StepReceipt | None:
        return find_step_by_request(conn, attempt_id, request_id)

    def append(
        self,
        conn: sqlite3.Connection,
        attempt_id: str,
        request_id: str,
        digest: str,
        block: StateBlock,
    ) -> StepReceipt:
        return append_step(conn, attempt_id, request_id, digest, block)

    async def read_async(
        self,
        writer: SqliteWriterThread,
        attempt_id: str,
    ) -> NodeAttempt | None:
        def operation(connection: sqlite3.Connection) -> NodeAttempt | None:
            return read_attempt(connection, attempt_id)

        return await writer.submit(operation)

    async def append_async(
        self,
        writer: SqliteWriterThread,
        attempt_id: str,
        request_id: str,
        digest: str,
        block: StateBlock,
    ) -> StepReceipt:
        def operation(connection: sqlite3.Connection) -> StepReceipt:
            return append_step(connection, attempt_id, request_id, digest, block)

        return await writer.submit(operation)

    async def find_by_request_async(
        self,
        writer: SqliteWriterThread,
        attempt_id: str,
        request_id: str,
    ) -> StepReceipt | None:
        def operation(connection: sqlite3.Connection) -> StepReceipt | None:
            return find_step_by_request(connection, attempt_id, request_id)

        return await writer.submit(operation)


__all__ = [
    "AttemptRepository",
    "StepReceipt",
    "append_step",
    "decode_receipt",
    "encode_receipt",
    "find_step_by_request",
    "load_step_replay",
    "read_attempt",
    "request_conflict",
]
