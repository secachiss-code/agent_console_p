"""The queue of web questions: claims and deliveries of the browser extension, decisions of a
person."""

from __future__ import annotations

import msgspec

from contracts.web_work_dto import WebFileView, WebSent

WEB_PROTOCOL = 3
"""The protocol of the daemon, the page and the browser extension: older parts get no work."""


class WebSource(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    url: str
    title: str = ""


class WebImportParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    task_id: str
    text: str
    question_id: str = ""
    """The question answered; empty for the head of the dialog, chosen by a person."""
    attempt_id: str = ""
    """The attempt of the browser extension that took the answer; empty for a person."""
    reply_id: str = ""
    """Names the answer on the site: the same one again with the same text changes nothing."""
    history_only: bool = False
    """A late answer to a finished question, kept in its history by a person."""
    session_url: str = ""
    sources: tuple[WebSource, ...] = ()
    """Links of the copied page that its plain text does not contain."""


class WebClaimParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """A page with the browser extension asks for one question to prepare."""

    protocol: int
    instance: str
    """The extension installation; an attempt belongs to it."""


class WebJob(msgspec.Struct, frozen=True, kw_only=True):
    """One question for the companion, claimed for one attempt."""
    task_id: str
    question_id: str
    attempt_id: str
    provider_id: str
    url: str
    resumed: bool
    mode: str
    prompt: str
    send: bool
    """False for a first question in another mode: a person switches it and sends it."""
    lease_ms: int
    files: tuple[WebFileView, ...] = ()
    """Attached on the site before the text; their contents come by ``web.file``."""


class WebClaim(msgspec.Struct, frozen=True, kw_only=True):
    job: WebJob | None = None
    reason: str = ""
    """Why nothing was given: ``protocol_outdated``, or empty when there is no work."""


class WebDeliveryParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """``renew``, ``needs_user``, ``begin_send``, ``sent`` or ``uncertain`` of one attempt."""

    task_id: str
    question_id: str
    attempt_id: str
    event: str
    reason: str = ""


class WebDelivery(msgspec.Struct, frozen=True, kw_only=True):
    state: str
    granted: bool = False
    """``begin_send`` only: this reply is the one right to click send."""
    window_ms: int = 0
    reason: str = ""


class WebResolveParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """A decision of a person about one question."""

    task_id: str
    question_id: str
    action: str


class WebQuestionView(msgspec.Struct, frozen=True, kw_only=True):
    question_id: str
    seq: int
    turn: str
    """``human``, ``agent`` or ``tool_results``."""
    state: str
    reason: str
    granted: bool
    """AConsole has once been allowed to click send for it."""
    answer_id: str
    title: str
    sent: WebSent | None = None
    """What the text made for the site consists of, in estimated tokens."""
    answer_tokens: int = 0
