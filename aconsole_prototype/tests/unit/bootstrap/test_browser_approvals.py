from __future__ import annotations

import asyncio
import sqlite3

from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_approval_rpc import ApprovalRpc
from bootstrap.browser_approvals import BrowserApprovals
from bootstrap.settings_lease import SettingsLease
from contracts.approval_command_dto import ApprovalAnswerParams, ApprovalSettingsParams
from domain.policies.approval_dto import ToolRequest
from domain.policies.approval_enums import ActionKind

_TABLE = """CREATE TABLE system_settings (key TEXT PRIMARY KEY, value_json TEXT NOT NULL,
rev INTEGER NOT NULL DEFAULT 0, updated_at_epoch_ms INTEGER NOT NULL)"""


def _service() -> tuple[BrowserApprovals, ApprovalRpc]:
    connection = sqlite3.connect(":memory:")
    _ = connection.execute(_TABLE)
    service = BrowserApprovals(SettingsLease.adopt_connection(connection))
    return service, ApprovalRpc(service)


def _shell(command: str) -> ToolRequest:
    return ToolRequest("claude", "Bash", ActionKind.SHELL, command=command)


def test_pre_phase_allows_denies_and_never_waits() -> None:
    service, _ = _service()

    async def scenario() -> None:
        claude = service.register("prj", "s1", "claude", "/p")
        codex = service.register("prj", "s1", "codex", "/p")
        assert (await service.decide(claude, _shell("ls"), "pre"))[0] == "allow"
        assert (await service.decide(codex, _shell("ls"), "pre"))[0] == "none"
        assert (await service.decide(codex, _shell("sudo ls"), "pre"))[0] == "deny"
        assert (await service.decide(claude, _shell("echo $(id)"), "pre"))[0] == "ask"
        assert (await service.decide(claude, _shell("make"), "pre"))[0] == "none"
        assert not service.cards

    asyncio.run(scenario())


def test_card_answer_remembers_rule_for_the_project() -> None:
    service, rpc = _service()
    principal = Principal("prj")

    async def scenario() -> None:
        launch = service.register("prj", "s1", "codex", "/p")
        waiting = asyncio.create_task(service.decide(launch, _shell("make build"), "permission"))
        await asyncio.sleep(0.01)
        cards = rpc.pending(principal, None)
        assert len(cards) == 1 and cards[0]["suggestion"] == "make build"
        _ = rpc.answer(principal, ApprovalAnswerParams(
            approval_id=str(cards[0]["id"]), decision="allow", remember="project",
            pattern="make"))
        assert (await waiting)[0] == "allow"
        again = await service.decide(launch, _shell("make test"), "permission")
        assert again[0] == "allow"
        assert service.rules[0].pattern == "make"
        assert [entry.by for entry in service.log][-1] == "person"

    asyncio.run(scenario())


def test_unattended_mode_refuses_a_miss_and_disabled_agent_is_native() -> None:
    service, rpc = _service()
    _ = rpc.save_settings(Principal("prj"), ApprovalSettingsParams(
        enabled=True, mode="autonomous", timeout_s=60, on_timeout="native", auto_read=True,
        auto_edit=False, auto_safe_shell=True, agents={"claude": True, "codex": False}))

    async def scenario() -> None:
        claude = service.register("prj", "s1", "claude", "/p")
        codex = service.register("prj", "s1", "codex", "/p")
        decision, reason = await service.decide(claude, _shell("make"), "permission")
        assert decision == "deny" and "unattended" in reason
        assert (await service.decide(codex, _shell("sudo ls"), "permission"))[0] == "none"

    asyncio.run(scenario())
    assert service.settings.agents == {"claude": True, "codex": False, "opencode": False}


def test_forgetting_a_launch_releases_its_cards() -> None:
    service, _ = _service()

    async def scenario() -> None:
        launch = service.register("prj", "s1", "claude", "/p")
        waiting = asyncio.create_task(service.decide(launch, _shell("make"), "permission"))
        await asyncio.sleep(0.01)
        service.forget(launch)
        assert (await waiting)[0] == "none"
        assert not service.cards

    asyncio.run(scenario())
