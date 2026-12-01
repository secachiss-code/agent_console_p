"""Alembic environment for ``projects/<id>/state.db``.

``upgrade(path, "0001")`` applies the sessions revision on that file.
``upgrade(path, "0002")`` keeps those rows and adds the plan graph.
``upgrade(path, "0003")`` keeps those rows and adds approvals.
``upgrade(path, "0004")`` keeps those rows and adds concepts, the search
cache, and jobs. ``upgrade(path, "0005")`` keeps those rows and adds the
code graph, the knowledge graph, quality runs, and the file FTS index.
``upgrade(path, "0006")`` keeps those rows and adds the deduplicated token
usage ledger. ``upgrade(path, "0007")`` keeps those rows and adds the node
version and lease boot id used by the D19 compare-and-set.
``upgrade(path, "0008")`` keeps those rows and adds durable operation replays
used by H23 to return one session id for one request.
``upgrade(path, "0009")`` keeps those rows and adds the optimistic draft
revision used by H24 to save one plan graph once per expected revision.
"""

from infrastructure.persistence.migrations.state.upgrade import downgrade, upgrade

__all__ = ["downgrade", "upgrade"]
