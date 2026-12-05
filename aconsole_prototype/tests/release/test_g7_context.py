"""G7 context gate: four languages, hashes, skeleton, budgets, and prefix ACK.

One project tree contains the reference Python, TypeScript, Rust, and C#
fixtures, a syntactically broken Python file, and a five-function call chain.
The gate scans the tree twice, indexes all four languages, and then edits only
the Python leaf body and, separately, its interface. The code index must keep
the incoming edges attached while the body hash moves and the interface hash
does not (body edit) or does (API edit). The broken file never replaces a
generation, and the neighbour skeleton keeps its signature and docstring while
the body literal disappears.

The second half assembles the context pipeline: I07 walks the stored call chain
for exactly three reverse hops; I10 crosses the 1600 B, 24 KiB, and 256 KiB
boundaries with Cyrillic text; I11 freezes a permuted stable prefix; I12
reuses it only after the provider ACK and only for the same session/provider.
I23 and I24 prove that another project's rows and an out-of-scope path are
inapplicable before they can reach the result. Provenance is written to
``G7_EVIDENCE_DIR/provenance.json`` when that variable is set, otherwise beside
the temporary state database.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import sysconfig
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import cast

import pytest

from application.context.delivered_prefix_registry import DeliveredPrefixRegistry
from application.context.interface_hash import (
    InterfaceHashes,
    Signature,
    hashes,
)
from application.context.prompt_cache_stabilizer import stabilize
from application.context.step_context_shaper import (
    ConceptPin,
    DependencyInput,
    LeaseSnapshot,
    ShapedContext,
    StepContextInputs,
    StepContextShaper,
)
from application.context.token_budget_packer import (
    MAX_GRAPH_SLICE_BYTES,
    MAX_HANDOFF_BYTES,
    MAX_TOTAL_BYTES,
    ContextBudgetError,
    PackedContext,
    Section,
    pack,
    section_wire_size,
)
from application.use_cases.concept_body import ConceptBody
from application.use_cases.concept_revision import ConceptRevision
from application.use_cases.read_blast_radius import ReadBlastRadius
from application.use_cases.read_blast_radius_dto import SymbolId
from application.use_cases.read_scoped_code import CodeSlice, ReadScopedCode
from application.use_cases.search_code_index import CodeSearchHit, SearchCodeIndex
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from infrastructure.ast.ast_compressor import (
    InvalidPythonModule,
    ParsedPythonModule,
    compress,
)
from infrastructure.index.csharp_symbol_parser import parse_csharp
from infrastructure.index.csharp_symbol_parser import (
    resolve_local_imports as resolve_csharp_imports,
)
from infrastructure.index.file_scanner import FileStamp, ScanDelta, scan
from infrastructure.index.python_symbol_parser import ParseResult, parse_python
from infrastructure.index.rust_symbol_parser import parse_rust
from infrastructure.index.rust_symbol_parser import (
    resolve_local_imports as resolve_rust_imports,
)
from infrastructure.index.scoped_file_reader import ScopedFileReader
from infrastructure.index.typescript_symbol_parser import (
    load_tsconfig,
    parse_typescript,
)
from infrastructure.persistence.code_index_store import (
    CodeSymbol,
    FileIndex,
    ProjectCodeIndex,
    remove_file,
    replace_file,
)
from infrastructure.persistence.migrations.state import upgrade

_APP = Path(__file__).resolve().parents[2]
_REPO = _APP.parent
_PROJECT = "prj_g7_context"
_FOREIGN_PROJECT = "prj_g7_foreign"
_NODE = "nod_g7_context"
_ATTEMPT = "att_g7_context"
_SESSION = "ses_g7_context"
_OTHER_SESSION = "ses_g7_other"
_PROVIDER_X = "provider-x"
_PROVIDER_Y = "provider-y"
_NOW_MS = 1_700_000_000_000
_EXPIRES_MS = _NOW_MS + 900_000
_SCOPE = ("pkg",)
_TARGET = "pkg/main.py"
_LEAF = "pkg/leaf.py"
_BROKEN = "pkg/broken.py"
_CHAIN = "pkg/graph/chain.py"
_UTIL = "src/util.ts"
_UNIQUE_UTIL_TOKEN = "G7UTILONLY"
_DIRECTION = "L0 invariant: keep the G7 context pipeline deterministic"
_CONTRACT = "L1 contract: assemble one bounded step context"
_CONCEPT_TEXT = "PINNED-CONCEPT-BODY"
_FOREIGN_SOURCE = b"export function util(): number { return 7; } // G7UTILONLY\n"

_PY_INIT = ""
_PY_MAIN = "from . import leaf\nfrom .leaf import greet\n"
_PY_LEAF_BASE = (
    "def greet(\n"
    "    name: str,\n"
    "    *, loud: bool = False,\n"
    ") -> str:\n"
    "    return name.upper() if loud else name\n"
)
_PY_LEAF_BODY = (
    "def greet(\n    name: str,\n    *, loud: bool = False,\n) -> str:\n    return name.strip()\n"
)
_PY_LEAF_SIGNATURE = (
    "def greet(\n    name: bytes,\n    *, loud: bool = False,\n) -> str:\n    return name.strip()\n"
)
_PY_BROKEN = "import os\n\n\ndef broken():\nreturn 1\n"
_PY_CHAIN = (
    "def a(\n"
    "    value: int,\n"
    "    *,\n"
    "    loud: bool = False,\n"
    ") -> int:\n"
    '    """Return the chain start.\n'
    "\n"
    "    The docstring survives skeletonization.\n"
    '    """\n'
    '    secret = "CHAIN-A-BODY-MUST-NOT-APPEAR"\n'
    "    return value\n"
    "\n"
    "\n"
    "def b() -> int:\n"
    "    return a(1) + 1\n"
    "\n"
    "\n"
    "def c() -> int:\n"
    "    return b() + 1\n"
    "\n"
    "\n"
    "def d() -> int:\n"
    "    return c() + 1\n"
    "\n"
    "\n"
    "def e() -> int:\n"
    "    return d() + 1\n"
)
_TS_MAIN = (
    b'import { leaf } from "@lib/leaf";\n'
    b'void import("./util");\n'
    b"export function run(): number { return leaf(); }\n"
)
_TS_LEAF = b"export function leaf(): number { return 1; }\n"
_TS_UTIL = b"export function util(): number { return 2; } // G7UTILONLY\n"
_TS_CONFIG = {
    "compilerOptions": {
        "baseUrl": ".",
        "paths": {"@lib/*": ["src/*"]},
    },
}
_RUST_LIB = b"mod leaf;\nuse crate::leaf::greet;\npub fn run() { greet(); }\n"
_RUST_LEAF = b"pub fn greet() {}\n"
_CS_MAIN = (
    b"using Example.Helpers;\n"
    b"namespace Example;\n"
    b"class Main { public void Run() { Helper.Go(); } }\n"
)
_CS_HELPER = b"namespace Example.Helpers;\npublic class Helper { public static void Go() {} }\n"

_SOURCE_BYTES: dict[str, bytes] = {
    "pkg/__init__.py": _PY_INIT.encode(),
    _LEAF: _PY_LEAF_BASE.encode(),
    _TARGET: _PY_MAIN.encode(),
    "src/main.ts": _TS_MAIN,
    "src/leaf.ts": _TS_LEAF,
    _UTIL: _TS_UTIL,
    "src/lib.rs": _RUST_LIB,
    "src/leaf.rs": _RUST_LEAF,
    "Main.cs": _CS_MAIN,
    "Helper.cs": _CS_HELPER,
    _CHAIN: _PY_CHAIN.encode(),
    _BROKEN: _PY_BROKEN.encode(),
}
_LANGUAGE_ORDER = (
    "pkg/__init__.py",
    _LEAF,
    _TARGET,
    "src/leaf.ts",
    _UTIL,
    "src/main.ts",
    "src/leaf.rs",
    "src/lib.rs",
    "Helper.cs",
    "Main.cs",
    _CHAIN,
)
_CHAIN_EDGES = (
    ("b", "a"),
    ("c", "b"),
    ("d", "c"),
    ("e", "d"),
    ("b", "c"),
)


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    project_ids: frozenset[str]


@dataclass(frozen=True, slots=True)
class _ScopedPrincipal:
    root: str
    project_id: str = _PROJECT
    scope: tuple[str, ...] = _SCOPE
    project_ids: frozenset[str] = frozenset({_PROJECT})


class _ProjectIndexes:
    """Route the application search to the database of the named project."""

    def __init__(self, indexes: Mapping[str, ProjectCodeIndex]) -> None:
        self._indexes: dict[str, ProjectCodeIndex] = dict(indexes)

    def search(
        self,
        project_id: str,
        query: str,
        *,
        limit: int = 100,
    ) -> tuple[CodeSearchHit, ...]:
        return self._indexes[project_id].search(project_id, query, limit=limit)


class _MemoryCache:
    """A bounded-cache stand-in that keeps the I12 key contract."""

    def __init__(self) -> None:
        self.values: dict[str, bytes] = {}
        self.gets: int = 0
        self.puts: int = 0

    def get(self, key: str) -> bytes | None:
        self.gets += 1
        return self.values.get(key)

    def put(self, key: str, value: bytes) -> bool:
        self.puts += 1
        self.values[key] = value
        return True


class _SqliteParentIndex:
    """A project-scoped adapter over ``code_edges`` for the I07 walk."""

    def __init__(self, connection: sqlite3.Connection, project_id: str) -> None:
        self._connection: sqlite3.Connection = connection
        self._project_id: str = project_id
        self.calls: list[tuple[SymbolId, ...]] = []

    def parents(
        self,
        project_id: str,
        symbol_ids: tuple[SymbolId, ...],
    ) -> tuple[SymbolId, ...]:
        assert project_id == self._project_id
        self.calls.append(tuple(symbol_ids))
        if not symbol_ids:
            return ()
        placeholders = ", ".join("?" for _ in symbol_ids)
        rows = _all_rows(
            self._connection,
            " ".join(
                (
                    "SELECT DISTINCT src_symbol_id FROM code_edges",
                    f"WHERE dst_symbol_id IN ({placeholders})",
                    "ORDER BY src_symbol_id DESC",
                )
            ),
            tuple(symbol_ids),
        )
        return tuple(str(row[0]) for row in rows)


class _SpyReader:
    """Delegate to the real scoped opener and record every attempted read."""

    def __init__(self, inner: ScopedFileReader) -> None:
        self._inner: ScopedFileReader = inner
        self.calls: list[tuple[str, int, int, int]] = []

    def read_lines(
        self,
        canonical_path: str,
        first_line: int,
        last_line: int,
        byte_cap: int,
    ) -> CodeSlice:
        self.calls.append((canonical_path, first_line, last_line, byte_cap))
        return self._inner.read_lines(canonical_path, first_line, last_line, byte_cap)


def _write(root: Path, relative: str, data: bytes) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    _ = path.write_bytes(data)
    return path


def _write_fixture(root: Path) -> dict[str, bytes]:
    sources: dict[str, bytes] = {}
    for relative, data in _SOURCE_BYTES.items():
        _ = _write(root, relative, data)
        sources[relative] = data
    _ = _write(
        root,
        "tsconfig.json",
        json.dumps(_TS_CONFIG, separators=(",", ":")).encode(),
    )
    return sources


def _stamp(root: Path, relative: str) -> FileStamp:
    data = (root / relative).read_bytes()
    return FileStamp(
        path=relative,
        digest=hashlib.sha256(data).hexdigest(),
        size=len(data),
    )


def _paths(stamps: tuple[FileStamp, ...]) -> tuple[str, ...]:
    return tuple(stamp.path for stamp in stamps)


def _signatures(parsed: ParseResult) -> tuple[Signature, ...]:
    return tuple(
        Signature(
            qualname=symbol.qualname,
            declaration=symbol.signature,
            exports=(symbol.qualname,),
        )
        for symbol in parsed.symbols
    )


def _language(path: str) -> str:
    return {
        ".py": "python",
        ".cs": "csharp",
        ".rs": "rust",
        ".ts": "typescript",
        ".tsx": "typescript",
    }[Path(path).suffix]


def _open_index_database(path: Path) -> sqlite3.Connection:
    upgrade(path, "0005")
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA foreign_keys = ON").close()
    return connection


def _one_row(
    connection: sqlite3.Connection,
    sql: str,
    parameters: Sequence[object] = (),
) -> tuple[object, ...] | None:
    cursor = connection.execute(sql, tuple(parameters))
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if raw is None:
        return None
    if not isinstance(raw, tuple):
        raise AssertionError("query did not return a row tuple")
    return cast("tuple[object, ...]", raw)


def _all_rows(
    connection: sqlite3.Connection,
    sql: str,
    parameters: Sequence[object] = (),
) -> list[tuple[object, ...]]:
    cursor = connection.execute(sql, tuple(parameters))
    rows: list[tuple[object, ...]] = []
    try:
        while True:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
            if raw is None:
                return rows
            if not isinstance(raw, tuple):
                raise AssertionError("query did not return row tuples")
            rows.append(cast("tuple[object, ...]", raw))
    finally:
        cursor.close()


def _file_row(
    connection: sqlite3.Connection,
    path: str,
) -> tuple[str, str, str, int] | None:
    row = _one_row(
        connection,
        " ".join(
            (
                "SELECT language, body_hash, interface_hash, loc",
                "FROM code_files WHERE path = ?",
            )
        ),
        (path,),
    )
    if row is None:
        return None
    return (str(row[0]), str(row[1]), str(row[2]), int(cast(int, row[3])))


def _symbol_rows(
    connection: sqlite3.Connection,
    path: str,
) -> tuple[tuple[str, str, int, int], ...]:
    return tuple(
        (str(row[0]), str(row[1]), int(cast(int, row[2])), int(cast(int, row[3])))
        for row in _all_rows(
            connection,
            " ".join(
                (
                    "SELECT name, kind, line_start, line_end",
                    "FROM code_symbols WHERE file_path = ?",
                    "ORDER BY line_start, symbol_id",
                )
            ),
            (path,),
        )
    )


def _file_edges(
    connection: sqlite3.Connection,
) -> tuple[tuple[str, str, str], ...]:
    rows = _all_rows(
        connection,
        " ".join(
            (
                "SELECT DISTINCT src.file_path, dst.file_path, edge.kind",
                "FROM code_edges AS edge",
                "JOIN code_symbols AS src ON src.symbol_id = edge.src_symbol_id",
                "JOIN code_symbols AS dst ON dst.symbol_id = edge.dst_symbol_id",
                "WHERE src.file_path != dst.file_path",
                "ORDER BY src.file_path, dst.file_path, edge.kind",
            )
        ),
    )
    return tuple((str(row[0]), str(row[1]), str(row[2])) for row in rows)


def _chain_rows(
    connection: sqlite3.Connection,
    path: str,
) -> tuple[tuple[str, str, str], ...]:
    rows = _all_rows(
        connection,
        " ".join(
            (
                "SELECT src.name, dst.name, edge.kind",
                "FROM code_edges AS edge",
                "JOIN code_symbols AS src ON src.symbol_id = edge.src_symbol_id",
                "JOIN code_symbols AS dst ON dst.symbol_id = edge.dst_symbol_id",
                "WHERE src.file_path = ? AND dst.file_path = ?",
                "ORDER BY src.name, dst.name, edge.kind",
            )
        ),
        (path, path),
    )
    return tuple((str(row[0]), str(row[1]), str(row[2])) for row in rows)


def _index_file(
    connection: sqlite3.Connection,
    path: str,
    parsed: ParseResult,
    source: bytes,
    *,
    edges: Sequence[object] = (),
) -> InterfaceHashes:
    computed = (
        hashes(source, _signatures(parsed))
        if parsed.is_valid and path.endswith(".py")
        else InterfaceHashes(
            body_hash=hashlib.sha256(source).hexdigest(),
            interface_hash=None,
        )
    )
    replace_file(
        connection,
        _PROJECT,
        FileIndex.from_parse(
            path,
            parsed,
            language=_language(path),
            source=source,
            content_snippet=source.decode("utf-8"),
            body_hash=computed.body_hash,
            interface_hash=computed.interface_hash or "",
            edges=tuple(edges),
        ),
    )
    return computed


def _parse_languages(
    root: Path,
    sources: Mapping[str, bytes],
) -> dict[str, ParseResult]:
    records: dict[str, ParseResult] = {}
    for path in _LANGUAGE_ORDER:
        source = sources[path]
        if path.endswith(".py"):
            records[path] = parse_python(path, source.decode("utf-8"))
        elif path.endswith(".ts"):
            config = load_tsconfig(root / "tsconfig.json", project_root=root)
            assert config is not None
            records[path] = parse_typescript(
                path,
                source,
                inventory=frozenset(sources),
                tsconfig=config,
            )
        elif path.endswith(".rs"):
            records[path] = parse_rust(path, source)
        elif path.endswith(".cs"):
            records[path] = parse_csharp(path, source)
        else:
            raise AssertionError(f"unexpected fixture suffix: {path}")
    return records


def _resolve_records(
    records: Mapping[str, ParseResult],
) -> dict[str, ParseResult]:
    rust = {path: record for path, record in records.items() if path.endswith(".rs")}
    csharp = {path: record for path, record in records.items() if path.endswith(".cs")}
    resolved = dict(records)
    resolved.update(resolve_rust_imports(rust))
    resolved.update(resolve_csharp_imports(csharp))
    return resolved


def _assert_exact_utf8(
    context: PackedContext,
    *,
    handoff: str,
    graph_slice: str,
) -> None:
    wire = context.wire
    text = wire.decode("utf-8")
    assert text.encode("utf-8") == wire
    assert context.total_bytes == len(wire)
    assert len(context.handoff.encode("utf-8")) <= MAX_HANDOFF_BYTES
    assert len(context.graph_slice.encode("utf-8")) <= MAX_GRAPH_SLICE_BYTES
    assert context.total_bytes <= MAX_TOTAL_BYTES
    assert context.handoff == handoff
    assert context.graph_slice == graph_slice
    decoded = PackedContext.from_wire(wire)
    assert decoded.total_bytes == context.total_bytes


def _exact_section(
    target_frame_bytes: int,
    *,
    mandatory: bool = False,
    kind: str = "dependency",
    section_id: str = "d",
    unit: str = "ж",
) -> Section:
    """Build a section whose complete I10 frame is exactly the target size."""
    unit_bytes = len(unit.encode("utf-8"))
    count = max(0, (target_frame_bytes - 128) // unit_bytes)
    while (
        section_wire_size(Section(kind, section_id, unit * (count + 1), mandatory=mandatory))
        <= target_frame_bytes
    ):
        count += 1
    while count > 0 and (
        section_wire_size(Section(kind, section_id, unit * count, mandatory=mandatory))
        > target_frame_bytes
    ):
        count -= 1

    for extra in range(0, 8):
        candidate = Section(
            kind,
            section_id,
            unit * count + ("a" * extra),
            mandatory=mandatory,
        )
        if section_wire_size(candidate) == target_frame_bytes:
            return candidate
    raise AssertionError("could not hit the exact framed size")


def _lease(*, fence: int, cursor: int) -> LeaseSnapshot:
    return LeaseSnapshot(
        lease_id="lease-g7",
        attempt_id=_ATTEMPT,
        fence=fence,
        revision=3,
        expires_at_epoch_ms=_EXPIRES_MS,
        cursor=cursor,
    )


def _concept_revision() -> ConceptRevision:
    return ConceptRevision(
        revision_id="rev_g7_context_1",
        project_id=_PROJECT,
        concept_slug="context",
        revision_num=1,
        body=ConceptBody(
            title="Context strategy",
            summary="Pinned revision",
            markdown_content=_CONCEPT_TEXT,
            research_mode="manual",
            author_role="human",
            status="verified",
        ),
        created_at_epoch_ms=_NOW_MS,
    )


def _step_inputs(
    *,
    provider_id: str,
    fence: int,
    cursor: int,
    target_source: str,
    dependency_source: str,
    signatures: tuple[Signature, ...],
    skeleton: str,
    interface_hash: str | None,
    session_id: str = _SESSION,
) -> StepContextInputs:
    return StepContextInputs(
        project_id=_PROJECT,
        node_id=_NODE,
        attempt_id=_ATTEMPT,
        fence=fence,
        revision=3,
        scope=_SCOPE,
        target_path=_TARGET,
        target_source=target_source,
        lease=_lease(fence=fence, cursor=cursor),
        handoff="handoff: continue the G7 context step",
        direction=_DIRECTION,
        contract=_CONTRACT,
        pinned_concepts=(ConceptPin("context", 1),),
        concept_revisions=(_concept_revision(),),
        dependencies=(
            DependencyInput(
                path=_LEAF,
                source=dependency_source,
                distance=1,
                signatures=signatures,
                cached_skeleton=skeleton,
                previous_interface_hash=interface_hash,
            ),
        ),
        session_id=session_id,
        provider_id=provider_id,
    )


def _candidate() -> dict[str, object]:
    tree = os.environ.get("G7_TREE_ID") or _git("rev-parse", "HEAD^{tree}")
    head = _git("rev-parse", "HEAD")
    return {
        "git_head": head,
        "git_tree": tree,
        "build_id": os.environ.get("G7_BUILD_ID") or tree,
        "cwd": str(_APP),
    }


def _git(*arguments: str) -> str | None:
    completed = subprocess.run(
        ["git", *arguments],
        cwd=_REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        return None
    return completed.stdout.strip() or None


def _environment() -> dict[str, object]:
    return {
        "python": sys.version.split()[0],
        "python_full": sys.version.replace("\n", " "),
        "interpreter": sys.executable,
        "build_gil_disabled": sysconfig.get_config_var("Py_GIL_DISABLED"),
        "parent_gil_enabled": sys._is_gil_enabled(),  # pyright: ignore[reportPrivateUsage]
        "sqlite3": sqlite3.sqlite_version,
        "pytest": _package_version("pytest"),
        "pytest_run_parallel": _package_version("pytest-run-parallel"),
        "tree_sitter": _package_version("tree-sitter"),
        "tree_sitter_c_sharp": _package_version("tree-sitter-c-sharp"),
        "tree_sitter_rust": _package_version("tree-sitter-rust"),
        "tree_sitter_typescript": _package_version("tree-sitter-typescript"),
    }


def _package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def _write_evidence(tmp_path: Path, evidence: Mapping[str, object]) -> Path:
    raw = os.environ.get("G7_EVIDENCE_DIR")
    target = Path(raw) / "provenance.json" if raw else tmp_path / "g7_provenance.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    _ = target.write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return target


def test_g7_context_gate(tmp_path: Path) -> None:
    root = tmp_path / "project"
    sources = _write_fixture(root)
    connection = _open_index_database(tmp_path / "state.db")
    foreign_connection = _open_index_database(tmp_path / "foreign.db")

    try:
        # I01: a first scan sees every source; an unchanged repeat sees nothing.
        initial: ScanDelta = scan(root, {})
        assert initial.removed == ()
        assert _paths(initial.updated) == tuple(sorted(sources))
        previous = {stamp.path: stamp for stamp in initial.updated}
        unchanged = scan(root, previous)
        assert unchanged.updated == ()
        assert unchanged.removed == ()

        # I02-I05: parse the shared four-language fixture.
        records = _resolve_records(_parse_languages(root, sources))
        for path, record in records.items():
            assert record.is_valid, f"{path}: {record.diagnostics}"
            assert record.diagnostics == ()
        assert tuple(symbol.qualname for symbol in records[_LEAF].symbols) == ("greet",)
        assert tuple(symbol.qualname for symbol in records[_TARGET].symbols) == ()
        assert tuple(symbol.qualname for symbol in records["src/main.ts"].symbols) == ("run",)
        assert tuple(symbol.qualname for symbol in records["src/lib.rs"].symbols) == ("run",)
        assert tuple(symbol.qualname for symbol in records["Main.cs"].symbols) == (
            "Example.Main",
            "Example.Main.Run",
        )

        # The broken revision reports one diagnostic and never becomes a file.
        broken = parse_python(_BROKEN, sources[_BROKEN].decode("utf-8"))
        assert not broken.is_valid
        assert broken.symbols == ()
        assert broken.imports == ()
        assert len(broken.diagnostics) == 1
        broken_diagnostic = broken.diagnostics[0]
        assert broken_diagnostic.kind == "python_syntax_error"
        assert broken_diagnostic.path == _BROKEN
        assert broken_diagnostic.line == 5
        assert broken_diagnostic.start_byte is not None
        assert "indent" in broken_diagnostic.message

        # I06: index dependencies before their consumers so every import edge is
        # confirmed. The chain receives explicit call edges from the reference
        # blast fixture because the Python parser extracts imports, not calls.
        chain = records[_CHAIN]
        chain_ids = {symbol.qualname: symbol.id for symbol in chain.symbols}
        chain_edges = tuple(
            (chain_ids[source], chain_ids[target], "calls") for source, target in _CHAIN_EDGES
        )
        parsed_hashes: dict[str, InterfaceHashes] = {}
        for path in _LANGUAGE_ORDER:
            parsed_hashes[path] = _index_file(
                connection,
                path,
                records[path],
                sources[path],
                edges=chain_edges if path == _CHAIN else (),
            )
        replace_file(
            connection,
            _PROJECT,
            FileIndex.from_parse(
                _BROKEN,
                broken,
                language="python",
                source=sources[_BROKEN],
                content_snippet=sources[_BROKEN].decode("utf-8"),
            ),
        )
        assert _file_row(connection, _BROKEN) is None
        assert _symbol_rows(connection, _BROKEN) == ()

        # Edges and ranges from the shared language fixture.
        edges = _file_edges(connection)
        assert ("pkg/main.py", "pkg/leaf.py", "imports") in edges
        assert ("Main.cs", "Helper.cs", "imports") in edges
        assert ("src/lib.rs", "src/leaf.rs", "imports") in edges
        assert ("src/main.ts", "src/leaf.ts", "imports") in edges
        assert ("src/main.ts", "src/util.ts", "imports") in edges

        leaf_symbols = {
            name: (kind, start, end) for name, kind, start, end in _symbol_rows(connection, _LEAF)
        }
        assert leaf_symbols["greet"] == ("function", 1, 5)
        ts_symbols = {
            name: (kind, start, end)
            for name, kind, start, end in _symbol_rows(connection, "src/main.ts")
        }
        assert ts_symbols["run"] == ("function", 3, 3)
        rust_symbols = {
            name: (kind, start, end)
            for name, kind, start, end in _symbol_rows(connection, "src/lib.rs")
        }
        assert rust_symbols["run"] == ("function", 3, 3)
        cs_symbols = {
            name: (kind, start, end)
            for name, kind, start, end in _symbol_rows(connection, "Main.cs")
        }
        assert cs_symbols["Example.Main.Run"] == ("method", 3, 3)

        # I08/I09: a body edit moves only the body hash; an interface edit moves
        # both. The neighbour skeleton stays identical for the body edit.
        base_hashes = parsed_hashes[_LEAF]
        base_parsed = ParsedPythonModule.parse(_LEAF, sources[_LEAF].decode("utf-8"))
        base_skeleton = compress(base_parsed, target=False)
        assert base_hashes.body_hash == hashlib.sha256(sources[_LEAF]).hexdigest()
        assert base_hashes.interface_hash is not None
        assert "CHAIN-A-BODY-MUST-NOT-APPEAR" not in base_skeleton
        assert compress(base_parsed, target=True) == sources[_LEAF].decode("utf-8")

        _ = _write(root, _LEAF, _PY_LEAF_BODY.encode())
        sources[_LEAF] = _PY_LEAF_BODY.encode()
        body_delta = scan(root, previous)
        assert _paths(body_delta.updated) == (_LEAF,)
        assert body_delta.removed == ()
        previous[_LEAF] = _stamp(root, _LEAF)
        assert scan(root, previous) == ScanDelta(updated=(), removed=())

        body_parsed = parse_python(_LEAF, _PY_LEAF_BODY)
        body_hashes = _index_file(
            connection,
            _LEAF,
            body_parsed,
            sources[_LEAF],
        )
        body_skeleton = compress(
            ParsedPythonModule.parse(_LEAF, _PY_LEAF_BODY),
            target=False,
        )
        assert body_hashes.body_hash != base_hashes.body_hash
        assert body_hashes.interface_hash == base_hashes.interface_hash
        assert body_skeleton == base_skeleton
        assert ("pkg/main.py", "pkg/leaf.py", "imports") in _file_edges(connection)
        body_row = _file_row(connection, _LEAF)
        assert body_row is not None
        assert body_row[1:3] == (
            body_hashes.body_hash,
            cast(str, body_hashes.interface_hash),
        )

        _ = _write(root, _LEAF, _PY_LEAF_SIGNATURE.encode())
        sources[_LEAF] = _PY_LEAF_SIGNATURE.encode()
        signature_delta = scan(root, previous)
        assert _paths(signature_delta.updated) == (_LEAF,)
        assert signature_delta.removed == ()
        previous[_LEAF] = _stamp(root, _LEAF)
        assert scan(root, previous) == ScanDelta(updated=(), removed=())

        signature_parsed = parse_python(_LEAF, _PY_LEAF_SIGNATURE)
        signature_hashes = _index_file(
            connection,
            _LEAF,
            signature_parsed,
            sources[_LEAF],
        )
        signature_skeleton = compress(
            ParsedPythonModule.parse(_LEAF, _PY_LEAF_SIGNATURE),
            target=False,
        )
        assert signature_hashes.body_hash != body_hashes.body_hash
        assert signature_hashes.interface_hash != body_hashes.interface_hash
        assert signature_skeleton != base_skeleton
        assert "name: bytes" in signature_skeleton
        assert "..." in signature_skeleton
        assert "return name" not in signature_skeleton
        assert ("pkg/main.py", "pkg/leaf.py", "imports") in _file_edges(connection)
        signature_row = _file_row(connection, _LEAF)
        assert signature_row is not None
        assert signature_row[1:3] == (
            signature_hashes.body_hash,
            cast(str, signature_hashes.interface_hash),
        )

        # The chain neighbour keeps its multiline signature and docstring at
        # d=1 while the body literal disappears.
        chain_skeleton = compress(
            ParsedPythonModule.parse(_CHAIN, _PY_CHAIN),
            target=False,
        )
        assert (
            "def a(\n    value: int,\n    *,\n    loud: bool = False,\n) -> int:" in chain_skeleton
        )
        assert '"""Return the chain start.' in chain_skeleton
        assert "The docstring survives skeletonization." in chain_skeleton
        assert "CHAIN-A-BODY-MUST-NOT-APPEAR" not in chain_skeleton
        assert "return value" not in chain_skeleton

        # A broken module never yields an interface hash or a skeleton.
        broken_hashes = hashes(
            sources[_BROKEN],
            _signatures(parse_python(_LEAF, _PY_LEAF_BASE)),
        )
        assert broken_hashes.body_hash == hashlib.sha256(sources[_BROKEN]).hexdigest()
        assert broken_hashes.interface_hash is None
        with pytest.raises(InvalidPythonModule, match="no reliable interface"):
            _ = compress(
                ParsedPythonModule.parse(_BROKEN, _PY_BROKEN),
                target=False,
            )

        # I07: reverse calls reach exactly three hops and never the fourth.
        parents = _SqliteParentIndex(connection, _PROJECT)
        blast = ReadBlastRadius(parents).read(_PROJECT, (chain_ids["a"],))
        id_to_qualname = {symbol.id: symbol.qualname for symbol in chain.symbols}
        blast_layers = tuple(
            tuple(id_to_qualname[symbol] for symbol in layer) for layer in blast.layers
        )
        assert blast_layers == (("a",), ("b",), ("c",), ("d",))
        assert blast.depth_of(chain_ids["d"]) == 3
        assert blast.depth_of(chain_ids["e"]) is None
        assert tuple(len(call) for call in parents.calls) == (1, 1, 1)
        assert _chain_rows(connection, _CHAIN) == (
            ("b", "a", "calls"),
            ("b", "c", "calls"),
            ("c", "b", "calls"),
            ("d", "c", "calls"),
            ("e", "d", "calls"),
        )

        # I10: all three UTF-8 boundaries are exact and never split a code point.
        handoff_exact = "ж" * (MAX_HANDOFF_BYTES // len("ж".encode()))
        graph_exact = "ж" * (MAX_GRAPH_SLICE_BYTES // len("ж".encode()))
        assert len(handoff_exact.encode("utf-8")) == MAX_HANDOFF_BYTES
        assert len(graph_exact.encode("utf-8")) == MAX_GRAPH_SLICE_BYTES
        two_limits = pack(handoff_exact, graph_exact, ())
        _assert_exact_utf8(
            two_limits,
            handoff=handoff_exact,
            graph_slice=graph_exact,
        )

        base_package = pack("handoff", "slice", ())
        exact_package_section = _exact_section(
            MAX_TOTAL_BYTES - base_package.total_bytes,
            mandatory=True,
        )
        package_exact = pack("handoff", "slice", (exact_package_section,))
        assert package_exact.total_bytes == MAX_TOTAL_BYTES
        _assert_exact_utf8(
            package_exact,
            handoff="handoff",
            graph_slice="slice",
        )

        handoff_cut = pack(handoff_exact + "a", "slice", ())
        assert handoff_cut.handoff_truncated is True
        assert len(handoff_cut.handoff.encode("utf-8")) == MAX_HANDOFF_BYTES
        _assert_exact_utf8(
            handoff_cut,
            handoff=handoff_exact,
            graph_slice="slice",
        )
        with pytest.raises(ContextBudgetError) as graph_over:
            _ = pack("handoff", graph_exact + "a", ())
        assert graph_over.value.code == ErrorCode.RESPONSE_TOO_LARGE
        assert graph_over.value.details["section"] == "graph_slice"
        assert graph_over.value.details["limit"] == MAX_GRAPH_SLICE_BYTES
        assert graph_over.value.details["actual"] == MAX_GRAPH_SLICE_BYTES + 1

        package_over = Section(
            exact_package_section.kind,
            exact_package_section.id,
            exact_package_section.body + "a",
            mandatory=True,
        )
        with pytest.raises(ContextBudgetError) as package_rejected:
            _ = pack("handoff", "slice", (package_over,))
        assert package_rejected.value.code == ErrorCode.RESPONSE_TOO_LARGE
        assert package_rejected.value.details["section"] == package_over.id
        assert package_rejected.value.details["limit"] == MAX_TOTAL_BYTES

        # I11: a permuted stable input and a changed lease share one prefix.
        stable = (
            Section("direction", "L0", _DIRECTION, priority=0, mandatory=True),
            Section("contract", "L1", _CONTRACT, priority=1, mandatory=True),
            Section("dependency", _LEAF, signature_skeleton, priority=10),
            Section("concept", "context@1", _CONCEPT_TEXT, priority=20),
        )
        tail_a = (
            Section("time", "clock", f"observed_at_epoch={_NOW_MS}", priority=90),
            Section("lease", "execution", "lease-a\nfence=5\ncursor=10", priority=100),
        )
        tail_b = (
            Section("time", "clock", f"observed_at_epoch={_NOW_MS + 1}", priority=90),
            Section("policy", "lease", "lease-b\nfence=6\ncursor=11", priority=100),
        )
        first_prompt = stabilize(stable, tail_a)
        second_prompt = stabilize(tuple(reversed(stable)), tail_b)
        assert first_prompt.prefix == second_prompt.prefix
        assert first_prompt.prefix_sha256 == second_prompt.prefix_sha256
        assert first_prompt.tail != second_prompt.tail
        assert first_prompt.prefix_sha256 == hashlib.sha256(first_prompt.prefix).hexdigest()

        # I12 + I13: confirm provider X, then X gets the tail and Y the package.
        cache = _MemoryCache()
        registry = DeliveredPrefixRegistry(cache)
        shaper = StepContextShaper(registry=registry, clock_ms=lambda: _NOW_MS)
        signatures = _signatures(signature_parsed)
        first_shape = shaper.shape(
            _step_inputs(
                provider_id=_PROVIDER_X,
                fence=5,
                cursor=10,
                target_source=_PY_MAIN,
                dependency_source=_PY_LEAF_SIGNATURE,
                signatures=signatures,
                skeleton=signature_skeleton,
                interface_hash=signature_hashes.interface_hash,
            )
        )
        assert isinstance(first_shape, ShapedContext)
        assert first_shape.prefix_reused is False
        assert "direction" in [section.kind for section in first_shape.sections]
        registry.confirm(_SESSION, _PROVIDER_X, first_shape.prefix_sha256)
        assert registry.was_delivered(_SESSION, _PROVIDER_X, first_shape.prefix_sha256) is True
        assert registry.was_delivered(_SESSION, _PROVIDER_Y, first_shape.prefix_sha256) is False
        assert (
            registry.was_delivered(
                _OTHER_SESSION,
                _PROVIDER_X,
                first_shape.prefix_sha256,
            )
            is False
        )

        reused = shaper.shape(
            _step_inputs(
                provider_id=_PROVIDER_X,
                fence=6,
                cursor=11,
                target_source=_PY_MAIN,
                dependency_source=_PY_LEAF_SIGNATURE,
                signatures=signatures,
                skeleton=signature_skeleton,
                interface_hash=signature_hashes.interface_hash,
            )
        )
        assert reused.prefix_reused is True
        assert reused.prefix_sha256 == first_shape.prefix_sha256
        reused_kinds = [section.kind for section in reused.sections]
        assert "direction" not in reused_kinds
        assert "contract" not in reused_kinds
        assert "scope" not in reused_kinds
        assert "dependency" not in reused_kinds
        assert "concept" in reused_kinds
        assert reused_kinds[-1] == "lease"
        assert _DIRECTION.encode("utf-8") not in reused.wire
        assert _CONCEPT_TEXT.encode("utf-8") in reused.wire
        assert reused.total_bytes <= MAX_TOTAL_BYTES

        other_provider = shaper.shape(
            _step_inputs(
                provider_id=_PROVIDER_Y,
                fence=7,
                cursor=12,
                target_source=_PY_MAIN,
                dependency_source=_PY_LEAF_SIGNATURE,
                signatures=signatures,
                skeleton=signature_skeleton,
                interface_hash=signature_hashes.interface_hash,
            )
        )
        assert other_provider.prefix_reused is False
        assert other_provider.prefix_sha256 == first_shape.prefix_sha256
        other_kinds = [section.kind for section in other_provider.sections]
        assert "direction" in other_kinds
        assert "contract" in other_kinds
        assert "scope" in other_kinds
        assert "dependency" in other_kinds
        assert other_provider.stabilized is not None
        assert other_provider.stabilized.prefix_sha256 == other_provider.prefix_sha256

        # I23: the same unique token exists in two projects; only the asked
        # project's row can be returned, and a foreign project id is refused.
        replace_file(
            foreign_connection,
            _FOREIGN_PROJECT,
            FileIndex(
                path="src/foreign.py",
                symbols=(
                    CodeSymbol(
                        symbol_id="foreign::util::0",
                        file_path="src/foreign.py",
                        name="util",
                        kind="function",
                        line_start=1,
                        line_end=1,
                    ),
                ),
                body_hash=hashlib.sha256(_FOREIGN_SOURCE).hexdigest(),
                language="typescript",
                content_snippet=_FOREIGN_SOURCE.decode("utf-8"),
                source=_FOREIGN_SOURCE,
            ),
        )
        gateway = _ProjectIndexes(
            {
                _PROJECT: ProjectCodeIndex(connection, _PROJECT),
                _FOREIGN_PROJECT: ProjectCodeIndex(
                    foreign_connection,
                    _FOREIGN_PROJECT,
                ),
            }
        )
        search = SearchCodeIndex(gateway)
        own_hits = search.search(
            _Principal(_PROJECT, frozenset({_PROJECT, _FOREIGN_PROJECT})),
            _UNIQUE_UTIL_TOKEN,
            100,
        )
        assert len(own_hits) == 1
        assert own_hits[0].path == _UTIL
        assert own_hits[0].project_id == _PROJECT
        foreign_hits = search.search(
            _Principal(_FOREIGN_PROJECT, frozenset({_PROJECT, _FOREIGN_PROJECT})),
            _UNIQUE_UTIL_TOKEN,
            100,
        )
        assert tuple(hit.path for hit in foreign_hits) == ("src/foreign.py",)
        with pytest.raises(AconsoleError) as foreign_refused:
            _ = ProjectCodeIndex(connection, _PROJECT).search(
                _FOREIGN_PROJECT,
                _UNIQUE_UTIL_TOKEN,
                limit=10,
            )
        assert foreign_refused.value.code == ErrorCode.SCOPE_VIOLATION

        # I24: the allowed range is reproducible; an external path is refused
        # before the scoped reader is called.
        spy = _SpyReader(ScopedFileReader(str(root)))
        scoped = ReadScopedCode(spy)
        principal = _ScopedPrincipal(root=str(root))
        first_slice = scoped.read(principal, _LEAF, 1, 5, 4096)
        second_slice = scoped.read(principal, _LEAF, 1, 5, 4096)
        assert first_slice == second_slice
        assert first_slice.text == _PY_LEAF_SIGNATURE
        assert first_slice.byte_count == len(_PY_LEAF_SIGNATURE.encode("utf-8"))
        assert first_slice.truncated is False
        calls_before_refusal = tuple(spy.calls)
        with pytest.raises(AconsoleError) as outside:
            _ = scoped.read(principal, "../outside.py", 1, 1, 128)
        assert outside.value.code == ErrorCode.SCOPE_VIOLATION
        assert tuple(spy.calls) == calls_before_refusal

        # Deletion: the unchanged scan names exactly one removed source, and the
        # index drops its symbols, edges, and FTS row.
        (root / _UTIL).unlink()
        _ = sources.pop(_UTIL)
        removed_delta = scan(root, previous)
        assert removed_delta.updated == ()
        assert removed_delta.removed == (_UTIL,)
        _ = previous.pop(_UTIL)
        remove_file(connection, _PROJECT, _UTIL)
        assert _file_row(connection, _UTIL) is None
        assert _symbol_rows(connection, _UTIL) == ()
        assert all(
            source != _UTIL and target != _UTIL for source, target, _ in _file_edges(connection)
        )
        after_delete_hits = search.search(
            _Principal(_PROJECT, frozenset({_PROJECT, _FOREIGN_PROJECT})),
            _UNIQUE_UTIL_TOKEN,
            100,
        )
        assert after_delete_hits == ()
        assert scan(root, previous) == ScanDelta(updated=(), removed=())
        final_edges = _file_edges(connection)

        evidence: dict[str, object] = {
            "candidate": _candidate(),
            "environment": _environment(),
            "fixture_files": tuple(sorted(sources)),
            "diagnostics": {
                "python": [],
                "typescript": [],
                "rust": [],
                "csharp": [],
                "broken": {
                    "path": broken_diagnostic.path,
                    "kind": broken_diagnostic.kind,
                    "line": broken_diagnostic.line,
                    "column": broken_diagnostic.column,
                    "start_byte": broken_diagnostic.start_byte,
                    "end_byte": broken_diagnostic.end_byte,
                    "message": broken_diagnostic.message,
                },
            },
            "edges_initial": tuple(edges),
            "edges_after_delete": final_edges,
            "ranges": {
                "python.greet": (1, 5),
                "typescript.run": (3, 3),
                "rust.run": (3, 3),
                "csharp.Example.Main.Run": (3, 3),
            },
            "three_hops": {
                "seed": "a",
                "layers": blast_layers,
                "edges": _chain_rows(connection, _CHAIN),
                "parents_calls": tuple(parents.calls),
                "excluded_fourth_hop": "e",
            },
            "hashes": {
                "base": {
                    "body": base_hashes.body_hash,
                    "interface": base_hashes.interface_hash,
                },
                "body_edit": {
                    "body": body_hashes.body_hash,
                    "interface": body_hashes.interface_hash,
                },
                "signature_edit": {
                    "body": signature_hashes.body_hash,
                    "interface": signature_hashes.interface_hash,
                },
                "broken": {
                    "body": broken_hashes.body_hash,
                    "interface": broken_hashes.interface_hash,
                },
            },
            "skeletons": {
                "base_bytes": len(base_skeleton.encode("utf-8")),
                "body_edit_bytes": len(body_skeleton.encode("utf-8")),
                "signature_edit_bytes": len(signature_skeleton.encode("utf-8")),
                "body_edit_unchanged": body_skeleton == base_skeleton,
                "signature_edit_changed": signature_skeleton != base_skeleton,
                "chain_bytes": len(chain_skeleton.encode("utf-8")),
            },
            "utf8_lengths": {
                "handoff_exact": len(handoff_exact.encode("utf-8")),
                "graph_slice_exact": len(graph_exact.encode("utf-8")),
                "package_exact": package_exact.total_bytes,
                "handoff_truncated": len(handoff_cut.handoff.encode("utf-8")),
                "source_bytes": {path: len(data) for path, data in sorted(sources.items())},
            },
            "prefix": {
                "prefix_sha256": first_shape.prefix_sha256,
                "prefix_bytes": len(first_shape.stabilized.prefix)
                if first_shape.stabilized is not None
                else 0,
                "tail_bytes": len(first_shape.stabilized.tail)
                if first_shape.stabilized is not None
                else 0,
                "reused_provider_x": reused.prefix_reused,
                "full_provider_y": other_provider.prefix_reused is False,
                "ack_provider_x": registry.was_delivered(
                    _SESSION,
                    _PROVIDER_X,
                    first_shape.prefix_sha256,
                ),
                "ack_provider_y": registry.was_delivered(
                    _SESSION,
                    _PROVIDER_Y,
                    first_shape.prefix_sha256,
                ),
                "ack_other_session": registry.was_delivered(
                    _OTHER_SESSION,
                    _PROVIDER_X,
                    first_shape.prefix_sha256,
                ),
            },
            "search": {
                "own_paths": tuple(hit.path for hit in own_hits),
                "foreign_paths": tuple(hit.path for hit in foreign_hits),
                "after_delete": tuple(hit.path for hit in after_delete_hits),
            },
            "read": {
                "path": first_slice.path,
                "first_line": first_slice.first_line,
                "last_line": first_slice.last_line,
                "utf8_bytes": first_slice.byte_count,
                "truncated": first_slice.truncated,
                "outside_refused": outside.value.code.value,
            },
        }
        _ = _write_evidence(tmp_path, evidence)
    finally:
        connection.close()
        foreign_connection.close()
