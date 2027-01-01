"""OpenCode private-server transport and model metadata."""

from __future__ import annotations

import http.client
from urllib.parse import urlsplit

import msgspec

from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_values import items, obj, text


def request_sync(
    url: str, auth: str, method: str, path: str, body: JsonValue, *, timeout: float
) -> JsonValue:
    endpoint = urlsplit(url)
    if endpoint.hostname != "127.0.0.1" or not endpoint.port:
        raise ValueError("OpenCode private server is unavailable")
    connection = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=timeout)
    try:
        connection.request(
            method,
            path,
            msgspec.json.encode(body) if body is not None else None,
            {"Authorization": "Basic " + auth, "Content-Type": "application/json"},
        )
        result = connection.getresponse()
        raw = result.read()
        if not 200 <= result.status < 300:
            raise ValueError(f"OpenCode HTTP {result.status}: {raw[:500].decode(errors='replace')}")
        return JsonSerializer.loads(raw.decode()) if raw else {}
    finally:
        connection.close()


def model_id(model: dict[str, JsonValue]) -> str:
    provider, name = text(model.get("providerID")), text(model.get("id"))
    return f"{provider}/{name}" if provider and name else ""


def model_variants(value: JsonValue) -> dict[str, list[str]]:
    return {
        name: [
            variant
            for row in items(obj(value).get("variants"))
            if (variant := text(obj(row).get("id"))) and variant != "default"
        ]
        for value in items(obj(value).get("data"))
        if (name := model_id(obj(value)))
    }


def primary_agents(value: JsonValue) -> list[str]:
    return [
        ident
        for row in items(obj(value).get("data"))
        if (agent := obj(row)).get("mode") in ("primary", "all")
        and not agent.get("hidden")
        and (ident := text(agent.get("id")) or text(agent.get("name")))
    ]
