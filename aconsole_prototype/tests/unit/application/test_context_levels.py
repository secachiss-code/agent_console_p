"""0.2.27: stability levels of the step prefix and the confirmed state of a delivery."""

from __future__ import annotations

from application.context.delivered_prefix_registry import DeliveredPrefixRegistry, cache_key
from application.context.prompt_cache_stabilizer import stabilize
from application.context.token_budget_packer import Section


def _section(kind: str, ident: str, body: str) -> Section:
    return Section(kind=kind, id=ident, body=body, priority=1, mandatory=True)


def _sections(module: str) -> tuple[Section, ...]:
    return (_section("contract", "L1", module), _section("direction", "L0", "project rules"),
            _section("concept", "auth@3", "the concept"), _section("dependency", "dep", "api"))


def test_levels_tell_which_part_changed_and_layering_keeps_the_project_prefix() -> None:
    tail = (_section("lease", "lease", "t=1"),)
    first = stabilize(_sections("module A"), tail, layered=True)
    second = stabilize(tuple(reversed(_sections("module B"))), tail, layered=True)
    assert [level for level, _ in first.levels] == ["project", "module"]
    assert dict(first.levels)["project"] == dict(second.levels)["project"]
    assert dict(first.levels)["module"] != dict(second.levels)["module"]
    assert [s.kind for s in first.stable] == ["concept", "direction", "contract", "dependency"]
    project = len(b"".join(s.body.encode() for s in first.stable[:2]))
    assert first.prefix[:project] == second.prefix[:project]
    # The default order stays the canonical one of 0.2.26.
    plain = stabilize(_sections("module A"), tail)
    assert [s.kind for s in plain.stable] == ["concept", "contract", "dependency", "direction"]
    assert plain.levels == first.levels


class _Cache:
    def __init__(self) -> None:
        self.values: dict[str, bytes] = {}

    def get(self, key: str) -> bytes | None:
        return self.values.get(key)

    def put(self, key: str, value: bytes) -> bool:
        self.values[key] = value
        return True


def test_delivery_states_and_generations() -> None:
    cache = _Cache()
    registry = DeliveredPrefixRegistry(cache)
    assert registry.state("s", "p", "h") == "formed"
    registry.confirm("s", "p", "h")
    registry.confirm("s", "p", "h", marker=b"3")
    registry.confirm("s", "p", "h")  # never goes back
    assert registry.state("s", "p", "h") == "read"
    # A new generation of the history (compaction, reset) knows nothing yet.
    assert not registry.was_delivered("s", "p", "h", generation=1)
    registry.confirm("s", "p", "h", generation=1, model="m", marker=b"2")
    assert registry.state("s", "p", "h", generation=1, model="m") == "present"
    assert cache_key("s", "p", "h") == "ACONSOLE-DELIVERED-PREFIX/1|1:s|1:p|1:h"
