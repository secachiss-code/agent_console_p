"""The text protocol of a web model working on a concept."""

from __future__ import annotations

from application.use_cases.concept_tool_text import (
    RESULTS,
    calls_in,
    first_question,
    replace_section,
    results_question,
)


def test_calls_are_found_in_fences_and_lines() -> None:
    text = """Сначала прочитаю.

```aconsole
{"tool": "concept_read"}
```

```json
{"tool": "file_read", "path": "src/a.py", "start": 1}
```

```python
print("not a call")
```

{"tool": "project_status"}
```
{"broken": 
```
"""
    # A call in a block of another language is an example, not a call.
    assert calls_in(text) == (("concept_read", {}), ("project_status", {}))
    assert calls_in('{"tool": "project_tree"}\n```aconsole\n{"tool": "concept_read"}\n```') == (
        ("project_tree", {}), ("concept_read", {}))
    assert len(calls_in("\n".join('{"tool": "concept_read"}' for _ in range(20)))) == 8


def test_a_section_is_replaced_or_added() -> None:
    text = "## Цель\n\nСтарое.\n\n## Риски\n\nМного.\n"
    assert replace_section(text, "цель", "Новое.") == "## Цель\n\nНовое.\n\n## Риски\n\nМного.\n"
    assert replace_section(text, "## Риски", "Мало.").endswith("## Риски\n\nМало.\n")
    assert replace_section(text, "План", "Шаги.").endswith("Много.\n\n## План\n\nШаги.\n")
    coded = "## Цель\n\n```md\n## Риски\n```\n\n## Итог\n\nДа.\n"
    # A heading inside a code block is not a section.
    assert replace_section(coded, "Риски", "Нет.").endswith("Да.\n\n## Риски\n\nНет.\n")
    assert "```md\n## Риски\n```" in replace_section(coded, "Итог", "Нет.")


def test_questions_carry_the_concept_and_the_results() -> None:
    first = first_question("Кэш", "## Цель\n\nБыстрее.", False, "Добавь риски")
    assert "```aconsole" in first and "Чтение файлов проекта: выключено" in first
    assert first.endswith("## Задача\n\nДобавь риски")
    results = results_question((("concept_read", "done", "Ревизия 1"),))
    assert results.startswith(RESULTS) and "concept_read — done" in results
