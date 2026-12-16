"""How one question of a web dialog moves from the queue to its answer.

AConsole may click the send button of a site at most once for a question. Once
the right to click was given, the outcome stays unknown until the site shows
the question or a person says what happened; nothing sends it again by itself.
"""

from __future__ import annotations

from typing import Final

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

STATES: Final = ("approval", "queued", "preparing", "needs_user", "submitting", "sent",
                 "uncertain", "answered", "cancelled")
FINAL: Final = frozenset({"answered", "cancelled"})
IN_FLIGHT: Final = frozenset({"preparing", "needs_user", "submitting", "sent", "uncertain"})
"""Such a question keeps its place at the head of the dialog."""
NOT_SENT: Final = frozenset({"approval", "queued", "preparing", "needs_user"})
RESOLVE_ACTIONS: Final = ("confirm_sent", "confirm_not_sent", "resume_preparation",
                          "approve_recovery", "cancel", "finish_without_answer", "close_dialog",
                          "send_manually")
DELIVERY_EVENTS: Final = ("renew", "needs_user", "begin_send", "sent", "uncertain")
LEASE_MS: Final = 30_000
SEND_WINDOW_MS: Final = 5_000
SUBMIT_MS: Final = 120_000
"""A granted click that the site never confirmed becomes uncertain after this."""

_MOVES: Final[dict[str, dict[str, str]]] = {
    "approve": {"approval": "queued"},
    "approve_recovery": {"approval": "queued"},
    "refuse": {"approval": "cancelled"},
    "claim": {"queued": "preparing"},
    "hold": {"queued": "needs_user", "preparing": "needs_user"},
    "send_manually": {"queued": "needs_user", "preparing": "needs_user"},
    "expire": {"preparing": "queued"},
    "revoke": {"preparing": "needs_user"},
    "needs_user": {"preparing": "needs_user"},
    "begin_send": {"preparing": "submitting"},
    "sent": {"submitting": "sent", "uncertain": "sent", "needs_user": "sent"},
    "uncertain": {"submitting": "uncertain"},
    "answer": {"needs_user": "answered", "submitting": "answered", "sent": "answered",
               "uncertain": "answered"},
    "confirm_sent": {"needs_user": "sent", "submitting": "sent", "uncertain": "sent"},
    "confirm_not_sent": {"uncertain": "needs_user", "submitting": "needs_user"},
    "resume_preparation": {"needs_user": "queued"},
    "cancel": {"approval": "cancelled", "queued": "cancelled", "preparing": "cancelled",
               "needs_user": "cancelled"},
    "finish_without_answer": {"submitting": "cancelled", "sent": "cancelled",
                              "uncertain": "cancelled"},
}


def advance(state: str, event: str, granted: bool = False) -> str | None:
    """The next state, or ``None`` when ``event`` does not apply to ``state``.

    A question whose click was granted is never prepared again: it can only be
    confirmed, answered, finished or closed. A person who says it did not go may
    still send it by hand or cancel it.
    """
    if event == "close_dialog":
        return None if state in FINAL else "cancelled"
    if granted and event in ("resume_preparation", "expire", "claim", "hold", "send_manually"):
        return None
    return _MOVES.get(event, {}).get(state)


def cli_state(state: str, reason: str) -> str:
    """The coarse state of ``web_wait`` that older agents understand."""
    if state == "approval":
        return "approval"
    if state == "cancelled":
        return "refused" if reason in ("refused", "approval_timeout") else "answered"
    if state == "answered":
        return "answered"
    if state == "sent":
        return "on_site"
    return "waiting_page"


def needs_person(state: str) -> bool:
    """``web_wait`` returns at once: nothing changes until a person acts."""
    return state in ("needs_user", "uncertain")


ACTIONS: Final[dict[str, str]] = {
    "needs_user": "The person has to act on the site: open the AConsole Web panel.",
    "uncertain": ("AConsole does not know whether the question reached the site. The person "
                  + "checks the site and tells AConsole in the Web panel."),
    "approval": "The person decides whether this question may go to the site.",
    "queued": "The question waits for an AConsole page with the browser extension.",
    "preparing": "The browser extension prepares the question on the site.",
    "submitting": "The browser extension is sending the question.",
    "sent": "The site has the question and is answering.",
}


def web_conflict(message: str, reason: str, **details: object) -> AconsoleError:
    """A request that the state of the question does not allow; ``reason`` is stable."""
    return AconsoleError(ErrorCode.INVALID_PARAMS, ErrorCategory.VALIDATION, message,
                         details={"reason": reason, **details})
