"""Encode the text frames the WebSocket gateway writes."""

from __future__ import annotations

from collections.abc import Mapping

import msgspec

from contracts.snapshot_dto import EventDelta
from core.errors.error_code import ErrorCode
from presentation.transport.rpc_router import RpcReply


def encode_resync(reason: str, dropped: int) -> str:
    return _encode(
        {
            "jsonrpc": "2.0",
            "method": "events.resync",
            "params": {
                "code": int(ErrorCode.RESYNC_REQUIRED),
                "error": ErrorCode.RESYNC_REQUIRED.name,
                "reason": reason,
                "dropped_pty_frames": dropped,
            },
        },
    )


def encode_hello(project_id: str, epoch: str) -> str:
    return _encode(
        {
            "jsonrpc": "2.0",
            "method": "events.hello",
            "params": {"project_id": project_id, "epoch": epoch},
        },
    )


def encode_event(event: EventDelta) -> str:
    return _encode(
        {
            "jsonrpc": "2.0",
            "method": "events.delta",
            "params": {
                "seq": event.seq,
                "event_type": event.event_type,
                "body_json": event.body_json,
            },
        },
    )


def encode_notice(method: str) -> str:
    return _encode({"jsonrpc": "2.0", "method": method, "params": {}})


def encode_reply(reply: RpcReply) -> str:
    if reply.error is None:
        return _encode(
            {
                "jsonrpc": "2.0",
                "id": reply.request_id,
                "result": reply.result,
            },
        )
    error = reply.error
    return _encode(
        {
            "jsonrpc": "2.0",
            "id": reply.request_id,
            "error": {
                "code": int(error.code),
                "message": error.message,
                "data": {
                    "category": str(error.category),
                    "retryable": error.retryable,
                    "hint": error.hint,
                    "details": dict(error.details),
                },
            },
        },
    )


def encode_decode_error(code: ErrorCode, request_id: object) -> str:
    return _encode(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": int(code), "message": code.name},
        },
    )


def _encode(document: Mapping[str, object]) -> str:
    return msgspec.json.encode(document).decode("utf-8")
