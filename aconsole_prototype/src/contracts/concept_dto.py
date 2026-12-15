"""The Concepts tab: concepts, their revisions and the work of a web model on them."""

from __future__ import annotations

import msgspec

from contracts.web_dto import WebMessageView, WebProviderView, WebSource, WebTaskView


class ConceptReadParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Without ``slug``, the concept changed last; ``revision`` 0 is the current one."""

    slug: str = ""
    revision: int = 0
    dialog: str = ""
    """A dialog of the concept to show; empty for the one changed last."""


class ConceptSaveParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """``slug`` empty creates a concept; otherwise ``revision`` must still be the current one."""

    title: str
    markdown: str
    slug: str = ""
    revision: int = 0


class ConceptRefParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    slug: str


class ConceptConfigureParams(msgspec.Struct, frozen=True, kw_only=True,
                             forbid_unknown_fields=True):
    slug: str
    files: bool
    """The web model may read files of the project: their text goes to the site."""


class ConceptAskParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Continue ``dialog``, or start one with ``provider_id`` that knows the concept and tools."""

    slug: str
    text: str
    dialog: str = ""
    provider_id: str = ""
    mode_id: str = ""


class ConceptDecideParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    call_id: str
    apply: bool


class ConceptItem(msgspec.Struct, frozen=True, kw_only=True):
    slug: str
    title: str
    revision: int
    updated_at_ms: int


class ConceptCallView(msgspec.Struct, frozen=True, kw_only=True):
    """A tool call of the model: ``pending`` waits for a person."""

    call_id: str
    task_id: str
    tool: str
    args: str
    """The JSON arguments as the model wrote them."""
    state: str
    result: str
    reported: bool


class ConceptState(msgspec.Struct, frozen=True, kw_only=True):
    concepts: tuple[ConceptItem, ...]
    providers: tuple[WebProviderView, ...]
    selected: str | None = None
    title: str = ""
    markdown: str = ""
    revision: int = 0
    current: int = 0
    """The current revision; ``revision`` may show an earlier one."""
    files: bool = False
    sources: tuple[WebSource, ...] = ()
    dialogs: tuple[WebTaskView, ...] = ()
    dialog: str | None = None
    messages: tuple[WebMessageView, ...] = ()
    calls: tuple[ConceptCallView, ...] = ()
