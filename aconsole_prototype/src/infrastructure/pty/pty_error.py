"""Predictable failure of a live PTY master."""

from __future__ import annotations


class PtyError(RuntimeError):
    """The master is closed, or its input queue refused a new chunk."""
