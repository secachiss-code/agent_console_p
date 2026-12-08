"""Two bounded non-blocking queues drained by one WebSocket send loop."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable

from presentation.transport.ws_gateway_dto import OutboundFrame


class BoundedFrameQueues:
    """Keep control and PTY frames separate, ordered, and bounded.

    ``offer_control`` never evicts an older control frame. A full control queue
    closes the connection: losing a reply or an event must be visible to the
    client, not silently reordered. ``offer_pty`` instead drops the oldest PTY
    frame and records a resync reason, keeping memory at ``pty_capacity``.
    """

    def __init__(self, control_capacity: int, pty_capacity: int) -> None:
        if control_capacity < 1 or pty_capacity < 1:
            raise ValueError("frame queue capacities must be positive")
        self._control_capacity: int = control_capacity
        self._pty_capacity: int = pty_capacity
        self._control: deque[OutboundFrame] = deque()
        self._pty: deque[OutboundFrame] = deque()
        self._wakeup: asyncio.Event = asyncio.Event()
        self._wakeup.set()
        self._closed: bool = False
        self._control_overflowed: bool = False
        self._dropped_pty: int = 0
        self._resync_reason: str | None = None

    @property
    def control_capacity(self) -> int:
        return self._control_capacity

    @property
    def pty_capacity(self) -> int:
        return self._pty_capacity

    @property
    def control_depth(self) -> int:
        return len(self._control)

    @property
    def pty_depth(self) -> int:
        return len(self._pty)

    @property
    def control_size(self) -> int:
        return len(self._control)

    @property
    def pty_size(self) -> int:
        return len(self._pty)

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def control_overflowed(self) -> bool:
        return self._control_overflowed

    @property
    def dropped_pty_frames(self) -> int:
        return self._dropped_pty

    @property
    def resync_required(self) -> bool:
        return self._resync_reason is not None

    @property
    def resync_reason(self) -> str | None:
        return self._resync_reason

    @property
    def pending(self) -> int:
        return len(self._control) + len(self._pty)

    def offer_control(self, frame: OutboundFrame | str) -> bool:
        """Queue a control frame. A full queue closes the connection."""
        item = OutboundFrame.control(frame) if isinstance(frame, str) else frame
        if not item.is_control:
            raise ValueError("control queue accepts only text frames")
        if self._closed:
            return False
        if len(self._control) >= self._control_capacity:
            self._control_overflowed = True
            self.close()
            return False
        self._control.append(item)
        self._wakeup.set()
        return True

    def offer_pty(self, frame: OutboundFrame | bytes) -> bool:
        """Queue PTY output, evicting the oldest frame on overflow."""
        item = OutboundFrame.pty(frame) if isinstance(frame, bytes) else frame
        if not item.is_pty:
            raise ValueError("PTY queue accepts only binary frames")
        if self._closed:
            return False
        if len(self._pty) >= self._pty_capacity:
            _ = self._pty.popleft()
            self._dropped_pty += 1
            self._resync_reason = "pty_overflow"
        self._pty.append(item)
        self._wakeup.set()
        return True

    def enqueue_control(self, frame: OutboundFrame | str) -> bool:
        return self.offer_control(frame)

    def enqueue_pty(self, frame: OutboundFrame | bytes) -> bool:
        return self.offer_pty(frame)

    def request_resync(self, reason: str) -> None:
        """Mark that the next send loop iteration must announce a gap."""
        if self._closed:
            return
        self._resync_reason = reason
        self._wakeup.set()

    def acknowledge_resync(self) -> None:
        self._resync_reason = None

    def next_nowait(self) -> OutboundFrame | None:
        """Return one frame, prioritising control over PTY."""
        if self._control:
            return self._control.popleft()
        if self._pty:
            return self._pty.popleft()
        return None

    async def next(self, notify_gap: Callable[[], None] | None = None) -> OutboundFrame | None:
        """Wait for the next frame or ``None`` after the connection closes."""
        while True:
            if notify_gap is not None and self.resync_required and not self._closed:
                notify_gap()
            frame = self.next_nowait()
            if frame is not None or self._closed:
                return frame
            self._wakeup.clear()
            if self._control or self._pty or self._closed:
                continue
            _ = await self._wakeup.wait()

    async def aclose(self) -> None:
        self.close()

    def close(self) -> None:
        """Drop every queued frame and wake the send loop."""
        self._closed = True
        self._control.clear()
        self._pty.clear()
        self._wakeup.set()
