from core.errors.error_code import ErrorCode
from presentation.transport.event_ring import EventBatch, EventRing, ResyncRequired
from presentation.transport.rpc_decoder import RpcDecodeError, RpcRequest, decode_rpc


def test_ring_returns_delta_or_requires_resync() -> None:
    ring = EventRing(2, 4096)
    for _ in range(3):
        _ = ring.append("test", "{}")
    assert isinstance(ring.catchup(0), ResyncRequired)
    batch = ring.catchup(1)
    assert isinstance(batch, EventBatch)
    assert [event.seq for event in batch.events] == [2, 3]


def test_rpc_preserves_id_and_rejects_duplicate_member() -> None:
    request = decode_rpc(b'{"jsonrpc":"2.0","id":4,"method":"app.snapshot"}')
    assert isinstance(request, RpcRequest)
    assert request.request_id == 4
    error = decode_rpc(b'{"jsonrpc":"2.0","id":4,"id":5}')
    assert isinstance(error, RpcDecodeError)
    assert error.code == ErrorCode.PARSE_ERROR
