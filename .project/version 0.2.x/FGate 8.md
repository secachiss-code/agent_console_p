Шаг 4. Фаза 8 (новая): PolyglotQualityEngine, bwrap, локальный CI (.aconsole/ci.toml), Tachyon, 4-языковой CodeGraph и Obsidian Canvas 1.0

Эта фаза полностью отсутствовала в исходном пакете Gate 0–10 (присутствуя лишь заголовками QUA-01, QUA-02, KNB-01, KNB-03 в docs/00_INDEX.md). Она объединяет статический анализ, строгую типизацию, локальный паритет с GitHub Actions, сэмплирующее профилирование Python 3.15t, мультиязычный граф зависимостей и экспорт в Obsidian без «волосяного шара» из AST-узлов.   
Gate 0 Checklist.md
1. Архитектура единого слоя качества и режимы прогона (Tier 0–3)

Все проверки работают через единый порт ICheckProvider (1 файл = 1 провайдер) внутри ExecutionTarget (по умолчанию read-only bwrap без сети) и питают три потребителя: экран Инд в UI, инструменты Lean MCP (code_lint, ci_run, code_profile) и ворота конвейера H-DAG. Небезопасный VSIX-мост Code OSS и произвольный порог RSS <= 120 МиБ (TD-HDG-MEM-1) окончательно заменены.   
Gate 0 Checklist.md
Plaintext

┌────────────────────────────────────────────────────────────────────────────────────────────────┐
│                        PolyglotQualityEngine (Application Layer)                               │
│  1. StackDetector (при project.add) -> маркеры стеков в settings.db                            │
│  2. FileStackRouter (по дельте)     -> запуск провайдеров ТОЛЬКО для изменённых расширений     │
│  3. L2-кэш (cache.db: linter_cache) -> ключ (file_sha256, config_sha256, tool_name, tool_ver)  │
│  4. CascadeFormatter                -> ActionableFinding[] (syntax -> typing -> sec -> arch)   │
└───────────────────────────────────────────────┬────────────────────────────────────────────────┘
                                                │
           ┌────────────────────────────────────┼────────────────────────────────────┐
           ▼                                    ▼                                    ▼
 [ AnalysisTarget: bwrap RO ]         [ VerifierTarget (OID) ]           [ E3: Profiling & Leaks ]
 • --ro-bind <repo> /work             • CiParityService (.aconsole/ci)   • python3.15t -m
 • --unshare-net --cap-drop ALL       • Одинаковая команда локально и      profiling.sampling
 • Волна 1: Python, TS, CSS/HTML        в .github/workflows/check.yml    • cpu vs wall (lock wait)
 • Волна 2: C#, Rust, C++             • Zero-Tool Verifier (--tools "")  • tracemalloc leak-diff

Четыре эшелона проверок и полиглотная матрица
Эшелон	Триггер и бюджет времени	Состав проверок
Tier 0 (Instant)	Сохранение / ответ step_submit (< 2 с)	ruff / tsc / stylelint + GranularityProvider + SecretRedactor только по изменённым файлам
Tier 1 (MicroGate)	Шаг verify в L2 (< 30 с)	ruff + pylint + basedpyright --level all + bandit + до 3 тестов из blast_radius
Tier 2 (BlastGate)	Закрытие узла L1 (AsyncJob, до 900 с)	Все тесты в blast_radius (1..3 хопа) в изолированном каталоге по commit_oid + import-linter + сложность (radon)
Tier 3 (Pre-Push CI)	Кнопка «Прогнать CI» / MCP ci_run (AsyncJob)	Полный манифест .aconsole/ci.toml + tracemalloc leak-detector + тест контраста WCAG AA

    Волна 1 (обязательно для AConsole 0.2.0):

        Python: basedpyright --level all (запрет Any/Unknown), ruff, pylint, radon (CC <= 10), bandit, import-linter, GranularityProvider (<= 200 строк), Tachyon + tracemalloc.

        TypeScript: tsc --noEmit --strict (noUncheckedIndexedAccess, exactOptionalPropertyTypes), biome/eslint, dependency-cruiser, TS AST granularity.

        CSS / HTML: stylelint (токены, запрет !important), html-validate, проверка CSP и контраста WCAG AA.

    Волна 2 (подключаются теми же портами без правки ядра): C# (.NET 10, <Nullable>enable</Nullable>, <TreatWarningsAsErrors>true</TreatWarningsAsErrors>, Roslyn), Rust (cargo clippy -- -D warnings -D clippy::unwrap_used, cargo-audit), C++ (clang-tidy, ASan/UBSan/LSan).

2. Модель ActionableFinding, каскадная сортировка и GranularityProvider

Сырой вывод линтеров и компиляторов сжигает контекст агента. Все провайдеры нормализуют ошибки в компактный ActionableFinding, сортируют их по каскаду (сначала синтаксис и типы, затем безопасность и архитектура, и только в конце стиль) и схлопывают повторы одного правила (3 примера + +N more).
Python

# src/aconsole/domain/quality/actionable_finding.py
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Sequence


class FindingCategory(StrEnum):
    SYNTAX = "syntax"
    TYPING = "typing"
    SECURITY = "security"
    ARCH = "arch"
    COMPLEXITY = "complexity"
    LINT = "lint"


class FindingSeverity(StrEnum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


_CATEGORY_ORDER: dict[FindingCategory, int] = {
    FindingCategory.SYNTAX: 0,
    FindingCategory.TYPING: 1,
    FindingCategory.SECURITY: 2,
    FindingCategory.ARCH: 3,
    FindingCategory.COMPLEXITY: 4,
    FindingCategory.LINT: 5,
}


@dataclass(frozen=True, slots=True)
class ActionableFinding:
    """Компактный формат ошибки, оптимизированный под мгновенное исправление LLM."""
    tool: str
    category: FindingCategory
    severity: FindingSeverity
    rule: str
    path: str
    line_start: int
    col_start: int
    message: str
    snippet: str = ""
    expected: str | None = None
    actual: str | None = None
    fix_hint: str | None = None
    autofixable: bool = False


class FindingCompressor:
    """Каскадная приоритизация и сжатие под бюджет MCP (<= 3 примера на правило)."""

    @staticmethod
    def prioritize_and_compress(
        findings: Sequence[ActionableFinding],
        max_per_rule: int = 3,
        max_total: int = 30,
    ) -> dict[str, object]:
        ordered = sorted(
            findings,
            key=lambda f: (
                0 if f.severity == FindingSeverity.ERROR else 1,
                _CATEGORY_ORDER[f.category],
                f.path,
                f.line_start,
            ),
        )
        kept: list[dict[str, object]] = []
        rule_counts: dict[str, int] = {}
        overflow_by_rule: dict[str, list[str]] = {}

        for f in ordered:
            key = f"{f.tool}:{f.rule}"
            cnt = rule_counts.get(key, 0)
            if cnt < max_per_rule and len(kept) < max_total:
                rule_counts[key] = cnt + 1
                kept.append({
                    "tool": f.tool,
                    "cat": f.category.value,
                    "sev": f.severity.value,
                    "rule": f.rule,
                    "loc": f"{f.path}:{f.line_start}:{f.col_start}",
                    "msg": f.message,
                    "expected": f.expected,
                    "actual": f.actual,
                    "hint": f.fix_hint,
                    "autofix": f.autofixable,
                })
            else:
                overflow_by_rule.setdefault(key, []).append(f"{f.path}:{f.line_start}")

        suppressed = {k: f"+{len(v)} more ({', '.join(v[:5])})" for k, v in overflow_by_rule.items()}
        return {"total": len(findings), "items": kept, "suppressed": suppressed}

AST-провайдер микромодульности (granularity_provider.py)

Автоматически проверяет правило «1 файл = 1 публичный класс / потолок 200 строк» на Tier 0 за миллисекунды.   
Gate 1 Definition.mdЕщё 1
Python

# src/aconsole/infrastructure/quality/providers/python/granularity_provider.py
from __future__ import annotations

import ast
from pathlib import Path
from aconsole.domain.quality.actionable_finding import (
    ActionableFinding,
    FindingCategory,
    FindingSeverity,
)


class GranularityProvider:
    """AST-контроль микромодульности: <= 200 строк и не более 1 публичного класса на файл."""

    MAX_LINES: int = 200
    ALLOWED_MULTI_CLASS_SUFFIXES: tuple[str, ...] = ("_enums.py", "_dto.py", "_protocol.py")

    @classmethod
    def check_file(cls, root: Path, rel_path: str) -> list[ActionableFinding]:
        full_path = root / rel_path
        if not full_path.is_file() or full_path.suffix != ".py":
            return []

        text = full_path.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        findings: list[ActionableFinding] = []

        if len(lines) > cls.MAX_LINES:
            findings.append(
                ActionableFinding(
                    tool="granularity",
                    category=FindingCategory.ARCH,
                    severity=FindingSeverity.ERROR,
                    rule="MAX_FILE_LINES",
                    path=rel_path,
                    line_start=cls.MAX_LINES + 1,
                    col_start=1,
                    message=f"File has {len(lines)} lines (limit {cls.MAX_LINES})",
                    fix_hint="Split responsibilities into separate micro-modules (1 class = 1 file)",
                )
            )

        try:
            tree = ast.parse(text)
        except SyntaxError as err:
            findings.append(
                ActionableFinding(
                    tool="granularity",
                    category=FindingCategory.SYNTAX,
                    severity=FindingSeverity.ERROR,
                    rule="SYNTAX_ERROR",
                    path=rel_path,
                    line_start=err.lineno or 1,
                    col_start=err.offset or 1,
                    message=str(err.msg),
                )
            )
            return findings

        if not rel_path.endswith(cls.ALLOWED_MULTI_CLASS_SUFFIXES):
            public_classes = [
                n for n in tree.body if isinstance(n, ast.ClassDef) and not n.name.startswith("_")
            ]
            if len(public_classes) > 1:
                extra = public_classes[1]
                findings.append(
                    ActionableFinding(
                        tool="granularity",
                        category=FindingCategory.ARCH,
                        severity=FindingSeverity.WARNING,
                        rule="ONE_CLASS_PER_FILE",
                        path=rel_path,
                        line_start=extra.lineno,
                        col_start=extra.col_offset + 1,
                        message=f"Multiple public classes ({', '.join(c.name for c in public_classes)}) in one module",
                        fix_hint=f"Extract class '{extra.name}' into its own dedicated file",
                    )
                )
        return findings

3. Песочница bwrap и локальный CI-паритет (.aconsole/ci.toml)
3.1. Read-Only песочница BwrapConfinementRunner

Запускает все статические анализаторы (ruff, pylint, basedpyright, bandit) строго с --ro-bind, --unshare-net и --cap-drop ALL (без доступа к сети, записи в проект и сокетам хоста).
Python

# src/aconsole/infrastructure/quality/bwrap_confinement_runner.py
from __future__ import annotations

import asyncio
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode


@dataclass(frozen=True, slots=True)
class SandboxedExecResult:
    exit_code: int
    stdout: str
    stderr: str


class BwrapConfinementRunner:
    """Read-only bubblewrap песочница для статических анализаторов (AnalysisTarget)."""

    @staticmethod
    def is_available() -> bool:
        return shutil.which("bwrap") is not None

    async def run_readonly(
        self,
        repo_root: Path,
        argv: Sequence[str],
        timeout_s: float = 45.0,
    ) -> SandboxedExecResult:
        if not self.is_available():
            raise AconsoleError(
                code=ErrorCode.INFRA_UNAVAILABLE,
                category=ErrorCategory.SECURITY,
                message="bubblewrap (bwrap) binary not found; refusing unsandboxed static analysis",
                hint="Install bubblewrap: sudo apt install bubblewrap",
            )

        bwrap_argv = [
            "bwrap",
            "--ro-bind", "/usr", "/usr",
            "--ro-bind", "/lib", "/lib",
            "--ro-bind-try", "/lib64", "/lib64",
            "--ro-bind", "/bin", "/bin",
            "--ro-bind", str(repo_root.resolve()), "/work",
            "--proc", "/proc",
            "--dev", "/dev",
            "--tmpfs", "/tmp",
            "--chdir", "/work",
            "--unshare-all",
            "--cap-drop", "ALL",
            "--new-session",
            "--die-with-parent",
            "--",
            *argv,
        ]
        proc = await asyncio.create_subprocess_exec(
            *bwrap_argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
        except asyncio.TimeoutError as err:
            proc.kill()
            await proc.communicate()
            raise AconsoleError(
                code=ErrorCode.INFRA_UNAVAILABLE,
                category=ErrorCategory.INFRA,
                message=f"Sandboxed analyzer timed out after {timeout_s}s: {' '.join(argv)}",
            ) from err

        return SandboxedExecResult(
            exit_code=proc.returncode or 0,
            stdout=out_b.decode("utf-8", errors="replace"),
            stderr=err_b.decode("utf-8", errors="replace"),
        )

3.2. Декларативный манифест локального CI (.aconsole/ci.toml)

GitHub Actions (.github/workflows/check.yml) и локальный CiParityService вызывают один и тот же манифест, исключая ситуацию «локально прошло, в CI упало».
Ini, TOML

# .aconsole/ci.toml
[ci]
version = 1
fail_fast = false

[[ci.stages]]
name = "lint"
stack = "python"
argv = ["ruff", "check", "--output-format=json", "src", "tests"]
sandbox = "bwrap_ro"

[[ci.stages]]
name = "types"
stack = "python"
argv = ["basedpyright", "--outputjson", "src"]
sandbox = "bwrap_ro"

[[ci.stages]]
name = "arch"
stack = "python"
argv = ["lint-imports", "--config", ".importlinter.ini"]
sandbox = "bwrap_ro"

[[ci.stages]]
name = "security"
stack = "python"
argv = ["bandit", "-r", "src", "-f", "json", "-q"]
sandbox = "bwrap_ro"

[[ci.stages]]
name = "tests"
stack = "python"
argv = ["pytest", "-q", "--cov=aconsole", "--cov-fail-under=90"]
sandbox = "verifier_oid"

[[ci.stages]]
name = "ui_types"
stack = "typescript"
argv = ["npm", "--prefix", "ui", "run", "typecheck"]
sandbox = "verifier_oid"

4. Профилировщик Tachyon (Python 3.15t) и детектор утечек tracemalloc

Реализация закрывает TD-HDG-MEM-1 и вводит инструмент MCP code_profile (эшелон E3):

    Tachyon (profiling.sampling): подключается к работающему процессу строго тем же интерпретатором python3.15t (для совпадения Py_DebugOffsets), снимает два профиля — cpu и wall — чтобы в многопоточном nogil-коде видеть конкуренцию на threading.Lock, а также поддерживает мгновенный dump стеков при зависании.

    Детектор утечек (tracemalloc): прогоняет K итераций целевого сценария и проверяет монотонный рост живых аллокаций вместо неадекватной константы 120 МиБ.   
    Gate 0 Checklist.md

Python

# src/aconsole/infrastructure/quality/tachyon_profiler_service.py
from __future__ import annotations

import asyncio
import sys
import tempfile
import tracemalloc
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode


@dataclass(frozen=True, slots=True)
class ProfileReport:
    pid: int
    mode: str                 # 'cpu' | 'wall' | 'dump'
    duration_s: float
    flamegraph_path: str | None
    summary_text: str


@dataclass(frozen=True, slots=True)
class LeakCheckResult:
    iterations: int
    baseline_kib: float
    final_kib: float
    monotonic_growth_detected: bool
    top_allocations: tuple[str, ...]


class TachyonProfilerService:
    """Обёртка над встроенным профилировщиком Python 3.15t (profiling.sampling) и tracemalloc."""

    async def attach_profile(
        self,
        target_pid: int,
        mode: str = "wall",
        duration_s: float = 5.0,
        generate_flamegraph: bool = True,
    ) -> ProfileReport:
        """
        Подключается к живому процессу python3.15t без остановки потоков (PEP 768).
        Использует sys.executable для гарантированного совпадения ABI free-threaded сборки.
        """
        if mode not in ("cpu", "wall", "dump"):
            raise AconsoleError(
                code=ErrorCode.INVALID_PARAMS,
                category=ErrorCategory.VALIDATION,
                message=f"Unsupported Tachyon mode '{mode}' for Python 3.15t (use cpu, wall, or dump)",
            )

        out_dir = Path(tempfile.mkdtemp(prefix="aconsole_tachyon_"))
        flame_path = (out_dir / f"profile_{target_pid}_{mode}.html") if (generate_flamegraph and mode != "dump") else None

        if mode == "dump":
            argv = [sys.executable, "-m", "profiling.sampling", "dump", str(target_pid)]
        else:
            argv = [
                sys.executable, "-m", "profiling.sampling", "attach",
                "--mode", mode,
                "--duration", str(duration_s),
            ]
            if flame_path is not None:
                argv.extend(["--flamegraph", "--output", str(flame_path)])
            argv.append(str(target_pid))

        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=duration_s + 15.0)
        if proc.returncode != 0:
            raise AconsoleError(
                code=ErrorCode.INFRA_UNAVAILABLE,
                category=ErrorCategory.INFRA,
                message=f"Tachyon attach failed (exit {proc.returncode}): {err_b.decode('utf-8', errors='replace').strip()}",
                hint="Ensure target uses the same python3.15t binary and ptrace is permitted (SYS_PTRACE)",
            )

        return ProfileReport(
            pid=target_pid,
            mode=mode,
            duration_s=duration_s,
            flamegraph_path=str(flame_path) if flame_path and flame_path.exists() else None,
            summary_text=out_b.decode("utf-8", errors="replace").strip()[:4000],
        )

    @staticmethod
    def run_leak_detector(
        scenario: Callable[[], None],
        warmup_runs: int = 5,
        measured_runs: int = 20,
        growth_threshold_kib: float = 256.0,
    ) -> LeakCheckResult:
        """Детектор утечек памяти (заменяет жёсткий порог RSS 120 МиБ)."""
        for _ in range(warmup_runs):
            scenario()

        tracemalloc.start(10)
        try:
            snap_start = tracemalloc.take_snapshot()
            checkpoints_kib: list[float] = []
            step = max(1, measured_runs // 4)

            for i in range(1, measured_runs + 1):
                scenario()
                if i % step == 0:
                    cur, _ = tracemalloc.get_traced_memory()
                    checkpoints_kib.append(cur / 1024.0)

            snap_end = tracemalloc.take_snapshot()
            diff_stats = snap_end.compare_to(snap_start, "lineno")[:5]
            top_allocs = tuple(str(s) for s in diff_stats)

            baseline = checkpoints_kib[0] if checkpoints_kib else 0.0
            final = checkpoints_kib[-1] if checkpoints_kib else 0.0
            is_monotonic = (
                len(checkpoints_kib) >= 3
                and all(checkpoints_kib[i] < checkpoints_kib[i + 1] for i in range(len(checkpoints_kib) - 1))
                and (final - baseline) > growth_threshold_kib
            )
            return LeakCheckResult(
                iterations=measured_runs,
                baseline_kib=round(baseline, 2),
                final_kib=round(final, 2),
                monotonic_growth_detected=is_monotonic,
                top_allocations=top_allocs,
            )
        finally:
            tracemalloc.stop()

5. 4-языковой CodeGraph и рекурсивный Blast Radius CTE

Ядро aconsoled не тянет tree-sitter внутрь процесса Python 3.15t: для Python используется встроенный ast, а для мульти-языков (grimp, dependency-cruiser, cargo-modules, Roslyn csgraph) экстракторы запускаются в контейнере devtools и возвращают единый JSON {"files": [...], "edges": [{"src", "dst", "kind"}], "tool": "...", "version": "..."}.

Данные пишутся строго в code_files / code_symbols / code_edges в state.db (полностью изолированно от kb_nodes).   
Gate 2 Checklist.mdЕщё 1
Python

# src/aconsole/application/services/codegraph_service.py
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Sequence
from aconsole.infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from aconsole.infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread, SqlWriteOperation


@dataclass(frozen=True, slots=True)
class BlastRadiusHit:
    symbol_id: str
    file_path: str
    depth: int


class CodeGraphService:
    """Загрузка JSON-выгрузки экстракторов devtools и расчёт Blast Radius (Recursive CTE)."""

    def __init__(self, reader: SqliteReadPool, writer: SqliteWriterThread) -> None:
        self._reader = reader
        self._writer = writer

    async def ingest_extractor_payload(self, payload: dict[str, Any]) -> int:
        """Батчевая загрузка файлов, символов и рёбер из единого JSON-протокола экстракторов."""
        now_ms = int(time.time() * 1000)
        ops: list[SqlWriteOperation] = []

        for f in payload.get("files", []):
            ops.append(
                SqlWriteOperation(
                    query="""
                        INSERT OR REPLACE INTO code_files (
                            path, language, interface_hash, body_hash, loc, complexity_cc, last_indexed_epoch_ms
                        ) VALUES (:path, :lang, :ihash, :bhash, :loc, :cc, :now);
                    """,
                    params={
                        "path": f["path"],
                        "lang": f.get("language", "unknown"),
                        "ihash": f["interface_hash"],
                        "bhash": f["body_hash"],
                        "loc": int(f.get("loc", 0)),
                        "cc": float(f.get("complexity_cc", 0.0)),
                        "now": now_ms,
                    },
                )
            )
            ops.append(
                SqlWriteOperation(
                    query="""
                        INSERT OR REPLACE INTO code_symbols (symbol_id, file_path, name, kind, line_start, line_end)
                        VALUES (:sid, :path, :name, 'module', 1, :loc);
                    """,
                    params={"sid": f["path"], "path": f["path"], "name": f["path"], "loc": int(f.get("loc", 1))},
                )
            )

        for e in payload.get("edges", []):
            ops.append(
                SqlWriteOperation(
                    query="""
                        INSERT OR IGNORE INTO code_edges (src_symbol_id, dst_symbol_id, kind)
                        VALUES (:src, :dst, :kind);
                    """,
                    params={"src": e["src"], "dst": e["dst"], "kind": e.get("kind", "imports")},
                )
            )

        if ops:
            await self._writer.execute_write(ops)
        return len(ops)

    async def compute_blast_radius(
        self,
        target_symbols: Sequence[str],
        max_depth: int = 3,
        limit: int = 100,
    ) -> list[BlastRadiusHit]:
        """Обратный обход зависимостей (кто зависит от изменяемого модуля) глубиной 1..3 хопа."""
        if not target_symbols:
            return []

        placeholders = ", ".join(f":t{i}" for i in range(len(target_symbols)))
        params: dict[str, Any] = {f"t{i}": sym for i, sym in enumerate(target_symbols)}
        params["max_depth"] = max_depth
        params["lim"] = limit

        rows = await self._reader.fetch_all(
            f"""
            WITH RECURSIVE blast_cte(symbol_id, depth) AS (
                SELECT e.src_symbol_id, 1
                FROM code_edges e
                WHERE e.dst_symbol_id IN ({placeholders})
                  AND e.kind IN ('imports', 'calls', 'inherits', 'project_ref')
                UNION ALL
                SELECT e.src_symbol_id, b.depth + 1
                FROM code_edges e
                JOIN blast_cte b ON e.dst_symbol_id = b.symbol_id
                WHERE b.depth < :max_depth
            )
            SELECT b.symbol_id, COALESCE(s.file_path, b.symbol_id) AS file_path, MIN(b.depth) AS depth
            FROM blast_cte b
            LEFT JOIN code_symbols s ON s.symbol_id = b.symbol_id
            GROUP BY b.symbol_id
            ORDER BY depth ASC, b.symbol_id ASC
            LIMIT :lim;
            """,
            params,
        )
        return [BlastRadiusHit(str(r["symbol_id"]), str(r["file_path"]), int(r["depth"])) for r in rows]

6. Экспорт в Obsidian Vault (JSON Canvas 1.0) и защита от эха (blake2b)

В 0.2.x трёхстороннее слияние статусов через Obsidian удалено — источником истины остаётся state.db. В хранилище ~/Obsidian/AConsole/<project>/ экспортируются только высокоуровневые сущности (узлы H-DAG L0/L1, концепции slug, ADR и карта слоёв модулей без тысяч мелких AST-символов). Атомарная запись (tmp + os.replace) и кэш blake2b исключают бесконечное эхо при работе watchdog.   
Gate 0 Checklist.md
Python

# src/aconsole/infrastructure/vault/obsidian_canvas_exporter.py
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence
from aconsole.domain.enums.domain_enums import NodeStatus
from aconsole.domain.graph.graph_algorithms import GraphAlgorithms


@dataclass(frozen=True, slots=True)
class CanvasExportNode:
    node_id: str
    node_key: str
    title: str
    status: NodeStatus
    note_rel_path: str


class ObsidianCanvasExporter:
    """Атомарный экспорт H-DAG в формат JSON Canvas 1.0 с подавлением эха по blake2b."""

    CARD_W: int = 280
    CARD_H: int = 120
    GAP_X: int = 90
    GAP_Y: int = 40

    _CANVAS_COLORS: dict[NodeStatus, str] = {
        NodeStatus.DONE: "4",        # Зелёный
        NodeStatus.ACCEPTED: "5",    # Циан
        NodeStatus.IN_PROGRESS: "6", # Синий/фиолетовый
        NodeStatus.VERIFYING: "3",   # Жёлтый
        NodeStatus.BLOCKED: "1",     # Красный
        NodeStatus.FAILED: "1",
    }

    def __init__(self, vault_project_root: Path) -> None:
        self._root = vault_project_root
        self._echo_hashes: dict[str, tuple[str, float]] = {}

    def export_plan_canvas(
        self,
        canvas_rel_path: str,
        nodes: Sequence[CanvasExportNode],
        edges: Sequence[tuple[str, str]],
    ) -> Path:
        """Генерирует валидный JSON Canvas 1.0 с послойной раскладкой Кана."""
        key_to_node = {n.node_key: n for n in nodes}
        layers = GraphAlgorithms.compute_layers_kahn([n.node_key for n in nodes], edges)

        canvas_nodes: list[dict[str, object]] = []
        for col_idx, layer in enumerate(layers):
            x = col_idx * (self.CARD_W + self.GAP_X)
            for row_idx, key in enumerate(layer):
                n = key_to_node[key]
                entry: dict[str, object] = {
                    "id": n.node_id,
                    "type": "file",
                    "file": n.note_rel_path,
                    "x": x,
                    "y": row_idx * (self.CARD_H + self.GAP_Y),
                    "width": self.CARD_W,
                    "height": self.CARD_H,
                }
                color = self._CANVAS_COLORS.get(n.status)
                if color:
                    entry["color"] = color
                canvas_nodes.append(entry)

        canvas_edges: list[dict[str, object]] = []
        for idx, (u_key, v_key) in enumerate(edges):
            u, v = key_to_node.get(u_key), key_to_node.get(v_key)
            if u and v:
                canvas_edges.append({
                    "id": f"edg_{idx}_{u.node_id}_{v.node_id}",
                    "fromNode": u.node_id,
                    "fromSide": "right",
                    "toNode": v.node_id,
                    "toSide": "left",
                })

        content = json.dumps({"nodes": canvas_nodes, "edges": canvas_edges}, indent=2, ensure_ascii=False) + "\n"
        return self._atomic_write_if_changed(self._root / canvas_rel_path, content)

    def _atomic_write_if_changed(self, target: Path, content: str) -> Path:
        """Запись через temp + os.replace; при совпадении blake2b не трогает mtime файла."""
        digest = hashlib.blake2b(content.encode("utf-8"), digest_size=16).hexdigest()
        if target.is_file():
            existing = hashlib.blake2b(target.read_bytes(), digest_size=16).hexdigest()
            if existing == digest:
                return target

        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_suffix(target.suffix + ".tmp")
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, target)
        self._echo_hashes[str(target)] = (digest, time.time() + 10.0)
        return target

    def is_self_echo(self, file_path: Path) -> bool:
        """Фильтр для watchdog: игнорирует события от собственной записи в течение 10 с."""
        rec = self._echo_hashes.get(str(file_path))
        if rec is None:
            return False
        expected_digest, expires_at = rec
        if time.time() > expires_at:
            self._echo_hashes.pop(str(file_path), None)
            return False
        if not file_path.is_file():
            return False
        actual = hashlib.blake2b(file_path.read_bytes(), digest_size=16).hexdigest()
        return actual == expected_digest

Чеклист готовности Шага 4 (Gate 8 Criteria)

    [x] Полиглотный слой качества (QUA-01): ActionableFinding с каскадной приоритизацией (syntax → typing → security → arch → complexity → lint), сжатием повторов под бюджет MCP и GranularityProvider (<= 200 строк, «1 файл = 1 класс»).

    [x] Песочница и локальный CI (QUA-02): BwrapConfinementRunner (--ro-bind, --unshare-net, --cap-drop ALL) полностью заменяет VSIX-мост Code OSS; единый .aconsole/ci.toml гарантирует паритет с GitHub Actions.   
    Gate 0 Checklist.md

    [x] Профилирование Python 3.15t и утечки: TachyonProfilerService запускает profiling.sampling (cpu / wall / dump) тем же бинарником python3.15t, а tracemalloc leak-detector окончательно закрывает TD-HDG-MEM-1.

    [x] 4-языковой CodeGraph (KNB-01): единый JSON-протокол для devtools-экстракторов (Python/TS/Rust/C#), физическое отделение от kb_nodes и расчёт Blast Radius через Recursive CTE глубиной 1..3 хопа.   
    Gate 0 Checklist.md

    [x] Obsidian Canvas 1.0 (KNB-03): атомарный экспорт только высокоуровневых узлов L0/L1 и концепций с послойной раскладкой и blake2b-подавлением эха.   
    Gate 0 Checklist.md
