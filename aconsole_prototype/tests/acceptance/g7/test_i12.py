"""I12: reuse a prefix only for the session, provider, and hash that ACKed it."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from application.context.delivered_prefix_registry import (
    DELIVERED_MARKER,
    KEY_SCHEMA,
    DeliveredPrefixRegistry,
    cache_key,
    confirm,
    was_delivered,
)
from application.context.prompt_cache_stabilizer import StabilizedPrompt, stabilize
from application.context.token_budget_packer import Section
from infrastructure.persistence.cache_db import CacheDb, open_cache

SESSION = "session-x"
PROVIDER = "provider-x"
OTHER_PROVIDER = "provider-y"
OTHER_SESSION = "session-y"
OTHER_HASH = "0" * 64


def _prompt() -> StabilizedPrompt:
    """The I11 split: one frozen prefix and one lease-bearing tail."""
    stable = (
        Section("direction", "L0", "Направление проекта", priority=0, mandatory=True),
        Section("contract", "L1", "MODULE CONTRACT", priority=1, mandatory=True),
        Section("concept", "pinned:cache", "revision=7", priority=2),
    )
    tail = (
        Section("handoff", "step-17", "handoff summary", priority=3),
        Section(
            "lease",
            "execution",
            "lease_id=lease-a\nfence=4\ncursor=10",
            priority=100,
        ),
    )
    return stabilize(stable, tail)


def _delivery(
    prompt: StabilizedPrompt,
    registry: DeliveredPrefixRegistry,
    *,
    session_id: str = SESSION,
    provider_id: str = PROVIDER,
    prefix_sha256: str | None = None,
) -> bytes:
    """Apply the I12 rule: a confirmed prefix is skipped, a miss is complete."""
    digest = prompt.prefix_sha256 if prefix_sha256 is None else prefix_sha256
    if registry.was_delivered(session_id, provider_id, digest):
        return prompt.tail
    return prompt.full_prompt


def _tmpfs_directory() -> tempfile.TemporaryDirectory[str]:
    shm = Path("/dev/shm")
    if not shm.is_dir():
        pytest.skip("requires /dev/shm")
    return tempfile.TemporaryDirectory(dir=shm)


def test_acked_prefix_is_skipped_for_the_same_provider_and_sent_whole_for_another() -> None:
    prompt = _prompt()
    directory = _tmpfs_directory()
    cache = open_cache(Path(directory.name))
    try:
        registry = DeliveredPrefixRegistry(cache)

        # Before the provider ACK there is no delivery fact, so even the same
        # provider receives the complete package.
        assert registry.was_delivered(SESSION, PROVIDER, prompt.prefix_sha256) is False
        assert _delivery(prompt, registry) == prompt.full_prompt

        registry.confirm(SESSION, PROVIDER, prompt.prefix_sha256)

        same = _delivery(prompt, registry)
        other = _delivery(prompt, registry, provider_id=OTHER_PROVIDER)

        assert same == prompt.tail
        assert same != prompt.full_prompt
        assert prompt.prefix not in same
        assert other == prompt.full_prompt
        assert other.startswith(prompt.prefix)
        assert other.endswith(prompt.tail)
    finally:
        cache.close()
        directory.cleanup()


def test_module_forms_share_the_same_acknowledged_prefix_rule() -> None:
    prompt = _prompt()
    directory = _tmpfs_directory()
    cache = open_cache(Path(directory.name))
    try:
        confirm(SESSION, PROVIDER, prompt.prefix_sha256, cache=cache)
        assert was_delivered(SESSION, PROVIDER, prompt.prefix_sha256, cache=cache) is True
        assert was_delivered(SESSION, OTHER_PROVIDER, prompt.prefix_sha256, cache=cache) is False
        assert was_delivered(SESSION, PROVIDER, OTHER_HASH, cache=cache) is False
    finally:
        cache.close()
        directory.cleanup()


def test_replacing_exactly_one_field_is_a_miss() -> None:
    prompt = _prompt()
    directory = _tmpfs_directory()
    cache = open_cache(Path(directory.name))
    try:
        registry = DeliveredPrefixRegistry(cache)
        registry.confirm(SESSION, PROVIDER, prompt.prefix_sha256)

        assert registry.was_delivered(SESSION, PROVIDER, prompt.prefix_sha256) is True
        assert registry.was_delivered(OTHER_SESSION, PROVIDER, prompt.prefix_sha256) is False
        assert registry.was_delivered(SESSION, OTHER_PROVIDER, prompt.prefix_sha256) is False
        assert registry.was_delivered(SESSION, PROVIDER, OTHER_HASH) is False

        assert _delivery(prompt, registry, session_id=OTHER_SESSION) == prompt.full_prompt
        assert _delivery(prompt, registry, provider_id=OTHER_PROVIDER) == prompt.full_prompt
        assert _delivery(prompt, registry, prefix_sha256=OTHER_HASH) == prompt.full_prompt
    finally:
        cache.close()
        directory.cleanup()


def test_length_framing_keeps_fields_with_separators_distinct() -> None:
    left = cache_key("a", "b:c", "d")
    right = cache_key("a:b", "c", "d")

    assert KEY_SCHEMA == "ACONSOLE-DELIVERED-PREFIX/1"
    assert left != right
    assert cache_key("a", "b:c", "d") == left

    directory = _tmpfs_directory()
    cache = open_cache(Path(directory.name))
    try:
        registry = DeliveredPrefixRegistry(cache)
        registry.confirm("a", "b:c", "d")
        assert registry.was_delivered("a", "b:c", "d") is True
        assert registry.was_delivered("a:b", "c", "d") is False
    finally:
        cache.close()
        directory.cleanup()


def test_rejected_write_keeps_the_next_turn_complete() -> None:
    prompt = _prompt()

    class RejectingCache:
        def get(self, key: str) -> bytes | None:
            del key
            return None

        def put(self, key: str, value: bytes) -> bool:
            del key, value
            return False

    registry = DeliveredPrefixRegistry(RejectingCache())
    registry.confirm(SESSION, PROVIDER, prompt.prefix_sha256)

    assert registry.was_delivered(SESSION, PROVIDER, prompt.prefix_sha256) is False
    assert _delivery(prompt, registry) == prompt.full_prompt


def test_restart_clears_delivery_facts_and_forces_the_full_prefix() -> None:
    prompt = _prompt()
    directory = _tmpfs_directory()
    try:
        first = open_cache(Path(directory.name))
        try:
            registry = DeliveredPrefixRegistry(first)
            registry.confirm(SESSION, PROVIDER, prompt.prefix_sha256)
            assert registry.was_delivered(SESSION, PROVIDER, prompt.prefix_sha256) is True
        finally:
            first.close()

        # D14 opens a fresh private tmpfs database after a restart. The fact is
        # gone, so the next turn must send the whole prefix again.
        second = open_cache(Path(directory.name))
        try:
            restarted = DeliveredPrefixRegistry(second)
            assert restarted.was_delivered(SESSION, PROVIDER, prompt.prefix_sha256) is False
            assert _delivery(prompt, restarted) == prompt.full_prompt
        finally:
            second.close()
    finally:
        directory.cleanup()


def test_unavailable_cache_is_always_a_safe_miss() -> None:
    prompt = _prompt()
    unavailable = CacheDb(connection=None, directory=None)

    for registry in (
        DeliveredPrefixRegistry(unavailable),
        DeliveredPrefixRegistry(None),
    ):
        registry.confirm(SESSION, PROVIDER, prompt.prefix_sha256)

        assert registry.was_delivered(SESSION, PROVIDER, prompt.prefix_sha256) is False
        assert _delivery(prompt, registry) == prompt.full_prompt
    assert DELIVERED_MARKER == b"1"
