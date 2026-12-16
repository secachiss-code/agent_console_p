"""The text protocol by which a web model works on a concept.

A chat site cannot call our functions. The first question tells the model the
tools and the format; a call is a fenced block with one JSON object. Results go
back as the next question of the same dialog.
"""

from __future__ import annotations

import re

from core.errors.aconsole_error import AconsoleError
from core.tools.json_text_parser import JsonTextParser, JsonValue

READS = ("concept_read", "project_status", "project_tree", "project_findings", "file_read")
WRITES = ("concept_write", "concept_section", "plan_draft")
RESULTS = "Результаты инструментов AConsole"
MAX_CALLS = 8
_FENCE = re.compile(r"^[ \t]*(```|~~~)([^\n`]*)\n(.*?)^[ \t]*\1[ \t]*$", re.DOTALL | re.MULTILINE)
_LINE = re.compile(r'^[ \t]*(\{\s*"tool"\s*:.*\})[ \t]*$', re.MULTILINE)
_HEADING = re.compile(r"^##\s+(.+?)\s*#*\s*$")
_OPEN_FENCE = re.compile(r"^[ \t]{0,3}(```|~~~)")

type Call = tuple[str, dict[str, JsonValue]]

SKILL = """# AConsole: работа над концепцией

Ты помогаешь развить концепцию программного проекта в AConsole. Концепция потом станет
планом, а план выполнят агенты-программисты.

У тебя есть инструменты AConsole. Чтобы вызвать инструмент, напиши в ответе блок кода
с одним JSON-объектом:

```aconsole
{"tool": "concept_read"}
```

Можно несколько блоков в одном ответе, не больше 8. После них закончи ответ и жди:
следующим сообщением придут результаты.

Инструменты:
- `concept_read` — текущий текст концепции и номер ревизии.
- `concept_section` `{"heading": "Заголовок", "markdown": "текст раздела"}` — заменить
  раздел `## Заголовок` или добавить его в конец.
- `concept_write` `{"markdown": "весь текст", "summary": "что изменилось"}` — заменить
  концепцию целиком.
- `project_status` — состояние проекта: файлы, проверки, ошибки.
- `project_tree` `{"path": "src"}` — файлы проекта под путём.
- `project_findings` `{"path": "src"}` — замечания анализаторов.
- `file_read` `{"path": "src/app.py", "start": 1, "end": 200}` — строки файла, если
  человек разрешил чтение файлов.
- `plan_draft` `{"title": "...", "nodes": [{"key": "api", "title": "...",
  "description": "...", "paths": ["src/api"], "after": []}]}` — черновик плана: шаги,
  файлы каждого шага и от каких шагов он зависит.

Изменения концепции и план применяются только после подтверждения человеком.
Не выдумывай содержимое файлов: читай их. Отвечай по-русски."""


def calls_in(text: str) -> tuple[Call, ...]:
    """Tool calls of one answer in the order written.

    A call is an ``aconsole`` block or a JSON object alone on a line outside any
    block. Examples in blocks of other languages stay text."""
    found: list[tuple[int, str]] = []
    for match in _FENCE.finditer(text):
        if match.group(2).strip().lower() == "aconsole":
            found.append((match.start(), match.group(3)))
    outside = _FENCE.sub(lambda match: " " * len(match.group(0)), text)
    found.extend((match.start(), match.group(1)) for match in _LINE.finditer(outside))
    calls: list[Call] = []
    for _, raw in sorted(found):
        try:
            value = JsonTextParser(raw.strip()).parse()
        except AconsoleError:
            continue
        if isinstance(value, dict) and isinstance(tool := value.get("tool"), str):
            calls.append((tool, {key: item for key, item in value.items() if key != "tool"}))
    return tuple(calls[:MAX_CALLS])


def first_question(title: str, markdown: str, files: bool, question: str) -> str:
    reading = "разрешено" if files else "выключено"
    return (f"{SKILL}\n\n## Концепция «{title}»\n\nЧтение файлов проекта: {reading}.\n\n"
            + f"{markdown}\n\n## Задача\n\n{question}")


def results_question(results: tuple[tuple[str, str, str], ...]) -> str:
    """``results`` are ``(tool, state, text)``."""
    parts = [f"{RESULTS}:"]
    for tool, state, text in results:
        parts.append(f"### {tool} — {state}\n\n```\n{text}\n```")
    parts.append("Продолжай работу. Если всё сделано, кратко подведи итог без вызовов.")
    return "\n\n".join(parts)


def headings(markdown: str) -> list[tuple[int, int, str]]:
    """``(start, end of line, title)`` of the ``##`` headings outside code blocks."""
    found: list[tuple[int, int, str]] = []
    fence, offset = "", 0
    for line in markdown.splitlines(keepends=True):
        opened = _OPEN_FENCE.match(line)
        if fence:
            if opened and opened.group(1) == fence:
                fence = ""
        elif opened:
            fence = opened.group(1)
        elif match := _HEADING.match(line.rstrip("\n")):
            found.append((offset, offset + len(line), match.group(1).strip()))
        offset += len(line)
    return found


def replace_section(markdown: str, heading: str, body: str) -> str:
    """Replace the section ``## heading`` or add it at the end; headings in code don't count."""
    title = " ".join(heading.strip().lstrip("#").split())
    marks = headings(markdown)
    for index, (start, _, found) in enumerate(marks):
        if found.lower() == title.lower():
            end = marks[index + 1][0] if index + 1 < len(marks) else len(markdown)
            kept = f"## {found}\n\n{body.strip()}\n"
            return f"{markdown[:start]}{kept}\n{markdown[end:].lstrip()}".rstrip() + "\n"
    return f"{markdown.rstrip()}\n\n## {title}\n\n{body.strip()}\n"
