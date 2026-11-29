"""Async profile port added by I18.

I16 normalizes findings. I17 yields a verified profile. Neither card, and
not the synchronous ``ICheckProvider.run``, accepts AnalysisTarget and a
deadline or returns stage output. B04, T12, and W14 read ``CiProfileReport``;
they do not define this port. The execution adapter reaps the child and
caps diagnostic output.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from application.interfaces.outbound.analysis_target import AnalysisTarget
from domain.quality.ci_profile_report_dto import CiProfileReport


class VerifiedCiStage(Protocol):
    """One allowlisted stage: name, stack, exec vector, and sandbox."""

    @property
    def name(self) -> str: ...

    @property
    def stack(self) -> str: ...

    @property
    def argv(self) -> tuple[str, ...]: ...

    @property
    def sandbox(self) -> str: ...


class VerifiedCiProfile(Protocol):
    """Profile I17 already admitted. The runner must not split argv."""

    @property
    def version(self) -> int: ...

    @property
    def fail_fast(self) -> bool: ...

    @property
    def stages(self) -> Sequence[VerifiedCiStage]: ...


class ICiProfileRunner(Protocol):
    """Run a verified profile in AnalysisTarget until ``deadline``."""

    async def run_profile(
        self,
        profile: VerifiedCiProfile,
        *,
        target: AnalysisTarget,
        deadline: float,
    ) -> CiProfileReport:
        """Return stage results. ``deadline`` is an absolute loop time."""
        ...
