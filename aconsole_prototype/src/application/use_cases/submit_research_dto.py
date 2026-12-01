"""Input and result DTOs for the K04 single research job.

``ResearchRequest`` keeps the exportable context fields and the explicit secret
values that K03 must remove. Alias fields let existing research call sites pass
``text``/``query``/``prompt``, ``context``, or ``secrets`` without rewriting the
payload first. ``RedactedRequest`` is the only payload handed to a worker or a
provider: it never contains the explicit secret values.

``JobRef`` is the stable pointer returned for an idempotent submit. ``created``
tells the caller whether this call inserted the queued row or replayed an
existing job, so a worker is started exactly once per job.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ResearchRequest:
    """One research submission before redaction."""

    fields: tuple[str, ...] = ()
    explicit_secret_values: tuple[str, ...] = ()
    mode: str = "perplexity_deep"
    focus: str = "internet"
    text: str = ""
    query: str = ""
    prompt: str = ""
    context: tuple[str, ...] = ()
    secrets: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        fields = self.fields or self.context
        if not fields:
            single = self.text or self.query or self.prompt
            if single:
                fields = (single,)
        object.__setattr__(self, "fields", tuple(fields))
        secrets = self.explicit_secret_values or self.secrets
        object.__setattr__(self, "explicit_secret_values", tuple(secrets))
        object.__setattr__(self, "mode", self.mode or "perplexity_deep")
        object.__setattr__(self, "focus", self.focus or "internet")


@dataclass(frozen=True, slots=True)
class RedactedRequest:
    """The redacted export fields that may cross the provider boundary."""

    fields: tuple[str, ...] = ()
    mode: str = "perplexity_deep"
    focus: str = "internet"
    replacements: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "fields", tuple(self.fields))

    @property
    def text(self) -> str:
        """The joined redacted context, suitable for a provider prompt."""
        return "\n".join(self.fields)

    @property
    def byte_count(self) -> int:
        """UTF-8 size of the redacted export."""
        return sum(len(field.encode("utf-8")) for field in self.fields)


@dataclass(frozen=True, slots=True)
class JobRef:
    """The stable job pointer returned for one request id."""

    job_id: str
    project_id: str = ""
    request_id: str = ""
    digest: str = ""
    status: str = "queued"
    created: bool = False

    @property
    def id(self) -> str:
        """Alias used by callers that name the job pointer ``id``."""
        return self.job_id

    @property
    def reused(self) -> bool:
        """True when an equal request replayed an already committed job."""
        return not self.created


@dataclass(frozen=True, slots=True)
class ResearchTask:
    """One task for the worker; the payload is already redacted."""

    job_id: str
    project_id: str
    request_id: str
    request: RedactedRequest

    @property
    def fields(self) -> tuple[str, ...]:
        """The redacted export fields handed to the provider."""
        return self.request.fields


@dataclass(frozen=True, slots=True)
class SubmissionDiagnostics:
    """Safe diagnostic counters; never the export text or secret values."""

    job_id: str
    project_id: str
    request_id: str
    replacements: int
    field_count: int
    byte_count: int


__all__ = [
    "JobRef",
    "RedactedRequest",
    "ResearchRequest",
    "ResearchTask",
    "SubmissionDiagnostics",
]
