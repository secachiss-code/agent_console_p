"""``fix.batch`` can list the fixes of some states; the counts stay those of the batch."""

from __future__ import annotations

from bootstrap.fix_batch_views import batch_view
from contracts.finding_fix_dto import FixItem, FixTarget
from contracts.fix_batch_dto import FixBatch


def _item(number: int, state: str) -> FixItem:
    target = FixTarget(extension_id="ruff", check_id="lint", rule="I001", path=f"f{number}.py",
                       line=1, message="m")
    return FixItem(fix_id=f"fix_{number}", state=state, method="auto", target=target)


def test_states_choose_the_page_and_keep_the_counts() -> None:
    items = [_item(number, state) for number, state in enumerate(
        ("review", "queued", "review", "applied", "running", "review"))]
    batch = FixBatch(batch_id="b", title="t", created_at_ms=1, method="smart", total=6)
    view = batch_view(batch, items, 0, 2, ("review",))
    assert [item.fix_id for item in view.items or ()] == ["fix_0", "fix_2"]
    assert view.next_offset == 2
    assert view.counts == {"review": 3, "queued": 1, "applied": 1, "running": 1}
    rest = batch_view(batch, items, 2, 2, ("review",))
    assert [item.fix_id for item in rest.items or ()] == ["fix_5"] and rest.next_offset is None
    every = batch_view(batch, items, 0, 10)
    assert len(every.items or ()) == 6
