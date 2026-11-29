"""I04: extract Rust declarations and module edges from a syntax tree."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from infrastructure.index.python_symbol_parser import ParseResult
from infrastructure.index.rust_symbol_parser import (
    module_index,
    parse_rust,
    resolve_local_imports,
)

LIB = b"mod leaf;\nuse crate::leaf::greet;\npub fn run() { greet(); }\n"
LEAF = b"pub fn greet() {}\n"


def _qualnames(result: ParseResult) -> tuple[str, ...]:
    return tuple(symbol.qualname for symbol in result.symbols)


def test_pub_fn_keeps_exact_range_and_use_edge() -> None:
    lib = parse_rust("src/lib.rs", LIB)
    leaf = parse_rust("src/leaf.rs", LEAF)

    assert lib.is_valid and leaf.is_valid
    assert _qualnames(lib) == ("run",)
    assert _qualnames(leaf) == ("leaf.greet",)

    run = lib.symbols[0]
    assert run.kind == "function"
    assert (run.start_line, run.end_line) == (3, 3)
    assert LIB[run.start_byte : run.end_byte] == b"pub fn run() { greet(); }"
    assert run.signature == "pub fn run()"

    assert lib.namespaces == ("leaf",)
    # ``mod leaf;`` and ``use crate::leaf::greet;`` name one and the same
    # dependency, so the module declaration does not duplicate the use edge.
    assert len(lib.imports) == 1
    imported = lib.imports[0]
    assert imported.specifier == "crate::leaf::greet"
    assert imported.module == "crate::leaf"
    assert imported.name == "greet"
    assert imported.alias is None
    assert imported.resolved_path == "src/leaf.rs"
    assert LIB[imported.start_byte : imported.end_byte] == (
        b"use crate::leaf::greet;"
    )

    records = {"src/lib.rs": lib, "src/leaf.rs": leaf}
    edges = {
        (path, ref.resolved_path)
        for path, record in records.items()
        for ref in record.imports
        if ref.resolved_path is not None
    }
    assert edges == {("src/lib.rs", "src/leaf.rs")}

    resolved = resolve_local_imports(records)
    assert resolved["src/lib.rs"].imports[0].resolved_path == "src/leaf.rs"
    assert module_index([lib, leaf]) == {
        "crate": "src/lib.rs",
        "leaf": "src/leaf.rs",
    }


def test_mod_declaration_alone_creates_the_module_edge() -> None:
    source = b"mod leaf;\n"
    result = parse_rust("src/lib.rs", source)

    assert result.is_valid
    dependency = result.imports[0]
    assert dependency.specifier == "leaf"
    assert dependency.name == "leaf"
    assert dependency.resolved_path == "src/leaf.rs"
    assert source[dependency.start_byte : dependency.end_byte] == b"mod leaf;"


def test_grouped_use_expands_aliases_and_keeps_the_whole_use_span() -> None:
    source = b'// use ignored::Thing;\nuse a::{b as c, d};\n'

    result = parse_rust("src/lib.rs", source)

    assert result.is_valid
    assert [
        (ref.specifier, ref.name, ref.alias, ref.module, ref.resolved_path)
        for ref in result.imports
    ] == [
        ("a::b", "b", "c", "a", None),
        ("a::d", "d", None, "a", None),
    ]
    statement = b"use a::{b as c, d};"
    start = source.index(statement)
    for ref in result.imports:
        assert source[ref.start_byte : ref.end_byte] == statement
        assert (ref.start_byte, ref.end_byte, ref.line) == (
            start,
            start + len(statement),
            2,
        )


def test_grouped_self_and_glob_are_distinct_references() -> None:
    source = b"use crate::leaf::{self as l, greet};\nuse dwarfs::*;\n"
    modules = b"mod leaf;\n"

    result = parse_rust("src/lib.rs", modules + source)

    assert result.is_valid
    refs = [ref for ref in result.imports if ref.specifier.startswith(("crate::", "dwarfs"))]
    assert [
        (ref.specifier, ref.name, ref.alias, ref.resolved_path) for ref in refs
    ] == [
        ("crate::leaf", "leaf", "l", "src/leaf.rs"),
        ("crate::leaf::greet", "greet", None, "src/leaf.rs"),
        ("dwarfs::*", "*", None, None),
    ]
    wildcard = refs[-1]
    assert wildcard.module == "dwarfs"
    assert wildcard.resolved_path is None


def test_methods_of_different_impl_blocks_are_not_merged() -> None:
    source = (
        b"impl S { pub fn new() -> Self { S } }\n"
        b"impl First for S { fn m(&self) {} }\n"
        b"impl Second for S { fn m(&self) {} }\n"
        b"mod inner { impl S { fn n() {} } }\n"
    )

    result = parse_rust("src/lib.rs", source)

    assert result.is_valid
    assert _qualnames(result) == (
        "S.new",
        "S.First.m",
        "S.Second.m",
        "inner.S.n",
    )
    assert [symbol.kind for symbol in result.symbols] == [
        "method",
        "method",
        "method",
        "method",
    ]
    identifiers = [symbol.id for symbol in result.symbols]
    assert len(set(identifiers)) == len(identifiers)
    first, second = result.symbols[1:3]
    assert first.qualname != second.qualname
    assert first.signature == "fn m(&self)"
    assert source[first.start_byte : first.end_byte] == b"fn m(&self) {}"


def test_module_file_follows_mod_rs_layout_and_missing_module_stays_external() -> None:
    nested = parse_rust("src/foo/mod.rs", b"mod bar;\npub fn f() {}\n")
    missing = parse_rust(
        "src/lib.rs",
        b"use crate::missing::thing;\npub fn f() {}\n",
    )

    assert nested.is_valid
    assert _qualnames(nested) == ("foo.f",)
    assert nested.imports[0].specifier == "foo::bar"
    assert nested.imports[0].resolved_path == "src/foo/bar.rs"

    assert missing.is_valid
    assert _qualnames(missing) == ("f",)
    assert missing.imports[0].specifier == "crate::missing::thing"
    assert missing.imports[0].resolved_path is None
    assert resolve_local_imports({"src/lib.rs": missing})["src/lib.rs"].imports[
        0
    ].resolved_path is None


def test_broken_source_returns_only_a_diagnostic() -> None:
    result = parse_rust("src/broken.rs", b"pub fn broken( {\n")

    assert not result.is_valid
    assert result.symbols == ()
    assert result.imports == ()
    assert result.namespaces == ()
    diagnostic = result.diagnostics[0]
    assert diagnostic.path == "src/broken.rs"
    assert diagnostic.kind == "rust_syntax_error"
    assert diagnostic.line == 1
    assert diagnostic.start_byte is not None
    assert "syntax error" in diagnostic.message


def test_importing_tree_sitter_rust_keeps_the_gil_disabled() -> None:
    app = Path(__file__).resolve().parents[3]
    script = """
import sys

import tree_sitter
import tree_sitter_rust
from tree_sitter import Language, Parser

from infrastructure.index.rust_symbol_parser import parse_rust

Language(tree_sitter_rust.language())
result = parse_rust("src/lib.rs", b"use crate::leaf::greet;\\npub fn run() {}\\n")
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
