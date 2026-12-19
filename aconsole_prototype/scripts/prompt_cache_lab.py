"""Prompt cache lab (0.2.27): controlled comparisons of caching choices, offline or live.

Offline (the default) runs every scenario against a simulated provider cache:
prefixes are stored at breakpoints, a lookup takes the longest stored prefix
that is still alive, a read refreshes its lifetime, a write becomes visible
only after its request ends, and another model has its own cache. It needs no
network and no key, and shows what each choice can save in principle.

Live mode sends the same scenarios to a provider API on synthetic text. It runs
only with ``--live``, an explicit ``--budget-tokens`` and the provider's key in
the environment (``ANTHROPIC_API_KEY`` or ``OPENAI_API_KEY``); it stops before
the budget is exceeded. Results go to ``--out`` as JSON and CSV with the date,
provider, model and settings of the run. Prices are not assumed: costs are in
units of one ordinary input token, with the multipliers given on the command
line.

    python scripts/prompt_cache_lab.py --out /tmp/lab
    python scripts/prompt_cache_lab.py --live --provider anthropic \\
        --model claude-haiku-5-5 --budget-tokens 200000 --pairs 5 --out /tmp/lab
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import http.client
import json
import os
import sys
import time
import urllib.parse
from dataclasses import asdict, dataclass, field
from pathlib import Path

_WORDS = "cache prefix stable module contract history tool schema context answer".split()


@dataclass(frozen=True, slots=True)
class Step:
    blocks: tuple[str, ...]
    """Names of synthetic blocks; a breakpoint follows each block whose name ends with ``|``."""
    wait_s: float = 0.0
    model: str = "m1"
    parallel: bool = False
    """Sent together with the previous step: its writes are not visible yet."""
    warming: bool = False


@dataclass(slots=True)
class Totals:
    requests: int = 0
    fresh: int = 0
    write: int = 0
    read: int = 0
    warming_requests: int = 0
    rows: list[dict[str, object]] = field(default_factory=list[dict[str, object]])

    def add(self, fresh: int, write: int, read: int, *, warming: bool) -> None:
        self.requests += 1
        self.fresh += fresh
        self.write += write
        self.read += read
        self.warming_requests += int(warming)
        self.rows.append({"fresh": fresh, "write": write, "read": read, "warming": warming})


def _block(name: str, size: int) -> str:
    seed = int(hashlib.sha256(name.encode()).hexdigest()[:8], 16)
    return " ".join(_WORDS[(seed + index * 7) % len(_WORDS)] for index in range(size))


def _tokens(text: str) -> int:
    return max(1, len(text) // 4)


@dataclass(slots=True)
class SimulatedCache:
    ttl_s: float
    min_tokens: int = 1024
    entries: dict[tuple[str, str], float] = field(default_factory=dict[tuple[str, str], float])
    now: float = 0.0

    def request(
        self, step: Step, size: int, totals: Totals, pending: list[tuple[str, str]],
    ) -> None:
        texts = [_block(name.rstrip("|"), size) for name in step.blocks]
        marks = [index for index, name in enumerate(step.blocks) if name.endswith("|")]
        marks = marks or [len(texts) - 1]
        prefixes = [(step.model, hashlib.sha256("".join(texts[:i + 1]).encode()).hexdigest())
                    for i in marks]
        lengths = [sum(_tokens(t) for t in texts[:i + 1]) for i in marks]
        whole = sum(_tokens(t) for t in texts)
        read = 0
        for key, length in zip(prefixes, lengths, strict=True):
            alive = self.entries.get(key, -1.0) > self.now
            if alive and length >= self.min_tokens:
                read = length
                self.entries[key] = self.now + self.ttl_s
        top = read
        for key, length in zip(prefixes, lengths, strict=True):
            if length > read and length >= self.min_tokens:
                top = max(top, length)
                pending.append(key)
        write = top - read
        totals.add(whole - read - write, write, read, warming=step.warming)

    def settle(self, pending: list[tuple[str, str]]) -> None:
        for key in pending:
            self.entries[key] = self.now + self.ttl_s
        pending.clear()


SCENARIOS: dict[str, tuple[Step, ...]] = {
    "append": (Step(("sys|", "project|", "task-1")),
               Step(("sys|", "project|", "task-1", "task-2"))),
    "shared_prefix": tuple(Step(("sys|", "project|", f"task-{n}")) for n in range(3)),
    "early_change": (Step(("sys|", "project|", "t")), Step(("sys-v2|", "project|", "t"))),
    "tool_added": (Step(("tools|", "sys|", "t")), Step(("tools+new|", "sys|", "t"))),
    "short_pause": (Step(("sys|", "project|", "t")), Step(("sys|", "project|", "t2"), wait_s=120)),
    "long_pause": (Step(("sys|", "project|", "t")), Step(("sys|", "project|", "t2"), wait_s=1200)),
    "model_change": (Step(("sys|", "project|", "t")), Step(("sys|", "project|", "t"), model="m2")),
    "parallel": (Step(("sys|", "project|", "a")), Step(("sys|", "project|", "b"), parallel=True)),
    "warming": (Step(("sys|", "project|", "t")),
                *(Step(("sys|", "project|"), wait_s=240, warming=True) for _ in range(4)),
                Step(("sys|", "project|", "t2"), wait_s=240)),
}


def simulate(name: str, ttl_s: float, size: int) -> Totals:
    cache, totals, pending = SimulatedCache(ttl_s=ttl_s), Totals(), list[tuple[str, str]]()
    for step in SCENARIOS[name]:
        if not step.parallel:
            cache.settle(pending)
        cache.now += step.wait_s
        cache.request(step, size, totals, pending)
    return totals


def cost(totals: Totals, write_mult: float, read_mult: float) -> float:
    return totals.fresh + totals.write * write_mult + totals.read * read_mult


def live_request(
    provider: str, model: str, step: Step, size: int, ttl: str,
) -> tuple[int, int, int]:
    """One request on synthetic text; ``(fresh, write, read)`` as the API reported them."""
    texts = [_block(name.rstrip("|"), size) for name in step.blocks]
    if provider == "anthropic":
        content: list[dict[str, object]] = []
        for name, text in zip(step.blocks, texts, strict=True):
            block: dict[str, object] = {"type": "text", "text": text}
            if name.endswith("|"):
                block["cache_control"] = {"type": "ephemeral", "ttl": ttl}
            content.append(block)
        body: dict[str, object] = {"model": model, "max_tokens": 16,
                                   "messages": [{"role": "user", "content": content}]}
        usage = _post("https://api.anthropic.com/v1/messages", body, {
            "x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"})
        return (_int(usage.get("input_tokens")), _int(usage.get("cache_creation_input_tokens")),
                _int(usage.get("cache_read_input_tokens")))
    parts: list[dict[str, object]] = []
    for name, text in zip(step.blocks, texts, strict=True):
        part: dict[str, object] = {"type": "input_text", "text": text}
        if name.endswith("|"):
            part["prompt_cache_breakpoint"] = {"mode": "explicit"}
        parts.append(part)
    body = {"model": model, "max_output_tokens": 16,
            "prompt_cache_options": {"mode": "implicit", "ttl": ttl},
            "input": [{"role": "developer", "content": parts}]}
    usage = _post("https://api.openai.com/v1/responses", body,
                  {"authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"})
    detail = _object(usage.get("input_tokens_details"))
    read = _int(detail.get("cached_tokens"))
    write = _int(detail.get("cache_write_tokens"))
    return max(_int(usage.get("input_tokens")) - read - write, 0), write, read


def _post(url: str, body: dict[str, object], headers: dict[str, str]) -> dict[str, object]:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("only https URLs are permitted")
    connection = http.client.HTTPSConnection(parts.hostname, parts.port, timeout=120)
    try:
        connection.request("POST", parts.path or "/", json.dumps(body).encode(), {
            "content-type": "application/json", **headers})
        with connection.getresponse() as response:
            raw: bytes = response.read()
    finally:
        connection.close()
    answer: object = json.loads(raw)  # pyright: ignore[reportAny]
    return _object(_object(answer).get("usage"))


def _object(value: object) -> dict[str, object]:
    """A JSON object as a typed dict; anything else is empty."""
    if not isinstance(value, dict):
        return {}
    return {str(key): item for key, item in value.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]


def _counts(totals: Totals) -> dict[str, object]:
    found: dict[str, object] = asdict(totals)
    return {key: value for key, value in found.items() if key != "rows"}


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    _ = parser.add_argument("--out", type=Path, required=True)
    _ = parser.add_argument("--size", type=int, default=600, help="words per synthetic block")
    _ = parser.add_argument("--live", action="store_true")
    _ = parser.add_argument("--provider", choices=("anthropic", "openai"), default="anthropic")
    _ = parser.add_argument("--model", default="")
    _ = parser.add_argument("--ttl", default="5m")
    _ = parser.add_argument("--budget-tokens", type=int, default=0)
    _ = parser.add_argument("--pairs", type=int, default=5)
    _ = parser.add_argument("--write-mult", type=float, default=1.25)
    _ = parser.add_argument("--read-mult", type=float, default=0.1)
    args = parser.parse_args()
    out: Path = args.out  # pyright: ignore[reportAny]
    out.mkdir(parents=True, exist_ok=True)
    size: int = args.size  # pyright: ignore[reportAny]
    write_mult: float = args.write_mult  # pyright: ignore[reportAny]
    read_mult: float = args.read_mult  # pyright: ignore[reportAny]
    rows: list[dict[str, object]] = []
    if not args.live:  # pyright: ignore[reportAny]
        for name in SCENARIOS:
            for ttl_name, ttl_s in (("5m", 300.0), ("1h", 3600.0)):
                totals = simulate(name, ttl_s, size)
                mult = write_mult if ttl_name == "5m" else 2.0
                rows.append({"mode": "offline", "scenario": name, "ttl": ttl_name,
                             **_counts(totals),
                             "cost_units": round(cost(totals, mult, read_mult), 1)})
    else:
        budget: int = args.budget_tokens  # pyright: ignore[reportAny]
        provider: str = args.provider  # pyright: ignore[reportAny]
        model: str = args.model  # pyright: ignore[reportAny]
        ttl: str = args.ttl  # pyright: ignore[reportAny]
        key = "ANTHROPIC_API_KEY" if provider == "anthropic" else "OPENAI_API_KEY"
        if budget <= 0 or not model or not os.environ.get(key):
            print(f"Live mode needs --budget-tokens, --model and {key}; nothing was sent.",
                  file=sys.stderr)
            return 2
        spent = 0
        for pair in range(args.pairs):  # pyright: ignore[reportAny]
            for name in SCENARIOS:
                totals = Totals()
                for step in SCENARIOS[name]:
                    if step.wait_s:
                        time.sleep(step.wait_s)
                    if spent >= budget:
                        print("The token budget is spent; the run stops.", file=sys.stderr)
                        break
                    fresh, write, read = live_request(provider, model, step, size, ttl)
                    spent += fresh + write + read
                    totals.add(fresh, write, read, warming=step.warming)
                rows.append({"mode": "live", "pair": pair, "scenario": name, "provider": provider,
                             "model": model, "ttl": ttl,
                             **_counts(totals)})
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    _ = (out / "prompt_cache_lab.json").write_text(json.dumps(
        {"at": stamp, "size": size, "write_mult": write_mult, "read_mult": read_mult,
         "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out / "prompt_cache_lab.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]) if rows else ["mode"])
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} rows written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
