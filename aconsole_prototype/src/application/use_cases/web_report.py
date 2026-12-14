"""Pure rules of the work in a browser account: the text to send and the answer."""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import urlsplit

from application.use_cases.concept_source import ConceptSource
from contracts.web_dto import WebSkill, WebSource

_LINK = re.compile(r"\[([^\]\n]{0,300})\]\(\s*<?(https?://[^\s<>()]+(?:\([^\s<>()]*\)[^\s<>()]*)*)")
_BARE = re.compile(r"https?://[^\s<>\[\]\"'`|]+")
_MAX_SOURCES = 1000
_MAX_URL = 2048
_MAX_TITLE = 512


def prompt(skill: WebSkill | None, goal: str) -> str:
    """The whole text for a chat that has no skills of its own."""
    return goal if skill is None else f"{skill.body}\n\n## Задача\n\n{goal}"


def first_line(text: str) -> str:
    lines = (line.strip().lstrip("#").strip() for line in text.splitlines())
    return next((line[:200] for line in lines if line), "")


def sources(text: str, extra: Iterable[WebSource] = ()) -> tuple[ConceptSource, ...]:
    """Every distinct link of the answer, the first useful title kept."""
    found: dict[str, str] = {}
    for title, url in _LINK.findall(text):  # pyright: ignore[reportAny]
        _keep(found, str(url), str(title))  # pyright: ignore[reportAny]
    rest = _LINK.sub(" ", text)
    for url in _BARE.findall(rest):  # pyright: ignore[reportAny]
        _keep(found, _trimmed(str(url)), "")  # pyright: ignore[reportAny]
    for item in extra:
        _keep(found, item.url, item.title)
    return tuple(ConceptSource(url, title) for url, title in list(found.items())[:_MAX_SOURCES])


def on_site(url: str, hosts: Iterable[str]) -> bool:
    """Whether ``url`` is an HTTPS page of the provider."""
    if not _web_address(url) or not url.startswith("https://"):
        return False
    name = urlsplit(url).hostname or ""
    return any(name == host or name.endswith(f".{host}") for host in hosts)


def _keep(found: dict[str, str], url: str, title: str) -> None:
    title = " ".join(title.split())[:_MAX_TITLE]
    if _web_address(url) and not found.get(url):
        found[url] = title


def _trimmed(url: str) -> str:
    url = url.rstrip(".,;:!?*_»”")
    while url.endswith(")") and url.count(")") > url.count("("):
        url = url[:-1].rstrip(".,;:!?*_»”")
    return url


def _web_address(url: str) -> bool:
    if len(url) > _MAX_URL or any(ord(char) <= 0x20 or ord(char) == 0x7F for char in url):
        return False
    try:
        parts = urlsplit(url)
        _ = parts.port
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname) and parts.username is None
