"""Register the live command catalog against explicit DTOs and handlers.

T05 owns decoding and principal checks; this module owns the method table. Every
base command from :class:`RpcCatalog` names one msgspec DTO and one application
handler. The W02 ``approval.release`` addition is registered when supplied.
Registration is all-or-nothing: a missing handler, duplicate method, dead name,
or a method already present on the router aborts before anything is installed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from contracts import browser_command_dto as browser_dto
from contracts import command_dto as dto
from contracts.rpc_catalog import RpcCatalog
from presentation.transport import rpc_command_arguments as args
from presentation.transport.rpc_command_registry import (
    CommandBindingError,
    CommandBindings,
    CommandHandler,
    CommandRoute,
    CommandSpec,
    ParamsType,
    resolve_command,
)
from presentation.transport.rpc_router import RpcRouter

COMMAND_ROUTES: tuple[CommandRoute, ...] = (
    CommandRoute("app.snapshot", dto.AppSnapshotParams, "app_snapshot",
                 args.field_args("project_id"),
                 ("read_app_snapshot", "snapshot")),
    CommandRoute("events.catchup", dto.CatchupParams, "events_catchup",
                 args.field_args("since_seq")),
    CommandRoute("session.acquireWriter", dto.AcquireWriterParams, "acquire_writer",
                 args.field_args("session_id", "tab_id")),
    CommandRoute("session.handoff", dto.HandoffParams, "handoff_writer",
                 args.field_args("session_id", "tab_id")),
    CommandRoute("session.releaseWriter", dto.ReleaseWriterParams, "release_writer",
                 args.field_args("session_id", "tab_id")),
    CommandRoute("session.archive", dto.ArchiveParams, "archive_session",
                 args.field_args("session_id", "workspace_removed")),
    CommandRoute("session.restore", dto.RestoreParams, "restore_session",
                 args.field_args("session_id")),
    CommandRoute("session.integratePreview", dto.IntegratePreviewParams, "preview_integration",
                 args.preview_args),
    CommandRoute("session.integrate", dto.IntegrateParams, "integrate_session",
                 args.integrate_args),
    CommandRoute("plan.freeze", dto.FreezeParams, "freeze_plan", args.freeze_args),
    CommandRoute("plan.registerAddition", dto.RegisterAdditionParams,
                 "register_plan_addition", args.field_args("plan_id", "count")),
    CommandRoute("plan.complete", dto.PlanIdParams, "complete_plan", args.complete_args),
    CommandRoute("plan.abort", dto.PlanIdParams, "abort_plan", args.field_args("plan_id")),
    CommandRoute("node.claim", dto.ClaimParams, "claim_node",
                 args.field_args("node_id", "expected_version", "lease_id")),
    CommandRoute("node.heartbeat", dto.HeartbeatParams, "heartbeat_node",
                 args.field_args("node_id", "fence")),
    CommandRoute("node.returnToQueue", dto.ReturnToQueueParams, "return_node_to_queue",
                 args.field_args("node_id", "expected_version")),
    CommandRoute("node.acceptCommit", dto.AcceptCommitParams, "recover_node",
                 args.field_args("node_id", "commit_oid", "report_ref")),
    CommandRoute("node.supersede", dto.SupersedeParams, "replace_node", args.supersede_args),
    CommandRoute("node.cancel", dto.CancelNodeParams, "cancel_node",
                 args.field_args("node_id", "expected_version")),
    CommandRoute("node.approveVerifying", dto.ApproveVerifyingParams, "approve_verifying",
                 args.approve_args),
    CommandRoute("approval.decide", dto.ApprovalDecideParams, "resolve_approval",
                 args.decision_args),
    CommandRoute("stream.subscribe", dto.StreamSubscribeParams, "stream_subscribe",
                 args.field_args("tab_id")),
)
EXTRA_COMMAND_ROUTES: tuple[CommandRoute, ...] = (
    CommandRoute("workspace.open", browser_dto.OpenWorkspaceParams, "open_workspace",
                 args.field_args("root")),
    CommandRoute("profile.register", browser_dto.RegisterProfileParams, "register_profile",
                 args.field_args("name", "executable")),
    CommandRoute("session.create", dto.CreateSessionParams, "create_session",
                 args.field_args("request_id", "title", "profile_id")),
    CommandRoute("approval.removeRule", dto.RemoveApprovalRuleParams, "remove_rule",
                 args.field_args("session_id", "rule_id")),
    CommandRoute("feature.activate", dto.ActivateFeatureParams, "activate_feature",
                 args.field_args("session_id", "feature")),
    CommandRoute("approval.release", dto.ApprovalReleaseParams, "approval_release",
                 args.field_args("approval_id", "nonce"),
                 ("release_approval",), ("release", "execute")),
)
ALL_ROUTES: tuple[CommandRoute, ...] = COMMAND_ROUTES + EXTRA_COMMAND_ROUTES
COMMAND_METHODS: tuple[str, ...] = tuple(route.method for route in COMMAND_ROUTES)
EXTRA_COMMAND_METHODS: tuple[str, ...] = tuple(route.method for route in EXTRA_COMMAND_ROUTES)
LIVE_COMMAND_METHODS: tuple[str, ...] = COMMAND_METHODS + EXTRA_COMMAND_METHODS

COMMANDS = COMMAND_ROUTES
COMMAND_SPECS = COMMAND_ROUTES
BASE_COMMANDS = COMMAND_ROUTES
ALL_COMMANDS = ALL_ROUTES


def register_commands(
    router: RpcRouter,
    bindings: CommandBindings | Mapping[str, object],
    expected: Iterable[str] | None = None,
) -> None:
    """Install every required command once, or raise before changing the router."""
    if not isinstance(bindings, CommandBindings):
        bindings = CommandBindings(bindings)
    wanted = COMMAND_METHODS if expected is None else tuple(expected)
    _reject_dead_binding_names(bindings)
    routes = tuple(
        route
        for route in ALL_ROUTES
        if route in COMMAND_ROUTES or bindings.has(route) or route.method in wanted
    )
    _reject_bad_routes(routes)
    commands = tuple(resolve_command(bindings, route) for route in routes)
    _precheck(router, commands, wanted)
    for command in commands:
        router.register(command.method, command.params_type, command.handler)


def validate_live(router: RpcRouter, expected: Iterable[str] = RpcCatalog.LIVE) -> None:
    """Assert that each expected LIVE name is bound once and no dead name is."""
    wanted = tuple(expected)
    present = router.methods
    catalog = frozenset(RpcCatalog.LIVE)
    dead = set(RpcCatalog.DEAD)
    missing = tuple(name for name in wanted if name not in present)
    dead_present = tuple(name for name in present if name in dead)
    outside = tuple(name for name in present if name not in catalog)
    duplicated = len(wanted) != len(set(wanted))
    if missing or dead_present or outside or duplicated:
        raise CommandBindingError(
            "live RPC table mismatch: "
            + f"missing={missing}, dead={dead_present}, outside_catalog={outside}, "
            + f"duplicate_expected={duplicated}"
        )


assert_live = validate_live
validate_live_commands = validate_live


def _reject_dead_binding_names(bindings: CommandBindings) -> None:
    dead = set(RpcCatalog.DEAD)
    for name in bindings.handlers:
        if name in dead or name.replace(".", "/") in dead:
            raise CommandBindingError(f"dead RPC method '{name}' cannot be bound")


def _reject_bad_routes(routes: tuple[CommandRoute, ...]) -> None:
    methods = tuple(route.method for route in routes)
    duplicate = tuple(name for name in methods if methods.count(name) > 1)
    dead = tuple(name for name in methods if name in RpcCatalog.DEAD)
    outside = tuple(name for name in methods if name not in RpcCatalog.LIVE)
    if duplicate or dead or outside:
        raise CommandBindingError(
            f"invalid command table: duplicate={duplicate}, dead={dead}, outside={outside}"
        )


def _precheck(
    router: RpcRouter,
    commands: tuple[CommandSpec, ...],
    expected: tuple[str, ...],
) -> None:
    existing = set(router.methods)
    added = tuple(command.method for command in commands)
    duplicate = tuple(name for name in added if added.count(name) > 1)
    taken = tuple(name for name in added if name in existing)
    missing = tuple(name for name in expected if name not in existing and name not in added)
    dead = tuple(name for name in expected if name in RpcCatalog.DEAD)
    if duplicate or taken or missing or dead:
        raise CommandBindingError(
            "cannot register commands: "
            + f"duplicate={duplicate}, already_registered={taken}, "
            + f"missing={missing}, dead={dead}"
        )


__all__ = [
    "ALL_COMMANDS",
    "ALL_ROUTES",
    "BASE_COMMANDS",
    "COMMAND_METHODS",
    "COMMAND_ROUTES",
    "COMMAND_SPECS",
    "COMMANDS",
    "CommandBindingError",
    "CommandBindings",
    "CommandHandler",
    "CommandRoute",
    "CommandSpec",
    "EXTRA_COMMAND_METHODS",
    "EXTRA_COMMAND_ROUTES",
    "LIVE_COMMAND_METHODS",
    "ParamsType",
    "assert_live",
    "register_commands",
    "validate_live",
    "validate_live_commands",
]
