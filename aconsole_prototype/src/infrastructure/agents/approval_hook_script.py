"""aconsole-approval-hook: ask the AConsole daemon whether a tool call may run.

Claude Code and Codex run this file as a command hook (``python3 -I -c``). It
reads the hook JSON on stdin, posts it to ``ACONSOLE_HOOK_URL`` with the
launch token, and prints the CLI's decision document. Any failure prints
nothing, so the CLI falls back to its own permission prompt.
"""

import json
import os
import sys
import urllib.request
from typing import TypeGuard


def _object(raw: object) -> TypeGuard[dict[str, object]]:
    return isinstance(raw, dict)


def _ask(phase: str, agent: str, payload: object) -> dict[str, object]:
    url = os.environ.get("ACONSOLE_HOOK_URL", "")
    token = os.environ.get("ACONSOLE_HOOK_TOKEN", "")
    if not url.startswith("http://127.0.0.1:") or not token:
        return {}
    body = json.dumps({"phase": phase, "agent": agent, "payload": payload}).encode()
    request = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "X-Aconsole-Token": token})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    timeout = 20 if phase == "pre" else 880
    try:
        with opener.open(request, timeout=timeout) as response:  # pyright: ignore[reportAny]
            answer: object = json.loads(response.read())  # pyright: ignore[reportAny]
    except (OSError, ValueError):
        return {}
    return answer if _object(answer) else {}


def main() -> None:
    phase, agent = sys.argv[1], sys.argv[2]
    try:
        payload: object = json.loads(sys.stdin.read())  # pyright: ignore[reportAny]
    except ValueError:
        return
    answer = _ask(phase, agent, payload)
    decision = answer.get("decision")
    reason = answer.get("reason")
    message = reason if isinstance(reason, str) and reason else "AConsole policy"
    if decision not in ("allow", "deny", "ask") or (decision == "ask" and phase != "pre"):
        return
    if phase == "pre":
        output: dict[str, object] = {"hookEventName": "PreToolUse",
                                     "permissionDecision": decision,
                                     "permissionDecisionReason": message}
    elif decision == "allow":
        output = {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}
    else:
        output = {"hookEventName": "PermissionRequest",
                  "decision": {"behavior": "deny", "message": message}}
    print(json.dumps({"hookSpecificOutput": output}))


if __name__ == "__main__":
    main()
