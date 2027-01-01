from __future__ import annotations

from pathlib import Path

from domain.policies.approval_dto import ApprovalSettings, RequestContext, ToolRequest
from domain.policies.approval_enums import ActionKind, Effect
from domain.policies.approval_policy import evaluate
from infrastructure.agents.approval_hook_launch import agent_kind, codex_hook_args
from infrastructure.agents.approval_request_reader import from_hook, from_opencode


def test_claude_and_codex_hook_payloads() -> None:
    bash = from_hook("claude", {"tool_name": "Bash", "cwd": "/p",
                                "tool_input": {"command": "ls"}}, "/p")
    assert (bash.kind, bash.command) == (ActionKind.SHELL, "ls")
    edit = from_hook("claude", {"tool_name": "Edit", "cwd": "/p/src",
                                "tool_input": {"file_path": "a.py"}}, "/p")
    assert (edit.kind, edit.paths) == (ActionKind.EDIT, ("/p/src/a.py",))
    patch = "*** Begin Patch\n*** Update File: src/x.py\n@@\n*** Add File: y.md\n*** End Patch"
    codex = from_hook("codex", {"tool_name": "apply_patch", "cwd": "/p",
                                "tool_input": {"command": patch}}, "/p")
    assert (codex.kind, codex.paths) == (ActionKind.EDIT, ("/p/src/x.py", "/p/y.md"))
    mcp = from_hook("claude", {"tool_name": "mcp__github__create_issue", "tool_input": {}}, "/p")
    assert mcp.kind is ActionKind.MCP


def test_opencode_requests() -> None:
    shell = from_opencode({"action": "shell", "resources": ["echo hi"]}, "/p")
    assert (shell.kind, shell.command) == (ActionKind.SHELL, "echo hi")
    edit = from_opencode({"action": "edit", "resources": ["src/a.py"]}, "/p")
    assert edit.paths == ("/p/src/a.py",)


def test_launch_helpers() -> None:
    assert agent_kind(Path("/home/u/.local/bin/codex"), "Codex") == "codex"
    assert agent_kind(Path("/x/opencode.exe"), "OpenCode") == "opencode"
    assert agent_kind(Path("/x/grok"), "Grok") is None
    args = codex_hook_args()
    assert args[0] == "-c" and args[1].startswith("hooks.PreToolUse=[{matcher=")
    assert "aconsole-approval-hook" in args[3]


def test_working_folder_and_unknown_shapes() -> None:
    inner = from_hook("codex", {"tool_name": "shell", "cwd": "/p/src", "tool_input": {
        "command": ["bash", "-lc", "ls .."]}}, "/p")
    assert (inner.command, inner.cwd, inner.recognized) == ("ls ..", "/p/src", True)
    empty = from_hook("codex", {"tool_name": "shell", "tool_input": {"script": "ls"}}, "/p")
    assert not empty.recognized and empty.cwd == "/p"
    assert not from_hook("claude", {"tool_name": "New"}, "/p").recognized
    free = from_hook("claude", {"tool_name": "Bash", "tool_input": {
        "command": "ls", "dangerouslyDisableSandbox": True}}, "/p")
    assert free.escalated
    assert from_hook("claude", {"tool_name": "TodoWrite", "tool_input": {}}, "/p").internal


def test_a_link_out_of_the_project_is_named(tmp_path: Path) -> None:
    root, outside = tmp_path / "project", tmp_path / "outside"
    (root / "src").mkdir(parents=True)
    outside.mkdir()
    _ = (outside / "notes.txt").write_text("x", encoding="utf-8")
    _ = (root / ".env").write_text("KEY=1", encoding="utf-8")
    (root / "docs").symlink_to(outside)
    (root / "same").symlink_to(root / "src")
    (root / "plain.txt").symlink_to(root / ".env")
    project = str(root)

    def edit(path: str) -> tuple[str, ...]:
        return from_hook("claude", {"tool_name": "Write", "cwd": project,
                                    "tool_input": {"file_path": path}}, project).paths

    assert edit("docs/new.md") == (f"{project}/docs/new.md", str(outside / "new.md"))
    assert edit("same/a.py") == (f"{project}/same/a.py",)
    assert edit("plain.txt")[1:] == (f"{project}/.env",)

    def shell(command: str) -> ToolRequest:
        return from_hook("claude", {"tool_name": "Bash", "cwd": project,
                                    "tool_input": {"command": command}}, project)

    context = RequestContext(project, "prj", "s1")
    for command in ("cat docs/notes.txt", "cat src/../docs/notes.txt",
                    "bash -lc 'cat docs/notes.txt'"):
        request = shell(command)
        assert request.linked == (str(outside / "notes.txt"),), command
        assert evaluate(request, context, ApprovalSettings(), ()).effect is not Effect.ALLOW
    assert evaluate(shell("cat plain.txt"), context, ApprovalSettings(), ()).effect is Effect.ASK
    assert evaluate(shell("ls same"), context, ApprovalSettings(), ()).effect is Effect.ALLOW
