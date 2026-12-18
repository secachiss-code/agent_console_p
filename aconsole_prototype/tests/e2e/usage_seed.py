"""Write token usage into the open project of the browser test of the Tokens panel.

``usage_seed.py <data folder> <session title> <json rows>`` inserts each row
(``agent``, ``model``, ``days_ago``, ``fresh``, ``cache_read``, ``output``) for
the session with that title, through the same WAL file the daemon reads.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import time
import uuid
from contextlib import closing
from pathlib import Path


def main() -> int:
    folder, title, raw = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    rows: list[dict[str, object]] = json.loads(raw)  # pyright: ignore[reportAny]
    path = next(iter(sorted(folder.glob("projects/*/state.db"))))
    now = time.time_ns() // 1_000_000
    with closing(sqlite3.connect(path, timeout=10, isolation_level=None)) as connection:
        found: tuple[str, str] = connection.execute(  # pyright: ignore[reportAny]
            "SELECT project_id, session_id FROM work_sessions WHERE title = ?", (title,)).fetchone()
        project, session = found
        for row in rows:
            ident = uuid.uuid4().hex
            connection.execute(
                """INSERT INTO token_usage_events (event_id, event_fingerprint, project_id,
                work_session_id, tab_id, agent_kind, model_name, source, fresh_input_tokens,
                cache_read_tokens, output_tokens, recorded_at_epoch_ms, requests_known,
                provider_request_key, plan_id, plan_node_id, attempt_no)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'usage_log', ?, ?, ?, ?, 1, ?, ?, ?, ?)""",
                (ident, ident, project, session, session, row["agent"], row["model"],
                 row["fresh"], row["cache_read"], row["output"],
                 now - int(str(row["days_ago"])) * 86_400_000, ident,
                 row.get("plan_id"), row.get("plan_node_id"), row.get("attempt_no"))).close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
