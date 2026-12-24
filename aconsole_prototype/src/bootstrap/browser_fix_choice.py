"""The findings a start of «Исправить» takes, and the preview that names them first."""

from __future__ import annotations

from application.interfaces.outbound.project_state_protocol import FindingsFilter
from bootstrap.finding_fixes import FindingFixes
from bootstrap.fix_batch_views import OPEN
from bootstrap.project_analysis import ProjectAnalysis
from contracts import finding_fix_dto as dto
from contracts.fix_batch_dto import FixPreview
from contracts.fix_command_dto import FixPreviewParams
from domain.analysis.check_keys import digest

_PAGE = 500


def choice_filter(choice: dto.FixChoice) -> FindingsFilter:
    """The same filter as the findings list, so a group means exactly its findings."""
    return FindingsFilter(choice.path.removeprefix("./").rstrip("/"), choice.rule,
                          choice.severity, choice.since_start, choice.extension, choice.check_id,
                          choice.search.strip()[:200], choice.role)


async def chosen_targets(
    analysis: ProjectAnalysis, session_id: str | None, choice: dto.FixChoice, limit: int,
) -> tuple[dto.FixTarget, ...]:
    """The findings of the filtered list, in its order, at most ``limit``."""
    chosen = choice_filter(choice)
    found: list[dto.FixTarget] = []
    after: int | None = None
    while len(found) < limit:
        part = await analysis.findings(session_id, chosen, after=after, limit=_PAGE)
        for marked in part.items:
            item, finding = marked.item, marked.item.finding
            found.append(dto.FixTarget(
                extension_id=item.extension_id, check_id=item.check_id, rule=finding.rule,
                path=finding.path, line=finding.line, message=finding.message,
                severity=finding.severity.value))
        if len(part.items) < _PAGE:
            break
        after = part.items[-1].position
    return tuple(found[:limit])


async def preview(
    analysis: ProjectAnalysis, fixes: FindingFixes, raw: FixPreviewParams, limit: int,
) -> FixPreview:
    if raw.choice is not None:
        total = (await analysis.findings(raw.session_id, choice_filter(raw.choice), after=None,
                                         limit=1)).total
        targets = await chosen_targets(analysis, raw.session_id, raw.choice, limit)
    else:
        targets = raw.findings[:limit]
        total = len(raw.findings)
    waiting = {(item.target.extension_id, item.target.check_id, item.target.rule,
                item.target.path, item.target.line, item.target.message)
               for item in fixes.history.items.values() if item.state in OPEN}
    duplicates = sum((target.extension_id, target.check_id, target.rule, target.path,
                      target.line, target.message) in waiting for target in targets)
    checks = {(target.extension_id, target.check_id) for target in targets}
    auto = any(check is not None and check.spec.fixes
               for check in (analysis.queue.checks.get(key) for key in checks))
    version = targets_version(targets)
    return FixPreview(total=total, queueable=len(targets) - duplicates, duplicates=duplicates,
                      limit=limit, over_limit=total > limit, auto=auto, version=version,
                      choice=raw.choice)


def targets_version(targets: tuple[dto.FixTarget, ...]) -> str:
    """Names the make-up of a choice: the start compares it with the preview's."""
    return digest(*(f"{target.path}:{target.line}:{target.rule}:{target.message}"
                    for target in targets))[:16]
