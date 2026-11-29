from infrastructure.research.secret_redactor import redact_export


def test_export_redacts_header_and_explicit_secret() -> None:
    result = redact_export(("Authorization: Bearer abc", "prefix custom.42 suffix"), ("custom.42",))
    assert result.fields == ("[REDACTED]", "prefix [REDACTED] suffix")
    assert result.replacements == 2
