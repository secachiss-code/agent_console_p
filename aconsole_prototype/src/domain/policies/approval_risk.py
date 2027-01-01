"""Grade how much a tool call can affect, part by part.

Low is a read inside the project, medium an edit of known paths inside it, and
high everything that reaches out, runs unknown code, or is not fully known. A
shell command is graded per simple command and per redirect; the caller takes
the highest grade. ``known=False`` marks a request whose effect the text does
not show: ``risk`` never allows it, whatever the threshold.
"""

from __future__ import annotations

from dataclasses import dataclass

from domain.policies.approval_dto import RequestContext, ToolRequest
from domain.policies.approval_enums import ActionKind, RiskLevel
from domain.policies.approval_paths import absolute, inside, is_agent_control
from domain.policies.shell_plan import ShellPlan, command_name
from domain.policies.shell_reads import expands, is_known_edit, is_verified_read

_FOLDER_CHANGES = frozenset(("cd", "pushd", "popd"))


@dataclass(frozen=True, slots=True)
class Assessment:
    level: RiskLevel
    reason: str
    known: bool = True


_LOW = Assessment(RiskLevel.LOW, "Read inside the project")


def assess_request(request: ToolRequest, plan: ShellPlan | None,
                   context: RequestContext) -> Assessment:
    """Facts about the call as a whole, whatever its parts do."""
    if not request.recognized:
        return _unknown("The request has an unknown format")
    if request.kind is ActionKind.SHELL:
        if plan is None:
            return _unknown("The command hides other commands")
        if plan.compound:
            return _unknown("The command uses shell control syntax")
        if any(expands(target) for target in (*plan.writes, *plan.reads)):
            return _unknown("A redirect target depends on a variable or pattern")
        base = request.cwd or context.root
        for segment in plan.segments:
            if command_name(segment) in _FOLDER_CHANGES and not (
                len(segment) == 2 and not expands(segment[1]) and not segment[1].startswith("-")
                and inside(absolute(segment[1], base), context.root)
            ):
                return _unknown("The command leaves the project folder")
    if request.linked:
        return _high(f"A link leads outside the project: {request.linked[0]}")
    if request.escalated:
        return _high("The agent asks to run outside its sandbox")
    return _LOW


def assess_parts(request: ToolRequest, plan: ShellPlan | None,
                 context: RequestContext) -> tuple[Assessment, ...]:
    """One grade per part, in the order the policy matches rules."""
    root, base = context.root, request.cwd or context.root
    if request.kind is ActionKind.SHELL:
        if plan is None:
            return (_unknown("The command hides other commands"),)
        grades = [_segment(segment, plan, base, root) if index not in plan.fed
                  else _unknown("Some arguments come from another command")
                  for index, segment in enumerate(plan.segments)]
        grades.extend(_path(absolute(target, base), root, writing=True)
                      for target in plan.writes)
        return tuple(grades)
    if request.kind in (ActionKind.EDIT, ActionKind.READ):
        if not request.paths:
            return (_unknown("The request names no path"),)
        writing = request.kind is ActionKind.EDIT
        grades = [_path(path, root, writing=writing) for path in request.paths]
        if not writing and (request.detail.startswith(("/", "~")) or ".." in request.detail):
            grades[0] = _high("The search pattern may leave the project")
        return tuple(grades)
    if request.kind is ActionKind.WEB:
        return (_high("Sends a request to the network"),)
    if request.kind is ActionKind.MCP:
        return (_high("Calls an external MCP tool"),)
    return (_unknown(f"'{request.tool}' is not a known tool"),)


def _segment(segment: tuple[str, ...], plan: ShellPlan, base: str, root: str) -> Assessment:
    name = command_name(segment)
    if plan.assigns:
        return _high("The command changes environment variables")
    touched = [absolute(arg, base) for arg in segment[1:] if not arg.startswith("-")]
    if name == "cd" and len(segment) == 2:
        return _LOW if not is_agent_control(touched[0] + "/") else _unknown(
            "The command works in a folder with agent settings")
    if any(not inside(absolute(target, base), root) and target != "/dev/null"
           for target in plan.reads):
        return _high("Reads outside the project")
    if is_verified_read(segment, base, root):
        return _LOW
    if any(is_agent_control(path) for path in touched):
        return _unknown("The command may change agent settings")
    if is_known_edit(segment, base, root):
        return Assessment(RiskLevel.MEDIUM, f"'{name}' changes files inside the project")
    return _high(f"The effect of '{name}' is not known")


def _path(path: str, root: str, *, writing: bool) -> Assessment:
    if not inside(path, root):
        return _high(f"{'Writes' if writing else 'Reads'} outside the project: {path}")
    if writing:
        return Assessment(RiskLevel.MEDIUM, "Edit inside the project")
    return _LOW


def _high(reason: str) -> Assessment:
    return Assessment(RiskLevel.HIGH, reason)


def _unknown(reason: str) -> Assessment:
    return Assessment(RiskLevel.HIGH, reason, known=False)
