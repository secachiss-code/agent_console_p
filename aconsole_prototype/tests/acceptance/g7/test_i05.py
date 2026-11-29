"""I05: extract TypeScript declarations and module edges from a syntax tree."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from infrastructure.index.python_symbol_parser import ParseResult
from infrastructure.index.typescript_symbol_parser import (
    TsConfig,
    load_tsconfig,
    parse_typescript,
    resolve_local_imports,
)

MAIN = (
    b"import { leaf } from \"./leaf\";\n"
    b"export function run(): number { return leaf(); }\n"
)
LEAF = b"export function leaf(): number { return 1; }\n"

CASE_MAIN = (
    b"import { leaf } from \"@lib/leaf\";\n"
    b"void import(\"./util\");\n"
    b"export function run(): number { return leaf(); }\n"
)
CASE_LEAF = b"export function leaf(): number { return 1; }\n"
CASE_UTIL = b"export function util(): number { return 2; }\n"


def _qualnames(result: ParseResult) -> tuple[str, ...]:
    return tuple(symbol.qualname for symbol in result.symbols)


def _edges(records: dict[str, ParseResult]) -> set[tuple[str, str]]:
    return {
        (path, ref.resolved_path)
        for path, record in records.items()
        for ref in record.imports
        if ref.resolved_path is not None
    }


def test_export_function_keeps_exact_range_and_import_edge() -> None:
    main = parse_typescript("src/main.ts", MAIN)
    leaf = parse_typescript("src/leaf.ts", LEAF)

    assert main.is_valid and leaf.is_valid
    assert _qualnames(main) == ("run",)
    assert _qualnames(leaf) == ("leaf",)

    run = main.symbols[0]
    assert run.kind == "function"
    assert (run.start_line, run.end_line) == (2, 2)
    assert MAIN[run.start_byte : run.end_byte] == (
        b"export function run(): number { return leaf(); }"
    )
    assert run.signature == "export function run(): number"

    imported = main.imports[0]
    assert imported.specifier == "./leaf"
    assert imported.module == "./leaf"
    assert imported.name == "leaf"
    assert imported.alias is None
    assert imported.type_only is False
    assert imported.resolved_path is None
    assert MAIN[imported.start_byte : imported.end_byte] == (
        b'import { leaf } from "./leaf";'
    )

    records = resolve_local_imports(
        {"src/main.ts": main, "src/leaf.ts": leaf}
    )
    assert records["src/main.ts"].imports[0].resolved_path == "src/leaf.ts"
    assert _edges(records) == {("src/main.ts", "src/leaf.ts")}


def test_tsconfig_alias_and_literal_dynamic_import_make_two_edges() -> None:
    records = {
        "src/main.ts": parse_typescript("src/main.ts", CASE_MAIN),
        "src/leaf.ts": parse_typescript("src/leaf.ts", CASE_LEAF),
        "src/util.ts": parse_typescript("src/util.ts", CASE_UTIL),
    }
    config = TsConfig(base_url=".", paths={"@lib/*": ("src/*",)})

    resolved = resolve_local_imports(records, tsconfig=config)

    run = next(
        symbol
        for symbol in resolved["src/main.ts"].symbols
        if symbol.qualname == "run"
    )
    assert (run.start_line, run.end_line) == (3, 3)
    assert CASE_MAIN[run.start_byte : run.end_byte] == (
        b"export function run(): number { return leaf(); }"
    )

    refs = resolved["src/main.ts"].imports
    assert [
        (ref.specifier, ref.name, ref.type_only, ref.resolved_path)
        for ref in refs
    ] == [
        ("@lib/leaf", "leaf", False, "src/leaf.ts"),
        ("./util", None, False, "src/util.ts"),
    ]
    assert _edges(resolved) == {
        ("src/main.ts", "src/leaf.ts"),
        ("src/main.ts", "src/util.ts"),
    }

    direct = parse_typescript(
        "src/main.ts",
        CASE_MAIN,
        inventory=records,
        tsconfig=config,
    )
    assert [ref.resolved_path for ref in direct.imports] == [
        "src/leaf.ts",
        "src/util.ts",
    ]


def test_expression_import_and_import_text_do_not_create_edges() -> None:
    source = (
        b'// import { fake } from "./fake";\n'
        b'const text = "import \'./fake\'";\n'
        b"const lazy = import(variable);\n"
        b"export function f() { return import(dynamicName); }\n"
    )

    result = parse_typescript("src/main.ts", source)

    assert result.is_valid
    assert _qualnames(result) == ("f",)
    assert result.imports == ()

    unresolved = parse_typescript("src/main.ts", b'void import("./missing");\n')
    resolved = resolve_local_imports({"src/main.ts": unresolved})
    assert resolved["src/main.ts"].imports[0].specifier == "./missing"
    assert resolved["src/main.ts"].imports[0].resolved_path is None
    assert _edges(resolved) == set()


def test_type_import_reexport_and_unicode_span_keep_expected_records() -> None:
    source = (
        "// привет мир\n"
        'import type { Shape } from "./shape";\n'
        'export type { Shape as PublicShape } from "./shape";\n'
        'export { thing as other } from "./thing";\n'
        'export * from "./barrel";\n'
        "export function f(значение: string): string { return значение; }\n"
    ).encode()

    result = parse_typescript("src/unicode.ts", source)

    assert result.is_valid
    assert _qualnames(result) == ("f",)
    assert [
        (ref.specifier, ref.name, ref.alias, ref.type_only)
        for ref in result.imports
    ] == [
        ("./shape", "Shape", None, True),
        ("./shape", "Shape", "PublicShape", True),
        ("./thing", "thing", "other", False),
        ("./barrel", "*", None, False),
    ]

    statements = (
        b'import type { Shape } from "./shape";',
        b'export type { Shape as PublicShape } from "./shape";',
        b'export { thing as other } from "./thing";',
        b'export * from "./barrel";',
    )
    for ref, statement in zip(result.imports, statements, strict=True):
        assert source[ref.start_byte : ref.end_byte] == statement
        assert ref.line == source[: ref.start_byte].count(b"\n") + 1

    symbol = result.symbols[0]
    assert (symbol.start_line, symbol.end_line) == (6, 6)
    assert source[symbol.start_byte : symbol.end_byte] == (
        "export function f(значение: string): string { return значение; }".encode()
    )
    assert symbol.signature == "export function f(значение: string): string"

    mixed = parse_typescript(
        "src/mixed.ts",
        b'import { type A, b as c } from "./x";\n',
    )
    assert [
        (ref.name, ref.alias, ref.type_only) for ref in mixed.imports
    ] == [("A", None, True), ("b", "c", False)]


def test_class_interface_and_methods_keep_nested_qualnames() -> None:
    source = (
        b"export class Runner {\n"
        b"  async method(x: string): Promise<void> {}\n"
        b"}\n"
        b"export interface Shape {\n"
        b"  area(): number;\n"
        b"}\n"
    )

    result = parse_typescript("src/shapes.ts", source)

    assert result.is_valid
    assert _qualnames(result) == (
        "Runner",
        "Runner.method",
        "Shape",
        "Shape.area",
    )
    assert [symbol.kind for symbol in result.symbols] == [
        "class",
        "method",
        "interface",
        "method",
    ]
    runner, method, shape, area = result.symbols
    assert (runner.start_line, runner.end_line) == (1, 3)
    assert (method.start_line, method.end_line) == (2, 2)
    assert (shape.start_line, shape.end_line) == (4, 6)
    assert (area.start_line, area.end_line) == (5, 5)
    assert method.signature == "async method(x: string): Promise<void>"
    assert source[method.start_byte : method.end_byte] == (
        b"async method(x: string): Promise<void> {}"
    )
    identifiers = [symbol.id for symbol in result.symbols]
    assert len(set(identifiers)) == len(identifiers)


def test_tsx_file_uses_the_tsx_grammar() -> None:
    source = "export function App() { return <main>привет</main>; }\n".encode()

    result = parse_typescript("src/App.tsx", source)

    assert result.is_valid
    assert _qualnames(result) == ("App",)
    assert source[result.symbols[0].start_byte : result.symbols[0].end_byte] == (
        source.rstrip(b"\n")
    )


def test_tsconfig_document_is_read_without_guessing_missing_targets(
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "tsconfig.json"
    _ = config_path.write_text(
        json.dumps(
            {
                "compilerOptions": {
                    "baseUrl": ".",
                    "paths": {"@lib/*": ["src/*"]},
                }
            }
        ),
        encoding="utf-8",
    )

    config = load_tsconfig(config_path, project_root=tmp_path)
    assert config == TsConfig(base_url=".", paths={"@lib/*": ("src/*",)})

    main = parse_typescript("src/main.ts", CASE_MAIN)
    leaf = parse_typescript("src/leaf.ts", CASE_LEAF)
    missing = parse_typescript(
        "src/other.ts",
        b'import { x } from "@lib/missing";\n',
    )
    records = resolve_local_imports(
        {"src/main.ts": main, "src/leaf.ts": leaf, "src/other.ts": missing},
        tsconfig=config,
    )
    assert records["src/main.ts"].imports[0].resolved_path == "src/leaf.ts"
    assert records["src/other.ts"].imports[0].resolved_path is None


def test_broken_source_returns_only_a_diagnostic() -> None:
    result = parse_typescript("src/broken.ts", b"export function broken( {\n")

    assert not result.is_valid
    assert result.symbols == ()
    assert result.imports == ()
    diagnostic = result.diagnostics[0]
    assert diagnostic.path == "src/broken.ts"
    assert diagnostic.kind == "typescript_syntax_error"
    assert diagnostic.line == 1
    assert diagnostic.start_byte is not None
    assert "syntax error" in diagnostic.message


def test_importing_tree_sitter_typescript_keeps_the_gil_disabled() -> None:
    app = Path(__file__).resolve().parents[3]
    script = """
import sys

import tree_sitter
import tree_sitter_typescript
from tree_sitter import Language, Parser

from infrastructure.index.typescript_symbol_parser import parse_typescript

Language(tree_sitter_typescript.language_typescript())
Language(tree_sitter_typescript.language_tsx())
result = parse_typescript(
    "src/main.ts",
    b'import { leaf } from "./leaf";\\nexport function run(): number { return leaf(); }\\n',
)
assert result.is_valid
assert tuple(symbol.qualname for symbol in result.symbols) == ("run",)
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
