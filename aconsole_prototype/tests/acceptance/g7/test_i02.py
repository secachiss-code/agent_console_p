"""I02: extract Python symbols and imports and keep broken revisions out."""

from __future__ import annotations

from infrastructure.index.python_symbol_parser import ParseResult, parse_python

LEAF = """def greet(
    name: str,
    *, loud: bool = False,
) -> str:
    return name.upper() if loud else name
"""

MAIN = """from . import leaf
from .leaf import greet


def run() -> str:
    return greet("x")
"""

BROKEN = """import os


def broken():
return 1
"""


def _names(result: ParseResult) -> tuple[str, ...]:
    return tuple(symbol.qualname for symbol in result.symbols)


def test_valid_module_yields_symbol_with_exact_byte_range() -> None:
    result = parse_python("pkg/leaf.py", LEAF)

    assert result.is_valid
    assert result.diagnostics == ()
    assert result.imports == ()
    assert _names(result) == ("greet",)
    greet = result.symbols[0]
    assert greet.id
    assert greet.path == "pkg/leaf.py"
    assert greet.kind == "function"
    assert (greet.start_line, greet.end_line) == (1, 5)
    assert greet.signature.startswith("def greet(")
    assert "loud: bool" in greet.signature
    assert greet.signature.endswith("-> str")

    raw = LEAF.encode("utf-8")
    segment = raw[greet.start_byte : greet.end_byte]
    assert segment.decode("utf-8") == LEAF.removesuffix("\n")


def test_two_import_forms_make_one_edge_between_index_records() -> None:
    main = parse_python("pkg/main.py", MAIN)
    leaf = parse_python("pkg/leaf.py", LEAF)

    assert main.is_valid and leaf.is_valid
    assert _names(main) == ("run",)
    assert [ref.is_relative for ref in main.imports] == [True, True]
    assert [ref.level for ref in main.imports] == [1, 1]
    assert [ref.specifier for ref in main.imports] == ["", "leaf"]
    assert [ref.name for ref in main.imports] == ["leaf", "greet"]
    assert [ref.module for ref in main.imports] == ["pkg.leaf", "pkg.leaf"]
    assert [ref.resolved_path for ref in main.imports] == [
        "pkg/leaf.py",
        "pkg/leaf.py",
    ]

    records = {"pkg/main.py": main, "pkg/leaf.py": leaf}
    edges = {
        (path, ref.resolved_path)
        for path, record in records.items()
        for ref in record.imports
        if ref.resolved_path is not None
    }
    assert edges == {("pkg/main.py", "pkg/leaf.py")}

    raw = MAIN.encode("utf-8")
    first, second = main.imports
    assert raw[first.start_byte : first.end_byte].decode() == "from . import leaf"
    assert raw[second.start_byte : second.end_byte].decode() == "from .leaf import greet"


def test_unicode_before_name_and_nested_async_method_use_byte_offsets() -> None:
    source = (
        'π = "π"\n'
        "class Сервис:\n"
        "    async def fetch(self, имя: str) -> str:\n"
        '        return f"{π}:{имя}"\n'
    )

    result = parse_python("pkg/unicode.py", source)

    assert result.is_valid
    assert _names(result) == ("Сервис", "Сервис.fetch")
    service, fetch = result.symbols
    assert service.kind == "class"
    assert (service.start_line, service.end_line) == (2, 4)
    assert fetch.kind == "async_function"
    assert (fetch.start_line, fetch.end_line) == (3, 4)
    assert fetch.signature.startswith("async def fetch(")
    assert "имя: str" in fetch.signature

    line_three = len('π = "π"\n'.encode()) + len("class Сервис:\n".encode())
    assert fetch.start_byte == line_three + 4
    raw = source.encode("utf-8")
    assert (
        raw[fetch.start_byte : fetch.end_byte]
        .decode()
        .startswith("async def fetch(self, имя: str) -> str:")
    )

    named_source = 'prefix = "π"\ndef привет(имя: str) -> str:\n    return имя\n'
    named = parse_python("pkg/greeting.py", named_source)
    greeting = named.symbols[0]
    assert greeting.qualname == "привет"
    assert greeting.start_byte == len('prefix = "π"\n'.encode())
    raw_named = named_source.encode("utf-8")
    assert raw_named[greeting.start_byte : greeting.end_byte].decode().startswith("def привет(")


def test_syntax_error_returns_only_a_diagnostic() -> None:
    result = parse_python("pkg/broken.py", BROKEN)

    assert not result.is_valid
    assert result.symbols == ()
    assert result.imports == ()
    assert len(result.diagnostics) == 1
    diagnostic = result.diagnostics[0]
    assert diagnostic.path == "pkg/broken.py"
    assert diagnostic.kind == "python_syntax_error"
    assert "indent" in diagnostic.message
    assert diagnostic.line == 5
    assert diagnostic.start_byte is not None

    unicode_broken = "π = 1\ndef f():\n    π = )\n"
    unicode_result = parse_python("pkg/unicode_broken.py", unicode_broken)
    unicode_diagnostic = unicode_result.diagnostics[0]
    assert unicode_diagnostic.start_byte == (
        len("π = 1\ndef f():\n".encode()) + len("    π = ".encode())
    )


def test_relative_imports_climb_packages_and_stop_outside_the_root() -> None:
    nested = parse_python(
        "pkg/sub/main.py",
        "from .. import leaf\nfrom .sibling import thing\n",
    )

    assert [ref.module for ref in nested.imports] == ["pkg.leaf", "pkg.sub.sibling"]
    assert [ref.resolved_path for ref in nested.imports] == [
        "pkg/leaf.py",
        "pkg/sub/sibling.py",
    ]

    beyond = parse_python("pkg/main.py", "from ... import missing\n")
    assert beyond.is_valid
    assert beyond.imports[0].is_relative
    assert beyond.imports[0].module is None
    assert beyond.imports[0].resolved_path is None
