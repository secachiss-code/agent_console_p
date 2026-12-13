"""Compose the browser's authenticated snapshot and event transport."""

from __future__ import annotations

from uuid import uuid4

from bootstrap.app_config import AppConfig
from bootstrap.browser_access import BrowserAccess
from bootstrap.loopback_gateway import LoopbackGateway
from contracts.command_dto import CatchupParams
from presentation.transport.event_ring import EventBatch, EventRing
from presentation.transport.rpc_router import RpcRouter
from presentation.transport.ws_gateway import WsGateway
from presentation.transport.ws_gateway_protocol import PtyInputSink


def browser_gateway(
    config: AppConfig,
    router: RpcRouter,
    access: BrowserAccess,
    *,
    pty_input: PtyInputSink | None = None,
) -> tuple[LoopbackGateway, WsGateway]:
    websocket = WsGateway(
        router, authenticate=access.authorize, hello_epoch=config.epoch, pty_input=pty_input,
        current=lambda who: access.epoch_of(who.project_id) == who.epoch,
    )
    return LoopbackGateway(websocket, browser_access=access), websocket


def event_epoch() -> str:
    return uuid4().hex


def catchup(ring: EventRing, epoch: str, params: object) -> dict[str, object]:
    if not isinstance(params, CatchupParams) or params.since_seq < 0:
        return {"resync_required": True, "latest_seq": ring.latest_seq}
    batch = ring.catchup(params.since_seq)
    if params.epoch != epoch or not isinstance(batch, EventBatch):
        return {"resync_required": True, "latest_seq": ring.latest_seq}
    return {"epoch": epoch, "latest_seq": batch.latest_seq, "events": batch.events}

