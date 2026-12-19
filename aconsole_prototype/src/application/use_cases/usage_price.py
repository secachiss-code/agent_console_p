"""Standard API token-price equivalent in USD, independent of subscription billing.

Published standard rates, checked 2026-12-19. Cache writes use the standard
five-minute Claude tier or thirty-minute OpenAI tier. Premium modes, regional
surcharges, and long-context tiers
are outside this equivalent. Unknown models have no estimate.
https://developers.openai.com/api/docs/pricing
https://platform.claude.com/docs/en/about-claude/pricing
"""
from __future__ import annotations

import re

from application.use_cases.usage_report_dto import UsageSlot

# Fresh input, cache read, cache write, output (USD per million tokens).
_RATES: dict[str, tuple[float, float, float, float]] = {
    "gpt-6.3-astra": (8, 0.4, 10, 40),
    "gpt-6.2-sol": (2, 0.1, 2.5, 10),
    "gpt-6.1-terra": (1, 0.05, 1.25, 5),
    "gpt-6-luna": (0.1, 0.01, 0.125, 0.5),
    "gpt-6-astra": (10, 1, 12.5, 50),
    "gpt-5.3-codex": (1.75, 0.175, 1.75, 14),
    "gpt-5.4": (2.5, 0.25, 2.5, 15),
    "gpt-5.4-mini": (0.75, 0.075, 0.75, 4.5),
    "gpt-5.5": (5, 0.5, 5, 30),
    "claude-opus-4-5": (5, 0.5, 6.25, 25),
    "claude-opus-4-6": (5, 0.5, 6.25, 25),
    "claude-opus-4-7": (5, 0.5, 6.25, 25),
    "claude-opus-4-8": (5, 0.5, 6.25, 25),
    "claude-sonnet-4-5": (3, 0.3, 3.75, 15),
    "claude-sonnet-4-6": (3, 0.3, 3.75, 15),
    "claude-haiku-4-5": (1, 0.1, 1.25, 5),
    "claude-opus-5-5": (4, 0.2, 5, 20),
    "claude-sonnet-5-5": (2, 0.1, 2.5, 10),
}
_DATE = re.compile(r"-(?:\d{4}-\d{2}-\d{2}|\d{8})$")


def estimate_cost(slot: UsageSlot) -> float | None:
    if slot.cost_usd_est is not None:
        return slot.cost_usd_est
    model = slot.model.lower()
    if slot.agent == "opencode":
        provider, _, model = model.partition("/")
        if provider not in ("openai", "anthropic"):
            return None
    rates = _RATES.get(_DATE.sub("", model))
    if rates is None:
        return None
    return sum(count * rate for count, rate in zip(
        (slot.fresh, slot.cache_read, slot.cache_write, slot.output), rates, strict=True)) / 1e6
