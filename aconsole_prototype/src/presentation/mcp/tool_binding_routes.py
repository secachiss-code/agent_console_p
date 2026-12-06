"""The MCP name to use-case table shared by discovery and invocation.

Each row repeats the catalog modes and required keys so registration can prove
that the advertised set and the executable set are the same. ``binding`` names
the application use case; ``aliases`` accepts the short names used by callers
and older bindings. ``methods`` names the callable on that use case.
"""

from __future__ import annotations

from dataclasses import dataclass

from contracts.mcp_catalog import McpCatalog
from contracts.mcp_dto import McpToolSpec


@dataclass(frozen=True, slots=True)
class McpToolBinding:
    name: str
    binding: str
    methods: tuple[str, ...]
    modes: tuple[str, ...]
    required: tuple[str, ...]
    aliases: tuple[str, ...] = ()

    @property
    def keys(self) -> tuple[str, ...]:
        """Accepted handler keys, with the tool name first and no duplicates."""
        return tuple(
            dict.fromkeys(
                (self.name, self.binding, self.binding.replace(".", "_"), *self.aliases),
            ),
        )


_SPECS: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "code_read": ("read_scoped_code", ("read", "execute"), ("read_code",)),
    "code_find": ("search_code_index", ("search", "execute"), ("find_code",)),
    "concept_save": ("save_concept_revision", ("execute", "save"), ("save_concept",)),
    "research_query": ("submit_research", ("submit", "execute"), ("research_start",)),
    "research_status": ("poll_research_job", ("poll", "execute"), ("research_poll",)),
    "plan_save": ("save_draft_plan", ("execute", "save"), ("save_plan",)),
    "plan_ready": ("list_ready_nodes", ("list_ready", "execute"), ("ready_nodes",)),
    "plan_get": ("plan_get", ("get", "execute"), ("read_plan",)),
    "node_claim": ("claim_node", ("claim", "execute"), ()),
    "step_begin": ("begin_node_step", ("begin", "execute"), ("begin_step",)),
    "step_submit": ("submit_node_step", ("submit", "execute"), ("submit_step",)),
    "step_reset": ("reset_node_step", ("reset", "reset_open_step", "execute"), ("reset_step",)),
    "gate_blast": ("enqueue_gate_blast", ("enqueue", "execute"), ("blast_gate",)),
    "node_escalate": ("escalate_node", ("escalate", "escalate_node", "execute"), ()),
    "code_lint": ("code_lint", ("lint", "execute"), ("lint_code",)),
    "ci_run": ("run_ci_profile", ("execute", "run"), ("run_ci",)),
    "review_diff": ("request_second_opinion", ("execute", "request"), ("diff_review",)),
    "session_handover": ("handoff_writer", ("handoff", "execute"), ("handover",)),
    "code_profile": ("code_profile", ("profile", "execute"), ("profile_code",)),
}


def _row(tool: McpToolSpec) -> McpToolBinding:
    binding, methods, aliases = _SPECS[tool.name]
    return McpToolBinding(
        name=tool.name,
        binding=binding,
        methods=methods,
        modes=tool.modes,
        required=tool.required,
        aliases=aliases,
    )


TOOL_BINDINGS: tuple[McpToolBinding, ...] = tuple(_row(tool) for tool in McpCatalog.TOOLS)
MCP_TOOL_BINDINGS = TOOL_BINDINGS
MCP_BINDINGS: dict[str, McpToolBinding] = {row.name: row for row in TOOL_BINDINGS}
MCP_TOOL_NAMES: tuple[str, ...] = tuple(row.name for row in TOOL_BINDINGS)


def route_for(tool: McpToolSpec | McpToolBinding | str) -> McpToolBinding:
    """Return the table row for a catalog spec, a row, or a tool name."""
    if isinstance(tool, McpToolBinding):
        return tool
    name = tool.name if isinstance(tool, McpToolSpec) else tool
    found = MCP_BINDINGS.get(name)
    if found is None:
        raise ValueError(f"MCP tool '{name}' is not in the binding table")
    return found


__all__ = [
    "MCP_BINDINGS",
    "MCP_TOOL_BINDINGS",
    "MCP_TOOL_NAMES",
    "TOOL_BINDINGS",
    "McpToolBinding",
    "route_for",
]
