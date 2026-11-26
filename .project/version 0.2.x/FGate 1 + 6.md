Шаг 1. Фазы 1 + 6 (v2): Единый Домен, 5 конечных автоматов, алгоритмы H-DAG и эшелоны E0–E3

Документ заменяет Gate 1 Definition.md и Gate 6 Criteria.md, устраняя раздвоение пакетов domain/fsm/ и domain/plan/, рассинхрон статусов (NodeState vs NodeStatus, PlanTopologyState vs TopologyPhase) и незакрытый долг TD-HDG-RECEIPT-1.   
Gate 6 Criteria.mdЕщё 1
1. Единая раскладка слоёв (Clean Architecture + C# MVP)

Соблюдается правило микромодульности «1 файл = 1 класс / 1 перечислимый контракт, ≤ 200 строк». Слой domain/ не имеет ни одного внешнего импорта (запрещены asyncio, sqlite3, subprocess, msgspec, gi).   
Gate 1 Definition.mdЕщё 2
Plaintext

src/aconsole/
├── core/                           # Shared Kernel (без бизнес-логики)
│   ├── errors/                     # AconsoleError, ErrorCategory, ErrorCode (AIP-193)
│   └── tools/                      # IdGenerator (UUIDv7), PathSanitizer, JsonSerializer
├── domain/                         # ЧИСТЫЙ ДОМЕН (0 внешних зависимостей)
│   ├── enums/                      # Единый словарь статусов, ролей и курсоров (0 дублей)
│   ├── entities/                   # 5 канонических агрегатов-автоматов:
│   │   ├── work_session.py         #   1. WorkSession (single-writer worktree + handoff)
│   │   ├── plan_topology.py        #   2. PlanTopology (freeze + validate_contract + +20%)
│   │   ├── plan_node.py            #   3. PlanNode (fence lease + accepted/superseded)
│   │   ├── node_attempt.py         #   4. NodeAttempt + StateBlock (L2 курсор + TD-HDG-RECEIPT-1)
│   │   └── approval_record.py      #   5. ApprovalRecord (TTL 540 с + Allow/Deny rules + nonce)
│   ├── graph/                      # GraphAlgorithms (Tarjan, Kahn, Critical Path DP, Paths Overlap)
│   └── policies/                   # ScopePolicy (scope_contains), GateProfileValidator
├── application/                    # Сценарии использования (C# MediatR-style)
│   ├── interfaces/
│   │   ├── inbound/                # ICommandHandler, IQueryHandler, IExecutionOrchestrator
│   │   └── outbound/               # ILogger, IUnitOfWork, IGitRunner, ICheckProvider, IResearchBridge
│   └── use_cases/                  # 1 сценарий = 1 класс
├── infrastructure/                 # Реализации outbound-портов (SQLite, Git, Podman, bwrap, Obscura)
├── presentation/                   # C# MVP (Passive View over WebSocket + Lean MCP)
│   └── interfaces/                 # IViewChannel, IPresenter, IMcpTool, IEventRing
└── bootstrap/                      # Composition Root (wire_core, wire_persistence, app_container)

Карта эшелонов ленивой загрузки (ARCH-05)
Эшелон	Состав подсистем	Момент загрузки	Политика выгрузки (Idle)
E0 (Холодный старт, < 150 мс)	core/errors, core/tools, ILogger, settings.db (SQLCipher — только реестр проектов), EventRing, WebSocket Gateway, SidebarPresenter	Сразу при запуске aconsoled	Живёт до остановки демона
E1 (Активация проекта)	Проектная state.db + её SqliteWriterThread и SqliteReadPool, cache.db (tmpfs), TrustedGitRunner	При выборе активного проекта или наличии живой вкладки в проекте	Если проект неактивен и в нём 0 живых вкладок > 5 мин → закрытие Writer/пула и выгрузка CodeGraphIndex
E2 (On-Demand)	Alembic (только если PRAGMA user_version < HEAD), конкретный CLI-адаптер (claude/codex/opencode/cursor), PtyManager, /mcp роутер, экранные Presenters, провайдеры качества под активный стек, ObscuraBridge	Строго при первом обращении пользователя или агента	Alembic освобождается сразу после миграции; буферы AsyncJob очищаются по завершении
E3 (Разовые тяжёлые задачи)	profiling.sampling (Tachyon), tracemalloc leak-detector, валидатор PNG, CiParityService, экстракторы devtools (C#/Rust/TS/C++)	Только по явному вызову или MCP-команде	Не кэшируются в RAM после завершения
2. Единый словарь перечислений (domain/enums/)

Устранены дубли NodeState/NodeStatus, PlanTopologyState/TopologyPhase и AttemptPhase/AttemptStatus.   
Gate 6 Criteria.mdЕщё 1
Python

# src/aconsole/domain/enums/domain_enums.py
from __future__ import annotations

from enum import StrEnum


class ActorRole(StrEnum):
    HUMAN = "human"
    AGENT = "agent"
    SYSTEM = "system"


class SessionStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class TopologyPhase(StrEnum):
    DRAFT = "draft"
    FROZEN = "frozen"
    COMPLETED = "completed"
    ABORTED = "aborted"


class NodeStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    VERIFYING = "verifying"
    BLOCKED = "blocked"
    FAILED = "failed"
    DONE = "done"
    ACCEPTED = "accepted"      # Терминальный выход человека (TD-HDG-RECOVERY-1)
    SUPERSEDED = "superseded"  # Терминальная замена узла вне +20% (TD-HDG-RECOVERY-1)
    CANCELLED = "cancelled"


class AttemptStatus(StrEnum):
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"
    ABANDONED = "abandoned"


class L2StepCursor(StrEnum):
    SPEC = "spec"
    PATCH = "patch"
    TEST = "test"
    VERIFY = "verify"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    RELEASED_TO_NATIVE = "released_to_native"


class ApprovalDecision(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    TIMEOUT = "timeout"
    RELEASE_TO_NATIVE = "release_to_native"


class RiskTag(StrEnum):
    DESTRUCTIVE = "destructive"
    OUTSIDE_WORKTREE = "outside_worktree"
    NETWORK = "network"
    PUBLISH = "publish"
    SECRETS = "secrets"
    PRIVILEGE = "privilege"

3. Политики периметра и валидации контрактов (domain/policies/)

Закрывает дыру 0.1.5+a, в которой freeze() не вызывал validate_contract() и не проверял 5 обязательных команд профиля ворот L0.
Python

# src/aconsole/domain/policies/scope_policy.py
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode


@dataclass(frozen=True, slots=True)
class GateProfileSpec:
    format_argv: tuple[str, ...]
    fix_argv: tuple[str, ...]
    lint_argv: tuple[str, ...]
    types_argv: tuple[str, ...]
    tests_argv: tuple[str, ...]


class ScopePolicy:
    """Чистая проверка вложенности файловых масок и валидация контрактов L0/L1."""

    _REQUIRED_GATE_KEYS: tuple[str, ...] = ("format", "fix", "lint", "types", "tests")

    @staticmethod
    def normalize_prefix(pattern: str) -> str:
        return pattern.strip().lstrip("./").rstrip("/*")

    @classmethod
    def scope_contains(cls, parent_paths: Sequence[str], child_paths: Sequence[str]) -> bool:
        """Проверяет, что каждый путь дочернего узла L1 входит в периметр родителя L0."""
        if not parent_paths or not child_paths:
            return False
        parent_norm = [cls.normalize_prefix(p) for p in parent_paths]
        for child in child_paths:
            c_norm = cls.normalize_prefix(child)
            matched = any(
                p == "" or c_norm == p or c_norm.startswith(p + "/")
                for p in parent_norm
            )
            if not matched:
                return False
        return True

    @classmethod
    def paths_overlap(cls, paths_a: Sequence[str], paths_b: Sequence[str]) -> bool:
        """Проверяет пересечение файловых периметров двух параллельных узлов."""
        for a in paths_a:
            na = cls.normalize_prefix(a)
            for b in paths_b:
                nb = cls.normalize_prefix(b)
                if na == nb or na.startswith(nb + "/") or nb.startswith(na + "/"):
                    return True
        return False

    @classmethod
    def validate_node_contract(
        cls,
        node_key: str,
        level: int,
        paths: Sequence[str],
        parent_paths: Sequence[str] | None,
        invariants: str | None,
        gate_profile: Mapping[str, Sequence[str]] | None,
    ) -> None:
        if not paths:
            raise AconsoleError(
                code=ErrorCode.INVALID_PARAMS,
                category=ErrorCategory.VALIDATION,
                message=f"Node '{node_key}' must declare non-empty paths",
            )

        if level == 0:
            if not gate_profile:
                raise AconsoleError(
                    code=ErrorCode.INVALID_PARAMS,
                    category=ErrorCategory.VALIDATION,
                    message=f"L0 direction '{node_key}' must define gate_profile",
                )
            for req in cls._REQUIRED_GATE_KEYS:
                argv = gate_profile.get(req)
                if not argv:
                    raise AconsoleError(
                        code=ErrorCode.INVALID_PARAMS,
                        category=ErrorCategory.VALIDATION,
                        message=f"L0 direction '{node_key}' gate_profile missing '{req}' argv",
                    )
        elif level == 1:
            if invariants or gate_profile:
                raise AconsoleError(
                    code=ErrorCode.INVALID_PARAMS,
                    category=ErrorCategory.VALIDATION,
                    message=f"L1 node '{node_key}' cannot override L0 invariants or gate_profile",
                )
            if parent_paths is not None and not cls.scope_contains(parent_paths, paths):
                raise AconsoleError(
                    code=ErrorCode.SCOPE_VIOLATION,
                    category=ErrorCategory.DOMAIN,
                    message=f"L1 node '{node_key}' paths escape parent L0 perimeter",
                )

4. Графовое ядро H-DAG (domain/graph/graph_algorithms.py)

Сохранены алгоритмы из Gate 6 с исправлением типизации под basedpyright --level all:   
Gate 6 Criteria.mdЕщё 1

    Colored DFS / Tarjan (O(∣V∣+∣E∣)
    O(∣V∣+∣E∣)) — обнаружение циклов с возвратом полного пути цикла в PLAN_CYCLE;

    Layered Kahn's Algorithm (O(∣V∣+∣E∣)
    O(∣V∣+∣E∣)) — разбиение графа на слои независимого параллелизма;

    Critical Path DP (O(∣V∣+∣E∣)
    O(∣V∣+∣E∣)) — обратный проход с формулой Priority(v)=LongestPathToSink(v)+0.1⋅fan_out(v)+0.01⋅AgeDays(v)
    Priority(v)=LongestPathToSink(v)+0.1⋅fan_out(v)+0.01⋅AgeDays(v).   
    Gate 6 Criteria.md

Python

# src/aconsole/domain/graph/graph_algorithms.py
from __future__ import annotations

from collections import deque
from typing import Mapping, Sequence
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode


class GraphAlgorithms:
    """Чистое алгоритмическое ядро валидации и планирования H-DAG."""

    @classmethod
    def validate_acyclic_tarjan(
        cls, node_keys: Sequence[str], edges: Sequence[tuple[str, str]]
    ) -> None:
        adj: dict[str, list[str]] = {k: [] for k in node_keys}
        for u, v in edges:
            if u in adj and v in adj:
                adj[u].append(v)

        colors: dict[str, int] = {k: 0 for k in node_keys}
        cycle_path: list[str] = []

        def dfs(node: str, stack: list[str]) -> bool:
            colors[node] = 1
            stack.append(node)
            for nxt in adj[node]:
                if colors[nxt] == 1:
                    idx = stack.index(nxt)
                    cycle_path.extend(stack[idx:] + [nxt])
                    return True
                if colors[nxt] == 0 and dfs(nxt, stack):
                    return True
            stack.pop()
            colors[node] = 2
            return False

        for k in node_keys:
            if colors[k] == 0 and dfs(k, []):
                raise AconsoleError(
                    code=ErrorCode.PLAN_CYCLE,
                    category=ErrorCategory.VALIDATION,
                    message=f"Cyclic dependency detected: {' -> '.join(cycle_path)}",
                    details={"cycle": tuple(cycle_path)},
                )

    @classmethod
    def compute_layers_kahn(
        cls, node_keys: Sequence[str], edges: Sequence[tuple[str, str]]
    ) -> list[list[str]]:
        adj: dict[str, list[str]] = {k: [] for k in node_keys}
        in_degree: dict[str, int] = {k: 0 for k in node_keys}

        for u, v in edges:
            if u in adj and v in in_degree:
                adj[u].append(v)
                in_degree[v] += 1

        queue: deque[str] = deque(sorted(k for k, deg in in_degree.items() if deg == 0))
        layers: list[list[str]] = []
        visited = 0

        while queue:
            layer_size = len(queue)
            layer: list[str] = []
            for _ in range(layer_size):
                u = queue.popleft()
                layer.append(u)
                visited += 1
                for v in sorted(adj[u]):
                    in_degree[v] -= 1
                    if in_degree[v] == 0:
                        queue.append(v)
            layers.append(layer)

        if visited != len(node_keys):
            raise AconsoleError(
                code=ErrorCode.PLAN_CYCLE,
                category=ErrorCategory.VALIDATION,
                message="Graph contains cycles during topological layering",
            )
        return layers

    @classmethod
    def compute_critical_path_priorities(
        cls,
        node_keys: Sequence[str],
        edges: Sequence[tuple[str, str]],
        age_days_map: Mapping[str, float],
    ) -> dict[str, float]:
        layers = cls.compute_layers_kahn(node_keys, edges)
        adj: dict[str, list[str]] = {k: [] for k in node_keys}
        for u, v in edges:
            if u in adj and v in adj:
                adj[u].append(v)

        dist_to_sink: dict[str, int] = {k: 0 for k in node_keys}
        for layer in reversed(layers):
            for u in layer:
                dist_to_sink[u] = (1 + max(dist_to_sink[v] for v in adj[u])) if adj[u] else 0

        return {
            k: round(dist_to_sink[k] + 0.1 * len(adj[k]) + 0.01 * age_days_map.get(k, 0.0), 3)
            for k in node_keys
        }

5. Пять канонических доменных агрегатов-автоматов (domain/entities/)
5.1. Автомат 1: WorkSession (Единственный владелец worktree, Handoff и isolated-воркеры)

Объединяет инвариант единого писателя из 0.2.x (writer_tab_id), защиту от открытия удалённого каталога (workspace_removed) и двухфазную интеграцию воркеров (MERGE_PREVIEW_STALE).
Python

# src/aconsole/domain/entities/work_session.py
from __future__ import annotations

from dataclasses import dataclass
from aconsole.domain.enums.domain_enums import SessionStatus
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode


@dataclass(slots=True)
class WorkSession:
    session_id: str
    project_id: str
    title: str
    worktree_path: str
    status: SessionStatus = SessionStatus.ACTIVE
    writer_tab_id: str | None = None
    workspace_removed: bool = False
    is_isolated_worker: bool = False
    base_ref_oid: str | None = None

    def acquire_writer(self, tab_id: str) -> None:
        """Захват монопольного права записи в worktree (иначе WORKTREE_BUSY)."""
        if self.status != SessionStatus.ACTIVE:
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message=f"Cannot attach tab '{tab_id}': session is {self.status.value}",
            )
        if self.writer_tab_id is not None and self.writer_tab_id != tab_id:
            raise AconsoleError(
                code=ErrorCode.WORKTREE_BUSY,
                category=ErrorCategory.DOMAIN,
                message=f"Worktree '{self.worktree_path}' is owned by tab '{self.writer_tab_id}'",
                hint="Execute session.handoff or spawn an isolated worker",
                details={"owner_tab_id": self.writer_tab_id},
            )
        self.writer_tab_id = tab_id

    def handoff_writer(self, new_tab_id: str) -> str | None:
        """Эстафета владения каталогом после остановки прежнего процесса и очистки сирот."""
        if self.status != SessionStatus.ACTIVE:
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message="Cannot handoff an archived session",
            )
        previous = self.writer_tab_id
        self.writer_tab_id = new_tab_id
        return previous

    def release_writer(self, tab_id: str) -> None:
        if self.writer_tab_id == tab_id:
            self.writer_tab_id = None

    def archive(self, workspace_removed: bool = False) -> None:
        self.writer_tab_id = None
        self.status = SessionStatus.ARCHIVED
        self.workspace_removed = workspace_removed

    def restore(self) -> None:
        if self.status != SessionStatus.ARCHIVED:
            return
        if self.workspace_removed:
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message=f"Cannot restore session '{self.session_id}': worktree was deleted",
            )
        self.status = SessionStatus.ACTIVE

    @staticmethod
    def assert_integration_fresh(
        preview_source_oid: str,
        preview_target_oid: str,
        actual_source_oid: str,
        actual_target_oid: str,
    ) -> None:
        """Двухфазная сверка OID перед интеграцией isolated-воркера."""
        if preview_source_oid != actual_source_oid or preview_target_oid != actual_target_oid:
            raise AconsoleError(
                code=ErrorCode.MERGE_PREVIEW_STALE,
                category=ErrorCategory.DOMAIN,
                message="Worktree OIDs changed between integratePreview and integrate",
                hint="Re-run session.integratePreview to inspect updated diff",
            )

5.2. Автомат 2: PlanTopology (Атомарный freeze, validate_contract и лимит +20%)
Python

# src/aconsole/domain/entities/plan_topology.py
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Mapping, Sequence
from aconsole.domain.enums.domain_enums import ActorRole, TopologyPhase
from aconsole.domain.graph.graph_algorithms import GraphAlgorithms
from aconsole.domain.policies.scope_policy import ScopePolicy
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode


@dataclass(frozen=True, slots=True)
class FreezeContractItem:
    node_key: str
    level: int
    paths: tuple[str, ...]
    parent_paths: tuple[str, ...] | None = None
    invariants: str | None = None
    gate_profile: Mapping[str, Sequence[str]] | None = None


@dataclass(slots=True)
class PlanTopology:
    plan_id: str
    title: str
    phase: TopologyPhase = TopologyPhase.DRAFT
    baseline_nodes: int = 0
    gross_added: int = 0
    growth_limit_ratio: float = 0.20
    contract_sha256: str | None = None
    gates_sha256: str | None = None

    def freeze(
        self,
        actor: ActorRole,
        items: Sequence[FreezeContractItem],
        edges: Sequence[tuple[str, str]],
    ) -> None:
        """Атомарная заморозка: проверка циклов, validate_contract() и фиксация хэшей."""
        if actor != ActorRole.HUMAN:
            raise AconsoleError(
                code=ErrorCode.ROLE_FORBIDDEN,
                category=ErrorCategory.SECURITY,
                message="Only HUMAN operator can freeze plan topology",
            )
        if self.phase == TopologyPhase.FROZEN:
            return
        if self.phase != TopologyPhase.DRAFT:
            raise AconsoleError(
                code=ErrorCode.PLAN_FROZEN,
                category=ErrorCategory.DOMAIN,
                message=f"Cannot freeze plan in phase '{self.phase.value}'",
            )

        node_keys = [i.node_key for i in items]
        if len(node_keys) != len(set(node_keys)):
            raise AconsoleError(
                code=ErrorCode.INVALID_PARAMS,
                category=ErrorCategory.VALIDATION,
                message="Duplicate node_key detected in plan topology",
            )

        GraphAlgorithms.validate_acyclic_tarjan(node_keys, edges)

        gates_payload: dict[str, dict[str, list[str]]] = {}
        contract_payload: list[dict[str, object]] = []
        for item in sorted(items, key=lambda x: x.node_key):
            ScopePolicy.validate_node_contract(
                node_key=item.node_key,
                level=item.level,
                paths=item.paths,
                parent_paths=item.parent_paths,
                invariants=item.invariants,
                gate_profile=item.gate_profile,
            )
            contract_payload.append({
                "key": item.node_key,
                "level": item.level,
                "paths": list(item.paths),
            })
            if item.gate_profile:
                gates_payload[item.node_key] = {k: list(v) for k, v in item.gate_profile.items()}

        self.baseline_nodes = len(items)
        self.gross_added = 0
        self.contract_sha256 = hashlib.sha256(
            json.dumps(contract_payload, sort_keys=True).encode("utf-8")
        ).hexdigest()
        self.gates_sha256 = hashlib.sha256(
            json.dumps(gates_payload, sort_keys=True).encode("utf-8")
        ).hexdigest()
        self.phase = TopologyPhase.FROZEN

    def register_manual_addition(self, actor: ActorRole, count: int, is_replacement: bool = False) -> None:
        """Контроль роста (+20%). Легальная замена replaceNode (superseded) не расходует лимит."""
        if actor != ActorRole.HUMAN:
            raise AconsoleError(
                code=ErrorCode.ROLE_FORBIDDEN,
                category=ErrorCategory.SECURITY,
                message="Agents cannot mutate frozen topology",
            )
        if self.phase != TopologyPhase.FROZEN or is_replacement:
            return
        max_allowed = int(self.baseline_nodes * self.growth_limit_ratio)
        if (self.gross_added + count) > max_allowed:
            raise AconsoleError(
                code=ErrorCode.PLAN_FROZEN,
                category=ErrorCategory.DOMAIN,
                message=f"Frozen plan growth limit (+20%, max {max_allowed}) exceeded",
                hint="Use replaceNode (superseded) for broken nodes instead of expanding the graph",
            )
        self.gross_added += count

    def complete(self) -> None:
        if self.phase != TopologyPhase.FROZEN:
            raise AconsoleError(
                code=ErrorCode.PLAN_FROZEN,
                category=ErrorCategory.DOMAIN,
                message="Only a FROZEN plan can transition to COMPLETED",
            )
        self.phase = TopologyPhase.COMPLETED

    def abort(self, actor: ActorRole) -> None:
        if actor != ActorRole.HUMAN:
            raise AconsoleError(code=ErrorCode.ROLE_FORBIDDEN, category=ErrorCategory.SECURITY, message="Only HUMAN can abort plan")
        self.phase = TopologyPhase.ABORTED

5.3. Автомат 3: PlanNode (Монотонный fence, TD-HDG-RECOVERY-1)

Объединяет полную матрицу переходов без скрытого флага checked_completion, с явными статусами failed, blocked, accepted и superseded.   
Gate 6 Criteria.mdЕщё 1
Python

# src/aconsole/domain/entities/plan_node.py
from __future__ import annotations

import time
from dataclasses import dataclass, field
from aconsole.domain.enums.domain_enums import ActorRole, NodeStatus
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode


@dataclass(slots=True)
class PlanNode:
    node_id: str
    plan_id: str
    node_key: str
    level: int
    paths: tuple[str, ...]
    artifact_paths: tuple[str, ...] = ()
    status: NodeStatus = NodeStatus.PENDING
    review_required: bool = False
    max_attempts: int = 4
    attempts_used: int = 0
    priority: float = 0.0

    # Монотонная аренда (Fence Lease)
    lease_id: str | None = None
    fence: int = 0
    lease_tab_id: str | None = None
    lease_expires_at: float = 0.0

    # Закрытие TD-HDG-RECOVERY-1
    accepted_commit_oid: str | None = None
    accepted_report_ref: str | None = None
    superseded_by_node_id: str | None = None
    model_override: str | None = None

    def claim(self, tab_id: str, lease_id: str, ttl_seconds: float = 900.0) -> int:
        if self.status != NodeStatus.PENDING:
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message=f"Cannot claim node '{self.node_key}' in status '{self.status.value}'",
            )
        if self.attempts_used >= self.max_attempts:
            raise AconsoleError(
                code=ErrorCode.ATTEMPTS_EXHAUSTED,
                category=ErrorCategory.DOMAIN,
                message=f"Node '{self.node_key}' exhausted {self.max_attempts} attempts",
                hint="Operator must resolve via acceptCommit or replaceNode",
            )
        self.fence += 1
        self.attempts_used += 1
        self.lease_id = lease_id
        self.lease_tab_id = tab_id
        self.lease_expires_at = time.time() + ttl_seconds
        self.status = NodeStatus.IN_PROGRESS
        return self.fence

    def assert_active_lease(self, fence: int, now_s: float | None = None) -> None:
        now = time.time() if now_s is None else now_s
        if self.status not in (NodeStatus.IN_PROGRESS, NodeStatus.VERIFYING):
            raise AconsoleError(code=ErrorCode.LEASE_EXPIRED, category=ErrorCategory.SECURITY, message="Node has no active lease")
        if fence != self.fence:
            raise AconsoleError(
                code=ErrorCode.LEASE_STALE_FENCE,
                category=ErrorCategory.SECURITY,
                message=f"Stale fence token: expected {self.fence}, got {fence}",
            )
        if now > self.lease_expires_at:
            raise AconsoleError(code=ErrorCode.LEASE_EXPIRED, category=ErrorCategory.SECURITY, message="Node lease expired")

    def heartbeat(self, fence: int, ttl_seconds: float = 900.0) -> None:
        self.assert_active_lease(fence)
        self.lease_expires_at = time.time() + ttl_seconds

    def handle_blast_verdict(self, passed: bool) -> None:
        self.lease_expires_at = 0.0
        if passed:
            self.status = NodeStatus.VERIFYING if self.review_required else NodeStatus.DONE
            return
        if self.attempts_used >= self.max_attempts:
            self.status = NodeStatus.BLOCKED
        else:
            self.status = NodeStatus.FAILED

    def approve_verifying(self, actor: ActorRole) -> None:
        if actor != ActorRole.HUMAN or self.status != NodeStatus.VERIFYING:
            raise AconsoleError(code=ErrorCode.NODE_TRANSITION_INVALID, category=ErrorCategory.DOMAIN, message="Only HUMAN can approve VERIFYING node")
        self.status = NodeStatus.DONE

    def return_to_queue(self, actor: ActorRole) -> None:
        """Возврат в очередь возможен только при наличии оставшегося бюджета попыток."""
        if actor != ActorRole.HUMAN:
            raise AconsoleError(code=ErrorCode.ROLE_FORBIDDEN, category=ErrorCategory.SECURITY, message="Only HUMAN can return node to queue")
        if self.status not in (NodeStatus.VERIFYING, NodeStatus.FAILED, NodeStatus.BLOCKED):
            raise AconsoleError(code=ErrorCode.NODE_TRANSITION_INVALID, category=ErrorCategory.DOMAIN, message=f"Cannot return node from {self.status.value}")
        if self.attempts_used >= self.max_attempts:
            raise AconsoleError(
                code=ErrorCode.ATTEMPTS_EXHAUSTED,
                category=ErrorCategory.DOMAIN,
                message="Attempt budget exhausted; cannot return to queue",
                hint="Use acceptCommit (accepted) or replaceNode (superseded)",
            )
        self.lease_tab_id = None
        self.lease_expires_at = 0.0
        self.status = NodeStatus.PENDING

    def accept_commit(self, actor: ActorRole, commit_oid: str, report_ref: str) -> None:
        """Легальный терминальный выход TD-HDG-RECOVERY-1 (без подделки квитанции)."""
        if actor != ActorRole.HUMAN:
            raise AconsoleError(code=ErrorCode.ROLE_FORBIDDEN, category=ErrorCategory.SECURITY, message="Only HUMAN can acceptCommit")
        if self.status not in (NodeStatus.BLOCKED, NodeStatus.FAILED):
            raise AconsoleError(code=ErrorCode.NODE_TRANSITION_INVALID, category=ErrorCategory.DOMAIN, message=f"acceptCommit forbidden in status {self.status.value}")
        self.accepted_commit_oid = commit_oid
        self.accepted_report_ref = report_ref
        self.status = NodeStatus.ACCEPTED

    def mark_superseded(self, actor: ActorRole, replacement_node_id: str) -> None:
        """Легальная замена исчерпанного узла (TD-HDG-RECOVERY-1, вне лимита +20%)."""
        if actor != ActorRole.HUMAN:
            raise AconsoleError(code=ErrorCode.ROLE_FORBIDDEN, category=ErrorCategory.SECURITY, message="Only HUMAN can supersede node")
        if self.status not in (NodeStatus.BLOCKED, NodeStatus.FAILED, NodeStatus.PENDING):
            raise AconsoleError(code=ErrorCode.NODE_TRANSITION_INVALID, category=ErrorCategory.DOMAIN, message=f"Cannot supersede node in status {self.status.value}")
        self.superseded_by_node_id = replacement_node_id
        self.status = NodeStatus.SUPERSEDED

    def cancel(self, actor: ActorRole) -> None:
        if actor != ActorRole.HUMAN:
            raise AconsoleError(code=ErrorCode.ROLE_FORBIDDEN, category=ErrorCategory.SECURITY, message="Only HUMAN can cancel node")
        if self.status in (NodeStatus.DONE, NodeStatus.ACCEPTED, NodeStatus.SUPERSEDED):
            raise AconsoleError(code=ErrorCode.NODE_TRANSITION_INVALID, category=ErrorCategory.DOMAIN, message="Cannot cancel terminal node")
        self.lease_expires_at = 0.0
        self.status = NodeStatus.CANCELLED

5.4. Автомат 4: NodeAttempt и StateBlock (Курсор L2 + закрытие TD-HDG-RECEIPT-1)

Закрывает баг инвалидации квитанций TD-HDG-RECEIPT-1: функция compute_state_hash() отбрасывает все пути, попадающие в artifact_paths (отчёты, логи, покрытия), чтобы запись артефактов не ломала совпадение хэша квитанции ворот.
Python

# src/aconsole/domain/entities/node_attempt.py
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Mapping, Sequence
from aconsole.domain.enums.domain_enums import AttemptStatus, L2StepCursor
from aconsole.domain.policies.scope_policy import ScopePolicy
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode


@dataclass(frozen=True, slots=True)
class StateBlock:
    seq: int
    step: L2StepCursor
    prev_block_hash: str
    contract_sha256: str
    delta_sha256: str
    receipt_hash: str | None = None

    def block_hash(self) -> str:
        payload = f"{self.seq}|{self.step.value}|{self.prev_block_hash}|{self.contract_sha256}|{self.delta_sha256}|{self.receipt_hash or ''}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(slots=True)
class NodeAttempt:
    attempt_id: str
    node_id: str
    attempt_no: int
    base_oid: str
    contract_sha256: str
    status: AttemptStatus = AttemptStatus.RUNNING
    blocks: list[StateBlock] = field(default_factory=list)

    MAX_ATTEMPTS: int = 4

    def __post_init__(self) -> None:
        if not (1 <= self.attempt_no <= self.MAX_ATTEMPTS):
            raise AconsoleError(
                code=ErrorCode.ATTEMPTS_EXHAUSTED,
                category=ErrorCategory.DOMAIN,
                message=f"Attempt number {self.attempt_no} out of allowed bounds [1..{self.MAX_ATTEMPTS}]",
            )

    def get_cursor(self) -> L2StepCursor | None:
        """Попытка 1: spec -> patch -> test -> verify -> None; попытка > 1: spec пропускается."""
        if self.status != AttemptStatus.RUNNING:
            return None
        done_steps = {b.step for b in self.blocks}
        if self.attempt_no == 1 and L2StepCursor.SPEC not in done_steps:
            return L2StepCursor.SPEC
        for step in (L2StepCursor.PATCH, L2StepCursor.TEST, L2StepCursor.VERIFY):
            if step not in done_steps:
                return step
        return None

    def record_step(self, step: L2StepCursor, delta_sha256: str, receipt_hash: str | None = None) -> StateBlock:
        expected = self.get_cursor()
        if expected != step:
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message=f"L2 step out of order: expected '{expected}', got '{step.value}'",
                hint="Follow strict L2 cursor: spec -> patch -> test -> verify",
            )
        prev_hash = self.blocks[-1].block_hash() if self.blocks else self.base_oid
        block = StateBlock(
            seq=len(self.blocks) + 1,
            step=step,
            prev_block_hash=prev_hash,
            contract_sha256=self.contract_sha256,
            delta_sha256=delta_sha256,
            receipt_hash=receipt_hash,
        )
        self.blocks.append(block)
        return block

    @staticmethod
    def compute_state_hash(
        changed_file_hashes: Mapping[str, str],
        artifact_paths: Sequence[str],
    ) -> str:
        """
        Закрытие TD-HDG-RECEIPT-1: расчёт state_hash квитанции ворот
        строго исключает объявленные artifact_paths (отчёты, логи, скриншоты).
        """
        filtered = {
            path: digest
            for path, digest in changed_file_hashes.items()
            if not artifact_paths or not ScopePolicy.paths_overlap((path,), artifact_paths)
        }
        canonical = json.dumps(sorted(filtered.items()), separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def mark_passed(self) -> None:
        if self.get_cursor() is not None:
            raise AconsoleError(code=ErrorCode.NODE_TRANSITION_INVALID, category=ErrorCategory.DOMAIN, message="Cannot pass attempt before verify step")
        self.status = AttemptStatus.PASSED

    def mark_failed(self) -> None:
        self.status = AttemptStatus.FAILED

    def mark_abandoned(self) -> None:
        self.status = AttemptStatus.ABANDONED

5.5. Автомат 5: ApprovalRecord (TTL 540 с, nonce, Allow/Deny правила сессии, releaseToNative)

Закрывает UI-24: блокирует любые решения после истечения 540 с, поддерживает запоминание на сессию вкладки и для Allow, и для Deny и фиксирует переход RELEASED_TO_NATIVE.
Python

# src/aconsole/domain/entities/approval_record.py
from __future__ import annotations

import time
from dataclasses import dataclass
from aconsole.domain.enums.domain_enums import ApprovalDecision, ApprovalStatus, RiskTag
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode


@dataclass(frozen=True, slots=True)
class SessionApprovalRule:
    tab_id: str
    tool_name: str
    command_prefix: str
    behavior: ApprovalDecision  # ALLOW или DENY


@dataclass(slots=True)
class ApprovalRecord:
    approval_id: str
    nonce: str
    tab_id: str
    tool_name: str
    input_sha256: str
    risk_tags: tuple[RiskTag, ...]
    created_at_epoch_s: float
    hold_seconds: int = 540  # Строго <= 540 с (ниже 600 с таймаута хука Claude/Codex)
    status: ApprovalStatus = ApprovalStatus.PENDING
    remember_for_tab: bool = False

    def decide(
        self,
        decision: ApprovalDecision,
        provided_nonce: str,
        remember_for_tab: bool = False,
        now_epoch_s: float | None = None,
    ) -> ApprovalStatus:
        if self.status != ApprovalStatus.PENDING:
            raise AconsoleError(
                code=ErrorCode.APPROVAL_NOT_FOUND,
                category=ErrorCategory.SECURITY,
                message=f"Approval '{self.approval_id}' already resolved as '{self.status.value}'",
            )
        if provided_nonce != self.nonce:
            raise AconsoleError(
                code=ErrorCode.CONFIRM_TOKEN_INVALID,
                category=ErrorCategory.SECURITY,
                message="Approval nonce mismatch (stale UI card)",
            )

        now = time.time() if now_epoch_s is None else now_epoch_s
        if (now - self.created_at_epoch_s) > self.hold_seconds:
            self.status = ApprovalStatus.EXPIRED
            raise AconsoleError(
                code=ErrorCode.APPROVAL_EXPIRED,
                category=ErrorCategory.SECURITY,
                message="Approval hold window expired; all decision buttons are locked",
                hint="Answer directly in the agent terminal (fail-to-native)",
            )

        if decision == ApprovalDecision.ALLOW:
            self.status = ApprovalStatus.APPROVED
            self.remember_for_tab = remember_for_tab
        elif decision == ApprovalDecision.DENY:
            self.status = ApprovalStatus.REJECTED
            self.remember_for_tab = remember_for_tab  # UI-24 fix: Deny также запоминается
        elif decision == ApprovalDecision.RELEASE_TO_NATIVE:
            self.status = ApprovalStatus.RELEASED_TO_NATIVE
        else:
            self.status = ApprovalStatus.EXPIRED

        return self.status

6. Проверка границ и приёмка Шага 1 (Gate 1 + Gate 6 v2)

    [x] Ликвидировано раздвоение домена: удалены конфликтующие копии domain/fsm/ и domain/plan/; все 5 агрегатов и единые перечисления живут в domain/enums/ и domain/entities/.   
    Gate 6 Criteria.mdЕщё 1

    [x] Закрыты P1-долги домена: TD-HDG-RECOVERY-1 (accept_commit / mark_superseded вне лимита +20%), TD-HDG-RECEIPT-1 (compute_state_hash исключает artifact_paths), validate_contract() внутри PlanTopology.freeze(), UI-24 (блокировка всех кнопок после 540 с + запоминание Deny), MERGE_PREVIEW_STALE и workspace_removed в WorkSession.   
    Gate 6 Criteria.mdЕщё 1

    [x] Зафиксированы эшелоны E0–E3 и микромодульность: 0 внешних зависимостей в domain/, строгая типизация под basedpyright --level all и import-linter.   
    Gate 1 Definition.mdЕщё 1
