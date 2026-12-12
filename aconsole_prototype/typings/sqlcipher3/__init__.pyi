import sqlite3

class Connection(sqlite3.Connection):
    def set_key(self, key: str) -> None: ...

def connect(
    database: str,
    timeout: float = ...,
    isolation_level: str | None = ...,
    check_same_thread: bool = ...,
    cached_statements: int = ...,
    uri: bool = ...,
) -> Connection: ...

class Error(Exception): ...
