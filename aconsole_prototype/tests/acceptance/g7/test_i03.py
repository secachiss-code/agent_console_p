"""I03: extract C# declarations and using edges from a syntax tree."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from infrastructure.index.csharp_symbol_parser import (
    namespace_index,
    parse_csharp,
    resolve_local_imports,
)

MAIN = (
    b"using Example.Helpers;\n"
    b"namespace Example;\n"
    b"class Main { public void Run() { Helper.Go(); } }\n"
)

HELPER = (
    b"namespace Example.Helpers;\n"
    b"public class Helper { public static void Go() {} }\n"
)

CLASS_C = (
    b"using Example.Helpers;\n"
    b"namespace Example;\n"
    b"\n"
    b"public class C\n"
    b"{\n"
    b"    public void M()\n"
    b"    {\n"
    b"    }\n"
    b"}\n"
)


def _qualnames(source: bytes) -> tuple[str, ...]:
    return tuple(symbol.qualname for symbol in parse_csharp("C.cs", source).symbols)


def test_class_and_method_keep_exact_ranges_and_using_edge() -> None:
    main = parse_csharp("Main.cs", CLASS_C)
    helper = parse_csharp("Helper.cs", HELPER)

    assert main.is_valid and helper.is_valid
    assert tuple(symbol.qualname for symbol in main.symbols) == ("Example.C", "Example.C.M")

    declaration, method = main.symbols
    assert declaration.kind == "class"
    assert (declaration.start_line, declaration.end_line) == (4, 9)
    assert CLASS_C[declaration.start_byte : declaration.end_byte] == (
        b"public class C\n{\n    public void M()\n    {\n    }\n}"
    )

    assert method.kind == "method"
    assert (method.start_line, method.end_line) == (6, 8)
    assert method.signature == "public void M()"
    assert CLASS_C[method.start_byte : method.end_byte] == b"public void M()\n    {\n    }"

    records = resolve_local_imports({"Main.cs": main, "Helper.cs": helper})
    using = records["Main.cs"].imports[0]
    assert using.module == "Example.Helpers"
    assert using.resolved_path == "Helper.cs"
    assert CLASS_C[using.start_byte : using.end_byte] == b"using Example.Helpers;"
    assert namespace_index([main, helper])["Example.Helpers"] == "Helper.cs"


def test_two_namespaces_and_overloads_get_distinct_ids() -> None:
    source = (
        b"namespace First\n"
        b"{\n"
        b"    public class C { public void M() {} public void M(int value) {} }\n"
        b"}\n"
        b"namespace Second\n"
        b"{\n"
        b"    public class C { public void M() {} }\n"
        b"}\n"
    )

    result = parse_csharp("C.cs", source)

    assert result.is_valid
    assert tuple(symbol.qualname for symbol in result.symbols) == (
        "First.C",
        "First.C.M",
        "First.C.M",
        "Second.C",
        "Second.C.M",
    )
    identifiers = [symbol.id for symbol in result.symbols]
    assert len(set(identifiers)) == len(identifiers)
    first_overload, second_overload = result.symbols[1:3]
    assert first_overload.signature == "public void M()"
    assert second_overload.signature == "public void M(int value)"
    assert result.namespaces == ("First", "Second")


def test_file_scoped_namespace_qualifies_following_types() -> None:
    source = b"namespace Demo.File;\nclass C { void M() {} }\n"

    result = parse_csharp("C.cs", source)

    assert result.is_valid
    assert tuple(symbol.qualname for symbol in result.symbols) == (
        "Demo.File.C",
        "Demo.File.C.M",
    )
    assert result.namespaces == ("Demo.File",)
    assert _qualnames(source) == ("Demo.File.C", "Demo.File.C.M")


def test_using_alias_keeps_target_alias_and_byte_range() -> None:
    source = (
        b"using Alias = Example.Helpers.Helper;\n"
        b"using Example.Helpers;\n"
    )
    helper = parse_csharp("Helper.cs", HELPER)

    result = parse_csharp("Main.cs", source)

    assert result.is_valid
    alias, plain = result.imports
    assert alias.alias == "Alias"
    assert alias.specifier == "Example.Helpers.Helper"
    assert alias.module == "Example.Helpers.Helper"
    assert alias.level == 0
    assert source[alias.start_byte : alias.end_byte] == (
        b"using Alias = Example.Helpers.Helper;"
    )
    assert plain.alias is None
    assert plain.module == "Example.Helpers"
    assert source[plain.start_byte : plain.end_byte] == b"using Example.Helpers;"

    resolved = resolve_local_imports({"Main.cs": result, "Helper.cs": helper})
    assert resolved["Main.cs"].imports[0].resolved_path == "Helper.cs"


def test_main_run_is_one_line_and_links_to_helper() -> None:
    main = parse_csharp("Main.cs", MAIN)
    helper = parse_csharp("Helper.cs", HELPER)
    records = resolve_local_imports({"Main.cs": main, "Helper.cs": helper})

    run = next(symbol for symbol in records["Main.cs"].symbols if symbol.qualname.endswith(".Run"))
    assert run.qualname == "Example.Main.Run"
    assert (run.start_line, run.end_line) == (3, 3)
    assert MAIN[run.start_byte : run.end_byte] == b"public void Run() { Helper.Go(); }"
    assert records["Main.cs"].imports[0].resolved_path == "Helper.cs"


def test_unknown_namespace_does_not_create_a_local_file() -> None:
    source = b"using Absent.Namespace;\nnamespace Example;\nclass Main {}\n"
    main = parse_csharp("Main.cs", source)
    helper = parse_csharp("Helper.cs", HELPER)

    resolved = resolve_local_imports({"Main.cs": main, "Helper.cs": helper})

    assert resolved["Main.cs"].imports[0].module == "Absent.Namespace"
    assert resolved["Main.cs"].imports[0].resolved_path is None
    assert "Absent.Namespace" not in namespace_index([main, helper])


def test_broken_source_returns_only_a_diagnostic() -> None:
    result = parse_csharp("Broken.cs", b"namespace Example { class C { void M( {} }")

    assert not result.is_valid
    assert result.symbols == ()
    assert result.imports == ()
    assert result.namespaces == ()
    diagnostic = result.diagnostics[0]
    assert diagnostic.path == "Broken.cs"
    assert diagnostic.kind == "csharp_syntax_error"
    assert diagnostic.line == 1
    assert diagnostic.start_byte is not None
    assert "syntax error" in diagnostic.message


def test_importing_tree_sitter_grammars_keeps_the_gil_disabled() -> None:
    app = Path(__file__).resolve().parents[3]
    script = """
import sys

import tree_sitter
import tree_sitter_c_sharp
import tree_sitter_rust
import tree_sitter_typescript
from tree_sitter import Language, Parser

from infrastructure.index.csharp_symbol_parser import parse_csharp

Language(tree_sitter_rust.language())
Language(tree_sitter_typescript.language_typescript())
Language(tree_sitter_typescript.language_tsx())
result = parse_csharp("C.cs", b"namespace Demo; class C { void M() {} }")
assert result.is_valid
assert tuple(symbol.qualname for symbol in result.symbols) == ("Demo.C", "Demo.C.M")
assert not sys._is_gil_enabled()
"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(app / "src")
    env["PYTHON_GIL"] = "0"
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=app,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
