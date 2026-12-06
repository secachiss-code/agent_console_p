"""I20: detect a parallel edit of one vault note.

The fixture starts from one common revision of a note. The database side edits
the generated managed block, while the vault side edits only the user text.
Because both digests moved away from the base, reconcile must return
``VAULT_SYNC_CONFLICT`` and keep both immutable revisions with their two links.

The remaining branches are checked separately: identical bytes are unchanged,
one edited side is accepted, and two independent edits that converge on the
same bytes are also unchanged. A user-only edit never changes the database
plan status, and a marker-looking line inside a fenced code block stays user
text instead of becoming a generated block boundary.
"""

from __future__ import annotations

import hashlib

import pytest

from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from infrastructure.vault.vault_reconciler import (
    ContentDigest,
    NoteRevision,
    ReconcileKind,
    reconcile,
    reconcile_or_raise,
)

_BASE = (
    b"---\r\n"
    b"slug: index-strategy\r\n"
    b"revision: 2\r\n"
    b"status: in_progress\r\n"
    b"---\r\n"
    b"\r\n"
    b"## User notes\r\n"
    b"Keep this paragraph unchanged.\r\n"
    b"\r\n"
    b"<!-- aconsole:managed:start -->\r\n"
    b"Revision 2. Linked node a.\r\n"
    b"<!-- aconsole:managed:end -->\r\n"
)

_LOCAL = _BASE.replace(
    b"Keep this paragraph unchanged.\r\n",
    b"Keep this paragraph unchanged.\r\nA vault-only paragraph.\r\n",
)
_REMOTE = _BASE.replace(
    b"Revision 2. Linked node a.\r\n",
    b"Revision 3. Linked node a and b.\r\n",
)
_LOCAL_REF = "vault:projects/prj_i20/index-strategy.md"
_REMOTE_REF = "db:prj_i20/index-strategy@3"


def _digest(payload: bytes) -> ContentDigest:
    return ContentDigest(hashlib.sha256(payload).hexdigest())


def _revision(
    payload: bytes,
    reference: str,
    *,
    status: str = "in_progress",
    revision: int = 2,
) -> NoteRevision:
    return NoteRevision(
        content=payload,
        digest=_digest(payload),
        reference=reference,
        plan_status=status,
        revision=revision,
    )


def test_two_changed_sides_return_conflict_and_keep_both_revisions() -> None:
    base = _digest(_BASE)
    local = _revision(_LOCAL, _LOCAL_REF)
    remote = _revision(_REMOTE, _REMOTE_REF, status="done", revision=3)

    decision = reconcile(base, local, remote)

    assert decision.kind is ReconcileKind.CONFLICT
    assert decision.conflict is True
    assert decision.unchanged is False
    assert decision.accepted is False
    assert decision.content is None
    assert decision.local is local
    assert decision.remote is remote
    assert decision.references == (_LOCAL_REF, _REMOTE_REF)
    assert decision.links == (_LOCAL_REF, _REMOTE_REF)
    assert decision.local_ref == _LOCAL_REF
    assert decision.remote_ref == _REMOTE_REF
    assert decision.error is not None
    assert decision.code is ErrorCode.VAULT_SYNC_CONFLICT
    assert decision.error.code is ErrorCode.VAULT_SYNC_CONFLICT
    assert decision.error.details["local_ref"] == _LOCAL_REF
    assert decision.error.details["remote_ref"] == _REMOTE_REF
    assert decision.error.details["base_digest"] == base.value
    assert decision.status_changed is True
    assert decision.plan_status == "done"

    # Both edits remain available byte-for-byte; neither side was overwritten.
    assert decision.local.content == _LOCAL
    assert decision.remote.content == _REMOTE
    conflict_document = decision.conflict_document
    assert b"A vault-only paragraph." in conflict_document
    assert b"Revision 3. Linked node a and b." in conflict_document
    assert b"VAULT_SYNC_CONFLICT" in conflict_document
    assert _LOCAL_REF.encode() in conflict_document
    assert _REMOTE_REF.encode() in conflict_document

    with pytest.raises(AconsoleError) as caught:
        decision.raise_if_conflict()
    assert caught.value.code is ErrorCode.VAULT_SYNC_CONFLICT


def test_identical_sides_and_identical_independent_edits_are_unchanged() -> None:
    base = _digest(_BASE)
    same = _revision(_BASE, "db:base")

    untouched = reconcile(base, same, _revision(_BASE, _LOCAL_REF))
    assert untouched.kind is ReconcileKind.UNCHANGED
    assert untouched.unchanged is True
    assert untouched.content == _BASE
    assert untouched.chosen is not None
    assert untouched.chosen.content == _BASE
    assert untouched.error is None
    assert untouched.code is None
    assert untouched.references == ("db:base", _LOCAL_REF)

    left = _revision(_LOCAL, "db:left")
    right = _revision(_LOCAL, "db:right")
    converged = reconcile(base, left, right)
    assert converged.kind is ReconcileKind.UNCHANGED
    assert converged.unchanged is True
    assert converged.conflict is False
    assert converged.content == _LOCAL
    assert converged.local.content == converged.remote.content
    assert converged.local.digest == converged.remote.digest
    assert converged.status_changed is False


def test_exactly_one_edited_side_is_accepted_without_losing_crlf() -> None:
    base = _digest(_BASE)
    base_revision = _revision(_BASE, _REMOTE_REF)

    local_only = _revision(_LOCAL, _LOCAL_REF)
    accepted_local = reconcile(base, local_only, base_revision)
    assert accepted_local.kind is ReconcileKind.ACCEPT_LOCAL
    assert accepted_local.local_wins is True
    assert accepted_local.remote_wins is False
    assert accepted_local.content == _LOCAL
    assert accepted_local.chosen is local_only
    assert accepted_local.error is None
    accepted_bytes = accepted_local.content
    assert accepted_bytes is not None
    assert b"\r\n" in accepted_bytes
    assert "A vault-only paragraph.\r\n" in accepted_local.local.user_text
    assert "Revision 2. Linked node a." in accepted_local.local.managed_text
    assert "A vault-only paragraph." not in accepted_local.local.managed_text

    remote_only = _revision(_REMOTE, _REMOTE_REF, status="done", revision=3)
    accepted_remote = reconcile(base, base_revision, remote_only)
    assert accepted_remote.kind is ReconcileKind.ACCEPT_REMOTE
    assert accepted_remote.local_wins is False
    assert accepted_remote.remote_wins is True
    assert accepted_remote.content == _REMOTE
    assert accepted_remote.chosen is remote_only
    assert accepted_remote.plan_status == "done"
    assert "Revision 3. Linked node a and b." in accepted_remote.remote.managed_text
    assert "Keep this paragraph unchanged." in accepted_remote.remote.user_text


def test_user_text_edit_keeps_plan_status_and_fenced_marker_is_user_data() -> None:
    fenced = (
        b"---\n"
        b"slug: index-strategy\n"
        b"revision: 2\n"
        b"status: in_progress\n"
        b"---\n"
        b"\n"
        b"```markdown\n"
        b"<!-- aconsole:managed:start -->\n"
        b"example only\n"
        b"<!-- aconsole:managed:end -->\n"
        b"```\n"
        b"\n"
        b"<!-- aconsole:managed:start -->\n"
        b"status: done\n"
        b"Revision 2. Linked node a.\n"
        b"<!-- aconsole:managed:end -->\n"
    )
    edited = fenced.replace(
        b"```\n",
        b"```\nA user-only line below the fence.\n",
        1,
    )
    local = _revision(edited, _LOCAL_REF)
    remote = _revision(fenced, _REMOTE_REF)

    # The explicit database status wins over the status-looking line in the
    # note. A user edit is not an FSM event and must not change that value.
    decision = reconcile(_digest(fenced), local, remote)

    assert decision.kind is ReconcileKind.ACCEPT_LOCAL
    assert decision.plan_status == "in_progress"
    assert decision.status_changed is False
    assert decision.local.plan_status == "in_progress"
    selected = decision.content
    assert selected is not None
    assert b"status: done" in selected
    assert b"A user-only line below the fence." in selected

    assert "<!-- aconsole:managed:start -->" in local.user_text
    assert "example only" in local.user_text
    assert "status: done" not in local.user_text
    assert "Revision 2. Linked node a." not in local.user_text
    assert "status: done" in local.managed_text
    assert local.managed_text.count("<!-- aconsole:managed:start -->") == 1
    assert local.managed_text.count("<!-- aconsole:managed:end -->") == 1

    # A status-looking line inside managed text is observable for diagnostics,
    # but it is not used as an FSM transition by this helper.
    assert NoteRevision(content=fenced).plan_status == "in_progress"


def test_reconcile_or_raise_returns_success_and_raises_on_conflict() -> None:
    base = _digest(_BASE)
    accepted = reconcile_or_raise(
        base,
        _revision(_BASE, _LOCAL_REF),
        _revision(_BASE, _REMOTE_REF),
    )
    assert accepted.kind is ReconcileKind.UNCHANGED

    with pytest.raises(AconsoleError) as caught:
        _ = reconcile_or_raise(
            base,
            _revision(_LOCAL, _LOCAL_REF),
            _revision(_REMOTE, _REMOTE_REF, status="done", revision=3),
        )
    assert caught.value.code is ErrorCode.VAULT_SYNC_CONFLICT
    assert caught.value.details["references"] == (_LOCAL_REF, _REMOTE_REF)


def test_raw_content_and_mapping_inputs_are_normalized() -> None:
    local = _revision(_LOCAL, _LOCAL_REF)
    remote = {"content": _BASE, "reference": _REMOTE_REF, "plan_status": "in_progress"}
    decision = reconcile(ContentDigest.of(_BASE), local.content, remote)

    assert decision.kind is ReconcileKind.ACCEPT_LOCAL
    assert decision.content == _LOCAL
    assert decision.local.reference == "local"
    assert decision.remote.reference == _REMOTE_REF
    assert decision.remote.content == _BASE
    assert decision.remote.digest == ContentDigest.of(_BASE)
