"""The JSON reader of CLI events and dialog snapshots."""

from __future__ import annotations

import json

import pytest

from core.errors.aconsole_error import AconsoleError
from core.tools.json_text_parser import JsonTextParser


@pytest.mark.parametrize(
    "document",
    [
        "0.0662",
        "0.06623520000000001",
        "1.05e-3",
        "[0,0.0,10,-0.5]",
        "0",
        "1e5",
        "-0.001E+2",
        '{"total_cost_usd":0.004,"n":[0.10,2]}',
    ],
)
def test_numbers_match_the_standard(document: str) -> None:
    assert JsonTextParser(document).parse() == json.loads(document)


@pytest.mark.parametrize("document", ["01", "1.", "-", "1e", "\u0663", "1.e5"])
def test_invalid_numbers_are_refused(document: str) -> None:
    with pytest.raises(AconsoleError):
        _ = JsonTextParser(document).parse()
