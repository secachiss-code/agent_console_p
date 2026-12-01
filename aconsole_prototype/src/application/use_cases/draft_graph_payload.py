"""Canonical JSON payloads for the H24 draft request and replay scope."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence

from application.use_cases.draft_graph_dto import DraftEdge, DraftGraph, DraftNode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue


def request_digest(expected_revision: int, draft: DraftGraph) -> str:
    """Hash the normalized request payload as canonical JSON UTF-8."""
    payload: dict[str, JsonValue] = {
        "expected_revision": expected_revision,
        "title": draft.title,
        "nodes": [_node_payload(node) for node in draft.nodes],
        "edges": [_edge_payload(edge) for edge in draft.edges],
    }
    encoded = JsonSerializer.dumps(payload).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def scope_key(plan_id: str, actor_id: str) -> str:
    """Encode the replay scope as a canonical JSON tuple, never by concatenation."""
    payload: list[JsonValue] = [plan_id, actor_id]
    return JsonSerializer.dumps(payload)


def _node_payload(node: DraftNode) -> JsonValue:
    payload: dict[str, JsonValue] = {
        "key": node.key,
        "level": node.level,
        "paths": _json_strings(node.paths),
        "title": node.title,
        "description": node.description,
        "parent_key": node.parent_key,
        "invariants": node.invariants,
        "artifact_paths": _json_strings(node.artifact_paths),
        "gate_profile": _gate_payload(node.gate_profile),
    }
    return payload


def _edge_payload(edge: DraftEdge) -> JsonValue:
    payload: dict[str, JsonValue] = {
        "source_key": edge.source_key,
        "target_key": edge.target_key,
        "kind": edge.kind,
    }
    return payload


def _gate_payload(profile: Mapping[str, Sequence[str]] | None) -> JsonValue:
    if profile is None:
        return None
    payload: dict[str, JsonValue] = {}
    for key in sorted(profile):
        payload[key] = _json_strings(profile[key])
    return payload


def _json_strings(values: Sequence[str]) -> list[JsonValue]:
    result: list[JsonValue] = []
    for item in values:
        result.append(item)
    return result


__all__ = ["request_digest", "scope_key"]
