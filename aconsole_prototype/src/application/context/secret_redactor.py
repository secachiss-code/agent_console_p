import re
from dataclasses import dataclass

from application.context.secret_rules import hide_secrets

_MARKER = "[REDACTED]"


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
    explicit = re.compile("|".join(map(re.escape, secrets))) if secrets else None
    clean: list[str] = []
    count = 0
    for field in fields:
        field, matches = hide_secrets(field, _MARKER)
        count += matches
        if explicit is not None:
            field, matches = explicit.subn(_MARKER, field)
            count += matches
        if any(value in field for value in secrets):
            raise ValueError("export redaction could not be completed")
        clean.append(field)
    if sum(len(field.encode("utf-8")) for field in clean) > 256 * 1024:
        raise ValueError("export exceeds output budget")
    return RedactedExport(tuple(clean), count)
