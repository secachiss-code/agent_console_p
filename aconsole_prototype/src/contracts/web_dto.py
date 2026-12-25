"""Work a person does in a browser account: catalog, tasks and their commands.

AConsole prepares the text and keeps the answer. Signing in, choosing the mode
and sending happen on the site itself.
"""

from __future__ import annotations

import msgspec

from contracts.web_catalog_dto import WebCatalog as WebCatalog
from contracts.web_catalog_dto import WebMode as WebMode
from contracts.web_catalog_dto import WebModeCheck as WebModeCheck
from contracts.web_catalog_dto import WebProvider as WebProvider
from contracts.web_queue_dto import WEB_PROTOCOL as WEB_PROTOCOL
from contracts.web_queue_dto import WebImportParams as WebImportParams
from contracts.web_queue_dto import WebQuestionView
from contracts.web_queue_dto import WebSource as WebSource
from contracts.web_work_dto import WebCallView, WebFileView, WebOptions


class WebSkill(msgspec.Struct, frozen=True, kw_only=True):
    id: str
    title: str
    description: str
    version: str
    body: str
    origin: str = ""
    """Empty for a skill of AConsole, ``personal`` or ``project``."""


class WebAskParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """A question of a person: the first one starts a conversation, others continue it."""
    text: str
    task_id: str | None = None
    provider_id: str = ""
    mode_id: str = ""
    skill_id: str = ""
    """The site, the mode and the skill are chosen with the first question only."""
    continues: str = ""
    """Only for a new conversation: the dialog of another site that it takes over."""
    session_id: str = ""
    """Only for a new conversation: the work session it belongs to."""
    files: tuple[str, ...] = ()
    """Files added with ``web.attach``; they go to the site as they are."""
    request_id: str = ""
    """Stable for one action of a person: a repeat returns the question created first."""


class WebTaskParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    task_id: str


class WebKeepParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Make a concept of one answer; a later one becomes its next revision."""
    task_id: str
    message_id: str


class WebOpenParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Open the site of a task or of a provider; without both, AConsole itself.

    Opening never says that a question was sent."""
    task_id: str | None = None
    provider_id: str | None = None


class WebConfigureParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """The automatic work of a site, or how agents may ask."""
    provider_id: str = ""
    auto: bool | None = None
    agents: str = ""
    """``session``: a person allows the first question of a session; ``free``: none."""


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
    origin: str = ""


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
    """Kept from revision 0017; the questions carry their own state now."""
    closed: bool = False
    """No more questions go to this conversation of the site."""
    run_owner: str = ""
    """A digest of the CLI run whose agent asked; its approval lasts as long as the run."""
    head_question: str = ""
    head_state: str = ""
    """The exact state of the head question; empty when nothing waits."""
    head_reason: str = ""
    waiting: int = 0
    """Questions after the head that still wait."""
    auto_steps: int = 0
    """Results of tools sent in a row without a question of a person."""
    continues: str = ""
    """The dialog of another site that this one took over."""
    session_id: str = ""
    """The work session of the dialog; empty for a dialog of a concept."""
    asked_at_ms: int = 0
    """The latest question of the dialog: the conversation goes on where it is greatest."""


class WebMessageView(msgspec.Struct, frozen=True, kw_only=True):
    message_id: str
    role: str
    """``question`` or ``answer``."""
    text: str
    created_at_ms: int
    question_id: str = ""
    """The question an answer belongs to; empty when it is not known."""
    provider_id: str = ""
    """The site of a message from another dialog of the conversation."""
    files: tuple[WebFileView, ...] = ()
    """Sent with a question, or made by the site with an answer."""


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
    earlier: tuple[WebMessageView, ...] = ()
    """What was said on the other sites of this conversation, oldest first."""
    companion: WebCompanion | None = None
    agents: str = "session"
    questions: tuple[WebQuestionView, ...] = ()
    """The questions of ``selected`` in their order."""
    calls: tuple[WebCallView, ...] = ()
    """Tools that the models of this conversation asked for."""
    options: WebOptions | None = None
    """Of the session of ``selected``."""
    skills_folder: str = ""
    """Where a person keeps skills of their own."""
    receipt: str = ""
    """The question created or the answer saved by this command."""
