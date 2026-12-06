"""I19: export the L0 lanes and L1 cards as a stable JSON Canvas.

The fixture has two lanes. ``g1`` owns ``a -> b`` and ``g2`` owns the parallel
card ``c``, so the Kahn columns put ``a`` and ``c`` on the left and ``b`` on
the right. Both exports must be byte-identical, every Canvas node id must come
from the stable graph key, and an edge must reference those ids rather than a
database id or a generated value.

The refusal boundary adds an L2 attempt, an edge into it, and a dangling edge.
Neither the attempt nor either edge may reach the note graph, so the dirty
export has exactly the same bytes as the clean one. Display names are checked
through a JSON roundtrip, including a quote, a backslash, a newline, and
Cyrillic text.
"""

from __future__ import annotations

import hashlib
import json
from typing import cast

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from core.tools.json_text_parser import JsonValue
from domain.entities.plan_aggregate import PlanAggregate
from domain.entities.plan_edge import PlanEdge
from domain.entities.plan_node import PlanNode
from domain.entities.plan_topology import PlanTopology
from infrastructure.vault.canvas_exporter import (
    CanvasEdge,
    CanvasGraph,
    CanvasNode,
    render_canvas,
)

_LANE = "g1"
_PARALLEL_LANE = "g2"
_SPECIAL_NAME = 'A "quoted" \\ name\nПривет'
_L2_KEY = "att_i19_l2"
_MISSING_KEY = "nod_i19_missing"


def _graph(
    *,
    reverse: bool = False,
    with_l2: bool = False,
    with_dangling: bool = False,
) -> CanvasGraph:
    nodes = [
        CanvasNode(key=_LANE, level=0, display_name="Acceptance lane"),
        CanvasNode(key=_PARALLEL_LANE, level=0, display_name="Parallel lane"),
        CanvasNode(
            key="a",
            level=1,
            display_name=_SPECIAL_NAME,
            parent_key=_LANE,
        ),
        CanvasNode(key="b", level=1, display_name="B", parent_key=_LANE),
        CanvasNode(key="c", level=1, display_name="C", parent_key=_PARALLEL_LANE),
    ]
    edges = [CanvasEdge(source="a", target="b")]
    if with_l2:
        nodes.append(CanvasNode(key=_L2_KEY, level=2, display_name="L2 attempt"))
        edges.append(CanvasEdge(source="b", target=_L2_KEY))
    if with_dangling:
        edges.append(CanvasEdge(source="c", target=_MISSING_KEY))
    if reverse:
        nodes.reverse()
        edges.reverse()
    return CanvasGraph(
        nodes=nodes,
        edges=edges,
        attempts=(_L2_KEY, "L2 step must stay in the application"),
    )


def _document(payload: bytes) -> dict[str, JsonValue]:
    parsed = cast(JsonValue, json.loads(payload))
    assert isinstance(parsed, dict)
    return cast(dict[str, JsonValue], parsed)


def _nodes(document: dict[str, JsonValue]) -> list[dict[str, JsonValue]]:
    nodes = document["nodes"]
    assert isinstance(nodes, list)
    result: list[dict[str, JsonValue]] = []
    for node in nodes:
        assert isinstance(node, dict)
        result.append(cast(dict[str, JsonValue], node))
    return result


def _edges(document: dict[str, JsonValue]) -> list[dict[str, JsonValue]]:
    edges = document["edges"]
    assert isinstance(edges, list)
    result: list[dict[str, JsonValue]] = []
    for edge in edges:
        assert isinstance(edge, dict)
        result.append(cast(dict[str, JsonValue], edge))
    return result


def _node(document: dict[str, JsonValue], node_id: str) -> dict[str, JsonValue]:
    return next(node for node in _nodes(document) if node["id"] == node_id)


def _integer(value: JsonValue) -> int:
    assert isinstance(value, int) and not isinstance(value, bool)
    return value


def _string(value: JsonValue) -> str:
    assert isinstance(value, str)
    return value


def test_two_exports_are_byte_identical_and_edges_use_stable_ids() -> None:
    first = render_canvas(_graph())
    second = render_canvas(_graph())

    assert first == second
    assert first.endswith(b"\n")
    assert not first.endswith(b"\n\n")
    assert hashlib.sha256(first).digest() == hashlib.sha256(second).digest()

    document = _document(first)
    ids = [node["id"] for node in _nodes(document)]
    assert ids == [_LANE, _PARALLEL_LANE, "a", "c", "b"]

    group = _node(document, _LANE)
    assert group["type"] == "group"
    assert group["label"] == "Acceptance lane"
    assert group["id"] == _LANE

    a = _node(document, "a")
    b = _node(document, "b")
    c = _node(document, "c")
    assert a["x"] == c["x"]
    assert _integer(a["x"]) < _integer(b["x"])
    assert a["text"] == _SPECIAL_NAME

    edges = _edges(document)
    assert len(edges) == 1
    assert edges[0]["fromNode"] == "a"
    assert edges[0]["toNode"] == "b"
    assert edges[0]["id"] == "edg_a_b"
    assert edges[0]["fromNode"] in ids
    assert edges[0]["toNode"] in ids


def test_reordered_input_and_a_parallel_lane_keep_the_same_bytes() -> None:
    ordered = render_canvas(_graph())
    reversed_input = render_canvas(_graph(reverse=True))

    assert ordered == reversed_input
    assert _document(ordered) == _document(reversed_input)

    document = _document(ordered)
    a = _node(document, "a")
    c = _node(document, "c")
    assert a["x"] == c["x"]
    assert a["y"] != c["y"]
    assert [edge["fromNode"] for edge in _edges(document)] == ["a"]


def test_l2_attempts_and_dangling_edges_never_reach_the_canvas() -> None:
    clean = render_canvas(_graph())
    dirty = render_canvas(_graph(with_l2=True, with_dangling=True))

    assert dirty == clean
    document = _document(dirty)
    ids = {_string(node["id"]) for node in _nodes(document)}
    assert _L2_KEY not in ids
    assert _MISSING_KEY not in ids
    assert "L2 attempt" not in dirty.decode("utf-8")
    assert "L2 step must stay in the application" not in dirty.decode("utf-8")

    for edge in _edges(document):
        assert _string(edge["fromNode"]) in ids
        assert _string(edge["toNode"]) in ids


def test_display_names_roundtrip_through_json_escaping() -> None:
    payload = render_canvas(_graph())
    document = _document(payload)
    a = _node(document, "a")

    assert a["text"] == _SPECIAL_NAME
    assert b'\\"' in payload
    assert b"\\n" in payload
    assert "Привет".encode() in payload


def test_plan_aggregate_keys_and_stored_ids_are_resolved() -> None:
    plan = PlanAggregate(
        topology=PlanTopology("pln_i19", "I19 fixture"),
        nodes=(
            PlanNode(
                node_id="nod_i19_group",
                plan_id="pln_i19",
                node_key=_LANE,
                level=0,
                paths=("src",),
                title="Acceptance lane",
            ),
            PlanNode(
                node_id="nod_i19_a",
                plan_id="pln_i19",
                node_key="a",
                level=1,
                paths=("src/a.py",),
                title="A",
                parent_node_id="nod_i19_group",
            ),
            PlanNode(
                node_id="nod_i19_b",
                plan_id="pln_i19",
                node_key="b",
                level=1,
                paths=("src/b.py",),
                title="B",
                parent_node_id="nod_i19_group",
            ),
        ),
        edges=(PlanEdge(src_node_id="nod_i19_a", dst_node_id="nod_i19_b"),),
    )
    document = _document(render_canvas(CanvasGraph(plan.nodes, plan.edges)))

    assert [node["id"] for node in _nodes(document)] == [_LANE, "a", "b"]
    edge = _edges(document)[0]
    assert edge["fromNode"] == "a"
    assert edge["toNode"] == "b"
    assert edge["id"] == "edg_a_b"


def test_duplicate_canvas_keys_are_refused_before_serialization() -> None:
    graph = CanvasGraph(
        nodes=(
            CanvasNode(key="a", level=1, display_name="first"),
            CanvasNode(key="a", level=1, display_name="second"),
        ),
        edges=(CanvasEdge(source="a", target="a"),),
    )

    with pytest.raises(AconsoleError) as caught:
        _ = render_canvas(graph)

    error = caught.value
    assert error.code is ErrorCode.INVALID_PARAMS
    assert error.details["check"] == "duplicate_node_key"
    assert error.details["node_key"] == "a"
