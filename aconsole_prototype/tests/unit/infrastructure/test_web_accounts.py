"""The text sent to a site, the links kept from its answer, and the browser start."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

from application.use_cases.concept_source import ConceptSource
from application.use_cases.web_report import on_site, prompt, sources
from contracts.web_dto import WebSource
from core.errors.aconsole_error import AconsoleError
from infrastructure.web.chrome_profile import ChromeProfile
from infrastructure.web.web_catalog import WebAccountCatalog


def test_bundled_catalog_and_skill_are_usable() -> None:
    catalog = WebAccountCatalog()
    assert set(catalog.providers) == {"gemini", "kimi", "perplexity", "deepseek", "zai"}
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
