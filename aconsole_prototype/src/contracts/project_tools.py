"""The read-only project methods offered to CLIs, over MCP and as shell commands."""

from __future__ import annotations

from dataclasses import dataclass

import msgspec

from contracts.project_state_dto import FileQuery, FindingsQuery, RunsQuery, StatusQuery

MCP_SERVER = "aconsole"

type ProjectQuery = StatusQuery | FindingsQuery | RunsQuery | FileQuery


@dataclass(frozen=True, slots=True)
class ProjectTool:
    name: str
    description: str
    query: type[StatusQuery] | type[FindingsQuery] | type[RunsQuery] | type[FileQuery]


TOOLS: tuple[ProjectTool, ...] = (
    ProjectTool("project_status", (
        "State of the project as AConsole sees it: revision, observation time, coverage, enabled "
        + "checks, findings in total and since this session started. Start here."), StatusQuery),
    ProjectTool("project_findings", (
        "Current findings of the enabled analyzers. Filter by path (file or folder), rule, "
        + "severity (error, warning, info) or since_start. At most 100 per page; pass "
        + "next_cursor as cursor to continue."), FindingsQuery),
    ProjectTool("project_check_runs", (
        "Runs of the analyzers: state, reason of a failure, saved profiler measurements. "
        + "failed=true keeps the failures that still matter; run_id returns one run in detail."),
        RunsQuery),
    ProjectTool("project_file_context", (
        "One file by its path relative to the project root: digest, parse state, check states, "
        + "symbols, links and findings. symbols_outdated marks data of an earlier version."),
        FileQuery),
)


def describe_tools() -> list[dict[str, object]]:
    """The MCP ``tools/list`` entries."""
    _, parts = msgspec.json.schema_components([tool.query for tool in TOOLS])
    return [{"name": tool.name, "description": tool.description,
             "inputSchema": {"properties": {}, **parts[tool.query.__name__]},
             "annotations": {"readOnlyHint": True, "openWorldHint": False}} for tool in TOOLS]


# Built at import: msgspec inspects a type for the first time on one thread.
DESCRIPTIONS = describe_tools()
DECODERS: dict[str, msgspec.json.Decoder[ProjectQuery]] = {
    tool.name: msgspec.json.Decoder(tool.query) for tool in TOOLS}
