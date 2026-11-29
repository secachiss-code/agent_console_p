import json
import math
from dataclasses import dataclass
from typing import Never, TypeGuard

import msgspec

from contracts.rpc_catalog import RpcCatalog
from core.errors.error_code import ErrorCode

MAX_FRAME_BYTES = 256 * 1024
type RpcId = int | str | None


@dataclass(frozen=True, slots=True)
class _RpcRequest:
    request_id: RpcId
    notification: bool
    method: str
    params: msgspec.Raw | None


@dataclass(frozen=True, slots=True)
class _RpcDecodeError:
    code: ErrorCode
    request_id: RpcId = None
    suppress_response: bool = False


RpcRequest = _RpcRequest
RpcDecodeError = _RpcDecodeError


def _pairs(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for name, value in items:
        if name in result:
            raise ValueError("duplicate JSON member")
        result[name] = value
    return result


def _reject_constant(_value: str) -> Never:
    raise ValueError("non-finite JSON number")


def _finite(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError("non-finite JSON number")
    return parsed


def _is_json_object(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict) and all(
        isinstance(key, str) for key in value  # pyright: ignore[reportUnknownVariableType]
    )


def _valid_text(value: str) -> bool:
    return not any(0xD800 <= ord(char) <= 0xDFFF for char in value)


def _id_valid(value: object) -> TypeGuard[RpcId]:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return abs(value) <= 2**53 - 1
    return value is None or (isinstance(value, str) and _valid_text(value))


_LIVE = frozenset(RpcCatalog.LIVE)


def decode_rpc(
    raw: bytes, live: frozenset[str] = _LIVE,
) -> RpcRequest | RpcDecodeError:
    if len(raw) > MAX_FRAME_BYTES:
        return RpcDecodeError(ErrorCode.INVALID_REQUEST)
    try:
        parsed: object = json.loads(  # pyright: ignore[reportAny]
            raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_reject_constant,
            parse_float=_finite,
        )
    except (ValueError, RecursionError):
        return RpcDecodeError(ErrorCode.PARSE_ERROR)
    if not _is_json_object(parsed):
        return RpcDecodeError(ErrorCode.INVALID_REQUEST)
    obj = parsed
    token = obj.get("id")
    method = obj.get("method")
    if (
        obj.get("jsonrpc") != "2.0" or not isinstance(method, str)
        or not method or not _valid_text(method) or not _id_valid(token)
    ):
        return RpcDecodeError(ErrorCode.INVALID_REQUEST)
    identity = token
    notification = "id" not in obj
    if method not in live:
        return RpcDecodeError(ErrorCode.METHOD_NOT_FOUND, identity, notification)
    if "params" not in obj:
        return RpcRequest(identity, notification, method, None)
    params = obj["params"]
    if not isinstance(params, dict):
        return RpcDecodeError(ErrorCode.INVALID_PARAMS, identity, notification)
    try:
        serialized = msgspec.json.encode(params)
    except (ValueError, OverflowError, RecursionError):
        return RpcDecodeError(ErrorCode.INVALID_PARAMS, identity, notification)
    return RpcRequest(identity, notification, method, msgspec.Raw(serialized))
