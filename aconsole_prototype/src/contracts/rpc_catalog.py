from __future__ import annotations


class RpcCatalog:
    """Live WebSocket commands. Dead 0.1.5+a methods stay listed so they cannot return."""

    LIVE: tuple[str, ...] = (
        "app.snapshot",
        "events.catchup",
        "session.acquireWriter",
        "session.handoff",
        "session.releaseWriter",
        "session.archive",
        "session.restore",
        "session.integratePreview",
        "session.integrate",
        "plan.freeze",
        "plan.registerAddition",
        "plan.complete",
        "plan.abort",
        "node.claim",
        "node.heartbeat",
        "node.returnToQueue",
        "node.acceptCommit",
        "node.supersede",
        "node.cancel",
        "node.approveVerifying",
        "approval.decide",
        "stream.subscribe",
        "approval.release",
        "session.create",
        "approval.removeRule",
        "feature.activate",
        "workspace.open",
        "profile.register",
        "pty.create",
        "pty.resize",
        "pty.subscribe",
        "pty.stop",
        "pty.status",
        "workspace.readPanel",
        "pty.runningLimits",
        "approval.pending",
        "approval.answer",
        "approval.config",
        "approval.saveSettings",
        "approval.addRule",
        "approval.deleteRule",
        "session.rename",
        "session.delete",
        "project.list",
        "project.forget",
        "project.close",
        "project.keepOpen",
        "project.touch",
        "analysis.status",
        "analysis.findings",
        "analysis.runs",
        "analysis.fileContext",
        "analysis.run",
        "analysis.resetBaseline",
        "extension.list",
        "extension.refresh",
        "extension.install",
        "extension.uninstall",
        "extension.configure",
        "web.list",
        "web.read",
        "web.ask",
        "web.open",
        "web.import",
        "web.keep",
        "web.verify",
        "web.delete",
        "web.configure",
        "web.pending",
        "concept.read",
        "concept.save",
        "concept.delete",
        "concept.configure",
        "concept.ask",
        "concept.decide",
    )
    DEAD: tuple[str, ...] = (
        "git/operation",
        "plan/directionGate",
        "approval/list",
        "palette/resetRanking",
        "knowledge/noteUri",
        "setup/previewFix",
        "setup/applyFix",
    )
    DEAD_EVENTS: tuple[str, ...] = (
        "Toast",
        "Banner",
        "OperationProgress",
        "VaultEditRejected",
        "ScreenTextRequested",
        "TabFocusRequested",
    )

    @staticmethod
    def assert_clean() -> None:
        overlap = set(RpcCatalog.LIVE) & set(RpcCatalog.DEAD)
        if overlap:
            joined = ", ".join(sorted(overlap))
            raise RuntimeError(f"dead RPC methods are still live: {joined}")
        if len(RpcCatalog.LIVE) != len(set(RpcCatalog.LIVE)):
            raise RuntimeError("duplicate live RPC method")
