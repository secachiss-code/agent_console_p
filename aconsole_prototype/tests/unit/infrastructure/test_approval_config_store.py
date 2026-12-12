from __future__ import annotations

import sqlite3

from domain.policies.approval_dto import ApprovalSettings
from domain.policies.approval_enums import ApprovalMode, RiskLevel
from infrastructure.persistence.approval_config_store import load_settings, save_settings

_OLD = ('{"enabled":true,"mode":"autonomous","timeout_s":60,"on_timeout":"deny","auto_read":true,'
        + '"auto_edit":true,"auto_safe_shell":false,"agents":{"claude":true,"codex":false}}')


def test_settings_saved_before_the_threshold_existed_still_load() -> None:
    connection = sqlite3.connect(":memory:")
    _ = connection.execute(
        "CREATE TABLE system_settings (key TEXT PRIMARY KEY, value_json TEXT NOT NULL, "
        + "rev INTEGER NOT NULL DEFAULT 0, updated_at_epoch_ms INTEGER NOT NULL)")
    _ = connection.execute("INSERT INTO system_settings VALUES ('approval:settings', ?, 0, 0)",
                           (_OLD,))
    loaded = load_settings(connection)
    assert loaded.mode is ApprovalMode.AUTONOMOUS
    assert loaded.risk_threshold is RiskLevel.LOW
    assert (loaded.timeout_s, loaded.auto_edit, loaded.agents["codex"]) == (60, True, False)

    fresh = ApprovalSettings(mode=ApprovalMode.RISK, risk_threshold=RiskLevel.MEDIUM)
    save_settings(connection, fresh)
    assert load_settings(connection) == fresh
