"""Why the usage of a provider session could not be read."""

from typing import final


@final
class UsageSourceError(Exception):
    def __init__(self, detail: str, *, missing: bool = False) -> None:
        super().__init__(detail)
        self.detail = detail
        self.missing = missing
        """The log does not exist (yet): the CLI writes it with the first message."""
