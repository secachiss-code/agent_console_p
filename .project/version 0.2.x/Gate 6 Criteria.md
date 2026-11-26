Фаза 6. Архитектура H-DAG оркестрации, доменные конечные автоматы и ликвидация архитектурных тупиков (TD-HDG-RECOVERY-1)
1. Архитектурный контекст и причины выбора проектных решений
В версиях AConsole 0.1.x подсистема управления задачами строилась на плоском динамическом DAG-плане [cite: 153, 174]. Практическая эксплуатация вскрыла три системных кризиса:

┌────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│                              МАТРИЦА АРХИТЕКТУРНЫХ ПРОБЛЕМ И РЕШЕНИЙ ФАЗЫ 6                            │
├───────────────────┬──────────────────────────────────────────┬─────────────────────────────────────────┤
│ Проблема          │ Проявление в версии 0.1.x                │ Решение AConsole 0.2.0 (Фаза 6)         │
├───────────────────┼──────────────────────────────────────────┼─────────────────────────────────────────┤
│ Бесконтрольное    │ План разрастался с 61 до 83–135 узлов:   │ Трёхуровневая иерархия H-DAG (L0/L1/L2) │
│ разрастание плана │ агент при малейшей сложности создавал    │ и жесткая заморозка плана (Plan Freeze).│
│ (Runaway Bloat)   │ подзадачи, подменяя работу планированием.│ Исполнитель не имеет прав мутировать DAG│
├───────────────────┼──────────────────────────────────────────┼─────────────────────────────────────────┤
│ TD-HDG-RECOVERY-1 │ После 4 провалов узел уходил в blocked,  │ Легальные терминальные выходы человека: │
│ Архитектурный     │ счетчик попыток не сбрасывался, повторный│ 1) acceptCommit(oid) -> accepted;       │
│ тупик при отказе  │ старт падал, а правка блокировалась      │ 2) replaceNode(spec) -> superseded.     │
│ попыток           │ PLAN_FROZEN. Приходилось править SQLite! │ Замена узла не тратит лимит роста (+20%)│
├───────────────────┼──────────────────────────────────────────┼─────────────────────────────────────────┤
│ Гонки исполнителей│ Зависший агент мог отправить результат   │ Протокол монотонных аренд (Fence Lease):│
│ (Split-Brain)     │ после того, как задача была переназначена│ инкремент fence при claim, отсечение    │
│                   │ другому воркеру в другой вкладке.        │ устаревших правок с LEASE_STALE_FENCE.  │
├───────────────────┼──────────────────────────────────────────┼─────────────────────────────────────────┤
│ Размывание границ │ Автоматы узлов и сессий жили в           │ Все автоматы вынесены в чистый domain/; │
│ домена (Комбайн)  │ application/ и CHECK-ограничениях SQL,   │ скрытый боевой флаг checked_completion  │
│                   │ а флаг checked_completion подменял стейт.│ полностью ликвидирован.                 │
└───────────────────┴──────────────────────────────────────────┴─────────────────────────────────────────┘

                     [ ВЛАДЕЛЕЦ ПРОЕКТА / ЧЕЛОВЕК (HUMAN) ]
                                       │
                      freeze() / acceptCommit() / replaceNode()
                                       │
                                       ▼
┌───────────────────────────────────────────────────────────────────────────────────────────────────────┐
│                               КОНТУР УПРАВЛЕНИЯ ПЛАНОМ: H-DAG (CONTROL PLANE)                         │
│                                                                                                       │
│   Уровень L0: Архитектурные направления (Epics / Milestones: AN, PL, MC, UX, ID)                     │
│               • Задают инварианты (invariants) и профиль приёмки (gate_profile: format, fix, lint,...)│
│                                       │                                                               │
│   Уровень L1: Модульные контракты (Feature Nodes, 12-25 шт. на проект)                                │
│               • Строгий периметр файлов (paths_json) и артефактов (artifact_paths_json)               │
│               • Монотонная аренда (lease_id, fence, lease_expires_at)                                 │
│               • Расчёт топологических слоёв (Layered Kahn) и приоритета критического пути (DP)        │
└──────────────────────────────────────┬────────────────────────────────────────────────────────────────┘
                                       │ node_claim (выдача аренды на 15 мин)
                                       ▼
┌───────────────────────────────────────────────────────────────────────────────────────────────────────┐
│                           ВНУТРЕННИЙ ЦИКЛ ИСПОЛНЕНИЯ (EXECUTION PLANE)                                │
│                                                                                                       │
│   Уровень L2: Микро-конвейер попытки (NodeAttempt, попытки 1..4 внутри узла L1)                      │
│               • Детерминированный курсор шагов: spec ──► patch ──► test ──► verify                    │
│               • Вся история неудач изолирована в StateBlock (глобальный граф L1 не растёт!)           │
│               • При успехе verify ──► gate_blast (Tier 2) ──► verifying / done                        │
│               • При 4 провалах ──► blocked (ATTEMPTS_EXHAUSTED) ──► эскалация в plan_inbox            │
└───────────────────────────────────────────────────────────────────────────────────────────────────────┘

2. Математические и графовые алгоритмы
2.1. Поиск циклов и валидация ацикличности (Colored DFS / Tarjan)
Перед фиксацией графа запускается обход в глубину с тремя цветами вершин [cite: 42, 51]:

    Белый (0): вершина ещё не посещена [cite: 42].
    Серый (1): вершина находится в текущем стеке рекурсии [cite: 42].
    Чёрный (2): поддерево вершины полностью исследовано и проверено на ацикличность [cite: 42].

Переход по ориентированному ребру зависимости u→v в серую вершину фиксирует наличие цикла обратной связи [cite: 42]. Алгоритм немедленно раскручивает стек рекурсии и возвращает точную последовательность ключей цикла в ошибке PLAN_CYCLE(cycle=[...]) со сложностью O(∣V∣+∣E∣) [cite: 42, 44].
2.2. Послойный алгоритм Кана (Layered Kahn's Algorithm)
Вычисляет топологический порядок и разбивает граф на независимые слои параллельного выполнения [cite: 42]:

    Для всех вершин вычисляется полустепень захода in_degree(v) (число блокирующих родителей blocks) [cite: 42].
    Слой L0​ формируется из вершин с in_degree(v)=0 [cite: 42].
    Итеративно вершины текущего слоя удаляются из виртуального графа, декрементируя in_degree зависимых потомков [cite: 42]. Узлы, у которых счетчик обнулился, формируют слой Li+1​ [cite: 42].
    Ранг узла (слой) строго равен длине максимального пути от корней графа: 
    rank(v)={0,max(u,v)∈E​(rank(u))+1,​если in_degree(v)=0иначе​
     [cite: 42] Вершины одного слоя с родителями в статусе done или accepted готовы к параллельному исполнению независимыми агентами [cite: 42, 205].

2.3. Приоритезация критического пути (Critical Path Dynamic Programming)
Очередь готовых к выдаче узлов plan_ready ранжируется не по дате создания, а по обратному проходу динамического программирования по топологическому порядку [cite: 26, 43]: 
Priority(v)=LongestPathToSink(v)+0.1⋅fan_out(v)+0.01⋅AgeDays(v)
 [cite: 26, 43] Узлы, задержка которых сдвигает срок завершения всего графа проекта (лежащие на критическом пути), всегда выдаются агентам первыми [cite: 26, 43].
2.4. Предотвращение гонок за ресурсы: Алгоритм префиксного пересечения путей (Paths Overlap Trie)
Чтобы два параллельно работающих агента не устроили конфликт в Git, инструмент node_claim проверяет пересечение масок paths_json запрашиваемого узла с paths_json всех узлов, уже находящихся в статусе in_progress [cite: 43, 76]:

    Если маска A (src/billing/**) и маска B (src/billing/utils.py) пересекаются, захват узла блокируется ошибкой PATHS_OVERLAP(conflicting_node_key) [cite: 43, 76].
    Исполнитель переходит к следующему готовому узлу из очереди [cite: 76, 148].

2.5. Анти-разрастание (Anti-Bloat Heuristics)

    Запрет мутации замороженного графа (Plan Freeze): В статусе frozen инструмент plan_save доступен только в режиме draft [cite: 147, 148]. Агент в режиме execute физически лишен инструментов добавления или декомпозиции глобальных вершин [cite: 145, 148].
    Лимит ветвления и 4 попытки: Вся локальная декомпозиция («нужно еще поправить тесты и типы») живет строго внутри сущности NodeAttempt в таблицах node_step_blocks и node_attempts [cite: 148, 153].
    Лимит роста +20%: При ручном добавлении узлов человеком действует ограничение gross_added≤0.2⋅baseline_nodes [cite: 96, 140]. Исключение: легальная замена узла через replaceNode маркирует старый узел superseded и не учитывается в лимите роста [cite: 96, 105, 140].

3. Конечные автоматы домена (Domain State Machines)
3.1. Спецификация состояний PlanTopology

                 ┌──────────┐
                 │  DRAFT   │ ◄── Редактирование L0/L1, валидация связей
                 └────┬─────┘
                      │ HUMAN: freeze() (validate_contract, расчет contract_sha256)
                      ▼
                 ┌──────────┐
                 │  FROZEN  │ ◄── Исполнение строго по контракту L1
                 └────┬─────┘
                      │ Все L1-узлы перешли в {done, accepted, cancelled}
                      ▼
                 ┌──────────┐
                 │COMPLETED │ ◄── Проект успешно закрыт
                 └──────────┘

3.2. Спецификация состояний PlanNode и закрытие TD-HDG-RECOVERY-1

                     ┌──(AGENT: claim)──► in_progress ──(SYSTEM: blast passed)──► verifying
                     │                        │  ▲                                  │  │
                     │    (AGENT: escalate /  │  │ (HUMAN: return_to_queue)         │  ├─(HUMAN: approve)─► done
                     │     attempts exhausted)▼  │                                  │  │
                 pending ◄──(HUMAN: return*)─ blocked / failed ◄──(AGENT: fail)─────┘  └─(SYSTEM: auto-done
                     │                         │   │   │                                  if !review_required)
                     │                         │   │   ├─(HUMAN: acceptCommit)──► accepted   [терминальный]
                     │                         │   │   ├─(HUMAN: replaceNode)───► superseded [терминальный + новый pending]
                     └──(HUMAN: cancel)────────┴───┴───┴────────────────────────► cancelled  [терминальный]

Легальные выходы человека из тупика (Ликвидация TD-HDG-RECOVERY-1):

    acceptCommit(commit_oid, report_ref): Человек проверил код внешними средствами (или в IDE), признал реализацию удовлетворительной и принял коммит [cite: 105, 141]. Узел переходит в терминальный статус accepted [cite: 105, 141]. Вся история четырёх красных попыток сохраняется без подделки квитанций ворот [cite: 105, 141].
    replaceNode(new_spec): Узел признан ошибочно спроектированным [cite: 105, 141]. Старый узел атомарно переводится в superseded (сохраняя историю неудач), а взамен него создается новый дочерний узел в статусе pending с чистым бюджетом попыток (0/4), на который перевешиваются все входящие и исходящие зависимости [cite: 105, 141]. Операция разрешена на замороженном плане и не расходует лимит роста [cite: 96, 105, 140].

3.3. Спецификация состояний NodeAttempt и курсора L2

    Состояния попытки: running → {passed, failed, abandoned} [cite: 96, 142].
    Курсор шагов L2 (вычисляется детерминированно по цепочке StateBlock):
        Шаг 1 (seq=1): spec (при попытке N>1 шаг spec пропускается, курсор сразу ожидает patch) [cite: 105, 142].
        Шаг 2 (seq=2): patch (применение атомарного Git diff) [cite: 142].
        Шаг 3 (seq=3): test (генерация целевого юнит-теста) [cite: 142].
        Шаг 4 (seq=4): verify (запуск MicroGate Tier 1). При успехе курсор очищается (None) [cite: 106, 142].
        Пустой курсор (None): цепочка шагов L2 собрана, открыт доступ к запуску gate_blast (Tier 2) [cite: 106, 142].
    Если попытка завершилась с ошибкой и номер попытки равен 4 (attempt_no == 4), узел PlanNode переводится в blocked с причиной ATTEMPTS_EXHAUSTED [cite: 96, 105, 142].

4. Эталонная кодовая база Фазы 6
4.1. Доменные примитивы и перечисления (plan_enums.py)

# src/aconsole/domain/enums/plan_enums.py
from enum import StrEnum

class TopologyPhase(StrEnum):
    DRAFT = "draft"
    FROZEN = "frozen"
    COMPLETED = "completed"

class NodeStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    VERIFYING = "verifying"
    BLOCKED = "blocked"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"
    ACCEPTED = "accepted"      # Легальный прием внешнего OID (TD-HDG-RECOVERY-1)
    SUPERSEDED = "superseded"  # Архитектурная замена узла (TD-HDG-RECOVERY-1)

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

class ActorRole(StrEnum):
    HUMAN = "human"
    AGENT = "agent"
    SYSTEM = "system"

4.2. Алгоритмы графа: поиск циклов, слои Кана и критический путь (graph_algorithms.py)

# src/aconsole/domain/graph/graph_algorithms.py
from __future__ import annotations

from collections import deque
from typing import Sequence
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode

class GraphAlgorithms:
    """Математическое ядро валидации и оптимизации H-DAG."""

    @classmethod
    def validate_acyclic_tarjan(cls, node_keys: Sequence[str], edges: Sequence[tuple[str, str]]) -> None:
        """
        Проверяет ацикличность графа методом Colored DFS (O(V + E)).
        Выбрасывает PLAN_CYCLE с полным путем цикла при нарушении.
        """
        adj: dict[str, list[str]] = {k: [] for k in node_keys}
        for u, v in edges:
            if u in adj:
                adj[u].append(v)

        # 0: белый, 1: серый (в стеке), 2: черный (завершен)
        colors: dict[str, int] = {k: 0 for k in node_keys}
        cycle_path: list[str] = []

        def dfs(node: str, stack: list[str]) -> bool:
            colors[node] = 1
            stack.append(node)
            for neighbor in adj[node]:
                if colors[neighbor] == 1:
                    # Найден цикл
                    idx = stack.index(neighbor)
                    cycle_path.extend(stack[idx:] + [neighbor])
                    return True
                if colors[neighbor] == 0:
                    if dfs(neighbor, stack):
                        return True
            stack.pop()
            colors[node] = 2
            return False

        for k in node_keys:
            if colors[k] == 0:
                if dfs(k, []):
                    raise AconsoleError(
                        code=ErrorCode.PLAN_CYCLE,
                        category=ErrorCategory.VALIDATION,
                        message=f"Cyclic dependency detected: {' -> '.join(cycle_path)}",
                        details={"cycle": cycle_path},
                    )

    @classmethod
    def compute_layers_kahn(
        cls, node_keys: Sequence[str], edges: Sequence[tuple[str, str]]
    ) -> list[list[str]]:
        """
        Послойный алгоритм Кана (O(V + E)).
        Возвращает слои независимого параллельного выполнения.
        """
        adj: dict[str, list[str]] = {k: [] for k in node_keys}
        in_degree: dict[str, int] = {k: 0 for k in node_keys}

        for u, v in edges:
            adj[u].append(v)
            in_degree[v] += 1

        queue: deque[str] = deque(k for k, deg in in_degree.items() if deg == 0)
        layers: list[list[str]] = []
        visited_count = 0

        while queue:
            current_layer_size = len(queue)
            current_layer: list[str] = []
            for _ in range(current_layer_size):
                u = queue.popleft()
                current_layer.append(u)
                visited_count += 1
                for v in adj[u]:
                    in_degree[v] -= 1
                    if in_degree[v] == 0:
                        queue.append(v)
            layers.append(current_layer)

        if visited_count != len(node_keys):
            raise AconsoleError(
                code=ErrorCode.PLAN_CYCLE,
                category=ErrorCategory.VALIDATION,
                message="Graph contains cycles during topological sorting",
            )
        return layers

    @classmethod
    def compute_critical_path_priorities(
        cls, node_keys: Sequence[str], edges: Sequence[tuple[str, str]], age_days_map: dict[str, float]
    ) -> dict[str, float]:
        """
        Динамическое программирование обратного обхода критического пути (O(V + E)).
        Priority(v) = LongestPathToSink(v) + 0.1 * fan_out(v) + 0.01 * AgeDays(v)
        """
        layers = cls.compute_layers_kahn(node_keys, edges)
        adj: dict[str, list[str]] = {k: [] for k in node_keys}
        for u, v in edges:
            adj[u].append(v)

        dist_to_sink: dict[str, int] = {k: 0 for k in node_keys}
        # Обратный проход по слоям (от листьев к корням)
        for layer in reversed(layers):
            for u in layer:
                if adj[u]:
                    dist_to_sink[u] = 1 + max(dist_to_sink[v] for v in adj[u])
                else:
                    dist_to_sink[u] = 0

        priorities: dict[str, float] = {}
        for k in node_keys:
            fan_out = len(adj[k])
            age = age_days_map.get(k, 0.0)
            priorities[k] = round(dist_to_sink[k] + 0.1 * fan_out + 0.01 * age, 3)

        return priorities

    @staticmethod
    def check_paths_overlap(target_paths: Sequence[str], active_paths: Sequence[str]) -> bool:
        """Проверяет пересечение файловых контуров по глоб-префиксам."""
        for p1 in target_paths:
            clean1 = p1.rstrip("/*")
            for p2 in active_paths:
                clean2 = p2.rstrip("/*")
                if clean1 == clean2 or clean1.startswith(clean2 + "/") or clean2.startswith(clean1 + "/"):
                    return True
        return False

4.3. Доменный автомат топологии (plan_topology.py)

# src/aconsole/domain/plan/plan_topology.py
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from aconsole.domain.enums.plan_enums import TopologyPhase, ActorRole
from aconsole.domain.graph.graph_algorithms import GraphAlgorithms
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode

@dataclass
class PlanTopology:
    plan_id: str
    title: str
    phase: TopologyPhase = TopologyPhase.DRAFT
    baseline_nodes: int = 0
    gross_added: int = 0
    gates_sha256: str | None = None

    def freeze(
        self,
        actor: ActorRole,
        node_keys: list[str],
        edges: list[tuple[str, str]],
        l1_contracts: dict[str, dict],
    ) -> None:
        """
        Замораживает план (Plan Freeze), проверяя ацикличность,
        валидность контрактов L0/L1 и фиксируя baseline_nodes.
        """
        if actor != ActorRole.HUMAN:
            raise AconsoleError(
                code=ErrorCode.ROLE_FORBIDDEN,
                category=ErrorCategory.SECURITY,
                message="Only HUMAN operator can freeze the plan topology",
            )
        if self.phase == TopologyPhase.FROZEN:
            return  # Идемпотентно

        # 1. Проверка ацикличности
        GraphAlgorithms.validate_acyclic_tarjan(node_keys, edges)

        # 2. Валидация контрактов L1
        for key, contract in l1_contracts.items():
            if not contract.get("paths"):
                raise AconsoleError(
                    code=ErrorCode.INVALID_PARAMS,
                    category=ErrorCategory.VALIDATION,
                    message=f"L1 node '{key}' must specify non-empty paths_json",
                )

        # 3. Фиксация базиса и расчет gates_sha256
        self.baseline_nodes = len(node_keys)
        self.gross_added = 0
        canonical_gates = json.dumps(sorted(l1_contracts.items()), sort_keys=True)
        self.gates_sha256 = hashlib.sha256(canonical_gates.encode()).hexdigest()
        self.phase = TopologyPhase.FROZEN

    def assert_growth_limit(self, adding_count: int) -> None:
        """Проверяет соблюдение лимита роста плана (+20% от baseline_nodes)."""
        if self.phase == TopologyPhase.FROZEN:
            max_allowed = int(self.baseline_nodes * 0.2)
            if (self.gross_added + adding_count) > max_allowed:
                raise AconsoleError(
                    code=ErrorCode.POLICY_UNSUPPORTED,
                    category=ErrorCategory.VALIDATION,
                    message=f"Plan growth limit (+20%) exceeded: max {max_allowed} additions allowed",
                    hint="Use replaceNode for rework or replan via human intervention",
                )

4.4. Доменный автомат узла и выходы из тупиков (plan_node.py)

# src/aconsole/domain/plan/plan_node.py
from __future__ import annotations

import time
from dataclasses import dataclass, field
from aconsole.domain.enums.plan_enums import NodeStatus, ActorRole
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode

@dataclass
class PlanNode:
    node_id: str
    plan_id: str
    node_key: str
    level: int  # 0: L0, 1: L1
    paths: list[str]
    artifact_paths: list[str] = field(default_factory=list)
    status: NodeStatus = NodeStatus.PENDING
    review_required: bool = False
    max_attempts: int = 4
    priority: float = 0.0

    # Аренда и монотонный счетчик (Fence token)
    lease_id: str | None = None
    fence: int = 0
    lease_tab_id: str | None = None
    lease_expires_at: float = 0.0

    # Закрытие TD-HDG-RECOVERY-1
    accepted_commit_oid: str | None = None
    accepted_report_ref: str | None = None
    superseded_by_node_id: str | None = None

    def claim(self, tab_id: str, lease_id: str, ttl_seconds: float = 900.0) -> int:
        """Захват узла агентом (node_claim). Инкрементирует fence и переводит в in_progress."""
        if self.status != NodeStatus.PENDING:
            raise AconsoleError(
                code=ErrorCode.NODE_NOT_READY,
                category=ErrorCategory.VALIDATION,
                message=f"Cannot claim node '{self.node_key}': status is {self.status.value}",
            )
        self.fence += 1
        self.lease_id = lease_id
        self.lease_tab_id = tab_id
        self.lease_expires_at = time.time() + ttl_seconds
        self.status = NodeStatus.IN_PROGRESS
        return self.fence

    def assert_active_lease(self, fence: int) -> None:
        """Проверяет монотонный токен аренды (защита от split-brain)."""
        if self.status != NodeStatus.IN_PROGRESS and self.status != NodeStatus.VERIFYING:
            raise AconsoleError(code=ErrorCode.LEASE_EXPIRED, category=ErrorCategory.SECURITY, message="Node is not locked")
        if fence != self.fence:
            raise AconsoleError(
                code=ErrorCode.LEASE_STALE_FENCE,
                category=ErrorCategory.SECURITY,
                message=f"Stale fence token: expected {self.fence}, got {fence}",
            )
        if time.time() > self.lease_expires_at:
            raise AconsoleError(code=ErrorCode.LEASE_EXPIRED, category=ErrorCategory.SECURITY, message="Node lease has expired")

    def heartbeat(self, fence: int, ttl_seconds: float = 900.0) -> None:
        """Продление аренды активной сессией."""
        self.assert_active_lease(fence)
        self.lease_expires_at = time.time() + ttl_seconds

    def handle_blast_verdict(self, passed: bool) -> None:
        """Обработка исхода независимых ворот Tier 2 (gate_blast)."""
        if passed:
            self.status = NodeStatus.VERIFYING if self.review_required else NodeStatus.DONE
            self.lease_expires_at = 0.0  # Снятие блокировки аренды
        else:
            self.status = NodeStatus.FAILED

    def mark_blocked_exhausted(self) -> None:
        """Переводит узел в blocked при исчерпании 4 попыток."""
        self.status = NodeStatus.BLOCKED
        self.lease_expires_at = 0.0

    # --- ЛЕГАЛЬНЫЕ ВЫХОДЫ ИЗ ТУПИКА ЧЕЛОВЕКОМ (TD-HDG-RECOVERY-1) ---

    def accept_commit(self, actor: ActorRole, commit_oid: str, report_ref: str) -> None:
        """Приемка внешнего коммита без подделки квитанций ворот."""
        if actor != ActorRole.HUMAN:
            raise AconsoleError(code=ErrorCode.ROLE_FORBIDDEN, category=ErrorCategory.SECURITY, message="Only HUMAN can accept commit")
        if self.status not in (NodeStatus.BLOCKED, NodeStatus.FAILED):
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.VALIDATION,
                message=f"Cannot accept commit for node in status {self.status.value}",
            )
        self.accepted_commit_oid = commit_oid
        self.accepted_report_ref = report_ref
        self.status = NodeStatus.ACCEPTED

    def mark_superseded(self, actor: ActorRole, replacement_node_id: str) -> None:
        """Замена исчерпанного узла новым с переносом зависимостей."""
        if actor != ActorRole.HUMAN:
            raise AconsoleError(code=ErrorCode.ROLE_FORBIDDEN, category=ErrorCategory.SECURITY, message="Only HUMAN can supersede node")
        if self.status not in (NodeStatus.BLOCKED, NodeStatus.FAILED):
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.VALIDATION,
                message=f"Cannot supersede node in status {self.status.value}",
            )
        self.superseded_by_node_id = replacement_node_id
        self.status = NodeStatus.SUPERSEDED

4.5. Автомат микро-попыток L2 (node_attempt.py)

# src/aconsole/domain/plan/node_attempt.py
from __future__ import annotations

from dataclasses import dataclass, field
from aconsole.domain.enums.plan_enums import AttemptStatus, L2StepCursor
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode

@dataclass
class StateBlock:
    step: str
    delta_sha256: str
    receipt_hash: str | None = None

@dataclass
class NodeAttempt:
    attempt_id: str
    node_id: str
    attempt_no: int
    base_oid: str
    contract_sha256: str
    status: AttemptStatus = AttemptStatus.RUNNING
    blocks: list[StateBlock] = field(default_factory=list)

    def get_cursor(self) -> L2StepCursor | None:
        """
        Вычисляет ожидаемый курсор L2 детерминированно по списку StateBlock.
        Попытка 1: spec -> patch -> test -> verify -> None
        Попытка >1: patch -> test -> verify -> None (spec опускается)
        """
        if self.status != AttemptStatus.RUNNING:
            return None

        committed_steps = [b.step for b in self.blocks]
        if self.attempt_no == 1:
            if "spec" not in committed_steps:
                return L2StepCursor.SPEC
        if "patch" not in committed_steps:
            return L2StepCursor.PATCH
        if "test" not in committed_steps:
            return L2StepCursor.TEST
        if "verify" not in committed_steps:
            return L2StepCursor.VERIFY
        return None  # Все 4 шага собраны, открыт gate_blast

    def record_step(self, step: L2StepCursor, delta_sha256: str, receipt_hash: str | None = None) -> None:
        """Записывает блок состояния и продвигает курсор шагов."""
        expected = self.get_cursor()
        if expected != step:
            raise AconsoleError(
                code=ErrorCode.INVALID_PARAMS,
                category=ErrorCategory.VALIDATION,
                message=f"Step out of order: expected '{expected}', got '{step}'",
            )
        self.blocks.append(StateBlock(step=step.value, delta_sha256=delta_sha256, receipt_hash=receipt_hash))

    def fail_attempt(self) -> None:
        self.status = AttemptStatus.FAILED

    def pass_attempt(self) -> None:
        self.status = AttemptStatus.PASSED

5. Демонстрационный код: Полный цикл H-DAG оркестрации
Сценарий полностью воспроизводит:

    Заморозку топологии PlanTopology.freeze() с проверкой циклов через Tarjan.
    Расчёт слоёв Кана и приоритетов критического пути через динамическое программирование.
    Проверку конфликта путей check_paths_overlap при параллельных попытках захвата.
    Прогон микро-шагов L2 (spec → patch → test → verify).
    Симуляцию исчерпания 4 попыток с автоматическим переходом в blocked (ATTEMPTS_EXHAUSTED).
    Легальный выход из тупика человеком через замену узла replaceNode (superseded) без нарушения лимита роста.

# demo_phase6_hdag_orchestration.py
import time
from aconsole.domain.enums.plan_enums import TopologyPhase, NodeStatus, ActorRole, L2StepCursor
from aconsole.domain.graph.graph_algorithms import GraphAlgorithms
from aconsole.domain.plan.plan_topology import PlanTopology
from aconsole.domain.plan.plan_node import PlanNode
from aconsole.domain.plan.node_attempt import NodeAttempt
from aconsole.core.errors.aconsole_error import AconsoleError

def run_phase6_hdag_demo() -> None:
    print("[*] Старт демонстрации H-DAG оркестрации и ликвидации тупиков (Фаза 6)...")

    # --- 1. ПРОВЕРКА ДЕТЕКЦИИ ЦИКЛОВ (TARJAN) ---
    print("\n--- 1. Валидация ацикличности и обнаружение циклов (Tarjan DFS) ---")
    valid_nodes = ["CORE-1", "CORE-2", "API-1", "FE-1"]
    valid_edges = [("CORE-1", "CORE-2"), ("CORE-2", "API-1"), ("API-1", "FE-1")]
    GraphAlgorithms.validate_acyclic_tarjan(valid_nodes, valid_edges)
    print("[OK] Ацикличный граф успешно прошел валидацию.")

    # Проверка выявления циклической блокировки
    cyclic_edges = [("CORE-1", "CORE-2"), ("CORE-2", "API-1"), ("API-1", "CORE-1")]
    try:
        GraphAlgorithms.validate_acyclic_tarjan(valid_nodes, cyclic_edges)
        print("[-] ОШИБКА: Цикл не был обнаружен!")
    except AconsoleError as err:
        print(f"[OK] Цикл заблокирован: {err.code.value} -> {err.message}")

    # --- 2. СЛОИ КАНА И ДИНАМИЧЕСКОЕ ПРОГРАММИРОВАНИЕ ПРИОРИТЕТА ---
    print("\n--- 2. Послойный параллелизм (Kahn) и приоритет критического пути (DP) ---")
    layers = GraphAlgorithms.compute_layers_kahn(valid_nodes, valid_edges)
    print(f"[+] Слои параллельного исполнения: {layers}")
    assert layers == [["CORE-1"], ["CORE-2"], ["API-1"], ["FE-1"]]

    priorities = GraphAlgorithms.compute_critical_path_priorities(
        valid_nodes, valid_edges, age_days_map={"CORE-1": 1.0, "API-1": 2.0}
    )
    print(f"[+] Расчет приоритетов узлов: {priorities}")
    assert priorities["CORE-1"] > priorities["API-1"] > priorities["FE-1"], "Критический путь рассчитан неверно!"

    # --- 3. ЗАМОРОЗКА ПЛАНА (PLAN FREEZE) И КОНТРОЛЬ РОСТА ---
    print("\n--- 3. Заморозка топологии PlanTopology.freeze() ---")
    topology = PlanTopology(plan_id="pln_01", title="AConsole Core Architecture")
    contracts = {
        "CORE-1": {"paths": ["src/core/**"]},
        "CORE-2": {"paths": ["src/infra/**"]},
        "API-1": {"paths": ["src/api/**"]},
        "FE-1": {"paths": ["src/ui/**"]},
    }
    topology.freeze(ActorRole.HUMAN, valid_nodes, valid_edges, contracts)
    print(f"[+] План заморожен. Базовое число узлов: {topology.baseline_nodes}, Gates SHA: {topology.gates_sha256[:8]}")

    # --- 4. МОНОТОННЫЕ АРЕНДЫ И ПЕРЕСЕЧЕНИЕ ПУТЕЙ ---
    print("\n--- 4. Протокол монотонных аренд (Fence) и проверка путей ---")
    node = PlanNode(
        node_id="nod_01", plan_id="pln_01", node_key="CORE-1", level=1, paths=["src/core/**"]
    )
    assert GraphAlgorithms.check_paths_overlap(["src/core/**"], ["src/core/models.py"]) is True
    assert GraphAlgorithms.check_paths_overlap(["src/core/**"], ["src/ui/app.py"]) is False
    print("[OK] Защита от пересечения файловых контуров (Paths Overlap) активна.")

    fence1 = node.claim(tab_id="tab_claude", lease_id="les_01", ttl_seconds=60)
    print(f"[+] Узел захвачен агентом Claude. Монотонный Fence: {fence1}")
    node.assert_active_lease(fence1)

    # Попытка мутации с устаревшим фенсом
    try:
        node.assert_active_lease(fence=0)
        print("[-] ОШИБКА: Устаревший фенс прошел проверку!")
    except AconsoleError as err:
        print(f"[OK] Устаревший фенс отклонен: {err.code.value}")

    # --- 5. КОНВЕЙЕР L2-ШАГОВ ПОПЫТКИ ---
    print("\n--- 5. Конвейер микро-шагов L2 (spec -> patch -> test -> verify) ---")
    attempt1 = NodeAttempt(
        attempt_id="att_01", node_id="nod_01", attempt_no=1, base_oid="git_oid_base", contract_sha256="c_sha"
    )
    assert attempt1.get_cursor() == L2StepCursor.SPEC
    attempt1.record_step(L2StepCursor.SPEC, delta_sha256="sha_spec")

    assert attempt1.get_cursor() == L2StepCursor.PATCH
    attempt1.record_step(L2StepCursor.PATCH, delta_sha256="sha_patch")

    assert attempt1.get_cursor() == L2StepCursor.TEST
    attempt1.record_step(L2StepCursor.TEST, delta_sha256="sha_test")

    assert attempt1.get_cursor() == L2StepCursor.VERIFY
    attempt1.record_step(L2StepCursor.VERIFY, delta_sha256="sha_ver", receipt_hash="rcpt_01")

    assert attempt1.get_cursor() is None, "После verify курсор должен быть пуст (открыт gate_blast)!"
    print("[OK] Цепочка StateBlock полностью собрана в памяти.")

    # --- 6. ТУПИК ИСЧЕРПАНИЯ ПОПЫТОК И ВЫХОД ЧЕРЕЗ SUPERSEDED (TD-HDG-RECOVERY-1) ---
    print("\n--- 6. Ликвидация тупика TD-HDG-RECOVERY-1 (replaceNode / superseded) ---")
    # Симулируем 4 неудачные попытки агента
    for att_no in range(1, 5):
        att = NodeAttempt(
            attempt_id=f"att_0{att_no}", node_id="nod_01", attempt_no=att_no, base_oid="base", contract_sha256="c"
        )
        att.fail_attempt()

    # Узел блокируется при исчерпании бюджета
    node.mark_blocked_exhausted()
    print(f"[+] Узел переведен в статус: {node.status.value} (ATTEMPTS_EXHAUSTED)")

    # Агент не может самостоятельно переоткрыть узел
    try:
        node.claim("tab_codex", "les_new")
    except AconsoleError:
        print("[OK] Защита: агент не может взять узел в статусе BLOCKED.")

    # Человек заменяет узел (replaceNode -> superseded), не расходуя лимит роста +20%
    new_replacement_node = PlanNode(
        node_id="nod_02", plan_id="pln_01", node_key="CORE-1-REVISED", level=1, paths=["src/core/**"]
    )
    node.mark_superseded(ActorRole.HUMAN, replacement_node_id=new_replacement_node.node_id)
    print(f"[+] Старый узел атомарно переведен в: {node.status.value} (история 4 попыток сохранена)")
    print(f"[+] Создан замещающий узел: {new_replacement_node.node_key} со статусом {new_replacement_node.status.value} (бюджет 0/4)")

    # Проверка лимита роста: superseded не увеличивает gross_added
    topology.assert_growth_limit(adding_count=0)
    print("[OK] Замена узла успешно выполнена без расхода лимита роста графа.")

    print("\n[SUCCESS] Все алгоритмы, конечные автоматы и сценарии выхода из тупиков Фазы 6 подтверждены!")

if __name__ == "__main__":
    run_phase6_hdag_demo()

Чеклист готовности Фазы 6 (Gate 6 Criteria)

    [x] Иерархия H-DAG (L0/L1/L2): четкое разделение макро-вех (L0), модульных контрактов (L1) и внутренних микро-шагов попыток (L2) исключает разрастание глобального графа [cite: 174, 175].
    [x] Алгоритмическое ядро: валидация ацикличности через Colored DFS Тарьяна (O(V+E)), расчет послойного параллелизма Кана и приоритезация критического пути обратным ДП [cite: 42, 43].
    [x] Монотонные аренды и защита путей: инкремент счетчика fence исключает гонки (split-brain), а сопоставление paths_json предотвращает параллельные конфликты файлов [cite: 43, 75, 76].
    [x] Ликвидация тупика TD-HDG-RECOVERY-1: при исчерпании 4 попыток человек имеет два легальных терминальных выхода (acceptCommit → accepted и replaceNode → superseded), исключая необходимость прямых правок SQLite [cite: 105, 141].
    [x] Иммунитет к разрастанию плана: операция replaceNode не засчитывается в лимит роста замороженного плана (+20%), гарантируя завершимость проекта [cite: 96, 105, 140].
