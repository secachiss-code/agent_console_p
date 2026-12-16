"""The text of the next question of a web model working on a concept, within a byte budget.

The question of the person and the context the model must have come first.
Results of tools fill what is left, cut with a visible mark; a result that held
the text of a file is withdrawn when the person withdrew the permission.
"""

from __future__ import annotations

from typing import Final

from application.use_cases.concept_outgoing_dto import Context, Result
from application.use_cases.concept_tool_text import first_question, results_question

BUDGET_BYTES: Final = 200_000
"""Below the 256 KiB of one WebSocket command, its envelope included."""
_CUT = "\n…(обрезано: не поместилось в сообщение)"
_REVOKED = "Человек отозвал разрешение читать файлы проекта: содержимое файла не передано."


def outgoing(context: Context, question: str, results: tuple[Result, ...]) -> tuple[str, str]:
    """``(text, "")``, or ``("", "payload_too_large")`` when the required part does not fit."""
    if context.first:
        required = first_question(context.title, context.markdown, context.files, question)
    elif context.changed:
        required = (f"Концепция изменилась, текущая ревизия {context.revision}:\n\n"
                    + f"{context.markdown}\n\n{question}").strip()
    else:
        required = question
    if _size(required) > BUDGET_BYTES:
        return "", "payload_too_large"
    if not results:
        return required, ""
    left = BUDGET_BYTES - _size(required) - 400
    shown: list[tuple[str, str, str]] = []
    for item in results:
        text = _REVOKED if item.kind == "file" and not context.files else item.text
        share = max(0, left // max(1, len(results) - len(shown)))
        if _size(text) > share:
            text = _fit(text, max(0, share - _size(_CUT))) + _CUT
        left -= _size(text)
        shown.append((item.tool, item.state, text))
    block = results_question(tuple(shown))
    if not question:
        return (f"{required}\n\n{block}" if required else block), ""
    return f"{block}\n\nСообщение человека:\n\n{required}", ""


def _size(text: str) -> int:
    return len(text.encode())


def _fit(text: str, limit: int) -> str:
    return text.encode()[:limit].decode("utf-8", "ignore")
