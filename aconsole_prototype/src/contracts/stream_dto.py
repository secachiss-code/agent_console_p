from __future__ import annotations

import msgspec


class StreamItem(msgspec.Struct, frozen=True, kw_only=True):
    tab_id: str
    source: str
    kind: str
    payload_json: str
