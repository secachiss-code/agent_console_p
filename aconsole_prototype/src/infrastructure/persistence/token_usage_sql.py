"""SQL used by the D16 token usage adapter.

The insert is ``ON CONFLICT DO NOTHING``: a repeat delivery cannot add a
second row, neither under the same ``event_fingerprint`` nor under the same
provider request key (revision 0021). Reads are scoped to committed rows
through the project read pool.
"""

from __future__ import annotations

INSERT_EVENT = " ".join(
    (
        "INSERT INTO token_usage_events (",
        "event_id, event_fingerprint, project_id, work_session_id, plan_id,",
        "plan_node_id, attempt_no, tab_id, agent_kind, model_name, source,",
        "fresh_input_tokens, cache_read_tokens, cache_write_tokens,",
        "output_tokens, mcp_calls, mcp_bytes, cost_usd_est,",
        "recorded_at_epoch_ms, provider_session_id, provider_request_key, requests_known)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        "ON CONFLICT DO NOTHING",
    )
)
SELECT_BY_FINGERPRINT = " ".join(
    (
        "SELECT event_id, event_fingerprint, project_id, work_session_id, plan_id,",
        "plan_node_id, attempt_no, tab_id, agent_kind, model_name, source,",
        "fresh_input_tokens, cache_read_tokens, cache_write_tokens,",
        "output_tokens, mcp_calls, mcp_bytes, cost_usd_est,",
        "recorded_at_epoch_ms FROM token_usage_events",
        "WHERE event_fingerprint = ?",
    )
)
PROJECT_SUMMARY = " ".join(
    (
        "SELECT COUNT(*),",
        "COALESCE(SUM(fresh_input_tokens), 0),",
        "COALESCE(SUM(cache_read_tokens), 0),",
        "COALESCE(SUM(cache_write_tokens), 0),",
        "COALESCE(SUM(output_tokens), 0),",
        "COALESCE(SUM(mcp_calls), 0),",
        "COALESCE(SUM(mcp_bytes), 0),",
        "COALESCE(SUM(cost_usd_est), 0.0)",
        "FROM token_usage_events WHERE project_id = ?",
    )
)

SESSION_SUMMARY = PROJECT_SUMMARY + " AND work_session_id = ?"

__all__ = ["INSERT_EVENT", "PROJECT_SUMMARY", "SELECT_BY_FINGERPRINT", "SESSION_SUMMARY"]
