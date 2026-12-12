"""Tell which current findings appeared or grew since a session started."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from domain.analysis.analysis_dto import Baseline, LocatedFinding
from domain.analysis.analysis_enums import SessionMark
from domain.analysis.check_keys import digest
from domain.quality.finding_enums import FindingSeverity

_RANK = {FindingSeverity.INFO: 0, FindingSeverity.WARNING: 1, FindingSeverity.ERROR: 2}


def rank(severity: FindingSeverity) -> int:
    return _RANK[severity]


def fingerprint(rule: str, path: str, source_line: str) -> str:
    """Identity of a finding that survives a shift of lines and reindentation."""
    return digest(rule, path, " ".join(source_line.split()))


def mark_findings(
    current: Iterable[LocatedFinding], baseline: Baseline | None,
) -> list[tuple[LocatedFinding, SessionMark]]:
    """Pair every finding with its mark, in the given order.

    Equal fingerprints are matched as a multiset: the most severe current one
    takes the most severe saved one, and those left over are new.
    """
    items = list(current)
    marks = [SessionMark.NO_BASE] * len(items)
    groups: defaultdict[tuple[str, str, str], list[int]] = defaultdict(list)
    for index, item in enumerate(items):
        if baseline is not None and _comparable(item, baseline):
            groups[item.extension_id, item.check_id, item.finding.fingerprint].append(index)
    for key, indexes in groups.items():
        saved = [] if baseline is None else sorted(
            map(rank, baseline.findings.get(key, ())), reverse=True)
        indexes.sort(key=lambda index: -rank(items[index].finding.severity))
        for place, index in enumerate(indexes):
            if place >= len(saved):
                marks[index] = SessionMark.NEW
            elif rank(items[index].finding.severity) > saved[place]:
                marks[index] = SessionMark.WORSE
            else:
                marks[index] = SessionMark.KNOWN
    return list(zip(items, marks, strict=True))


def _comparable(item: LocatedFinding, baseline: Baseline) -> bool:
    check = (item.extension_id, item.check_id)
    if baseline.tools.get(check) != item.tool_key:
        return False
    return baseline.scopes.get((*check, item.scope), item.scope != "")
