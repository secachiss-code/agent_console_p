"""Apply ``state.db`` revisions through the Alembic environment in this package.

``upgrade(path)`` moves an empty or older file to the current head.
``upgrade(path, "0001")`` stops at sessions and handovers.
``upgrade(path, "0002")`` adds the plan graph, attempts, and receipts
without rewriting rows from ``0001``.
``upgrade(path, "0003")`` adds approvals and session rules without
rewriting rows from ``0002``.
``upgrade(path, "0004")`` adds concepts, the search cache, and jobs
without rewriting rows from ``0003``. A second call leaves stored rows.
``upgrade(path, "0005")`` adds the code graph, the separate knowledge
graph, quality runs, and the file FTS index without rewriting ``0004``.
``upgrade(path, "0006")`` adds the deduplicated token usage ledger without
rewriting ``0005``. ``upgrade(path, "0007")`` adds the node version and lease
boot id used by the D19 compare-and-set without rewriting ``0006``.
``upgrade(path, "0008")`` adds durable operation replays used by H23 without
rewriting ``0007``. ``upgrade(path, "0009")`` adds the optimistic draft
revision used by H24 without rewriting ``0008``. ``upgrade(path, "0010")``
adds the ``review_diff`` kind used by K10 without rewriting ``0009`` rows.
``upgrade(path, "0011")`` adds the agent profile of a session.
``upgrade(path, "0012")`` adds provider sessions with their usage read position.
``upgrade(path, "0013")`` adds the file inventory, check runs and baselines.
``upgrade(path, "0014")`` adds imports and modules of the code index and read indexes.
``upgrade(path, "0015")`` adds tasks for browser accounts and the origin of their answers.
``upgrade(path, "0016")`` adds the messages of their conversations.
``upgrade(path, "0017")`` marks conversations started by an agent of a session.
``upgrade(path, "0018")`` adds the options and tool calls of a web model working on a concept.
``upgrade(path, "0019")`` adds the queue of questions and the attempts of the browser extension.
``upgrade(path, "0020")`` adds the jobs of concept answers, proposal bases and revision titles.
``upgrade(path, "0021")`` adds provider request keys of token usage and rotated log sources.
``upgrade(path, "0022")`` adds the sizes of project answers delivered to agents.
``upgrade(path, "0023")`` adds the prompt cache diagnostics of provider requests.
``upgrade(path, "0024")`` adds the language, role and function metrics of indexed files.
``upgrade(path, "0025")`` links a web dialog to the one it continues on another site.
``upgrade(path, "0026")`` gives every web dialog the work session it belongs to.
``upgrade(path, "0027")`` adds files, tools and estimated tokens of web dialogs.
``upgrade(path, "0028")`` keeps the files that a site made with an answer.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from infrastructure.persistence.migrations.alembic_gate import require_revisions, serialized_alembic

if TYPE_CHECKING:
    from alembic.config import Config

_SCRIPT_LOCATION = Path(__file__).resolve().parent


def upgrade(db_path: Path, revision: str = "head") -> None:
    """Upgrade ``db_path`` to ``revision`` (default: the current head)."""
    # Alembic belongs to E2. Load it only when a migration runs.
    from alembic import command

    with serialized_alembic():
        config = _config(db_path)
        require_revisions(config)
        command.upgrade(config, revision)


def downgrade(db_path: Path, revision: str) -> None:
    """Downgrade ``db_path`` to ``revision`` using the same Alembic script."""
    from alembic import command

    with serialized_alembic():
        command.downgrade(_config(db_path), revision)


def _config(db_path: Path) -> Config:
    from alembic.config import Config

    target = db_path.resolve()
    config = Config()
    config.set_main_option("script_location", str(_SCRIPT_LOCATION))
    config.set_main_option("state_db_path", _escape(str(target)))
    config.set_main_option("sqlalchemy.url", _escape(_sqlite_url(target)))
    return config


def _sqlite_url(path: Path) -> str:
    return f"sqlite:///{path.as_posix()}"


def _escape(value: str) -> str:
    """ConfigParser treats ``%`` as interpolation. Keep path characters literal."""
    return value.replace("%", "%%")
