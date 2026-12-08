import re
from dataclasses import dataclass

_MARKER = "[REDACTED]"
_HEADER = re.compile(r"(?im)^(?:authorization|x-api-key)[ \t]*:[^\r\n]*")
_NAMED = re.compile(
    r"""(?i)\b(?:api[_-]?key|access[_-]?token|client[_-]?secret|password)""" +
    r"""["']?\s*[:=]\s*(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;}]+)"""
)
_PEM = re.compile(
    r"-----BEGIN ([A-Z ]*PRIVATE KEY)-----.*?-----END \1-----", re.DOTALL,
)
_TOKEN = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{16,})\b")


@dataclass(frozen=True, slots=True)
class RedactedExport:
    fields: tuple[str, ...]
    replacements: int


def redact_export(
    fields: tuple[str, ...], explicit_secret_values: tuple[str, ...],
) -> RedactedExport:
    if len(explicit_secret_values) > 64 or sum(
        len(value.encode("utf-8")) for value in explicit_secret_values
    ) > 16 * 1024:
        raise ValueError("secret list exceeds export budget")
    if sum(len(field.encode("utf-8")) for field in fields) > 256 * 1024:
        raise ValueError("export exceeds input budget")
    secrets = sorted({value for value in explicit_secret_values if value},
                     key=lambda value: (-len(value), value))
    rules: list[re.Pattern[str]] = [_PEM, _HEADER, _NAMED, _TOKEN]
    if secrets:
        rules.append(re.compile("|".join(map(re.escape, secrets))))
    clean: list[str] = []
    count = 0
    for field in fields:
        for rule in rules:
            field, matches = rule.subn(_MARKER, field)
            count += matches
        if any(value in field for value in secrets):
            raise ValueError("export redaction could not be completed")
        clean.append(field)
    if sum(len(field.encode("utf-8")) for field in clean) > 256 * 1024:
        raise ValueError("export exceeds output budget")
    return RedactedExport(tuple(clean), count)
