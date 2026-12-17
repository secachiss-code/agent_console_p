"""The failure of a start whose own rollback overran its window."""

from __future__ import annotations


class RollbackTimeout(Exception):
    """A failed start could not release what it created within its window.

    The process entry exits with 124, as after a stop that ran out of time.
    """


__all__ = ["RollbackTimeout"]
