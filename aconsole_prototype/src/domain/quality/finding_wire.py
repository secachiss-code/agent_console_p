from __future__ import annotations

from typing import TypedDict


class FindingWire(TypedDict):
    tool: str
    cat: str
    sev: str
    rule: str
    loc: str
    msg: str
    expected: str | None
    actual: str | None
    hint: str | None
    autofix: bool
