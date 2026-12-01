"""Input validation for the H24 draft save.

The use case normalizes node and edge identifiers before the writer is called.
Duplicate keys, unknown endpoints, dependency cycles, parent cycles, and stale
revisions are therefore rejected without touching the stored graph.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TypeGuard

from application.use_cases.draft_graph_dto import DraftEdge, DraftGraph, DraftNode
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.graph.graph_algorithms import GraphAlgorithms

_EDGE_KINDS = ("blocks", "informs")


def validated_plan_id(value: object) -> str:
    return _identifier(value, "plan_id")


def validated_request_id(value: object) -> str:
    return _identifier(value, "request_id")


def validated_actor_id(value: object) -> str:
    return _identifier(value, "actor_id")


def validated_expected_revision(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise invalid("expected_revision must be a non-negative integer", check="expected_revision")
    return value


def normalize_draft(draft: object) -> DraftGraph:
    """Return a deterministic graph after all structural checks pass."""
    if not isinstance(draft, DraftGraph):
        raise invalid("draft must be a DraftGraph", check="draft")
    nodes = sorted(
        (_validated_node(node) for node in draft.nodes),
        key=lambda node: node.key,
    )
    keys = [node.key for node in nodes]
    duplicate = _first_duplicate(keys)
    if duplicate is not None:
        raise invalid(
            f"duplicate node key '{duplicate}'",
            check="duplicate_node_key",
            duplicate=duplicate,
        )

    edges = sorted(
        (_validated_edge(edge) for edge in draft.edges),
        key=lambda edge: (edge.source_key, edge.target_key, edge.kind),
    )
    seen_edges: set[tuple[str, str]] = set()
    for edge in edges:
        pair = (edge.source_key, edge.target_key)
        if pair in seen_edges:
            raise invalid(
                f"duplicate edge '{pair[0]} -> {pair[1]}'",
                check="duplicate_edge",
                edge=pair,
            )
        seen_edges.add(pair)

    dependency_edges = [(edge.source_key, edge.target_key) for edge in edges]
    GraphAlgorithms.validate_acyclic_tarjan(keys, dependency_edges)
    parent_edges = [(node.parent_key, node.key) for node in nodes if node.parent_key is not None]
    if parent_edges:
        GraphAlgorithms.validate_acyclic_tarjan(keys, parent_edges)
    title = None if draft.title is None else _text(draft.title, "title")
    return DraftGraph(nodes=tuple(nodes), edges=tuple(edges), title=title)


def invalid(message: str, **details: object) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )


def _validated_node(node: object) -> DraftNode:
    if not isinstance(node, DraftNode):
        raise invalid("every draft node must be a DraftNode", check="draft_node")
    key = _identifier(node.key, "node_key")
    level = _level(node.level)
    paths = _strings(node.paths, "paths")
    artifact_paths = _strings(node.artifact_paths, "artifact_paths")
    title = _optional_text(node.title, "title")
    description = _optional_text(node.description, "description")
    invariants = _optional_text(node.invariants, "invariants")
    parent_key = None if node.parent_key is None else _identifier(node.parent_key, "parent_key")
    return DraftNode(
        key=key,
        level=level,
        paths=paths,
        title=title,
        description=description,
        parent_key=parent_key,
        invariants=invariants,
        artifact_paths=artifact_paths,
        gate_profile=_gate_profile(node.gate_profile),
    )


def _validated_edge(edge: object) -> DraftEdge:
    if not isinstance(edge, DraftEdge):
        raise invalid("every draft edge must be a DraftEdge", check="draft_edge")
    source = _identifier(edge.source_key, "source_key")
    target = _identifier(edge.target_key, "target_key")
    if edge.kind not in _EDGE_KINDS:
        raise invalid(
            f"edge kind must be one of {_EDGE_KINDS}",
            check="edge_kind",
            kind=edge.kind,
        )
    return DraftEdge(source_key=source, target_key=target, kind=edge.kind)


def _gate_profile(value: object) -> Mapping[str, tuple[str, ...]] | None:
    if value is None:
        return None
    if not _is_mapping(value):
        raise invalid("gate_profile must be a mapping", check="gate_profile")
    result: dict[str, tuple[str, ...]] = {}
    for key, argv in value.items():
        if not isinstance(key, str) or not key:
            raise invalid("gate_profile names must be non-empty strings", check="gate_profile")
        result[key] = _strings(argv, "gate_profile")
    return result


def _strings(value: object, field: str) -> tuple[str, ...]:
    if isinstance(value, str) or not _is_text_sequence(value):
        raise invalid(f"{field} must be a sequence of strings", check=field)
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or "\x00" in item:
            raise invalid(f"{field} must contain safe strings", check=field)
        result.append(item)
    return tuple(result)


def _is_mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    return isinstance(value, Mapping)


def _is_text_sequence(value: object) -> TypeGuard[list[object] | tuple[object, ...]]:
    return isinstance(value, (list, tuple))


def _text(value: object, field: str) -> str:
    if not isinstance(value, str) or "\x00" in value:
        raise invalid(f"{field} must be a string", check=field)
    return value


def _optional_text(value: object, field: str) -> str | None:
    if value is None:
        return None
    return _text(value, field)


def _identifier(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise invalid(f"{field} must be a non-empty string", check=field)
    return value


def _level(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value not in (0, 1):
        raise invalid("node level must be 0 or 1", check="level")
    return value


def _first_duplicate(values: Sequence[str]) -> str | None:
    seen: set[str] = set()
    for value in values:
        if value in seen:
            return value
        seen.add(value)
    return None


__all__ = [
    "invalid",
    "normalize_draft",
    "validated_actor_id",
    "validated_expected_revision",
    "validated_plan_id",
    "validated_request_id",
]
