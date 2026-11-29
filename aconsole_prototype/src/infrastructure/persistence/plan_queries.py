"""Typed row fetch helpers for the D18 plan repository."""

from __future__ import annotations

import sqlite3
from typing import TypeGuard


def one(
    connection: sqlite3.Connection,
    sql: str,
    parameters: tuple[object, ...],
) -> tuple[object, ...] | None:
    cursor = connection.execute(sql, parameters)
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if raw is None:
        return None
    if not is_row(raw):
        raise sqlite3.IntegrityError("plan query did not return a row tuple")
    return raw


def all_rows(
    connection: sqlite3.Connection,
    sql: str,
    parameters: tuple[object, ...],
) -> list[tuple[object, ...]]:
    cursor = connection.execute(sql, parameters)
    rows: list[tuple[object, ...]] = []
    try:
        while True:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
            if raw is None:
                return rows
            if not is_row(raw):
                raise sqlite3.IntegrityError("plan query did not return row tuples")
            rows.append(raw)
    finally:
        cursor.close()


def is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)
