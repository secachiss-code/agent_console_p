"""A model a CLI offers, and the answer of one CLI about its models."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Model:
    model_id: str
    title: str = ""
    provider: str = ""
    default: bool = False


@dataclass(frozen=True, slots=True)
class Catalog:
    """``state``: ok, empty, no_cli, no_provider, unavailable, aliases."""

    state: str
    models: tuple[Model, ...] = ()
    reason: str = ""
