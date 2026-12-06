"""Render the L0 lanes and L1 cards of a plan as a JSON Canvas (I19).

A note graph contains only the high-level plan vertices: the L0 lanes and the
L1 cards that belong to them. Internal L2 attempts are execution history and
are deliberately absent from this document, so the exported bytes can be
compared by digest without depending on the current attempt cursor.

The layout is deterministic and depends only on the graph, never on input
order:

* L1 cards are layered with the same Kahn layering that the plan kernel uses.
* Within one lane and layer, cards are sorted by their stable key.
* L0 lanes are ordered by their first layer and then by key.
* Each lane is a JSON Canvas ``group`` that encloses its L1 children.

The Canvas node id is the stable graph key, not a generated UUID. Every edge is
resolved through both the node key and the optional stored node id, and an edge
is serialized only when both endpoints are visible. A dangling edge or an edge
to an L2 attempt is therefore dropped before it can appear in the note graph.

The result is UTF-8 JSON with exactly one trailing newline. Two exports of the
same graph, including a graph whose nodes and edges were reordered, produce the
same bytes.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TypeGuard, cast

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.graph.graph_algorithms import GraphAlgorithms

__all__ = [
    "CANVAS_CARD_HEIGHT",
    "CANVAS_CARD_WIDTH",
    "CANVAS_GAP_X",
    "CANVAS_GAP_Y",
    "CANVAS_LANE_GAP",
    "CANVAS_PADDING",
    "CanvasEdge",
    "CanvasGraph",
    "CanvasNode",
    "render_canvas",
]

CANVAS_CARD_WIDTH = 280
CANVAS_CARD_HEIGHT = 120
CANVAS_GAP_X = 90
CANVAS_GAP_Y = 40
CANVAS_LANE_GAP = 60
CANVAS_PADDING = 24

_VISIBLE_LEVELS = frozenset({0, 1})
_STEP_X = CANVAS_CARD_WIDTH + CANVAS_GAP_X
_STEP_Y = CANVAS_CARD_HEIGHT + CANVAS_GAP_Y
_MISSING = object()


@dataclass(frozen=True, slots=True, init=False)
class CanvasNode:
    """One visible vertex of the note graph.

    ``key`` is the stable graph key and becomes the Canvas node id. ``level``
    is 0 for an L0 lane or 1 for an L1 card; any other level is execution data
    and is filtered out by :func:`render_canvas`. ``node_id`` is an optional
    stored database id that edges may use as an alias for ``key``.
    """

    key: str
    level: int
    display_name: str
    parent_key: str | None
    node_id: str | None
    note_path: str | None

    def __init__(
        self,
        key: object = "",
        level: object = 1,
        display_name: object = "",
        parent_key: object = None,
        *,
        id: object = "",
        node_id: object = "",
        node_key: object = "",
        title: object = "",
        label: object = "",
        text: object = "",
        parent: object = None,
        parent_node_id: object = None,
        parent_id: object = None,
        file: object = None,
        note_path: object = None,
    ) -> None:
        resolved_key = _first_text(
            key,
            node_key,
            id,
            node_id,
            what="canvas node key",
            check="node_key",
        )
        resolved_id = _first_text(
            node_id,
            id,
            what="canvas node id",
            check="node_id",
            required=False,
        )
        resolved_name = _first_text(
            display_name,
            title,
            label,
            text,
            what="canvas display name",
            check="display_name",
            required=False,
        )
        resolved_parent = _first_text(
            parent_key,
            parent,
            parent_node_id,
            parent_id,
            what="canvas parent key",
            check="parent_key",
            required=False,
        )
        resolved_note = _first_text(
            note_path,
            file,
            what="canvas note path",
            check="note_path",
            required=False,
        )
        object.__setattr__(self, "key", resolved_key)
        object.__setattr__(self, "level", _integer(level, "level"))
        object.__setattr__(self, "display_name", resolved_name or resolved_key)
        object.__setattr__(self, "parent_key", resolved_parent or None)
        object.__setattr__(self, "node_id", resolved_id or None)
        object.__setattr__(self, "note_path", resolved_note or None)

    @property
    def id(self) -> str:
        """Alias for the stable Canvas node id."""
        return self.key

    @property
    def node_key(self) -> str:
        """Compatibility alias for graph-oriented callers."""
        return self.key

    @property
    def title(self) -> str:
        """Compatibility alias for the visible card title."""
        return self.display_name

    @property
    def parent_id(self) -> str | None:
        """Compatibility alias for the lane membership key."""
        return self.parent_key


@dataclass(frozen=True, slots=True, init=False)
class CanvasEdge:
    """One directed edge between two stable Canvas node ids."""

    source: str
    target: str
    kind: str

    def __init__(
        self,
        source: object = "",
        target: object = "",
        kind: object = "blocks",
        *,
        src: object = "",
        dst: object = "",
        from_key: object = "",
        to_key: object = "",
        source_key: object = "",
        target_key: object = "",
        from_node_id: object = "",
        to_node_id: object = "",
        src_node_id: object = "",
        dst_node_id: object = "",
        from_id: object = "",
        to_id: object = "",
    ) -> None:
        resolved_source = _first_text(
            source,
            source_key,
            from_key,
            src,
            from_node_id,
            src_node_id,
            from_id,
            what="canvas edge source",
            check="edge_source",
        )
        resolved_target = _first_text(
            target,
            target_key,
            to_key,
            dst,
            to_node_id,
            dst_node_id,
            to_id,
            what="canvas edge target",
            check="edge_target",
        )
        resolved_kind = _first_text(
            kind,
            what="canvas edge kind",
            check="edge_kind",
            required=False,
        )
        object.__setattr__(self, "source", resolved_source)
        object.__setattr__(self, "target", resolved_target)
        object.__setattr__(self, "kind", resolved_kind or "blocks")

    @property
    def src(self) -> str:
        """Alias for the source node id."""
        return self.source

    @property
    def dst(self) -> str:
        """Alias for the target node id."""
        return self.target

    @property
    def from_node(self) -> str:
        """Alias used by JSON Canvas readers."""
        return self.source

    @property
    def to_node(self) -> str:
        """Alias used by JSON Canvas readers."""
        return self.target


@dataclass(frozen=True, slots=True, init=False)
class CanvasGraph:
    """The L0/L1 graph that is safe to publish into the vault.

    ``attempts`` is accepted only to make the boundary explicit: L2 execution
    history is not a part of the note graph and is discarded here. Nodes and
    edges may be supplied as :class:`CanvasNode`/:class:`CanvasEdge` values or
    as plan entities/mappings with the usual aliases, so a caller can pass
    ``PlanAggregate.nodes`` and ``PlanAggregate.edges`` directly.
    """

    nodes: tuple[CanvasNode, ...]
    edges: tuple[CanvasEdge, ...]

    def __init__(
        self,
        nodes: Iterable[object] | Mapping[object, object] = (),
        edges: Iterable[object] | Mapping[object, object] = (),
        *,
        attempts: Iterable[object] = (),
    ) -> None:
        del attempts
        node_source = nodes.values() if _is_mapping(nodes) else nodes
        edge_source = edges.values() if _is_mapping(edges) else edges
        object.__setattr__(self, "nodes", tuple(_as_node(node) for node in node_source))
        object.__setattr__(self, "edges", tuple(_as_edge(edge) for edge in edge_source))


def render_canvas(graph: CanvasGraph) -> bytes:
    """Return a stable UTF-8 JSON Canvas document for ``graph``."""
    document = _as_graph(graph)
    visible = tuple(node for node in document.nodes if node.level in _VISIBLE_LEVELS)
    _ = _unique_nodes(visible)
    aliases = _aliases(visible)
    edges = _visible_edges(document.edges, aliases)
    visible_by_key = {node.key: node for node in visible}
    layers = _layer_index(visible, edges)
    positions, ordered_lanes = _position(visible_by_key, layers)
    lane_rank = {lane.key: index for index, lane in enumerate(ordered_lanes)}
    ordered = sorted(
        visible,
        key=lambda node: _node_order(node, lane_rank, layers),
    )
    canvas_nodes = [_node_entry(node, positions[node.key]) for node in ordered]
    canvas_edges = [_edge_entry(edge) for edge in edges]
    payload: dict[str, object] = {"nodes": canvas_nodes, "edges": canvas_edges}
    text = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=False,
    )
    return (text + "\n").encode("utf-8")


def _as_graph(graph: object) -> CanvasGraph:
    if isinstance(graph, CanvasGraph):
        return graph
    if _is_mapping(graph):
        nodes = graph.get("nodes", ())
        edges = graph.get("edges", ())
        return CanvasGraph(_iterable(nodes, "nodes"), _iterable(edges, "edges"))
    nodes = getattr(graph, "nodes", _MISSING)
    edges = getattr(graph, "edges", _MISSING)
    if nodes is _MISSING or edges is _MISSING:
        raise _invalid("canvas graph has no nodes/edges", check="graph")
    return CanvasGraph(_iterable(nodes, "nodes"), _iterable(edges, "edges"))


def _as_node(value: object) -> CanvasNode:
    if isinstance(value, CanvasNode):
        return value
    if isinstance(value, str):
        return CanvasNode(value)
    if _is_mapping(value):
        return CanvasNode(
            key=_mapping_value(value, "key"),
            node_key=_mapping_value(value, "node_key"),
            id=_mapping_value(value, "id"),
            node_id=_mapping_value(value, "node_id"),
            level=_mapping_value(value, "level", default=1),
            display_name=_mapping_value(value, "display_name"),
            title=_mapping_value(value, "title"),
            label=_mapping_value(value, "label"),
            text=_mapping_value(value, "text"),
            parent_key=_mapping_value(value, "parent_key"),
            parent=_mapping_value(value, "parent"),
            parent_node_id=_mapping_value(value, "parent_node_id"),
            note_path=_mapping_value(value, "note_path"),
            file=_mapping_value(value, "file"),
        )
    return CanvasNode(
        key=_attribute(value, "key"),
        node_key=_attribute(value, "node_key"),
        id=_attribute(value, "id"),
        node_id=_attribute(value, "node_id"),
        level=_attribute(value, "level", default=1),
        display_name=_attribute(value, "display_name"),
        title=_attribute(value, "title"),
        label=_attribute(value, "label"),
        text=_attribute(value, "text"),
        parent_key=_attribute(value, "parent_key"),
        parent=_attribute(value, "parent"),
        parent_node_id=_attribute(value, "parent_node_id"),
        parent_id=_attribute(value, "parent_id"),
        note_path=_attribute(value, "note_path"),
        file=_attribute(value, "file"),
    )


def _as_edge(value: object) -> CanvasEdge:
    if isinstance(value, CanvasEdge):
        return value
    if isinstance(value, tuple | list):
        items = cast(Sequence[object], value)
        if len(items) < 2:
            raise _invalid("canvas edge tuple needs a source and target", check="edge")
        kind = items[2] if len(items) > 2 else "blocks"
        return CanvasEdge(items[0], items[1], kind)
    if _is_mapping(value):
        return CanvasEdge(
            source=_mapping_value(value, "source"),
            source_key=_mapping_value(value, "source_key"),
            from_key=_mapping_value(value, "from_key"),
            src=_mapping_value(value, "src"),
            from_node_id=_mapping_value(value, "from_node_id"),
            src_node_id=_mapping_value(value, "src_node_id"),
            from_id=_mapping_value(value, "from_id"),
            target=_mapping_value(value, "target"),
            target_key=_mapping_value(value, "target_key"),
            to_key=_mapping_value(value, "to_key"),
            dst=_mapping_value(value, "dst"),
            to_node_id=_mapping_value(value, "to_node_id"),
            dst_node_id=_mapping_value(value, "dst_node_id"),
            to_id=_mapping_value(value, "to_id"),
            kind=_mapping_value(value, "kind", default="blocks"),
        )
    return CanvasEdge(
        source=_attribute(value, "source"),
        source_key=_attribute(value, "source_key"),
        from_key=_attribute(value, "from_key"),
        src=_attribute(value, "src"),
        from_node_id=_attribute(value, "from_node_id"),
        src_node_id=_attribute(value, "src_node_id"),
        from_id=_attribute(value, "from_id"),
        target=_attribute(value, "target"),
        target_key=_attribute(value, "target_key"),
        to_key=_attribute(value, "to_key"),
        dst=_attribute(value, "dst"),
        to_node_id=_attribute(value, "to_node_id"),
        dst_node_id=_attribute(value, "dst_node_id"),
        to_id=_attribute(value, "to_id"),
        kind=_attribute(value, "kind", default="blocks"),
    )


def _unique_nodes(nodes: tuple[CanvasNode, ...]) -> dict[str, CanvasNode]:
    by_key: dict[str, CanvasNode] = {}
    for node in nodes:
        if node.key in by_key:
            raise _invalid(
                f"duplicate canvas node key '{node.key}'",
                check="duplicate_node_key",
                node_key=node.key,
            )
        by_key[node.key] = node
    return by_key


def _aliases(nodes: tuple[CanvasNode, ...]) -> dict[str, str]:
    aliases = {node.key: node.key for node in nodes}
    for node in nodes:
        if node.node_id is not None and node.node_id not in aliases:
            aliases[node.node_id] = node.key
    return aliases


def _visible_edges(
    edges: tuple[CanvasEdge, ...],
    aliases: Mapping[str, str],
) -> tuple[CanvasEdge, ...]:
    selected: dict[tuple[str, str, str], CanvasEdge] = {}
    for edge in edges:
        source = aliases.get(edge.source)
        target = aliases.get(edge.target)
        if source is None or target is None:
            continue
        key = (source, target, edge.kind)
        selected[key] = CanvasEdge(source=source, target=target, kind=edge.kind)
    return tuple(selected[key] for key in sorted(selected))


def _layer_index(
    nodes: tuple[CanvasNode, ...],
    edges: tuple[CanvasEdge, ...],
) -> dict[str, int]:
    keys = sorted(node.key for node in nodes if node.level == 1)
    if not keys:
        return {}
    known = set(keys)
    pairs = sorted(
        {
            (edge.source, edge.target)
            for edge in edges
            if edge.source in known and edge.target in known
        }
    )
    layers = GraphAlgorithms.compute_layers_kahn(keys, pairs)
    index: dict[str, int] = {}
    for depth, layer in enumerate(layers):
        for key in layer:
            index[key] = depth
    return index


def _position(
    by_key: Mapping[str, CanvasNode],
    layers: Mapping[str, int],
) -> tuple[dict[str, tuple[int, int, int, int]], tuple[CanvasNode, ...]]:
    lane_nodes = tuple(node for node in by_key.values() if node.level == 0)
    lane_keys = {node.key for node in lane_nodes}
    aliases = _aliases(tuple(by_key.values()))
    lane_children: dict[str, list[CanvasNode]] = {key: [] for key in lane_keys}
    loose: list[CanvasNode] = []
    for node in by_key.values():
        if node.level != 1:
            continue
        lane = _root_lane(node, by_key, lane_keys, aliases)
        if lane is None:
            loose.append(node)
        else:
            lane_children[lane].append(node)

    ordered_lanes = tuple(
        sorted(
            lane_nodes,
            key=lambda node: (_lane_layer(node, lane_children, layers), node.key),
        )
    )
    positions: dict[str, tuple[int, int, int, int]] = {}
    cursor_y = 0
    for lane in ordered_lanes:
        box, cursor_y = _place_lane(
            lane_children[lane.key],
            layers,
            positions,
            cursor_y,
        )
        positions[lane.key] = box
    if loose:
        base = cursor_y if ordered_lanes else 0
        _place_loose(loose, layers, positions, base)
    return positions, ordered_lanes


def _root_lane(
    node: CanvasNode,
    by_key: Mapping[str, CanvasNode],
    lane_keys: set[str],
    aliases: Mapping[str, str],
) -> str | None:
    current = node
    seen = {node.key}
    while True:
        raw_parent = current.parent_key
        if raw_parent is None:
            return None
        parent_key = aliases.get(raw_parent, raw_parent)
        if parent_key in lane_keys:
            return parent_key
        parent = by_key.get(parent_key)
        if parent is None or parent.key in seen:
            return None
        if parent.level == 0:
            return parent.key
        seen.add(parent.key)
        current = parent


def _lane_layer(
    lane: CanvasNode,
    children: Mapping[str, list[CanvasNode]],
    layers: Mapping[str, int],
) -> int:
    depths = [layers[child.key] for child in children.get(lane.key, ())]
    return min(depths, default=0)


def _place_lane(
    children: list[CanvasNode],
    layers: Mapping[str, int],
    positions: dict[str, tuple[int, int, int, int]],
    top: int,
) -> tuple[tuple[int, int, int, int], int]:
    if not children:
        return (
            (
                -CANVAS_PADDING,
                top,
                CANVAS_CARD_WIDTH + 2 * CANVAS_PADDING,
                CANVAS_CARD_HEIGHT + 2 * CANVAS_PADDING,
            ),
            top + CANVAS_CARD_HEIGHT + 2 * CANVAS_PADDING + CANVAS_LANE_GAP,
        )
    rows: dict[int, list[CanvasNode]] = {}
    for child in children:
        rows.setdefault(layers[child.key], []).append(child)
    max_layer = max(rows)
    max_rows = max(len(items) for items in rows.values())
    width = (max_layer + 1) * _STEP_X - CANVAS_GAP_X + 2 * CANVAS_PADDING
    height = max_rows * CANVAS_CARD_HEIGHT + (max_rows - 1) * CANVAS_GAP_Y + 2 * CANVAS_PADDING
    for depth, items in rows.items():
        for row, child in enumerate(sorted(items, key=lambda item: item.key)):
            positions[child.key] = (
                depth * _STEP_X,
                top + CANVAS_PADDING + row * _STEP_Y,
                CANVAS_CARD_WIDTH,
                CANVAS_CARD_HEIGHT,
            )
    return (
        (-CANVAS_PADDING, top, width, height),
        top + height + CANVAS_LANE_GAP,
    )


def _place_loose(
    loose: list[CanvasNode],
    layers: Mapping[str, int],
    positions: dict[str, tuple[int, int, int, int]],
    top: int,
) -> None:
    rows: dict[int, list[CanvasNode]] = {}
    for node in loose:
        rows.setdefault(layers[node.key], []).append(node)
    for depth, nodes in rows.items():
        for row, node in enumerate(sorted(nodes, key=lambda item: item.key)):
            positions[node.key] = (
                depth * _STEP_X,
                top + row * _STEP_Y,
                CANVAS_CARD_WIDTH,
                CANVAS_CARD_HEIGHT,
            )


def _node_order(
    node: CanvasNode,
    lane_rank: Mapping[str, int],
    layers: Mapping[str, int],
) -> tuple[int, int, str]:
    if node.level == 0:
        return (0, lane_rank[node.key], node.key)
    return (1, layers[node.key], node.key)


def _node_entry(
    node: CanvasNode,
    position: tuple[int, int, int, int],
) -> dict[str, object]:
    x, y, width, height = position
    entry: dict[str, object] = {
        "id": node.key,
        "type": "text",
        "x": x,
        "y": y,
        "width": width,
        "height": height,
    }
    if node.level == 0:
        entry["type"] = "group"
        entry["label"] = node.display_name
    elif node.note_path is not None:
        entry["type"] = "file"
        entry["file"] = node.note_path
    else:
        entry["text"] = node.display_name
    return entry


def _edge_entry(edge: CanvasEdge) -> dict[str, str]:
    return {
        "id": _edge_id(edge),
        "fromNode": edge.source,
        "fromSide": "right",
        "toNode": edge.target,
        "toSide": "left",
    }


def _edge_id(edge: CanvasEdge) -> str:
    base = f"edg_{edge.source}_{edge.target}"
    if edge.kind != "blocks":
        return f"{base}_{edge.kind}"
    return base


def _mapping_value(
    mapping: Mapping[object, object],
    key: str,
    *,
    default: object = "",
) -> object:
    value = mapping.get(key, _MISSING)
    return default if value is _MISSING else value


def _attribute(value: object, name: str, *, default: object = "") -> object:
    try:
        result = cast(object, getattr(value, name))
    except AttributeError:
        return default
    return result


def _iterable(value: object, field: str) -> Iterable[object]:
    if isinstance(value, str | bytes) or not isinstance(value, Iterable):
        raise _invalid(f"canvas {field} must be an iterable", check=field)
    return value


def _first_text(
    *values: object,
    what: str,
    check: str,
    required: bool = True,
) -> str:
    for value in values:
        if value is None or value == "":
            continue
        if not isinstance(value, str):
            raise _invalid(f"{what} must be a string", check=check)
        if "\x00" in value:
            raise _invalid(f"{what} must not contain NUL", check=check)
        if any(0xD800 <= ord(char) <= 0xDFFF for char in value):
            raise _invalid(f"{what} must be valid Unicode", check=check)
        return value
    if required:
        raise _invalid(f"{what} must be a non-empty string", check=check)
    return ""


def _integer(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _invalid(f"canvas node {field} must be an integer", check=field)
    return value


def _is_mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    return isinstance(value, Mapping)


def _invalid(message: str, **details: object) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )
