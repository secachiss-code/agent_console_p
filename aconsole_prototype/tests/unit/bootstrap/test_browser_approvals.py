from __future__ import annotations

import asyncio
import sqlite3
from typing import cast

import pytest

from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_approval_rpc import ApprovalRpc
from bootstrap.browser_approvals import BrowserApprovals
from bootstrap.settings_lease import SettingsLease
from contracts.approval_command_dto import (
    ApprovalAnswerParams,
    ApprovalRuleParams,
    ApprovalSettingsParams,
)
from core.errors.aconsole_error import AconsoleError
from core.tools.json_text_parser import JsonValue
from domain.policies.approval_dto import ToolRequest, Verdict
from domain.policies.approval_enums import ActionKind

_TABLE = """CREATE TABLE system_settings (key TEXT PRIMARY KEY, value_json TEXT NOT NULL,
rev INTEGER NOT NULL DEFAULT 0, updated_at_epoch_ms INTEGER NOT NULL)"""


def _service() -> tuple[BrowserApprovals, ApprovalRpc]:
    connection = sqlite3.connect(":memory:")
    _ = connection.execute(_TABLE)
    service = BrowserApprovals(SettingsLease.adopt_connection(connection))
    return service, ApprovalRpc(service)


def _requests(rpc: ApprovalRpc) -> list[dict[str, object]]:
    requests = rpc.pending(Principal("prj"), None)["requests"]
    assert isinstance(requests, list)
    return cast("list[dict[str, object]]", requests)


def _mode(rpc: ApprovalRpc, mode: str, *, on_timeout: str = "native",
          threshold: str = "low") -> None:
    _ = rpc.save_settings(Principal("prj"), ApprovalSettingsParams(
        enabled=True, mode=mode, timeout_s=60, on_timeout=on_timeout, auto_read=True,
        auto_edit=False, auto_safe_shell=True, risk_threshold=threshold,
        agents={"claude": True, "codex": True, "opencode": True}))


def _shell(command: str) -> ToolRequest:
    return ToolRequest("claude", "Bash", ActionKind.SHELL, command=command)


def test_own_methods_need_a_launch_that_received_them_and_obey_rules() -> None:
    service, rpc = _service()
    _mode(rpc, "deny")

    async def note() -> str:
        return ""

    async def scenario() -> None:
        ours = service.register("prj", "s1", "claude", "/p", context=note)
        foreign = service.register("prj", "s2", "claude", "/p")
        document: dict[str, JsonValue] = {"phase": "pre", "payload": {
            "tool_name": "mcp__aconsole__project_status", "tool_input": {}}}
        assert (await service.hook(ours.token, document))["decision"] == "allow"
        assert (await service.hook(foreign.token, document))["decision"] == "deny"
        other: dict[str, JsonValue] = {"phase": "pre", "payload": {
            "tool_name": "mcp__aconsole__delete_all", "tool_input": {}}}
        assert (await service.hook(ours.token, other))["decision"] == "deny"
        _ = rpc.add_rule(Principal("prj"), ApprovalRuleParams(
            effect="deny", kind="mcp", pattern="", agent="", scope="global"))
        assert (await service.hook(ours.token, document))["decision"] == "deny"

    asyncio.run(scenario())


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
        assert not service.queue.cards

    asyncio.run(scenario())


def test_card_answer_remembers_rule_for_the_project() -> None:
    service, rpc = _service()
    principal = Principal("prj")

    async def scenario() -> None:
        launch = service.register("prj", "s1", "codex", "/p")
        waiting = asyncio.create_task(service.decide(launch, _shell("make build"), "permission"))
        await asyncio.sleep(0.01)
        cards = _requests(rpc)
        assert len(cards) == 1 and cards[0]["suggestion"] == "make build"
        _ = await rpc.answer(principal, ApprovalAnswerParams(
            approval_id=str(cards[0]["id"]), decision="allow", remember="project",
            pattern="make"))
        assert (await waiting)[0] == "allow"
        again = await service.decide(launch, _shell("make test"), "permission")
        assert again[0] == "allow"
        assert service.rules[0].pattern == "make"
        assert [entry.by for entry in service.queue.log][-1] == "person"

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
        assert not service.queue.cards

    asyncio.run(scenario())


def test_codex_gets_a_final_answer_before_the_call() -> None:
    service, rpc = _service()
    _mode(rpc, "risk")

    async def scenario() -> None:
        launch = service.register("prj", "s1", "codex", "/p")
        payload: dict[str, JsonValue] = {"tool_name": "Bash", "cwd": "/p",
                                         "tool_input": {"command": "make"}}
        waiting = asyncio.create_task(
            service.hook(launch.token, {"phase": "pre", "payload": payload}))
        await asyncio.sleep(0.01)
        card = _requests(rpc)[0]
        assert (card["native"], card["level"]) == (False, "high")
        with pytest.raises(AconsoleError, match="would not ask"):
            _ = await rpc.answer(Principal("prj"), ApprovalAnswerParams(
                approval_id=str(card["id"]), decision="native"))
        _ = await rpc.answer(Principal("prj"), ApprovalAnswerParams(
            approval_id=str(card["id"]), decision="allow"))
        # Codex knows no early "allow"; its own question about the call is answered once.
        assert (await waiting)["decision"] == "none"
        document: dict[str, JsonValue] = {"phase": "permission", "payload": payload}
        assert (await service.hook(launch.token, document))["decision"] == "allow"
        asked_again = asyncio.create_task(service.hook(launch.token, document))
        await asyncio.sleep(0.01)
        assert len(_requests(rpc)) == 1
        _mode(rpc, "deny")
        assert (await asked_again)["decision"] == "deny"
        denied = await service.hook(launch.token, {"phase": "pre", "payload": payload})
        assert denied["decision"] == "deny"

    asyncio.run(scenario())
    assert service.queue.log[0].level == "high" and service.queue.log[0].by == "mode"


def test_internal_tools_keep_the_flow_of_the_cli() -> None:
    service, rpc = _service()
    _mode(rpc, "deny")

    async def scenario() -> None:
        launch = service.register("prj", "s1", "claude", "/p")
        for tool, expected in (("TodoWrite", "none"), ("Unheard", "deny"), ("Read", "deny")):
            answer = await service.hook(launch.token, {"phase": "pre", "payload": {
                "tool_name": tool, "cwd": "/p", "tool_input": {"file_path": "a"}}})
            assert answer["decision"] == expected

    asyncio.run(scenario())


def test_failed_rule_save_leaves_the_request_open(monkeypatch: pytest.MonkeyPatch) -> None:
    service, rpc = _service()
    principal = Principal("prj")

    def broken(*_: object) -> None:
        raise sqlite3.OperationalError("disk full")

    async def scenario() -> None:
        launch = service.register("prj", "s1", "claude", "/p")
        waiting = asyncio.create_task(service.decide(launch, _shell("make"), "permission"))
        await asyncio.sleep(0.01)
        params = ApprovalAnswerParams(
            approval_id=str(_requests(rpc)[0]["id"]), decision="allow", remember="global")
        with monkeypatch.context() as patch:
            patch.setattr("bootstrap.browser_approval_rpc.save_rules", broken)
            with pytest.raises(AconsoleError, match="disk full"):
                _ = await rpc.answer(principal, params)
        assert not waiting.done() and len(_requests(rpc)) == 1 and service.rules == ()
        _ = await rpc.answer(principal, params)
        assert (await waiting)[0] == "allow" and len(service.rules) == 1
        with pytest.raises(AconsoleError, match="no longer waiting"):
            _ = await rpc.answer(principal, params)

    asyncio.run(scenario())
    assert [entry.by for entry in service.queue.log] == ["person"]


def test_rule_and_mode_changes_recheck_the_queue() -> None:
    service, rpc = _service()
    noticed: list[str] = []
    service.queue.notify = noticed.append

    async def scenario() -> None:
        launch = service.register("prj", "s1", "claude", "/p")
        made = asyncio.create_task(service.decide(launch, _shell("make"), "permission"))
        edit = ToolRequest("claude", "Edit", ActionKind.EDIT, paths=("/p/a.py",))
        edited = asyncio.create_task(service.decide(launch, edit, "permission"))
        await asyncio.sleep(0.01)
        assert [card["summary"] for card in _requests(rpc)] == ["make", "/p/a.py"]
        _mode(rpc, "risk", threshold="medium")
        assert (await edited)[0] == "allow"
        assert not made.done()
        _ = rpc.add_rule(Principal("prj"), ApprovalRuleParams(
            effect="deny", kind="shell", pattern="make"))
        assert (await made)[0] == "deny"

    asyncio.run(scenario())
    assert noticed and set(noticed) == {"prj"}


def test_allow_mode_answers_everything_but_the_agents_own_question() -> None:
    service, rpc = _service()
    _mode(rpc, "allow")

    async def scenario() -> None:
        launch = service.register("prj", "s1", "claude", "/p")

        async def send(phase: str, tool: str, **data: str) -> object:
            answer = await asyncio.wait_for(service.hook(launch.token, {
                "phase": phase, "payload": {"tool_name": tool, "cwd": "/p", "tool_input": {**data}},
            }), 1)
            return answer["decision"]

        for phase in ("pre", "permission"):
            assert await send(phase, "Bash", command="for f in $(ls); do cat .env; done") == "allow"
            assert await send(phase, "Write", file_path="/tmp/x") == "allow"
            assert await send(phase, "BrandNewTool") == "allow"
            assert await send(phase, "AskUserQuestion") == "none"
        assert not service.queue.cards

    asyncio.run(scenario())


def test_stopping_codex_denies_a_call_that_still_waits() -> None:
    service, rpc = _service()
    _mode(rpc, "risk")

    async def scenario() -> None:
        launch = service.register("prj", "s1", "codex", "/p")
        waiting = asyncio.create_task(service.decide(launch, _shell("echo $(id)"), "pre"))
        await asyncio.sleep(0.01)
        service.forget(launch)
        assert (await waiting)[0] == "deny"
        assert not service.queue.cards

    asyncio.run(scenario())


def test_timeout_denies_when_the_cli_would_not_ask() -> None:
    service, _ = _service()

    async def ask(*, native: bool) -> str:
        launch = service.register("prj", "s1", "codex", "/p")
        decision = await service.queue.ask(
            launch, _shell("make"), Verdict(None), "pre", native=native, timeout_s=0,
            on_timeout="native", deliver=None)
        return decision[0]

    assert asyncio.run(ask(native=False)) == "deny"
    assert asyncio.run(ask(native=True)) == "none"


def test_coverage_belongs_to_its_project_and_follows_settings() -> None:
    service, rpc = _service()
    _ = service.register("prj", "s1", "claude", "/p")
    service.cover("prj", "s2", "Grok", "unavailable", "no hooks")
    service.cover("other", "s3", "claude", "active")

    def states() -> object:
        rows = cast("list[dict[str, object]]", rpc.pending(Principal("prj"), None)["coverage"])
        return {row["session_id"]: row["state"] for row in rows}

    assert states() == {"s1": "active", "s2": "unavailable"}
    _ = rpc.save_settings(Principal("prj"), ApprovalSettingsParams(
        enabled=False, mode="auto", timeout_s=60, on_timeout="native", auto_read=True,
        auto_edit=False, auto_safe_shell=True, agents={}))
    assert states() == {"s1": "off", "s2": "unavailable"}
