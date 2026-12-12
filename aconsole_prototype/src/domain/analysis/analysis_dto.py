"""Values shared by the index, the check queue and the readers."""

from __future__ import annotations

from dataclasses import dataclass, field

from domain.analysis.analysis_enums import (
    CheckKind,
    CheckScope,
    CheckTrigger,
    FileState,
    RunState,
    TargetState,
)
from domain.quality.finding_enums import FindingSeverity


@dataclass(frozen=True, slots=True)
class FileRecord:
    """One file of the inventory; ``digest`` is the hash of the bytes that were parsed."""

    path: str
    digest: str
    size: int
    state: FileState
    error: str = ""


@dataclass(frozen=True, slots=True)
class CheckSpec:
    """One check declared by an extension package."""

    check_id: str
    title: str
    kind: CheckKind
    scope: CheckScope
    trigger: CheckTrigger
    files: tuple[str, ...]
    inputs: tuple[str, ...] = ()
    timeout_s: int = 60


@dataclass(frozen=True, slots=True)
class EnabledCheck:
    """A check switched on for a project, pinned to a package and its settings."""

    extension_id: str
    package_sha256: str
    spec: CheckSpec
    settings_json: str = "{}"

    @property
    def key(self) -> tuple[str, str]:
        return self.extension_id, self.spec.check_id


@dataclass(frozen=True, slots=True)
class Target:
    """The newest wanted report of one check for a file, or for the project (``""``)."""

    extension_id: str
    check_id: str
    scope: str
    input_key: str
    tool_key: str
    state: TargetState = TargetState.PENDING
    run_id: str | None = None


@dataclass(frozen=True, slots=True)
class Finding:
    rule: str
    severity: FindingSeverity
    path: str
    line: int
    column: int
    message: str
    fingerprint: str = ""


@dataclass(frozen=True, slots=True)
class FunctionTime:
    name: str
    path: str
    line: int
    calls: int
    total_ms: float
    own_ms: float


@dataclass(frozen=True, slots=True)
class Measurement:
    scenario: str
    duration_ms: float
    functions: tuple[FunctionTime, ...] = ()


@dataclass(frozen=True, slots=True)
class Report:
    findings: tuple[Finding, ...] = ()
    measurement: Measurement | None = None


@dataclass(frozen=True, slots=True)
class Run:
    run_id: str
    extension_id: str
    check_id: str
    kind: CheckKind
    package_sha256: str
    revision: int
    trigger: CheckTrigger
    state: RunState
    files: int
    started_at_ms: int
    finished_at_ms: int | None = None
    reason: str = ""
    measurement: Measurement | None = None


@dataclass(frozen=True, slots=True)
class LocatedFinding:
    """A current finding together with the check and the scope that reported it."""

    extension_id: str
    check_id: str
    scope: str
    tool_key: str
    finding: Finding


@dataclass(frozen=True, slots=True)
class Baseline:
    """What a session saw at its first start.

    ``tools`` holds the tool key of every check enabled then. ``scopes`` maps a
    scope to ``True`` when it had a fresh report. A scope that is absent did not
    exist yet, so everything found in it appeared during the session.
    """

    revision: int
    created_at_ms: int
    tools: dict[tuple[str, str], str] = field(default_factory=dict)
    scopes: dict[tuple[str, str, str], bool] = field(default_factory=dict)
    findings: dict[tuple[str, str, str], tuple[FindingSeverity, ...]] = field(
        default_factory=dict)
    """Severities by extension, check and fingerprint."""
