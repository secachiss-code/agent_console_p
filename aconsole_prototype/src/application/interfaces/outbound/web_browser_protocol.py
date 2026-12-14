"""The browser in which a person keeps the accounts."""

from __future__ import annotations

from typing import Protocol


class IWebBrowser(Protocol):
    def obstacle(self) -> str:
        """Why it cannot start here, or an empty text."""
        ...

    async def open(self, url: str) -> None:
        """Show ``url`` in a tab of the profile; start the browser when it is closed."""
        ...
