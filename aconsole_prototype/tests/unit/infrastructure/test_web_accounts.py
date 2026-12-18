"""The text sent to a site, the links kept from its answer, and the browser start."""

from __future__ import annotations

import asyncio
import sys
from fnmatch import fnmatch
from pathlib import Path

import msgspec
import pytest

from application.use_cases.concept_source import ConceptSource
from application.use_cases.web_report import on_site, prompt, sources
from contracts.web_dto import WebSource
from core.errors.aconsole_error import AconsoleError
from infrastructure.web.chrome_profile import ChromeProfile
from infrastructure.web.companion_folder import CompanionFolder
from infrastructure.web.web_catalog import WebAccountCatalog


def test_bundled_catalog_and_skill_are_usable() -> None:
    catalog = WebAccountCatalog()
    assert set(catalog.providers) == {
        "gemini", "kimi", "perplexity", "deepseek", "zai", "chatgpt", "claude"}
    for provider in catalog.providers.values():
        assert on_site(provider.url, provider.hosts)
        assert len({mode.id for mode in provider.modes}) == len(provider.modes) > 0
    skill = catalog.skills["tech-overview"]
    text = prompt(skill, "Сравни SQLite и DuckDB")
    assert skill.title == "Обзор технологии" and text.startswith("# Обзор технологии")
    assert text.endswith("## Задача\n\nСравни SQLite и DuckDB") and "name:" not in text
    # It runs without AConsole: no command or method of the project may be named.
    assert "aconsole" not in text.lower() and "project_" not in text
    assert prompt(None, "Просто вопрос") == "Просто вопрос"


def test_sources_keep_every_distinct_link_once() -> None:
    text = ("См. [Док](https://a.dev/x) и [вики](https://w.org/A_(b)), снова https://a.dev/x.\n"
            "1. https://b.dev/q?p=1, (https://c.dev/z). [файл](file:///etc/passwd) "
            "https://user:pw@evil.dev/ http://[bad")
    extra = (WebSource(url="https://b.dev/q?p=1", title="  Б \n сайт "),
             WebSource(url="javascript:alert(1)", title="x"))
    assert sources(text, extra) == (
        ConceptSource("https://a.dev/x", "Док"), ConceptSource("https://w.org/A_(b)", "вики"),
        ConceptSource("https://b.dev/q?p=1", "Б сайт"), ConceptSource("https://c.dev/z", ""))


@pytest.mark.parametrize(("url", "expected"), [
    ("https://www.kimi.com/chat/1", True), ("https://kimi.com/chat/1", True),
    ("http://kimi.com/chat/1", False), ("https://notkimi.com/", False),
    ("https://kimi.com.evil.dev/", False), ("https://kimi.com@evil.dev/", False),
])
def test_conversation_link_stays_on_the_site(url: str, expected: bool) -> None:
    assert on_site(url, ("kimi.com",)) is expected


def _browser(folder: Path, source: str) -> ChromeProfile:
    program = folder / "browser"
    _ = program.write_text(f"#!{sys.executable} -I\nimport sys\n{source}", encoding="utf-8")
    program.chmod(0o755)
    return ChromeProfile({"ACONSOLE_WEB_BROWSER": str(program), "DISPLAY": ":0",
                          "XDG_DATA_HOME": str(folder / "data")})


@pytest.mark.thread_unsafe
def test_browser_gets_its_own_profile_and_no_automation(tmp_path: Path) -> None:
    browser = _browser(tmp_path, f"open({str(tmp_path / 'args')!r}, 'w').write(repr(sys.argv[1:]))")
    asyncio.run(browser.open("https://kimi.com/"))
    folder = tmp_path / "data" / "aconsole" / "browser"
    assert (tmp_path / "args").read_text(encoding="utf-8") == repr(
        [f"--user-data-dir={folder}", "--no-first-run", "--no-default-browser-check",
         "https://kimi.com/"])
    assert folder.stat().st_mode & 0o777 == 0o700


@pytest.mark.thread_unsafe
def test_browser_failure_is_named(tmp_path: Path) -> None:
    with pytest.raises(AconsoleError, match="кодом 3"):
        asyncio.run(_browser(tmp_path, "sys.exit(3)").open("https://kimi.com/"))
    assert "не найден" in ChromeProfile({"PATH": str(tmp_path), "DISPLAY": ":0"}).obstacle()
    assert "графического" in ChromeProfile(
        {"ACONSOLE_WEB_BROWSER": sys.executable}).obstacle()


class _Scripts(msgspec.Struct):
    matches: list[str]
    js: list[str]


class _Manifest(msgspec.Struct):
    version_name: str
    host_permissions: list[str]
    content_scripts: list[_Scripts]


def _companion(client: Path) -> bytes:
    source = Path(__file__).parents[3] / "src/presentation/client/companion/manifest.json"
    folder = client / "companion"
    folder.mkdir(parents=True)
    for name in ("background.js", "bridge.js", "site.js", "overlay.js", "popup.js", "popup.html"):
        _ = (folder / name).write_text(name, encoding="utf-8")
    _ = (folder / "manifest.json").write_bytes(source.read_bytes())
    return source.read_bytes()


def test_companion_is_copied_for_this_address_only(tmp_path: Path) -> None:
    client, env = tmp_path / "client", {"XDG_DATA_HOME": str(tmp_path / "data")}
    _ = _companion(client)

    companion = CompanionFolder(client, env)

    async def prepare() -> tuple[str, Path]:
        ready = await companion.prepare("http://127.0.0.1:8765")
        assert ready is not None
        return ready.version, Path(ready.folder)

    version, folder = asyncio.run(prepare())
    manifest = msgspec.json.decode((folder / "manifest.json").read_bytes(), type=_Manifest)
    page, sites, overlay = manifest.content_scripts
    assert overlay.js == ["overlay.js"] and overlay.matches == sites.matches
    assert page.matches == manifest.host_permissions == [
        "http://127.0.0.1:8765/*", "http://localhost:8765/*"]
    assert manifest.version_name == version and asyncio.run(prepare())[0] == version
    for provider in WebAccountCatalog().providers.values():
        assert any(fnmatch(provider.url, pattern) for pattern in sites.matches)
    _ = (client / "companion" / "site.js").write_text("newer", encoding="utf-8")
    assert asyncio.run(prepare())[0] != version
    assert (folder / "site.js").read_text(encoding="utf-8") == "newer"


def test_a_build_without_the_companion_offers_none(tmp_path: Path) -> None:
    env = {"XDG_DATA_HOME": str(tmp_path / "data")}
    for client in (None, tmp_path / "client"):
        assert asyncio.run(CompanionFolder(client, env).prepare("http://127.0.0.1:1")) is None
