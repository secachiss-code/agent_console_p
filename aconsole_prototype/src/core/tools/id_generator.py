from __future__ import annotations

import uuid


class IdGenerator:
    """Typed UUIDv7 identities: prj_, ses_, tab_, pln_, nod_, att_, job_, web_."""

    @staticmethod
    def _mint(prefix: str) -> str:
        return f"{prefix}_{uuid.uuid7().hex}"

    @staticmethod
    def project_id() -> str:
        return IdGenerator._mint("prj")

    @staticmethod
    def session_id() -> str:
        return IdGenerator._mint("ses")

    @staticmethod
    def tab_id() -> str:
        return IdGenerator._mint("tab")

    @staticmethod
    def plan_id() -> str:
        return IdGenerator._mint("pln")

    @staticmethod
    def node_id() -> str:
        return IdGenerator._mint("nod")

    @staticmethod
    def attempt_id() -> str:
        return IdGenerator._mint("att")

    @staticmethod
    def job_id() -> str:
        return IdGenerator._mint("job")

    @staticmethod
    def web_task_id() -> str:
        return IdGenerator._mint("web")
