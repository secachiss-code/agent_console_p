"""Recognise a finding again after the file around it has changed."""

from __future__ import annotations

from domain.analysis.check_keys import digest


def fingerprint(rule: str, path: str, source_line: str) -> str:
    """Identity of a finding that survives a shift of lines and reindentation."""
    return digest(rule, path, " ".join(source_line.split()))
