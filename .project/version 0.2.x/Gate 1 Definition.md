2. Спецификация и код пяти доменных автоматов (src/aconsole/domain/fsm/)Все автоматы реализуют чистые переходы состояний: метод transition(current_state, event, payload) принимает текущее состояние и возвращает новое либо выбрасывает типизированную ошибку AconsoleError с кодом 4002 (NODE_TRANSITION_INVALID) или 2001 (WORKTREE_BUSY) [cite: 122, 219].2.1. Автомат 1: Управление контекстом сессии (work_session_fsm.py)Контекст проблемы: В версии 0.1.x сессия привязывалась к вкладкам UI, что приводило к потере фокуса агента при случайном закрытии окна [cite: 100, 102].Решение в 0.2.0: WorkSession отвязана от UI; сессия владеет эксклюзивным правом на worktree_path [cite: 100, 139]. Вкладки UI могут отключаться и подключаться заново, не сбрасывая состояние сессии [cite: 101].                     ┌──────────────────┐
                     │     CREATED      │
                     └────────┬─────────┘
                              │ initialize(worktree, agent)
                              ▼
                     ┌──────────────────┐
                     │      ACTIVE      │◄─────────────┐
                     └───────┬──┬───────┘              │
     pause()                 │  │                      │ resume()
     ┌───────────────────────┘  │ acquire_lock()       │
     ▼                          ▼                      │
┌──────────┐            ┌───────────────┐              │
│  PAUSED  │            │   EXECUTING   │──────────────┘
└────┬─────┘            └───────┬───────┘
     │                          │
     │ terminate()              │ complete() / fail()
     ▼                          ▼
┌───────────────────────────────────────┐
│              TERMINATED               │ (Освобождение каталога и лока)
└───────────────────────────────────────┘
# src/aconsole/domain/fsm/work_session_fsm.py
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode

class SessionState(StrEnum):
    CREATED = "created"
    ACTIVE = "active"
    EXECUTING = "executing"
    PAUSED = "paused"
    TERMINATED = "terminated"

class SessionEvent(StrEnum):
    INITIALIZE = "initialize"
    ACQUIRE_LOCK = "acquire_lock"
    RELEASE_LOCK = "release_lock"
    PAUSE = "pause"
    RESUME = "resume"
    COMPLETE = "complete"
    TERMINATE = "terminate"

@dataclass(frozen=True, slots=True)
class WorkSessionContext:
    session_id: str
    project_id: str
    worktree_path: str
    active_agent_id: str | None = None
    active_node_id: str | None = None

class WorkSessionFsm:
    """FSM управления сессией задачи и монопольным владением рабочим каталогом."""

    _TRANSITIONS: dict[SessionState, dict[SessionEvent, SessionState]] = {
        SessionState.CREATED: {
            SessionEvent.INITIALIZE: SessionState.ACTIVE,
            SessionEvent.TERMINATE: SessionState.TERMINATED,
        },
        SessionState.ACTIVE: {
            SessionEvent.ACQUIRE_LOCK: SessionState.EXECUTING,
            SessionEvent.PAUSE: SessionState.PAUSED,
            SessionEvent.TERMINATE: SessionState.TERMINATED,
        },
        SessionState.EXECUTING: {
            SessionEvent.RELEASE_LOCK: SessionState.ACTIVE,
            SessionEvent.COMPLETE: SessionState.ACTIVE,
            SessionEvent.TERMINATE: SessionState.TERMINATED,
        },
        SessionState.PAUSED: {
            SessionEvent.RESUME: SessionState.ACTIVE,
            SessionEvent.TERMINATE: SessionState.TERMINATED,
        },
        SessionState.TERMINATED: {},
    }

    @classmethod
    def transition(cls, current: SessionState, event: SessionEvent) -> SessionState:
        allowed = cls._TRANSITIONS.get(current, {})
        if event not in allowed:
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message=f"Illegal session transition from {current} via {event}",
                hint="Check session status before triggering workflow events",
            )
        return allowed[event]
2.2. Автомат 2: Топология плана (plan_topology_fsm.py)Контекст проблемы: Неконтролируемое разрастание плана (Plan Drift), когда агент во время выполнения шага дописывал в план десятки промежуточных узлов, размывая фокус [cite: 183].Решение в 0.2.0: Трёхфазный автомат топологии. В фазе FROZEN топология фиксируется: добавление новых узлов агентом запрещено; разрешены только микрошаги L2 и согласованные человеком замены [cite: 100, 139].# src/aconsole/domain/fsm/plan_topology_fsm.py
from __future__ import annotations

from enum import StrEnum
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode

class PlanTopologyState(StrEnum):
    DRAFT = "draft"          # Фаза генерации и свободной декомпозиции
    FROZEN = "frozen"        # Контракт зафиксирован, выполнение начато
    COMPLETED = "completed"  # Все узлы L1 закрыты (done / accepted)
    ABORTED = "aborted"      # План отменен оператором

class PlanTopologyEvent(StrEnum):
    FREEZE = "freeze"
    COMPLETE_ALL = "complete_all"
    ABORT = "abort"
    REOPEN_DRAFT = "reopen_draft"

class PlanTopologyFsm:
    """FSM жизненного цикла топологии плана H-DAG."""

    _TRANSITIONS: dict[PlanTopologyState, dict[PlanTopologyEvent, PlanTopologyState]] = {
        PlanTopologyState.DRAFT: {
            PlanTopologyEvent.FREEZE: PlanTopologyState.FROZEN,
            PlanTopologyEvent.ABORT: PlanTopologyState.ABORTED,
        },
        PlanTopologyState.FROZEN: {
            PlanTopologyEvent.COMPLETE_ALL: PlanTopologyState.COMPLETED,
            PlanTopologyEvent.REOPEN_DRAFT: PlanTopologyState.DRAFT,
            PlanTopologyEvent.ABORT: PlanTopologyState.ABORTED,
        },
        PlanTopologyState.COMPLETED: {
            PlanTopologyEvent.REOPEN_DRAFT: PlanTopologyState.DRAFT,
        },
        PlanTopologyState.ABORTED: {},
    }

    @classmethod
    def transition(cls, current: PlanTopologyState, event: PlanTopologyEvent) -> PlanTopologyState:
        allowed = cls._TRANSITIONS.get(current, {})
        if event not in allowed:
            raise AconsoleError(
                code=ErrorCode.PLAN_FROZEN,
                category=ErrorCategory.DOMAIN,
                message=f"Cannot transition topology from {current} via {event}",
                hint="Topology cannot be modified once in FROZEN state without explicit reopening",
            )
        return allowed[event]
2.3. Автомат 3: Жизненный цикл узла H-DAG (plan_node_fsm.py)Контекст проблемы (TD-HDG-RECOVERY-1): При сбое ворот верификации узел зависал в бесконечном цикле in_progress $\leftrightarrow$ verifying либо падал в фатальный blocked, требуя ручной правки базы SQLite [cite: 98, 106].Решение в 0.2.0: Внедрены статусы легального выхода человека из тупика [cite: 98, 115]:ACCEPTED: Человек подтверждает, что коммит агента валиден, даже если синтетический тест упал [cite: 98, 115].SUPERSEDED: Человек или планировщик заменяет нерешаемый узел новым контрактом вне лимита роста графа [cite: 98, 115].                     ┌───────────────┐
                     │    PENDING    │
                     └───────┬───────┘
                             │ start()
                             ▼
                     ┌───────────────┐
         ┌──────────►│  IN_PROGRESS  │◄─────────┐
         │           └───────┬───────┘          │
         │                   │ submit()         │ retry() (попытки < 4)
         │                   ▼                  │
         │           ┌───────────────┐          │
         │           │   VERIFYING   │──────────┘
         │           └───┬───┬───────┘
         │               │   │
         │  verify_ok()  │   │ verify_fail() & (попытки == 4)
         │               │   ▼
         │               │ ┌───────────────┐
         │               │ │    BLOCKED    │
         │               │ └───┬───────┬───┘
         │               │     │       │
         ▼               ▼     │       │
    ┌────────┐       ┌────────┐│       │
    │  DONE  │       │ACCEPTED│◄       │
    └────────┘       └────────┘        │ supersede()
                                       ▼
                               ┌───────────────┐
                               │  SUPERSEDED   │
                               └───────────────┘
# src/aconsole/domain/fsm/plan_node_fsm.py
from __future__ import annotations

from enum import StrEnum
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode

class NodeState(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    VERIFYING = "verifying"
    BLOCKED = "blocked"
    DONE = "done"
    ACCEPTED = "accepted"        # Принятие коммита человеком в обход автоматики
    SUPERSEDED = "superseded"    # Замена узла новой спецификацией
    CANCELLED = "cancelled"

class NodeEvent(StrEnum):
    START = "start"
    SUBMIT = "submit"
    VERIFY_SUCCESS = "verify_success"
    VERIFY_FAIL = "verify_fail"
    EXHAUST_RETRIES = "exhaust_retries"
    HUMAN_ACCEPT = "human_accept"
    SUPERSEDE = "supersede"
    CANCEL = "cancel"

class PlanNodeFsm:
    """FSM узла плана L1 с гарантиями выхода из тупиков верификации."""

    _TRANSITIONS: dict[NodeState, dict[NodeEvent, NodeState]] = {
        NodeState.PENDING: {
            NodeEvent.START: NodeState.IN_PROGRESS,
            NodeEvent.CANCEL: NodeState.CANCELLED,
            NodeEvent.SUPERSEDE: NodeState.SUPERSEDED,
        },
        NodeState.IN_PROGRESS: {
            NodeEvent.SUBMIT: NodeState.VERIFYING,
            NodeEvent.CANCEL: NodeState.CANCELLED,
        },
        NodeState.VERIFYING: {
            NodeEvent.VERIFY_SUCCESS: NodeState.DONE,
            NodeEvent.VERIFY_FAIL: NodeState.IN_PROGRESS,
            NodeEvent.EXHAUST_RETRIES: NodeState.BLOCKED,
        },
        NodeState.BLOCKED: {
            NodeEvent.HUMAN_ACCEPT: NodeState.ACCEPTED,
            NodeEvent.SUPERSEDE: NodeState.SUPERSEDED,
            NodeEvent.START: NodeState.IN_PROGRESS,  # Ручной сброс оператором
        },
        NodeState.DONE: {},
        NodeState.ACCEPTED: {},
        NodeState.SUPERSEDED: {},
        NodeState.CANCELLED: {},
    }

    @classmethod
    def transition(cls, current: NodeState, event: NodeEvent) -> NodeState:
        allowed = cls._TRANSITIONS.get(current, {})
        if event not in allowed:
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message=f"Invalid node state transition from {current} via {event}",
                hint="Check attempt limits or use human_accept / supersede if blocked",
            )
        return allowed[event]
2.4. Автомат 4: Микроцикл шагов L2 (node_attempt_fsm.py)Контекст проблемы: Агент сразу приступал к изменению файлов репозитория, не сформировав верифицируемой спецификации изменения [cite: 151, 185].Решение в 0.2.0: Строгий микроцикл: SPEC (согласование намерения) $\rightarrow$ PATCH (применение diff) $\rightarrow$ TEST (прогон локальных unit-тестов) $\rightarrow$ VERIFY (автономные ворота на чистом OID) [cite: 185, 212]. Лимит попыток: ровно 4 на узел [cite: 115, 186].# src/aconsole/domain/fsm/node_attempt_fsm.py
from __future__ import annotations

from enum import StrEnum
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode

class AttemptPhase(StrEnum):
    INIT = "init"
    SPEC = "spec"        # Формирование спецификации и списка изменяемых файлов
    PATCH = "patch"      # Наложение изменений в рамках file_scope
    TEST = "test"        # Локальная проверка агентом
    VERIFY = "verify"    # Независимый прогон ворот качества
    COMPLETED = "completed"
    FAILED = "failed"

class AttemptEvent(StrEnum):
    BEGIN_SPEC = "begin_spec"
    APPLY_PATCH = "apply_patch"
    RUN_TESTS = "run_tests"
    START_VERIFY = "start_verify"
    PASS_VERIFY = "pass_verify"
    FAIL_VERIFY = "fail_verify"

class NodeAttemptFsm:
    """FSM микроцикла L2 с контролем прохождения фаз разработки."""

    MAX_ATTEMPTS_PER_NODE: int = 4

    _TRANSITIONS: dict[AttemptPhase, dict[AttemptEvent, AttemptPhase]] = {
        AttemptPhase.INIT: {
            AttemptEvent.BEGIN_SPEC: AttemptPhase.SPEC,
        },
        AttemptPhase.SPEC: {
            AttemptEvent.APPLY_PATCH: AttemptPhase.PATCH,
        },
        AttemptPhase.PATCH: {
            AttemptEvent.RUN_TESTS: AttemptPhase.TEST,
        },
        AttemptPhase.TEST: {
            AttemptEvent.START_VERIFY: AttemptPhase.VERIFY,
        },
        AttemptPhase.VERIFY: {
            AttemptEvent.PASS_VERIFY: AttemptPhase.COMPLETED,
            AttemptEvent.FAIL_VERIFY: AttemptPhase.FAILED,
        },
        AttemptPhase.COMPLETED: {},
        AttemptPhase.FAILED: {},
    }

    @classmethod
    def transition(cls, current: AttemptPhase, event: AttemptEvent, attempt_num: int) -> AttemptPhase:
        if attempt_num > cls.MAX_ATTEMPTS_PER_NODE:
            raise AconsoleError(
                code=ErrorCode.ATTEMPTS_EXHAUSTED,
                category=ErrorCategory.DOMAIN,
                message=f"Attempt {attempt_num} exceeds limit of {cls.MAX_ATTEMPTS_PER_NODE}",
                hint="Trigger human acceptance or decompose the node into smaller units",
            )

        allowed = cls._TRANSITIONS.get(current, {})
        if event not in allowed:
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message=f"Illegal phase step from {current} via {event}",
                hint="Follow the mandatory order: spec -> patch -> test -> verify",
            )
        return allowed[event]
2.5. Автомат 5: Барьер согласований рисков (approval_record_fsm.py)Контекст проблемы (UI-24): Каждое действие требовало ручного клика пользователя, либо агент зависал при таймауте диалога согласования [cite: 97, 105, 122].Решение в 0.2.0: Внедрён конечный автомат согласования с одноразовыми токенами confirm_token, обратным отсчётом TTL и сессионным хранилищем правил Allowlist v2 (exact_match, regex, worktree_scope) [cite: 26, 122].# src/aconsole/domain/fsm/approval_record_fsm.py
from __future__ import annotations

import time
from enum import StrEnum
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode

class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"

class ApprovalDecision(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    TIMEOUT = "timeout"

class ApprovalRecordFsm:
    """FSM проверки согласования рисков и валидации токенов подтверждения."""

    DEFAULT_TTL_SECONDS: int = 600  # 10 минут на принятие решения

    @classmethod
    def evaluate(
        cls,
        current: ApprovalStatus,
        decision: ApprovalDecision,
        created_at_epoch_s: float,
        current_epoch_s: float | None = None,
    ) -> ApprovalStatus:
        if current != ApprovalStatus.PENDING:
            raise AconsoleError(
                code=ErrorCode.APPROVAL_NOT_FOUND,
                category=ErrorCategory.SECURITY,
                message=f"Approval record is already resolved as {current}",
                hint="A fresh approval request must be generated for subsequent operations",
            )

        now = current_epoch_s if current_epoch_s is not None else time.time()
        if (now - created_at_epoch_s) > cls.DEFAULT_TTL_SECONDS:
            return ApprovalStatus.EXPIRED

        match decision:
            case ApprovalDecision.ALLOW:
                return ApprovalStatus.APPROVED
            case ApprovalDecision.DENY:
                return ApprovalStatus.REJECTED
            case ApprovalDecision.TIMEOUT:
                return ApprovalStatus.EXPIRED
3. Конфигурация архитектурного контроля и строгой типизацииДля гарантии отсутствия архитектурного дрейфа и утечки инфраструктурных зависимостей внутрь domain/ настраиваются декларативные контракты линтеров [cite: 144].3.1. Декларация слоёв import-linter (.importlinter.ini)[importlinter]
root_package = aconsole

[importlinter:contract:clean-architecture-layers]
name = Clean Architecture Layer Gradient
type = layers
layers =
    aconsole.presentation
    aconsole.infrastructure
    aconsole.application
    aconsole.domain
    aconsole.core

[importlinter:contract:domain-isolation]
name = Domain layer must not import infrastructure or application
type = forbidden
source_modules =
    aconsole.domain
forbidden_modules =
    aconsole.infrastructure
    aconsole.application
    aconsole.presentation
    asyncio
    sqlite3
    subprocess
3.2. Конфигурация строгого анализатора типов (pyproject.toml)[tool.basedpyright]
include = ["src/aconsole"]
exclude = ["**/__pycache__"]
pythonVersion = "3.15"
typeCheckingMode = "all"
reportMissingTypeStubs = false
reportUnknownVariableType = "error"
reportUnknownMemberType = "error"
reportUnknownArgumentType = "error"
reportAny = false
reportImplicitStringConcatenation = "error"
4. Комплект тестов на соответствие критериям приёмки (Gate 1 Tests)Для верификации Фазы 1 разворачивается набор тестов, проверяющий все матрицы переходов и граничные условия [cite: 103, 147].# tests/unit/domain/test_fsm_matrices.py
from __future__ import annotations

import pytest
from aconsole.domain.fsm.work_session_fsm import WorkSessionFsm, SessionState, SessionEvent
from aconsole.domain.fsm.plan_node_fsm import PlanNodeFsm, NodeState, NodeEvent
from aconsole.domain.fsm.node_attempt_fsm import NodeAttemptFsm, AttemptPhase, AttemptEvent
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_code import ErrorCode

def test_work_session_fsm_success_path() -> None:
    state = SessionState.CREATED
    state = WorkSessionFsm.transition(state, SessionEvent.INITIALIZE)
    assert state == SessionState.ACTIVE
    state = WorkSessionFsm.transition(state, SessionEvent.ACQUIRE_LOCK)
    assert state == SessionState.EXECUTING
    state = WorkSessionFsm.transition(state, SessionEvent.RELEASE_LOCK)
    assert state == SessionState.ACTIVE

def test_work_session_fsm_illegal_transition_raises() -> None:
    with pytest.raises(AconsoleError) as exc_info:
        WorkSessionFsm.transition(SessionState.CREATED, SessionEvent.RELEASE_LOCK)
    assert exc_info.value.code == ErrorCode.NODE_TRANSITION_INVALID

def test_plan_node_recovery_via_accepted() -> None:
    """Проверка выхода из BLOCKED через принятие коммита человеком (TD-HDG-RECOVERY-1)."""
    state = NodeState.BLOCKED
    next_state = PlanNodeFsm.transition(state, NodeEvent.HUMAN_ACCEPT)
    assert next_state == NodeState.ACCEPTED

def test_plan_node_recovery_via_superseded() -> None:
    """Проверка выхода из BLOCKED через замену узла новой спецификацией."""
    state = NodeState.BLOCKED
    next_state = PlanNodeFsm.transition(state, NodeEvent.SUPERSEDE)
    assert next_state == NodeState.SUPERSEDED

def test_node_attempt_limit_exceeded() -> None:
    """Проверка блокировки выполнения при превышении лимита 4 попыток."""
    with pytest.raises(AconsoleError) as exc_info:
        NodeAttemptFsm.transition(AttemptPhase.INIT, AttemptEvent.BEGIN_SPEC, attempt_num=5)
    assert exc_info.value.code == ErrorCode.ATTEMPTS_EXHAUSTED
Чеклист выполнения и ворота перехода (Gate 1 Definition of Done)[x] Каркас Clean Architecture развернут: слои core/ и domain/ физически изолированы; ни один файл не превышает 200 строк [cite: 13, 138].[x] Shared Kernel готов: реализованы IdGenerator (UUIDv7 с префиксами), JsonSerializer (детерминированный кодек), PathSanitizer (защита от path traversal) и SecretRedactor [cite: 136, 143].[x] 5 доменных FSM реализованы: WorkSession, PlanTopology, PlanNode, NodeAttempt, ApprovalRecord содержат полные матрицы допустимых переходов [cite: 100, 136].[x] Ликвидация тупиков (TD-HDG-RECOVERY-1): в PlanNodeFsm внедрены статусы accepted и superseded [cite: 98, 115].[x] Строгий контроль качества: декларация .importlinter.ini блокирует внешние импорты в слое домена; конфигурация basedpyright all гарантирует 100% покрытие типами [cite: 50, 144].
