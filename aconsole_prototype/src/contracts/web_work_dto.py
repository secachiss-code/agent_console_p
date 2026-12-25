"""What a web model of a person's dialog works with: files, tools, skills and estimated tokens."""

from __future__ import annotations

import msgspec


class WebFileView(msgspec.Struct, frozen=True, kw_only=True):
    """A file that goes to a site as it is, not as text."""
    file_id: str
    name: str
    mime: str
    size: int


class WebCallView(msgspec.Struct, frozen=True, kw_only=True):
    """One tool that the model asked for in an answer."""
    call_id: str
    answer_id: str
    tool: str
    args: str
    state: str
    """``done`` or ``failed``."""
    note: str = ""
    """Why it failed, or an empty text."""
    file: str = ""
    """The name of the file that goes to the site, or an empty text."""


class WebSent(msgspec.Struct, frozen=True, kw_only=True):
    """Estimated tokens of the text made for the site, by its parts."""
    question: int = 0
    history: int = 0
    skills: int = 0
    tools: int = 0
    results: int = 0


class WebOptions(msgspec.Struct, frozen=True, kw_only=True):
    """What the models of one session may use."""
    tools: bool = True
    skills: tuple[str, ...] = ()


class WebOptionsParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """``None`` leaves a choice as it is; without both the options are only read."""
    session_id: str
    tools: bool | None = None
    skills: tuple[str, ...] | None = None


class WebAttachParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """The next part of a file a person adds to a question; ``data`` is base64."""
    session_id: str
    upload_id: str
    name: str
    mime: str
    size: int
    offset: int
    data: str


class WebAttached(msgspec.Struct, frozen=True, kw_only=True):
    """``file`` comes with the last part."""
    received: int
    file: WebFileView | None = None


class WebFileParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """The browser extension takes a file of the question it holds, part by part."""
    task_id: str
    question_id: str
    attempt_id: str
    file_id: str
    offset: int


class WebFilePart(msgspec.Struct, frozen=True, kw_only=True):
    data: str
    """Base64."""
    last: bool


class WebReceiveParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """A file the browser has downloaded from the site of a question; ``path`` is on this disk."""
    file_id: str
    task_id: str
    question_id: str
    path: str


class WebSaveFileParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """``path`` is relative to the project; an existing file is never replaced."""
    file_id: str
    path: str


class WebSavedFile(msgspec.Struct, frozen=True, kw_only=True):
    path: str


class WebSkillParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """A skill of the person, for every project; the same title replaces it."""
    title: str
    description: str
    text: str


class WebUsageParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """``session_id`` empty: the whole project."""
    from_ms: int
    to_ms: int
    session_id: str = ""


class WebUsageRow(msgspec.Struct, frozen=True, kw_only=True):
    """Estimated tokens of one site. Sites report none, so these are no exact numbers."""
    provider_id: str
    title: str
    questions: int
    service: int
    """Questions that only carried results of tools; they spend the limit of the site too."""
    sent: int
    received: int
    context: int
    """What the models read again with every question: the visible text of the dialog."""
    last_5h: int
    last_24h: int


class WebUsage(msgspec.Struct, frozen=True, kw_only=True):
    rows: tuple[WebUsageRow, ...]
