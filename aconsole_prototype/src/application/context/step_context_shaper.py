"""Assemble the inputs of one ``step_begin`` call (I13).

The shaper is the composition point of the G7 context pipeline. It accepts one
already-scoped node snapshot and produces a single I10 package:

* a scoped target slice at ``d=0`` (the full target source),
* a short handoff,
* pinned concept revisions, read by their exact pinned revision number,
* one dynamic lease tail that stays strictly after every stable section,
* the dependency skeletons produced by I08 and classified by I09.

The stable prefix is frozen with I11. Its SHA-256 is looked up in I12 for the
same session and provider. A confirmed prefix is not sent again; the package
then contains only the dynamic tail (pinned concepts and the lease). A miss, an
unavailable cache, or ``full_context=True`` sends the complete prefix.

Every refusal happens before a prefix lookup or packing: a stale fence, another
attempt, a different revision, an out-of-scope target, or a concept link whose
pinned revision is absent never reaches delivery. Dependencies outside the
confirmed scope are dropped instead of being read, so a blast-radius slice can
never pull a foreign file into the prompt.

The output is a :class:`PackedContext`: the caller can serialize it directly
with I10's wire encoder. :class:`ShapedContext` keeps the frozen prefix hash and
the per-file interface hashes as reporting metadata without changing the wire.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import NoReturn, Protocol, cast, final

from application.context.ast_compressor import (
    InvalidPythonModule,
    ParsedPythonModule,
    compress,
)
from application.context.delivered_prefix_registry import DeliveredPrefixRegistry
from application.context.interface_hash import Signature, hashes
from application.context.prompt_cache_stabilizer import (
    StabilizedPrompt,
    stabilize,
)
from application.context.token_budget_packer import (
    PackedContext,
    Section,
    pack,
)
from application.use_cases.concept_body import ConceptBody
from application.use_cases.concept_revision import ConceptRevision
from application.use_cases.concept_revision_validation import validated_slug
from application.use_cases.concept_source import ConceptSource
from application.use_cases.read_blast_radius import ReadBlastRadius
from application.use_cases.read_blast_radius_dto import SymbolId
from application.use_cases.read_blast_radius_protocol import ParentIndex
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.policies.scope_policy import ScopePolicy

__all__ = [
    "BlastInput",
    "ConceptPin",
    "DependencyInput",
    "LeaseSnapshot",
    "ShapedContext",
    "StepContextInputs",
    "StepContextShaper",
    "shape",
]

_MAX_DISTANCE = 3
_PREFIX_PRIORITY = 90
_LEASE_PRIORITY = 100
_DEPENDENCY_PRIORITY = 10
_CONCEPT_PRIORITY = 20


class LeaseClock(Protocol):
    """The current time in the persisted epoch-millisecond scale."""

    def __call__(self) -> int: ...


@dataclass(frozen=True, slots=True)
class ConceptPin:
    """One ``concept_links`` row: a slug and its exact pinned revision."""

    slug: str
    revision: int


@dataclass(frozen=True, slots=True)
class DependencyInput:
    """One scoped dependency file supplied by the blast-radius/index layer.

    ``distance`` is the reverse-edge hop count. Distances above three are
    outside the card's radius and are ignored. ``cached_skeleton`` is reused
    only while the I09 interface hash still matches ``previous_interface_hash``;
    a body-only edit therefore keeps the cached skeleton.
    """

    path: str
    source: str
    distance: int = 1
    signatures: tuple[Signature, ...] = ()
    cached_skeleton: str | None = None
    previous_interface_hash: str | None = None


@dataclass(frozen=True, slots=True)
class LeaseSnapshot:
    """The committed execution lease that owns this step.

    The request fields on :class:`StepContextInputs` are compared with these
    values before any context is assembled. ``revision`` is the committed
    attempt/context revision, not a concept revision number.
    """

    lease_id: str
    attempt_id: str
    fence: int
    revision: int
    expires_at_epoch_ms: int
    cursor: int


@dataclass(frozen=True, slots=True)
class BlastInput:
    """An optional I07 expansion used to narrow a dependency list.

    When supplied, the reverse-edge walk is executed for ``seeds`` and only the
    files named by reachable symbols are considered. ``symbol_paths`` maps a
    stable symbol id to its project-relative file path. A symbol with no path
    entry is ignored rather than guessed.
    """

    seeds: tuple[SymbolId, ...] = ()
    parents: ParentIndex | None = None
    symbol_paths: Mapping[SymbolId, str] = field(default_factory=dict[SymbolId, str])


@dataclass(frozen=True, slots=True)
class StepContextInputs:
    """All fixed and dynamic inputs of one ``step_begin`` assembly.

    ``attempt_id``, ``fence``, and ``revision`` are the request values. They
    must equal the committed :class:`LeaseSnapshot`; any mismatch is refused
    before a prefix lookup or packing. ``scope`` is the node's confirmed path
    perimeter. Only the target and dependencies inside it can enter the
    package.
    """

    project_id: str
    node_id: str
    attempt_id: str
    fence: int
    revision: int
    scope: tuple[str, ...]
    target_path: str
    target_source: str
    lease: LeaseSnapshot
    handoff: str = ""
    direction: str = ""
    contract: str = ""
    pinned_concepts: tuple[ConceptPin, ...] = ()
    concept_revisions: tuple[ConceptRevision, ...] = ()
    dependencies: tuple[DependencyInput, ...] = ()
    blast: BlastInput | None = None
    session_id: str = ""
    provider_id: str = ""
    full_context: bool = False


@dataclass(frozen=True, slots=True)
class ShapedContext(PackedContext):
    """A :class:`PackedContext` with the stable-prefix reporting metadata."""

    prefix_sha256: str = ""
    prefix_reused: bool = False
    scope: tuple[str, ...] = ()
    pinned_revisions: tuple[tuple[str, int], ...] = ()
    interface_hashes: tuple[tuple[str, str, str | None], ...] = ()
    stabilized: StabilizedPrompt | None = None


@final
class StepContextShaper:
    """Build one bounded ``step_begin`` package from a scoped node snapshot."""

    def __init__(
        self,
        *,
        registry: DeliveredPrefixRegistry | None = None,
        clock_ms: LeaseClock | None = None,
    ) -> None:
        self._registry: DeliveredPrefixRegistry | None = registry
        self._clock_ms: Callable[[], int] = _now_ms if clock_ms is None else clock_ms

    def shape(self, inputs: StepContextInputs) -> ShapedContext:
        """Validate ``inputs``, freeze the prefix, and pack one step context."""
        project_id = _required_id(inputs.project_id, "project_id")
        _ = _required_id(inputs.node_id, "node_id")
        attempt_id = _required_id(inputs.attempt_id, "attempt_id")
        fence = _non_negative_int(inputs.fence, "fence")
        revision = _non_negative_int(inputs.revision, "revision")
        scope = _validated_scope(inputs.scope)
        lease = _validated_lease(inputs.lease, attempt_id, fence, revision, self._clock_ms())

        _ = _scoped_path(inputs.target_path, scope, field_name="target_path")
        target_source = _text(inputs.target_source, "target_source")
        handoff = _text(inputs.handoff, "handoff")

        pins, revisions = _pinned_concepts(
            project_id,
            inputs.pinned_concepts,
            inputs.concept_revisions,
        )
        dependencies = _scoped_dependencies(inputs, scope, project_id)
        dependency_sections, interface_hashes = _dependency_sections(dependencies)

        stable = _stable_sections(inputs, scope, dependency_sections, pins)
        concept_sections = _concept_sections(revisions)
        tail_without_prefix = (
            *concept_sections,
            _lease_section(lease),
        )
        tentative = stabilize(tuple(stable), tuple(tail_without_prefix))
        prefix_sha256 = tentative.prefix_sha256
        reused = self._prefix_reused(inputs, prefix_sha256)

        dynamic = (
            *concept_sections,
            _prefix_section(prefix_sha256, reused),
            _lease_section(lease),
        )
        delivered_sections = dynamic if reused else (*stable, *dynamic)
        packed = pack(handoff, target_source, tuple(delivered_sections))

        final_tail = (
            *concept_sections,
            _prefix_section(prefix_sha256, reused),
            _lease_section(lease),
        )
        final = stabilize(tuple(stable), tuple(final_tail))
        return ShapedContext(
            handoff=packed.handoff,
            graph_slice=packed.graph_slice,
            sections=packed.sections,
            handoff_truncated=packed.handoff_truncated,
            omitted=packed.omitted,
            prefix_sha256=prefix_sha256,
            prefix_reused=reused,
            scope=scope,
            pinned_revisions=pins,
            interface_hashes=interface_hashes,
            stabilized=final,
        )

    def _prefix_reused(self, inputs: StepContextInputs, prefix_sha256: str) -> bool:
        if inputs.full_context:
            return False
        registry = self._registry
        if registry is None:
            return False
        session_id = _optional_id(inputs.session_id, "session_id")
        provider_id = _optional_id(inputs.provider_id, "provider_id")
        if not session_id or not provider_id:
            return False
        return registry.was_delivered(session_id, provider_id, prefix_sha256)


def shape(
    inputs: StepContextInputs,
    *,
    registry: DeliveredPrefixRegistry | None = None,
    clock_ms: LeaseClock | None = None,
) -> ShapedContext:
    """Module-level form of :meth:`StepContextShaper.shape`."""
    return StepContextShaper(registry=registry, clock_ms=clock_ms).shape(inputs)


def _validated_lease(
    lease: LeaseSnapshot,
    attempt_id: str,
    fence: int,
    revision: int,
    now_ms: int,
) -> LeaseSnapshot:
    raw = _as_object(lease)
    if not isinstance(raw, LeaseSnapshot):
        _invalid("lease must be a LeaseSnapshot", check="lease")
    _ = _required_id(raw.lease_id, "lease_id")
    current_attempt = _required_id(raw.attempt_id, "lease.attempt_id")
    current_fence = _non_negative_int(raw.fence, "lease.fence")
    current_revision = _non_negative_int(raw.revision, "lease.revision")
    expires_at = _non_negative_int(raw.expires_at_epoch_ms, "lease.expires_at_epoch_ms")
    _ = _non_negative_int(raw.cursor, "lease.cursor")

    if current_attempt != attempt_id:
        raise AconsoleError(
            code=ErrorCode.LEASE_EXPIRED,
            category=ErrorCategory.SECURITY,
            message="The lease belongs to another attempt",
            hint="Resume the active attempt before asking for step context",
            details={
                "check": "attempt",
                "attempt_id": attempt_id,
                "lease_attempt_id": current_attempt,
            },
        )
    if current_fence != fence:
        raise AconsoleError(
            code=ErrorCode.LEASE_STALE_FENCE,
            category=ErrorCategory.SECURITY,
            message=f"Stale fence token: expected {current_fence}, got {fence}",
            hint="Renew the lease and repeat step_begin with the current fence",
            details={
                "check": "fence",
                "expected_fence": current_fence,
                "requested_fence": fence,
            },
        )
    if current_revision != revision:
        raise AconsoleError(
            code=ErrorCode.NODE_VERSION_CONFLICT,
            category=ErrorCategory.DOMAIN,
            message=f"Step revision mismatch: expected {current_revision}, got {revision}",
            hint="Reload the attempt before asking for step context",
            details={
                "check": "revision",
                "expected_revision": current_revision,
                "requested_revision": revision,
            },
        )
    if expires_at <= now_ms:
        raise AconsoleError(
            code=ErrorCode.LEASE_EXPIRED,
            category=ErrorCategory.SECURITY,
            message="The lease has expired",
            hint="Claim the node again or extend the lease before step_begin",
            details={
                "check": "expires_at_epoch_ms",
                "expires_at_epoch_ms": expires_at,
                "now_epoch_ms": now_ms,
            },
        )
    return raw


def _validated_scope(scope: object) -> tuple[str, ...]:
    if not isinstance(scope, tuple) or not scope:
        _invalid("scope must be a non-empty tuple of paths", check="scope")
    normalized: list[str] = []
    for item in cast("tuple[object, ...]", scope):
        path = _normalized_path(item, "scope")
        if path not in normalized:
            normalized.append(path)
    return tuple(sorted(normalized))


def _scoped_path(path: object, scope: tuple[str, ...], *, field_name: str) -> str:
    raw = _normalized_path(path, field_name)
    if not ScopePolicy.scope_contains(scope, (raw,)):
        raise AconsoleError(
            code=ErrorCode.SCOPE_VIOLATION,
            category=ErrorCategory.DOMAIN,
            message=f"Path '{raw}' is outside the confirmed node scope",
            hint="Read only files inside the node's declared paths",
            details={"check": "scope", "path": raw, "scope": list(scope)},
        )
    return raw


def _normalized_path(path: object, field_name: str) -> str:
    if not isinstance(path, str) or not path or "\x00" in path:
        _invalid(f"{field_name} must be a non-empty path", check=field_name)
    if "\\" in path or path.startswith(("/", "~")):
        raise AconsoleError(
            code=ErrorCode.SCOPE_VIOLATION,
            category=ErrorCategory.SECURITY,
            message=f"{field_name} must be project-relative",
            details={"check": "path", "path": path},
        )
    components = ScopePolicy.normalize_prefix(path)
    if not components:
        _invalid(f"{field_name} must name a file or directory", check=field_name)
    return "/".join(components)


def _scoped_dependencies(
    inputs: StepContextInputs,
    scope: tuple[str, ...],
    project_id: str,
) -> tuple[DependencyInput, ...]:
    reachable = _blast_paths(inputs, project_id)
    selected: list[DependencyInput] = []
    for dependency in inputs.dependencies:
        raw = _as_object(dependency)
        if not isinstance(raw, DependencyInput):
            _invalid("dependencies must contain DependencyInput values", check="dependencies")
        distance = _distance(raw.distance)
        if distance > _MAX_DISTANCE:
            continue
        path = _normalized_path(raw.path, "dependency.path")
        if not ScopePolicy.scope_contains(scope, (path,)):
            continue
        if reachable is not None and path not in reachable:
            continue
        source = _text(raw.source, "dependency.source")
        selected.append(
            DependencyInput(
                path=path,
                source=source,
                distance=distance,
                signatures=raw.signatures,
                cached_skeleton=raw.cached_skeleton,
                previous_interface_hash=raw.previous_interface_hash,
            ),
        )
    selected.sort(key=lambda item: (item.distance, item.path))
    return tuple(selected)


def _blast_paths(inputs: StepContextInputs, project_id: str) -> set[str] | None:
    blast = inputs.blast
    if blast is None or not blast.seeds or blast.parents is None:
        return None
    result = ReadBlastRadius(blast.parents).read(project_id, blast.seeds)
    paths = {
        _normalized_path(blast.symbol_paths[symbol], "blast.symbol_paths")
        for symbol in result
        if symbol in blast.symbol_paths
    }
    return paths or None


def _dependency_sections(
    dependencies: tuple[DependencyInput, ...],
) -> tuple[tuple[Section, ...], tuple[tuple[str, str, str | None], ...]]:
    sections: list[Section] = []
    hashed: list[tuple[str, str, str | None]] = []
    for dependency in dependencies:
        body, body_hash, interface_hash = _dependency_body(dependency)
        sections.append(
            Section(
                kind="dependency",
                id=dependency.path,
                body=body,
                priority=_DEPENDENCY_PRIORITY + dependency.distance,
                mandatory=True,
            ),
        )
        hashed.append((dependency.path, body_hash, interface_hash))
    return tuple(sections), tuple(hashed)


def _dependency_body(
    dependency: DependencyInput,
) -> tuple[str, str, str | None]:
    computed = hashes(dependency.source, dependency.signatures)
    if (
        dependency.cached_skeleton is not None
        and dependency.previous_interface_hash is not None
        and dependency.previous_interface_hash == computed.interface_hash
    ):
        return dependency.cached_skeleton, computed.body_hash, computed.interface_hash

    if not dependency.path.endswith(".py"):
        return _compact_source(dependency.source), computed.body_hash, computed.interface_hash

    parsed = ParsedPythonModule.parse(dependency.path, dependency.source)
    try:
        skeleton = compress(parsed, target=False)
    except InvalidPythonModule as error:
        skeleton = f"# interface unavailable: {error}"
    return skeleton, computed.body_hash, computed.interface_hash


def _compact_source(source: str) -> str:
    """Keep a non-Python dependency to a bounded one-line-per-file summary."""
    lines = tuple(line.rstrip() for line in source.splitlines() if line.strip())
    if not lines:
        return ""
    return "\n".join(lines[:8])


def _pinned_concepts(
    project_id: str,
    pins: tuple[ConceptPin, ...],
    revisions: tuple[ConceptRevision, ...],
) -> tuple[tuple[tuple[str, int], ...], tuple[ConceptRevision, ...]]:
    loaded = {
        (revision.concept_slug, revision.revision_num): revision
        for revision in sorted(
            revisions,
            key=lambda item: (item.concept_slug, item.revision_num, item.revision_id),
        )
    }
    ordered: list[tuple[str, int]] = []
    selected: list[ConceptRevision] = []
    for pin in sorted(pins, key=lambda item: (item.slug, item.revision)):
        slug = validated_slug(pin.slug)
        revision_num = _positive_int(pin.revision, "pinned_concepts.revision")
        key = (slug, revision_num)
        revision = loaded.get(key)
        if revision is None:
            raise AconsoleError(
                code=ErrorCode.CONCEPT_REVISION_CONFLICT,
                category=ErrorCategory.DOMAIN,
                message=(f"Pinned concept revision '{slug}@{revision_num}' is not available"),
                hint="Read the pinned revision before building the step context",
                details={
                    "check": "pinned_revision",
                    "slug": slug,
                    "revision": revision_num,
                },
            )
        if revision.project_id != project_id:
            raise AconsoleError(
                code=ErrorCode.SCOPE_VIOLATION,
                category=ErrorCategory.SECURITY,
                message=f"Concept '{slug}' belongs to another project",
                details={
                    "check": "concept_project",
                    "project_id": project_id,
                    "stored_project_id": revision.project_id,
                },
            )
        ordered.append(key)
        selected.append(revision)
    return tuple(ordered), tuple(selected)


def _stable_sections(
    inputs: StepContextInputs,
    scope: tuple[str, ...],
    dependencies: tuple[Section, ...],
    pins: tuple[tuple[str, int], ...],
) -> tuple[Section, ...]:
    sections: list[Section] = []
    direction = _text(inputs.direction, "direction")
    if direction:
        sections.append(
            Section(
                kind="direction",
                id="L0",
                body=direction,
                priority=0,
                mandatory=True,
            ),
        )
    contract = _text(inputs.contract, "contract")
    if contract:
        sections.append(
            Section(
                kind="contract",
                id="L1",
                body=contract,
                priority=1,
                mandatory=True,
            ),
        )
    sections.append(
        Section(
            kind="scope",
            id="node",
            body="\n".join(scope),
            priority=2,
            mandatory=True,
        ),
    )
    if pins:
        sections.append(
            Section(
                kind="concept_index",
                id="pinned",
                body="\n".join(f"{slug}@{revision}" for slug, revision in pins),
                priority=3,
                mandatory=True,
            ),
        )
    sections.extend(dependencies)
    return tuple(sections)


def _concept_sections(revisions: tuple[ConceptRevision, ...]) -> tuple[Section, ...]:
    sections: list[Section] = []
    for index, revision in enumerate(revisions):
        sections.append(
            Section(
                kind="concept",
                id=f"{revision.concept_slug}@{revision.revision_num}",
                body=_concept_body(revision),
                priority=_CONCEPT_PRIORITY + index,
                mandatory=True,
            ),
        )
    return tuple(sections)


def _concept_body(revision: ConceptRevision) -> str:
    body: ConceptBody = revision.body
    header = [
        f"slug: {revision.concept_slug}",
        f"revision: {revision.revision_num}",
    ]
    if body.title:
        header.append(f"title: {body.title}")
    if body.summary:
        header.append(f"summary: {body.summary}")
    if body.markdown_content:
        header.append("markdown:")
        header.append(body.markdown_content)
    if body.sources:
        header.append("sources:")
        header.extend(_source_line(source) for source in body.sources)
    return "\n".join(header)


def _source_line(source: object) -> str:
    if isinstance(source, str):
        return f"- {source}"
    if isinstance(source, ConceptSource):
        return _source_text(source.url, source.title)
    if isinstance(source, Mapping):
        mapping = cast("Mapping[str, object]", source)
        return _source_text(mapping.get("url", ""), mapping.get("title", ""))
    return f"- {source}"


def _source_text(url: object, title: object) -> str:
    return f"- {url} {title}".rstrip()


def _prefix_section(prefix_sha256: str, reused: bool) -> Section:
    body = f"sha256: {prefix_sha256}\nreused: {'true' if reused else 'false'}"
    return Section(
        kind="prefix",
        id="sha256",
        body=body,
        priority=_PREFIX_PRIORITY,
        mandatory=True,
    )


def _lease_section(lease: LeaseSnapshot) -> Section:
    body = "\n".join(
        (
            f"lease_id: {lease.lease_id}",
            f"attempt_id: {lease.attempt_id}",
            f"fence: {lease.fence}",
            f"revision: {lease.revision}",
            f"expires_at_epoch_ms: {lease.expires_at_epoch_ms}",
            f"cursor: {lease.cursor}",
        ),
    )
    return Section(
        kind="lease",
        id="execution",
        body=body,
        priority=_LEASE_PRIORITY,
        mandatory=True,
    )


def _required_id(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        _invalid(f"{field_name} must be a non-empty string", check=field_name)
    return value


def _optional_id(value: object, field_name: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or "\x00" in value:
        _invalid(f"{field_name} must be a string", check=field_name)
    return value


def _non_negative_int(value: object, field_name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        _invalid(f"{field_name} must be a non-negative integer", check=field_name)
    return value


def _positive_int(value: object, field_name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        _invalid(f"{field_name} must be a positive integer", check=field_name)
    return value


def _distance(value: object) -> int:
    return _non_negative_int(value, "dependency.distance")


def _text(value: object, field_name: str) -> str:
    if not isinstance(value, str):
        _invalid(f"{field_name} must be text", check=field_name)
    return value


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _as_object(value: object) -> object:
    return value


def _invalid(message: str, **details: object) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )
