"""0.2.27: the caching policy: validation, precedence, support, «Авто» and launch values."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import msgspec
import pytest

from application.use_cases.cache_launch_settings import warming_window
from application.use_cases.cache_policy import (
    CachePolicy,
    CacheStats,
    CacheValues,
    Capability,
    PolicyError,
    claude_settings,
    effective,
    launch_values,
    opencode_settings,
    parse_version,
    quota_allows,
    resolve,
    validate,
)
from bootstrap import cache_policy_service as caching
from infrastructure.persistence.cache_policy_store import StalePolicy, read_policy, save_policy

_CLAUDE = Capability(kind="claude", version=(2, 1, 350), version_text="2.1.350")
_OLD_CLAUDE = Capability(kind="claude", version=(2, 1, 100), version_text="2.1.100")
_CODEX = Capability(kind="codex", version=(0, 99, 0))
_OPENCODE = Capability(kind="opencode", version=(2, 5, 1))


def test_model_beats_profile_beats_project_beats_default() -> None:
    policy = CachePolicy(
        defaults=CacheValues(claude_main_ttl="5m", conditional_reads=True),
        profiles={"claude": CacheValues(claude_main_ttl="1h")},
        models={"anthropic/claude-haiku-5-5": CacheValues(claude_main_ttl="5m")})
    assert resolve(policy, "claude")["claude_main_ttl"] == ("1h", "profile")
    assert resolve(policy, "claude", "anthropic/claude-haiku-5-5")["claude_main_ttl"] == (
        "5m", "model")
    assert resolve(policy, "other")["claude_main_ttl"] == ("5m", "project")
    assert resolve(policy, "other")["warming_enabled"] == (False, "default")


@pytest.mark.parametrize("policy", [
    CachePolicy(local_capacity_mib=7),
    CachePolicy(local_ttl_s=30),
    CachePolicy(defaults=CacheValues(claude_main_ttl="2h")),
    CachePolicy(models={"claude-haiku-5-5": CacheValues(ttl="5m")}),
    CachePolicy(profiles={f"p{n}": CacheValues() for n in range(65)}),
    CachePolicy(defaults=CacheValues(warming_interval="10m", warming_duration="5m")),
    CachePolicy(defaults=CacheValues(warming_max_requests=1000)),
])
def test_out_of_range_values_are_refused(policy: CachePolicy) -> None:
    with pytest.raises(PolicyError):
        _ = validate(policy)


def test_support_follows_the_installed_cli() -> None:
    policy = CachePolicy(defaults=CacheValues(claude_main_ttl="1h", ttl="1h",
                                              warming_enabled=True))
    new = effective(policy, "claude", _CLAUDE, CacheStats())
    assert (new["claude_main_ttl"]["support"], new["claude_main_ttl"]["applied"]) == (
        "supported", True)
    assert effective(policy, "claude", _OLD_CLAUDE, CacheStats())[
        "claude_main_ttl"]["support"] == "unsupported"
    codex = effective(policy, "codex", _CODEX, CacheStats())
    assert codex["ttl"]["support"] == "unsupported" and not codex["ttl"]["applied"]
    assert effective(policy, "oc", _OPENCODE, CacheStats())["warming_enabled"]["support"] == (
        "documented")
    assert claude_settings(launch_values(policy, "claude", _CLAUDE, CacheStats())) == {
        "promptCacheTtl": "1h"}
    assert launch_values(policy, "codex", _CODEX, CacheStats()) == {}


def test_auto_needs_enough_observations_and_never_turns_warming_on() -> None:
    policy = CachePolicy(auto=True, defaults=CacheValues(warming_enabled=True))
    few = effective(policy, "claude", _CLAUDE, CacheStats(requests=3))
    assert few["claude_main_ttl"]["value"] == "default"
    assert few["claude_main_ttl"]["source"] == "auto"
    assert few["conditional_reads"]["value"] is True
    # A manual value wins over «Авто»: warming stays as the person set it.
    manual = effective(policy, "oc", _OPENCODE, CacheStats())["warming_enabled"]
    assert (manual["value"], manual["source"]) == (True, "project")
    assert effective(CachePolicy(auto=True), "oc", _OPENCODE, CacheStats())[
        "warming_enabled"]["value"] is False
    pinned = CachePolicy(auto=True, profiles={"claude": CacheValues(
        claude_main_ttl="1h", conditional_reads=False)})
    kept = effective(pinned, "claude", _CLAUDE, CacheStats(requests=3))
    assert (kept["claude_main_ttl"]["value"], kept["conditional_reads"]["value"]) == ("1h", False)
    paying = CacheStats(requests=200, mid_gap_requests=40, mid_gap_write=900_000,
                        cache_write=1_000_000)
    assert effective(policy, "claude", _CLAUDE, paying)["claude_main_ttl"]["value"] == "1h"
    already = CacheStats(requests=200, mid_gap_requests=40, mid_gap_write=900_000,
                         cache_write=1_000_000, write_1h=900_000)
    assert effective(policy, "claude", _CLAUDE, already)["claude_main_ttl"]["value"] == "default"
    # «Авто» never wrote into the manual values.
    assert policy.defaults == CacheValues(warming_enabled=True)


def test_opencode_settings_go_to_the_model_of_the_provider() -> None:
    values: dict[str, object] = {"ttl": "5m", "warming_enabled": True, "warming_interval": "auto",
              "warming_duration": "30m", "opencode_cache_format": "anthropic"}
    assert opencode_settings(values, "") == {
        "warming": {"interval": "auto", "duration": "30 minutes"}}
    assert opencode_settings(values, "anthropic/claude-haiku-5-5") == {
        "providers": {"anthropic": {"models": {"claude-haiku-5-5": {
            "settings": {"cache": {"ttl": "5m", "warming": True}},
            "compatibility": {"cacheFormat": "anthropic"}}}}}}
    assert opencode_settings({"ttl": "5m"}, "") == {}
    # The window holds at most warming_max_requests intervals; 0 turns warming off.
    capped = {**values, "warming_interval": "5m", "warming_max_requests": 3}
    assert warming_window(capped) == {"interval": "5 minutes", "duration": "15 minutes"}
    assert opencode_settings({**values, "warming_max_requests": 0}, "") == {}


def test_saving_needs_the_revision_it_was_based_on(tmp_path: Path) -> None:
    with closing(sqlite3.connect(tmp_path / "s.db", isolation_level=None)) as settings:
        _ = settings.execute("""CREATE TABLE system_settings (key TEXT PRIMARY KEY,
            value_json TEXT, rev INTEGER NOT NULL DEFAULT 1, updated_at_epoch_ms INTEGER)""")
        assert read_policy(settings, "p") == CachePolicy()
        saved = save_policy(settings, "p", CachePolicy(auto=True), 0)
        assert (saved.rev, read_policy(settings, "p").auto) == (1, True)
        with pytest.raises(StalePolicy):
            _ = save_policy(settings, "p", CachePolicy(), 0)
        # Another project keeps its own policy.
        assert read_policy(settings, "q") == CachePolicy()
        _ = settings.execute("UPDATE system_settings SET value_json = '{\"version\": 9}'")
        assert read_policy(settings, "p") == CachePolicy()
        # A newer AConsole saved it: shown as defaults, never overwritten.
        with pytest.raises(PolicyError):
            _ = save_policy(settings, "p", CachePolicy(), 0)
        # Fields of 0.2.27 that had no effect are dropped, the rest is kept.
        old = ('{"version": 1, "rev": 4, "auto": true, "diagnostic_detail": "basic", '
               '"experiment_budget_tokens": 0, "defaults": {"stable_context": true, '
               '"ttl": "1h"}, "profiles": {"oc": {"cache_key": "x", "warming_enabled": true}}}')
        _ = settings.execute("UPDATE system_settings SET value_json = ?", (old,))
        kept = read_policy(settings, "p")
        assert (kept.rev, kept.auto, kept.defaults.ttl) == (4, True, "1h")
        assert kept.profiles["oc"] == CacheValues(warming_enabled=True)
    assert msgspec.json.encode(CacheValues()) == b"{}"


def test_versions_are_read_from_cli_output() -> None:
    assert parse_version("2.1.350 (Claude Code)") == (2, 1, 350)
    assert parse_version("codex-cli 0.99.0") == (0, 99, 0)
    assert parse_version("") is None


def test_warming_brings_its_window_and_a_low_quota_leaves_it_out() -> None:
    policy = CachePolicy(defaults=CacheValues(warming_enabled=True))
    values = launch_values(policy, "oc", _OPENCODE, CacheStats())
    assert values == {"warming_enabled": True, "warming_interval": "auto",
                      "warming_duration": "30m", "warming_max_requests": 7,
                      "min_quota_remaining": 20}
    # Defaults alone are not «applied»: nothing to pass, nothing to restart for.
    assert launch_values(CachePolicy(), "oc", _OPENCODE, CacheStats()) == {}
    windows: list[dict[str, object]] = [{"profile_id": "oc", "used_percent": 85.0}]
    assert not quota_allows(windows, "oc", values)
    assert quota_allows(windows, "other", values)
    assert quota_allows([], "oc", values)


def test_a_launch_is_forgotten_only_by_its_own_token() -> None:
    old, new = object(), object()
    caching._launched["p", "s"] = (new, "claude", {})  # pyright: ignore[reportPrivateUsage]
    caching.ended("p", "s", old)
    assert ("p", "s") in caching._launched  # pyright: ignore[reportPrivateUsage]
    caching.ended("p", "s", new)
    assert ("p", "s") not in caching._launched  # pyright: ignore[reportPrivateUsage]
