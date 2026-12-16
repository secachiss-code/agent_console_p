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
    new_dialog: bool = False
    """Show no dialog: the person starts a new one. Not together with ``dialog``."""


class ConceptSaveParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """``slug`` empty creates a concept; otherwise ``revision`` is the one the editor opened and
    must still be the current one."""

    title: str
    markdown: str
    slug: str = ""
    revision: int = 0


class ConceptRestoreParams(msgspec.Struct, frozen=True, kw_only=True,
                           forbid_unknown_fields=True):
    """A new revision from the text, title and sources of ``revision``, while ``head`` is
    still the current one."""

    slug: str
    revision: int
    head: int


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
    request_id: str = ""
    """Stable for one action of a person: a repeat returns the question created first."""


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
    """``pending``, ``applied``, ``rejected``, ``done``, ``failed``, ``conflict`` (the concept
    changed since it was proposed) or ``stale`` (its base is not known)."""
    result: str
    reported: bool
    base_revision: int = 0
    """The revision of the concept the model saw when it proposed this."""
    answer_id: str = ""
    decided: str = ""
    """``apply`` or ``reject`` once a person decided."""
    file: bool = False
    """The result holds the text of a project file."""


class ConceptState(msgspec.Struct, frozen=True, kw_only=True):
    concepts: tuple[ConceptItem, ...]
    providers: tuple[WebProviderView, ...]
    selected: str | None = None
    title: str = ""
    markdown: str = ""
    revision: int = 0
    current: int = 0
    """The current revision; ``revision`` may show an earlier one."""
    title_inferred: bool = False
    """The shown revision is older than titles kept with revisions: ``title`` is today's."""
    new_dialog: bool = False
    files: bool = False
    sources: tuple[WebSource, ...] = ()
    dialogs: tuple[WebTaskView, ...] = ()
    dialog: str | None = None
    messages: tuple[WebMessageView, ...] = ()
    calls: tuple[ConceptCallView, ...] = ()
    """Every waiting proposal of ``dialog``, and the latest of the others."""
    blocked: str = ""
    """Why the next question of ``dialog`` waits: ``processing``, ``decisions`` or the reason
    of its head question."""
