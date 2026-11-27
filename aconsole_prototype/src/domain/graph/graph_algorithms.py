from __future__ import annotations

from collections import deque
from collections.abc import Iterator, Mapping, Sequence

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


def normalize_prefix(pattern: str) -> str:
    return pattern.strip().lstrip("./").rstrip("/*")


class GraphAlgorithms:
    """Pure H-DAG kernel: Tarjan coloring, Kahn layers, critical path, path overlap."""

    @classmethod
    def validate_acyclic_tarjan(
        cls, node_keys: Sequence[str], edges: Sequence[tuple[str, str]]
    ) -> None:
        seen: set[str] = set()
        for key in node_keys:
            if key in seen:
                raise AconsoleError(
                    code=ErrorCode.INVALID_PARAMS,
                    category=ErrorCategory.VALIDATION,
                    message=f"Duplicate node id: {key}",
                    details={"duplicate": key},
                )
            seen.add(key)

        unknown = {key for edge in edges for key in edge} - seen
        if unknown:
            missing = tuple(sorted(unknown))
            raise AconsoleError(
                code=ErrorCode.INVALID_PARAMS,
                category=ErrorCategory.VALIDATION,
                message=f"Edge references unknown node: {', '.join(missing)}",
                details={"unknown": missing},
            )

        adj: dict[str, list[str]] = {key: [] for key in node_keys}
        for source, target in edges:
            adj[source].append(target)

        colors: dict[str, int] = {key: 0 for key in node_keys}
        cycle_path: list[str] = []

        def dfs(root: str) -> bool:
            stack: list[tuple[str, Iterator[str]]] = [(root, iter(adj[root]))]
            colors[root] = 1
            while stack:
                node, neighbors = stack[-1]
                nxt = next(neighbors, None)
                if nxt is None:
                    _ = stack.pop()
                    colors[node] = 2
                    continue
                if colors[nxt] == 1:
                    active = [frame[0] for frame in stack]
                    start = active.index(nxt)
                    cycle_path.extend(active[start:])
                    cycle_path.append(nxt)
                    return True
                if colors[nxt] == 0:
                    colors[nxt] = 1
                    stack.append((nxt, iter(adj[nxt])))
            return False

        for key in node_keys:
            if colors[key] == 0 and dfs(key):
                raise AconsoleError(
                    code=ErrorCode.PLAN_CYCLE,
                    category=ErrorCategory.VALIDATION,
                    message=f"Cyclic dependency detected: {' -> '.join(cycle_path)}",
                    details={"cycle": tuple(cycle_path)},
                )

    @classmethod
    def compute_layers_kahn(
        cls, node_keys: Sequence[str], edges: Sequence[tuple[str, str]]
    ) -> list[list[str]]:
        adj: dict[str, list[str]] = {key: [] for key in node_keys}
        in_degree: dict[str, int] = {key: 0 for key in node_keys}
        for source, target in edges:
            if source in adj and target in in_degree:
                adj[source].append(target)
                in_degree[target] += 1

        queue: deque[str] = deque(sorted(key for key, deg in in_degree.items() if deg == 0))
        layers: list[list[str]] = []
        visited = 0
        while queue:
            layer_size = len(queue)
            layer: list[str] = []
            for _ in range(layer_size):
                source = queue.popleft()
                layer.append(source)
                visited += 1
                for target in sorted(adj[source]):
                    in_degree[target] -= 1
                    if in_degree[target] == 0:
                        queue.append(target)
            layers.append(layer)

        if visited != len(node_keys):
            raise AconsoleError(
                code=ErrorCode.PLAN_CYCLE,
                category=ErrorCategory.VALIDATION,
                message="Graph contains cycles during topological layering",
            )
        return layers

    @classmethod
    def compute_critical_path_priorities(
        cls,
        node_keys: Sequence[str],
        edges: Sequence[tuple[str, str]],
        age_days_map: Mapping[str, float],
    ) -> dict[str, float]:
        layers = cls.compute_layers_kahn(node_keys, edges)
        adj: dict[str, list[str]] = {key: [] for key in node_keys}
        for source, target in edges:
            if source in adj and target in adj:
                adj[source].append(target)

        dist_to_sink: dict[str, int] = {key: 0 for key in node_keys}
        for layer in reversed(layers):
            for source in layer:
                children = adj[source]
                dist_to_sink[source] = (
                    (1 + max(dist_to_sink[child] for child in children)) if children else 0
                )

        return {
            key: round(
                dist_to_sink[key] + 0.1 * len(adj[key]) + 0.01 * age_days_map.get(key, 0.0),
                3,
            )
            for key in node_keys
        }

    @staticmethod
    def paths_overlap(paths_a: Sequence[str], paths_b: Sequence[str]) -> bool:
        """True when two file perimeters nest or share a prefix."""
        for left in paths_a:
            normalized_left = normalize_prefix(left)
            for right in paths_b:
                normalized_right = normalize_prefix(right)
                if (
                    normalized_left == normalized_right
                    or normalized_left.startswith(normalized_right + "/")
                    or normalized_right.startswith(normalized_left + "/")
                ):
                    return True
        return False
