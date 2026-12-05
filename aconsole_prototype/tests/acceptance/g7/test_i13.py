"""I13: one step_begin package keeps the pinned revision, scope, and budgets.

The test builds a node snapshot with a confirmed scope, two saved revisions of
one concept, a link pinned to the older revision, an in-scope neighbour, and a
foreign file. The shaper must include only the older revision and the scoped
files, freeze a deterministic prefix, reuse it only after I12 confirms it for
the same session and provider, and refuse a stale fence or a missing pinned
revision before any prefix lookup.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

import pytest

from application.context.delivered_prefix_registry import DeliveredPrefixRegistry
from application.context.prompt_cache_stabilizer import stabilize
from application.context.step_context_shaper import (
    BlastInput,
    ConceptPin,
    DependencyInput,
    LeaseSnapshot,
    ShapedContext,
    StepContextInputs,
    StepContextShaper,
    shape,
)
from application.context.token_budget_packer import (
    MAX_GRAPH_SLICE_BYTES,
    MAX_HANDOFF_BYTES,
    MAX_TOTAL_BYTES,
    PackedContext,
)
from application.use_cases.concept_body import ConceptBody
from application.use_cases.concept_revision import ConceptRevision
from application.use_cases.read_blast_radius_dto import SymbolId
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode

_PROJECT = "prj_i13"
_NODE = "nod_i13"
_ATTEMPT = "att_i13"
_SESSION = "ses_i13"
_PROVIDER = "provider-x"
_OTHER_PROVIDER = "provider-y"
_SCOPE = ("src/app",)
_TARGET = "src/app/target.py"
_OLD_TEXT = "OLD-PINNED-CONCEPT-BODY"
_NEW_TEXT = "NEW-UNPINNED-CONCEPT-BODY"
_FOREIGN_TEXT = "FOREIGN-PROJECT-TEXT"
_NOW_MS = 1_700_000_000_000
_EXPIRES_MS = _NOW_MS + 900_000

_DIRECTION = "L0 invariants: keep the G7 context pipeline deterministic"
_CONTRACT = "L1 contract: implement one step context shaper"
_TARGET_SOURCE = '''"""Target module."""

from .neighbor import helper


def run(value: str) -> str:
    return helper(value)
'''
_NEIGHBOR_SOURCE = '''"""Scoped neighbour."""


def helper(value: str) -> str:
    secret = "NEIGHBOUR-BODY-MUST-NOT-APPEAR"
    return value.upper() + secret[0]
'''

_OLD_REVISION = ConceptRevision(
    revision_id="rev_i13_old",
    project_id=_PROJECT,
    concept_slug="cache",
    revision_num=1,
    body=ConceptBody(
        title="Cache strategy",
        summary="Pinned revision",
        markdown_content=_OLD_TEXT,
        research_mode="manual",
        author_role="human",
        status="verified",
    ),
    created_at_epoch_ms=_NOW_MS,
)
_NEW_REVISION = ConceptRevision(
    revision_id="rev_i13_new",
    project_id=_PROJECT,
    concept_slug="cache",
    revision_num=2,
    body=ConceptBody(
        title="Cache strategy",
        summary="Newer head",
        markdown_content=_NEW_TEXT,
        research_mode="manual",
        author_role="human",
        status="verified",
    ),
    created_at_epoch_ms=_NOW_MS + 1,
)


class _MemoryCache:
    """A bounded-cache stand-in for D14 that keeps the I12 key contract."""

    def __init__(self) -> None:
        self.values: dict[str, bytes] = {}
        self.gets: int = 0
        self.puts: int = 0

    def get(self, key: str) -> bytes | None:
        self.gets += 1
        return self.values.get(key)

    def put(self, key: str, value: bytes) -> bool:
        self.puts += 1
        self.values[key] = value
        return True


class _Parents:
    """A deterministic reverse-edge fixture for the I07 expansion."""

    def __init__(self, edges: Mapping[SymbolId, tuple[SymbolId, ...]]) -> None:
        self._edges: Mapping[SymbolId, tuple[SymbolId, ...]] = edges
        self.calls: int = 0

    def parents(
        self,
        project_id: str,
        symbol_ids: tuple[SymbolId, ...],
    ) -> Iterable[SymbolId]:
        assert project_id == _PROJECT
        self.calls += 1
        found: list[SymbolId] = []
        for symbol in symbol_ids:
            found.extend(self._edges.get(symbol, ()))
        return tuple(found)


def _lease(
    *,
    fence: int = 7,
    revision: int = 3,
    cursor: int = 10,
    expires_at_epoch_ms: int = _EXPIRES_MS,
) -> LeaseSnapshot:
    return LeaseSnapshot(
        lease_id="lease-i13",
        attempt_id=_ATTEMPT,
        fence=fence,
        revision=revision,
        expires_at_epoch_ms=expires_at_epoch_ms,
        cursor=cursor,
    )


def _inputs(
    *,
    fence: int = 7,
    revision: int = 3,
    lease: LeaseSnapshot | None = None,
    handoff: str = "handoff: continue the pinned step",
    target_source: str = _TARGET_SOURCE,
    direction: str = _DIRECTION,
    contract: str = _CONTRACT,
    pins: tuple[ConceptPin, ...] | None = None,
    revisions: tuple[ConceptRevision, ...] | None = None,
    dependencies: tuple[DependencyInput, ...] | None = None,
    blast: BlastInput | None = None,
    session_id: str = _SESSION,
    provider_id: str = _PROVIDER,
    full_context: bool = False,
) -> StepContextInputs:
    committed = _lease(fence=fence, revision=revision) if lease is None else lease
    selected_pins = (ConceptPin("cache", 1),) if pins is None else pins
    selected_revisions = (_OLD_REVISION, _NEW_REVISION) if revisions is None else revisions
    selected_dependencies = (
        (
            DependencyInput(path="src/app/neighbor.py", source=_NEIGHBOR_SOURCE, distance=1),
            DependencyInput(path="src/foreign/other.py", source=_FOREIGN_TEXT, distance=1),
        )
        if dependencies is None
        else dependencies
    )
    return StepContextInputs(
        project_id=_PROJECT,
        node_id=_NODE,
        attempt_id=_ATTEMPT,
        fence=fence,
        revision=revision,
        scope=_SCOPE,
        target_path=_TARGET,
        target_source=target_source,
        lease=committed,
        handoff=handoff,
        direction=direction,
        contract=contract,
        pinned_concepts=selected_pins,
        concept_revisions=selected_revisions,
        dependencies=selected_dependencies,
        blast=blast,
        session_id=session_id,
        provider_id=provider_id,
        full_context=full_context,
    )


def _shaper(cache: _MemoryCache | None = None) -> StepContextShaper:
    registry = None if cache is None else DeliveredPrefixRegistry(cache)
    return StepContextShaper(registry=registry, clock_ms=lambda: _NOW_MS)


def test_pinned_revision_scope_and_three_limits_are_preserved() -> None:
    result = _shaper().shape(_inputs())

    assert isinstance(result, PackedContext)
    assert isinstance(result, ShapedContext)
    assert result.scope == _SCOPE
    assert result.pinned_revisions == (("cache", 1),)
    assert result.graph_slice == _TARGET_SOURCE

    wire = result.wire
    assert _OLD_TEXT.encode("utf-8") in wire
    assert _NEW_TEXT.encode("utf-8") not in wire
    assert _FOREIGN_TEXT.encode("utf-8") not in wire
    assert b"src/foreign/other.py" not in wire
    assert b"src/app/neighbor.py" in wire
    assert b"NEIGHBOUR-BODY-MUST-NOT-APPEAR" not in wire

    dependency_ids = [section.id for section in result.sections if section.kind == "dependency"]
    assert dependency_ids == ["src/app/neighbor.py"]
    assert "concept_index" in [section.kind for section in result.sections]
    assert [section.kind for section in result.sections][-1] == "lease"

    assert len(result.handoff.encode("utf-8")) <= MAX_HANDOFF_BYTES
    assert len(result.graph_slice.encode("utf-8")) <= MAX_GRAPH_SLICE_BYTES
    assert result.total_bytes <= MAX_TOTAL_BYTES
    assert result.wire.decode("utf-8")
    assert result.stabilized is not None
    assert result.stabilized.prefix_sha256 == result.prefix_sha256


def test_repeating_fixed_inputs_produces_the_same_package() -> None:
    shaper = _shaper()

    first = shaper.shape(_inputs())
    second = shaper.shape(_inputs())

    assert first.wire == second.wire
    assert first.total_bytes == second.total_bytes
    assert first.prefix_sha256 == second.prefix_sha256
    assert first.sections == second.sections

    # A direct I11 re-freeze over the same stable inputs agrees with the
    # shaper's reported prefix digest.
    stable = tuple(
        section
        for section in first.sections
        if section.kind in {"direction", "contract", "scope", "concept_index", "dependency"}
    )
    tail = tuple(section for section in first.sections if section not in stable)
    assert stabilize(stable, tail).prefix_sha256 == first.prefix_sha256


def test_confirmed_prefix_is_reused_only_for_the_same_session_and_provider() -> None:
    cache = _MemoryCache()
    shaper = _shaper(cache)

    first = shaper.shape(_inputs())
    assert first.prefix_reused is False
    assert "direction" in [section.kind for section in first.sections]

    DeliveredPrefixRegistry(cache).confirm(_SESSION, _PROVIDER, first.prefix_sha256)

    second = shaper.shape(_inputs(fence=8, lease=_lease(fence=8, cursor=11)))
    assert second.prefix_reused is True
    assert second.prefix_sha256 == first.prefix_sha256
    kinds = [section.kind for section in second.sections]
    assert "direction" not in kinds
    assert "contract" not in kinds
    assert "scope" not in kinds
    assert "concept_index" not in kinds
    assert "dependency" not in kinds
    assert "concept" in kinds
    assert kinds[-1] == "lease"
    # The pinned concept remains in the dynamic tail even when the stable
    # prefix is omitted.
    assert _OLD_TEXT.encode("utf-8") in second.wire
    assert _NEW_TEXT.encode("utf-8") not in second.wire

    other = shaper.shape(_inputs(provider_id=_OTHER_PROVIDER))
    assert other.prefix_reused is False
    assert "direction" in [section.kind for section in other.sections]

    forced = shaper.shape(_inputs(full_context=True))
    assert forced.prefix_reused is False
    assert "direction" in [section.kind for section in forced.sections]


def test_stale_fence_is_refused_before_any_prefix_lookup() -> None:
    cache = _MemoryCache()

    with pytest.raises(AconsoleError) as caught:
        _ = _shaper(cache).shape(_inputs(fence=8, lease=_lease(fence=7)))

    assert caught.value.code == ErrorCode.LEASE_STALE_FENCE
    assert caught.value.details["check"] == "fence"
    assert cache.gets == 0
    assert cache.puts == 0


def test_missing_pinned_revision_is_refused_before_any_prefix_lookup() -> None:
    cache = _MemoryCache()

    with pytest.raises(AconsoleError) as caught:
        _ = _shaper(cache).shape(
            _inputs(pins=(ConceptPin("cache", 99),)),
        )

    assert caught.value.code == ErrorCode.CONCEPT_REVISION_CONFLICT
    assert caught.value.details["check"] == "pinned_revision"
    assert caught.value.details["slug"] == "cache"
    assert caught.value.details["revision"] == 99
    assert cache.gets == 0
    assert cache.puts == 0


def test_handoff_slice_and_package_stay_inside_utf8_limits() -> None:
    handoff = "ж" * 4_000
    target_source = "# target\n" + ("ж" * 11_000)

    result = _shaper().shape(
        _inputs(handoff=handoff, target_source=target_source),
    )

    assert result.handoff_truncated is True
    assert len(handoff.encode("utf-8")) > MAX_HANDOFF_BYTES
    assert len(result.handoff.encode("utf-8")) <= MAX_HANDOFF_BYTES
    assert len(result.graph_slice.encode("utf-8")) <= MAX_GRAPH_SLICE_BYTES
    assert result.total_bytes <= MAX_TOTAL_BYTES
    assert result.handoff == result.handoff.encode("utf-8")[:MAX_HANDOFF_BYTES].decode("utf-8")
    assert result.wire.decode("utf-8")


def test_blast_radius_stops_at_three_hops_and_keeps_only_scoped_files() -> None:
    paths = {
        "s0": _TARGET,
        "s1": "src/app/dep1.py",
        "s2": "src/app/dep2.py",
        "s3": "src/app/dep3.py",
        "s4": "src/app/dep4.py",
    }
    parents = _Parents(
        {
            "s0": ("s1",),
            "s1": ("s2",),
            "s2": ("s3",),
            "s3": ("s4",),
        },
    )
    dependencies = tuple(
        DependencyInput(
            path=paths[f"s{hop}"],
            source=f"def from_hop_{hop}() -> int:\n    return {hop}\n",
            distance=hop,
        )
        for hop in range(1, 5)
    )
    blast = BlastInput(
        seeds=("s0",),
        parents=parents,
        symbol_paths=paths,
    )

    result = _shaper().shape(_inputs(dependencies=dependencies, blast=blast))

    dependency_ids = [section.id for section in result.sections if section.kind == "dependency"]
    assert dependency_ids == [
        "src/app/dep1.py",
        "src/app/dep2.py",
        "src/app/dep3.py",
    ]
    assert b"src/app/dep4.py" not in result.wire
    # One parents() call per explored layer: s0, s1, s2. The fourth hop is
    # never requested.
    assert parents.calls == 3


def test_module_level_shape_matches_the_service() -> None:
    service = _shaper().shape(_inputs())
    module = shape(_inputs(), clock_ms=lambda: _NOW_MS)

    assert module.wire == service.wire
    assert isinstance(module, PackedContext)
