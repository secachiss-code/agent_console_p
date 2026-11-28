from collections.abc import Generator
from contextlib import contextmanager
from threading import Lock

_gate = Lock()


@contextmanager
def serialized_alembic() -> Generator[None]:
    with _gate:
        yield
