"""Work a person does in a browser account: catalog, tasks and their commands.

AConsole prepares the text and keeps the answer. Signing in, choosing the mode
and sending happen on the site itself.
"""

from __future__ import annotations

import msgspec


class WebMode(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """``documented``: the provider's own help names this mode for this kind of account."""

    id: str
    title: str
    documented: bool
    hint: str = ""


class WebProvider(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    id: str
    title: str
    url: str
    hosts: tuple[str, ...]
    """Where a saved link to a conversation may lead, subdomains included."""
    terms: str = ""
    """Why sending and taking the answer by itself needs a decision of a person here."""
    modes: tuple[WebMode, ...]


class WebCatalog(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    providers: tuple[WebProvider, ...]


class WebModeCheck(msgspec.Struct, frozen=True, kw_only=True):
    """What a person saw in the account."""
    provider_id: str
    mode_id: str
    available: bool
    checked_at_ms: int


class WebSkill(msgspec.Struct, frozen=True, kw_only=True):
    id: str
    title: str
    description: str
    version: str
    body: str


class WebAskParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """A question of a person: the first one starts a conversation, others continue it."""

    text: str
    task_id: str | None = None
    provider_id: str = ""
    mode_id: str = ""
    skill_id: str = ""
    """The site, the mode and the skill are chosen with the first question only."""


class WebTaskParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    task_id: str


class WebKeepParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Make a concept of one answer; a later one becomes its next revision."""

    task_id: str
    message_id: str


class WebOpenParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Open the site of a task or of a provider; without both, AConsole itself."""

    task_id: str | None = None
    provider_id: str | None = None
    companion: bool = False
    """The companion has opened the site already: only note that the task was sent."""


class WebSource(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    url: str
    title: str = ""


class WebImportParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    task_id: str
    text: str
    reply_id: str = ""
    """Names the answer on the site: the same one again replaces its earlier text."""
    session_url: str = ""
    sources: tuple[WebSource, ...] = ()
    """Links of the copied page that its plain text does not contain."""


class WebConfigureParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """The automatic work of a site, or how agents may ask."""
    provider_id: str = ""
    auto: bool | None = None
    agents: str = ""
    """``session``: a person allows the first question of a session; ``free``: none."""


class WebJob(msgspec.Struct, frozen=True, kw_only=True):
    """A question of an agent for the companion: sent and answered without a person."""
    task_id: str
    provider_id: str
    url: str
    resumed: bool
    mode: str
    prompt: str
    send: bool
    """False for a first question in another mode: a person switches it on the site."""


class WebVerifyParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """``available`` is ``None`` to forget the mark."""

    provider_id: str
    mode_id: str
    available: bool | None


class WebModeView(msgspec.Struct, frozen=True, kw_only=True):
    id: str
    title: str
    hint: str
    documented: bool
    available: bool | None
    checked_at_ms: int | None


class WebProviderView(msgspec.Struct, frozen=True, kw_only=True):
    id: str
    title: str
    url: str
    terms: str
    auto: bool
    """The companion sends the question and takes the answer without a click."""
    modes: tuple[WebModeView, ...]


class WebSkillView(msgspec.Struct, frozen=True, kw_only=True):
    id: str
    title: str
    description: str
    version: str


class WebTaskView(msgspec.Struct, frozen=True, kw_only=True):
    """One conversation with one site."""

    task_id: str
    provider_id: str
    mode_id: str
    skill_id: str
    skill_version: str
    title: str
    prompt: str
    """The exact text to send for the last question."""
    state: str
    """``draft``, ``sent`` (the last question went to the site) or ``imported`` (answered)."""
    session_url: str
    updated_at_ms: int
    origin_session: str = ""
    hold: str = ""
    """An agent's question: ``approval`` while a person decides, ``refused`` after a no."""


class WebMessageView(msgspec.Struct, frozen=True, kw_only=True):
    message_id: str
    role: str
    """``question`` or ``answer``."""
    text: str
    created_at_ms: int


class WebCompanion(msgspec.Struct, frozen=True, kw_only=True):
    """The browser extension of this build, ready to be installed from ``folder``."""

    folder: str
    version: str


class WebState(msgspec.Struct, frozen=True, kw_only=True):
    providers: tuple[WebProviderView, ...]
    skills: tuple[WebSkillView, ...]
    tasks: tuple[WebTaskView, ...]
    obstacle: str
    """Why the browser cannot be started here, or an empty text."""
    selected: str | None = None
    messages: tuple[WebMessageView, ...] = ()
    """The conversation ``selected``, oldest first."""
    companion: WebCompanion | None = None
    agents: str = "session"
    jobs: tuple[WebJob, ...] = ()
    """Questions of agents for the companion; ``web.pending`` only."""
