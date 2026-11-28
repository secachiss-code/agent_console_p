from __future__ import annotations

import json

from contracts.mcp_dto import McpToolSpec


def _tool(
    name: str,
    description: str,
    modes: tuple[str, ...],
    required: tuple[str, ...],
) -> McpToolSpec:
    return McpToolSpec(name=name, description=description, modes=modes, required=required)


class McpCatalog:
    """Named Lean MCP tools. Phase 1 freezes the tools the 0.2 notes actually name.

    ADR-04 uses this registry for advertising and for call checks. Execute is
    the Gate 8 twelve, in this order: code_read, code_find, plan_ready,
    plan_get, node_claim, step_begin, step_submit, step_reset, gate_blast,
    node_escalate, code_lint, session_handover. ci_run and review_diff stay
    registered for debug. Taking the first twelve execute rows would keep
    ci_run and drop session_handover.
    """

    MODES: tuple[str, ...] = ("concept", "plan", "execute", "debug", "dialog")
    TOOLS: tuple[McpToolSpec, ...] = (
        _tool(
            "code_read",
            "Read a file inside the session scope",
            ("concept", "plan", "execute", "debug", "dialog"),
            ("path",),
        ),
        _tool(
            "code_find",
            "Search symbols inside the session scope",
            ("concept", "plan", "execute", "debug", "dialog"),
            ("query",),
        ),
        _tool("concept_save", "Write a concept document", ("concept",), ("slug", "body")),
        _tool("research_query", "Start a research query", ("concept", "plan"), ("prompt",)),
        _tool("research_status", "Read research query status", ("concept",), ("query_id",)),
        _tool("plan_save", "Save a draft plan", ("plan",), ("plan_id",)),
        _tool("plan_ready", "List ready H-DAG nodes", ("plan", "execute"), ("plan_id",)),
        _tool("plan_get", "Read one plan", ("plan", "execute"), ("plan_id",)),
        _tool("node_claim", "Claim an L1 node lease", ("execute",), ("node_id",)),
        _tool("step_begin", "Open the next L2 step", ("execute",), ("node_id",)),
        _tool(
            "step_submit", "Submit the current L2 step", ("execute",), ("node_id", "delta_sha256")
        ),
        _tool("step_reset", "Reset the current L2 step", ("execute",), ("node_id",)),
        _tool("gate_blast", "Run the blast-radius gate", ("execute",), ("node_id",)),
        _tool("node_escalate", "Escalate a blocked node", ("execute",), ("node_id",)),
        _tool("code_lint", "Lint the node scope", ("execute", "debug"), ("node_id",)),
        # Not part of the execute twelve. Debug keeps both tools.
        _tool("ci_run", "Run the local CI profile", ("debug",), ("node_id",)),
        _tool("review_diff", "Read the node diff", ("debug",), ("node_id",)),
        _tool(
            "session_handover",
            "Hand the worktree to another tab",
            ("execute", "dialog"),
            ("session_id", "tab_id"),
        ),
        _tool("code_profile", "Profile the current process", ("debug",), ("node_id",)),
    )

    @staticmethod
    def input_schema(tool: McpToolSpec) -> dict[str, object]:
        """Object schema sent to the client. Required keys stay in registry order."""
        properties: dict[str, object] = {key: {"type": "string"} for key in tool.required}
        return {
            "type": "object",
            "additionalProperties": False,
            "properties": properties,
            "required": list(tool.required),
        }

    @staticmethod
    def tool_entry(tool: McpToolSpec) -> dict[str, object]:
        return {
            "name": tool.name,
            "description": tool.description,
            "modes": list(tool.modes),
            "inputSchema": McpCatalog.input_schema(tool),
        }

    @staticmethod
    def document(
        tools: tuple[McpToolSpec, ...] | None = None,
        modes: tuple[str, ...] | None = None,
    ) -> dict[str, object]:
        """Catalog object. Defaults are the full registry and every mode."""
        selected = McpCatalog.TOOLS if tools is None else tools
        listed = McpCatalog.MODES if modes is None else modes
        entries: list[object] = [McpCatalog.tool_entry(tool) for tool in selected]
        return {"modes": list(listed), "tools": entries}

    @staticmethod
    def lean_payload() -> dict[str, object]:
        return McpCatalog.document()

    @staticmethod
    def encode(payload: dict[str, object]) -> bytes:
        """UTF-8 JSON the catalog measurement and the client payload share."""
        rendered = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return rendered.encode("utf-8")

    @staticmethod
    def encoded_size() -> int:
        return len(McpCatalog.encode(McpCatalog.lean_payload()))
