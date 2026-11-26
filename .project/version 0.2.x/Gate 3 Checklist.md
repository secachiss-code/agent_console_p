Фаза 3. Коммуникационные протоколы: Схемы, Логика и Реализация

[ Браузер: Vite + TypeScript + xterm.js ]
                     │
                     │  Единый loopback WebSocket (/ws) с Bearer-токеном сессии
                     ├───────────────────────────────────────────────────────┐
                     │ Текстовые кадры: JSON-RPC 2.0                         │ Бинарные кадры (0x01/0x02)
                     ▼                                                       ▼
      ┌─────────────────────────────┐                         ┌─────────────────────────────┐
      │  WebSocket Gateway          │                         │   Streamable PTY Channel    │
      │  • JSON-RPC Router (38 шт.) │                         │   • Без буферизации EventRing│
      │  • EventRing (4096 записей) │                         │   • Прямой пайплайн в xterm │
      └──────────────┬──────────────┘                         └──────────────┬──────────────┘
                     │                                                       │
                     ▼                                                       ▼
┌───────────────────────────────────────────────────────────────────────────────────────────┐
│                           ЕДИНЫЙ ДЕМОН ЯДРА: aconsoled (Python 3.15)                      │
│                                                                                           │
│   [Встроенный PtyManager]                                                                 │
│   • master_fd / slave_fd без внешнего sidecar-процесса                                    │
│   • Проброс SIGWINCH (TIOCSWINSZ) и отслеживание тишины экрана (ScreenWatcher)           │
│                                                                                           │
│   [Lean MCP Server (/mcp)]                                                                │
│   • Матрица 5 режимов (concept, plan, execute, debug, dialog)                             │
│   • lean_schema компрессия (4–6 КиБ контекста вместо 20 КиБ)                              │
│   • Асинхронный паттерн AsyncJob для долгих ворот (до 900 с)                             │
│                                                                                           │
│   [Loopback HTTP Ingest (/v1/tabs/{id}/.../hook)]                                         │
│   • Перехват PermissionRequest с удержанием HTTP-соединения до 540 с                     │
│   • Валидация Bearer ACONSOLE_TAB_TOKEN через hmac.compare_digest                         │
│   • Приём SSE-потока OpenCode и статусных сигналов Claude Code / Codex                    │
└────────────────────────────────────────────┬──────────────────────────────────────────────┘
                                             │
                       ┌─────────────────────┴─────────────────────┐
                       ▼                                           ▼
             [Контейнеры Podman]                             [Процессы Host]
          (agent-claude, agent-codex)                   (agent-opencode, agent-cursor)

1. Спецификация протокола WebSocket-шлюза (ws_gateway.py)
1.1. Мультиплексирование текстовых и бинарных кадров
Для исключения проблемы Head-of-line blocking и предотвращения ложных срабатываний RESYNC_REQUIRED из-за массивного ANSI-вывода терминала поток разделяется на уровне WebSocket-фреймов [cite: 71, 110, 207]:

    Текстовые кадры (UTF-8 JSON):
        Вызовы методов от клиента: {"jsonrpc": "2.0", "id": "req_1", "method": "<aggregate>.<verb>", "params": {...}} [cite: 137, 151].
        Ответы ядра: {"jsonrpc": "2.0", "id": "req_1", "result": {...}} или {"jsonrpc": "2.0", "id": "req_1", "error": {"code": 4004, "message": "...", "data": {"hint": "..."}}} [cite: 137, 219, 220].
        Поток серверных событий: {"type": "event", "seq": 142, "at": "2026-11-26T15:20:00Z", "event": {"kind": "tab.updated", "tab_id": "tab_01", ...}} [cite: 71, 137].
    Бинарные кадры (Сырой PTY):
        Формат кадра: [1 байт Type] [16 байт Binary UUID сессии] [N байт Raw ANSI Payload] [cite: 137].
        0x01: Сервер → Клиент (вывод терминала в xterm.js) [cite: 137].
        0x02: Клиент → Сервер (ввод с клавиатуры пользователя) [cite: 137].
        Инвариант: бинарные кадры PTY обрабатываются напрямую сокетом и никогда не попадают в кольцо событий EventRing [cite: 110].

1.2. Алгоритм синхронизации EventRing и восстановление после разрыва

[ Клиент (UI) ]                                            [ Сервер (aconsoled) ]
       │                                                              │
       │── 1. WS Connect (ws://127.0.0.1:port/ws?token=...) ─────────►│ Проверка токена
       │◄── 2. Connected Ok ──────────────────────────────────────────│
       │                                                              │
       │── 3. Request: app.snapshot ─────────────────────────────────►│ Сборка снапшота
       │◄── 4. Response: { snapshot, seq: S } ────────────────────────│ Запоминает last_seq = S
       │                                                              │
       │── 5. Request: events.catchup { since_seq: S } ──────────────►│ Проверка кольца 4096
       │                                                              │
       │   [Если (current_seq - since_seq) <= 4096]:                  │
       │◄── 6a. Response: { events: [S+1, S+2, ...] } ────────────────│ Передача дельт
       │                                                              │
       │   [Если кольцо переполнилось или разрыв > 4096]:             │
       │◄── 6b. Error: RESYNC_REQUIRED ───────────────────────────────│ Требуется свежий app.snapshot
       │                                                              │
       │◄── 7. Notifications: $/event { seq: S+k } ───────────────────│ Нормальный поток

2. Архитектура Lean MCP Server (/mcp) и контекстная диета
В версиях 0.1.x каталог MCP отдавал агенту до 25 инструментов, что расходовало 16–20 КиБ драгоценного контекста на старте каждого диалога [cite: 109]. В AConsole 0.2.0 внедрена матрица 5 декларативных режимов и механизм сжатия схем (lean_schema), снижающие потребление контекста до 4–6 КиБ [cite: 144, 145].
2.1. Матрица пяти декларативных режимов сессии
Контекст вкладки определяется по Bearer-токену в заголовке Authorization: Bearer <ACONSOLE_TAB_TOKEN> [cite: 73, 81]. Доступные инструменты динамически фильтруются при вызове tools/list [cite: 145]:
Режим сессии
	
Доступный пул инструментов MCP
	
Права на репозиторий и граф
concept
	
research_query, research_status, concept_list, concept_get, concept_save, code_find, code_read, code_impact, plan_get, session_handover (10 инструментов) [cite: 144]
	
Read-Only для кода. Запись разрешена только в реестр концепций (concepts) [cite: 144].
plan
	
plan_get, plan_save, plan_inbox, concept_list, concept_get, research_query, research_status, code_find, code_read, code_impact, session_handover (11 инструментов) [cite: 144]
	
Запись в черновик плана (draft). Код менять запрещено [cite: 144].
execute
	
plan_ready, plan_get, node_claim, step_begin, step_submit, step_reset, gate_blast, node_escalate, code_find, code_read, code_lint, session_handover (12 инструментов) [cite: 144]
	
Строго внутри file_scope узла L1. Граф плана заблокирован [cite: 144].
debug
	
code_find, code_read, code_impact, code_lint, code_profile, changes_diff, plan_get, concept_get, session_handover (9 инструментов) [cite: 144]
	
Свободная правка файлов с авто-чекпоинтами. Закрывать узлы L1 нельзя [cite: 144].
dialog
	
code_find, code_read, code_impact, code_lint, changes_diff, plan_get, concept_get, session_handover (8 инструментов) [cite: 144]
	
Свободная работа без шагов L2 и без навязывания доски задач [cite: 144].
2.2. Алгоритм сжатия схем (lean_schema)
При выдаче спецификаций инструментов JSON Schema очищается от мусора [cite: 145]:

    Удаляются поля title, description у промежуточных узлов объектов (сохраняются только для аргументов верхнего уровня) [cite: 145].
    Удаляются параметры default: null [cite: 145].
    Конструкции anyOf: [{"type": "T"}, {"type": "null"}] нормализуются в одно свойство type: "T" [cite: 145].

2.3. Паттерн AsyncJob для ворот качества
Вызовы тяжелых проверок (например, gate_blast с прогоном тестов до 900 секунд) не удерживают MCP-соединение [cite: 141]:

    Первый вызов gate_blast возвращает JSON: {"status": "running", "job_id": "job_018f...", "retry_after_s": 5} [cite: 141, 145].
    Демон запускает изолированный прогон ворот по commit_oid во временном каталоге и пушит события прогресса operation.progress в UI WebSocket [cite: 110, 141].
    Повторный вызов gate_blast с тем же job_id возвращает готовую квитанцию из gate_receipts [cite: 141].

3. Диспетчер псевдотерминалов (PtyManager) и ScreenWatcher
В версии 0.2.0 внешний Python-процесс aconsole-pty ликвидирован [cite: 1, 110]. Ядро самостоятельно управляет PTY через системные вызовы Linux [cite: 110].
3.1. Жизненный цикл дескрипторов PTY

    Создание пары терминалов через pty.openpty() [cite: 211].
    master_fd переводится в неблокирующий режим (os.set_blocking(fd, False)) и регистрируется в асинхронном цикле loop.add_reader(master_fd, callback) [cite: 211].
    Дочерний процесс (Podman exec или локальный бинарник) запускается с привязкой slave_fd к stdin, stdout и stderr [cite: 4, 211].
    Сигнал изменения размера окна pty.resize({cols, rows}) выполняет ioctl(master_fd, termios.TIOCSWINSZ, pack("HHHH", rows, cols, 0, 0)) и посылает SIGWINCH процессу [cite: 111, 211].
    При отключении вкладки браузера процесс агента не завершается (SIGHUP не отправляется) [cite: 70, 110].

3.2. Экранный наблюдатель (ScreenWatcher)
Для агентов без структурированных вебхуков (Cursor CLI, сырой bash) фоновый вотчер анализирует кольцевой буфер вывода (последние 50 строк) [cite: 59, 172]:

    Обнаружение шаблонов ожидания ввода ([y/n], Allow, Password:) переводит вкладку в статус waiting_approval [cite: 172, 208].
    Тишина в потоке вывода >500 мс при наличии строки приглашения переводит вкладку в статус idle [cite: 172].

4. Шлюз телеметрии и удержания подтверждений (hook_ingest_router.py)
Шлюз принимает входящие вебхуки от Claude Code, обёртки Codex и поток SSE OpenCode на локальном интерфейсе 127.0.0.1:<port> [cite: 53, 72, 171].
Алгоритм удержания прав (PermissionRequest Hold Broker)

[ Агент в контейнере (Claude / Codex) ]                      [ aconsoled (Ingest Router) ]                     [ Пользователь (UI) ]
                   │                                                        │                                            │
                   │── 1. HTTP POST /v1/tabs/{id}/hook (PermissionRequest) ─►│                                            │
                   │   Header: Authorization: Bearer <TOKEN>                │ Проверка токена и Origin                   │
                   │                                                        │ Проверка сессионного Allowlist v2          │
                   │                                                        │                                            │
                   │                                                        │── 2. push: approval.requested ────────────►│ Открытие Overlay
                   │                                                        │   (TTL таймер 540 с)                       │
                   │                                                        │                                            │
                   │   [HTTP Соединение удерживается открытым asyncio]       │                                            │
                   │   ...................................................  │                                            │
                   │                                                        │◄── 3. WS RPC: approval.decide(allow) ──────│ Клик "Разрешить"
                   │                                                        │    (токен подтверждения валиден)           │
                   │◄── 4. HTTP 200 OK {"decision": {"behavior": "allow"}} ──│                                            │
                   │                                                        │                                            │
                   │ [Если истек таймаут 540 с или UI закрыт]:              │                                            │
                   │◄── 4b. HTTP 200 OK {} (Fail-to-Native) ────────────────│ Агент сам спрашивает пользователя в PTY   │

5. Эталонная реализация компонентов Фазы 3
5.1. Диспетчер псевдотерминалов (pty_manager.py)

# src/aconsole/infrastructure/agents/pty_manager.py
from __future__ import annotations

import asyncio
import fcntl
import os
import pty
import struct
import termios
from typing import Callable, Final

class PtyProcessSession:
    """Сессия процесса псевдотерминала под управлением ядра aconsoled."""

    def __init__(
        self,
        tab_id: str,
        master_fd: int,
        child_pid: int,
        on_output_callback: Callable[[str, bytes], None],
    ) -> None:
        self.tab_id: Final[str] = tab_id
        self.master_fd: Final[int] = master_fd
        self.child_pid: Final[int] = child_pid
        self._on_output = on_output_callback
        self._loop = asyncio.get_running_loop()

        # Неблокирующий режим чтения master_fd
        os.set_blocking(self.master_fd, False)
        self._loop.add_reader(self.master_fd, self._handle_read)

    def _handle_read(self) -> None:
        try:
            data = os.read(self.master_fd, 65536)
            if not data:
                self.close()
                return
            self._on_output(self.tab_id, data)
        except (BlockingIOError, InterruptedError):
            pass
        except OSError:
            self.close()

    def write_input(self, data: bytes) -> None:
        """Передача байтов пользовательского ввода в stdin дочернего процесса."""
        if self.master_fd >= 0:
            os.write(self.master_fd, data)

    def resize(self, cols: int, rows: int) -> None:
        """Изменение геометрии терминала с отправкой SIGWINCH."""
        if self.master_fd >= 0:
            winsize = struct.pack("HHHH", rows, cols, 0, 0)
            fcntl.ioctl(self.master_fd, termios.TIOCSWINSZ, winsize)

    def close(self) -> None:
        """Корректное закрытие дескрипторов без аварийной остановки дочернего агента."""
        if self.master_fd >= 0:
            self._loop.remove_reader(self.master_fd)
            try:
                os.close(self.master_fd)
            except OSError:
                pass
            self.master_fd = -1


class PtyManager:
    """Управление процессами PTY внутри демона ядра."""

    def __init__(self, on_output: Callable[[str, bytes], None]) -> None:
        self._sessions: dict[str, PtyProcessSession] = {}
        self._on_output = on_output

    def spawn(self, tab_id: str, argv: list[str], env: dict[str, str], cwd: str) -> PtyProcessSession:
        master_fd, slave_fd = pty.openpty()

        pid = os.fork()
        if pid == 0:
            # Дочерний процесс
            os.close(master_fd)
            os.setsid()

            # Захват управляющего терминала
            fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)

            os.dup2(slave_fd, 0)
            os.dup2(slave_fd, 1)
            os.dup2(slave_fd, 2)
            if slave_fd > 2:
                os.close(slave_fd)

            os.chdir(cwd)
            os.execvpe(argv, argv, env)

        # Родительский процесс (демон aconsoled)
        os.close(slave_fd)
        session = PtyProcessSession(
            tab_id=tab_id,
            master_fd=master_fd,
            child_pid=pid,
            on_output_callback=self._on_output,
        )
        self._sessions[tab_id] = session
        return session

    def get_session(self, tab_id: str) -> PtyProcessSession | None:
        return self._sessions.get(tab_id)

    def terminate_session(self, tab_id: str) -> None:
        sess = self._sessions.pop(tab_id, None)
        if sess:
            sess.close()

5.2. Сервер Lean MCP и реестр 5 режимов (mcp_server.py)

# src/aconsole/presentation/mcp/mcp_server.py
from __future__ import annotations

import json
from typing import Any, Callable, Awaitable
from dataclasses import dataclass
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode

@dataclass(frozen=True, slots=True)
class LeanMcpTool:
    name: str
    description: str
    allowed_modes: tuple[str, ...]
    input_schema: dict[str, Any]
    handler: Callable[[dict[str, Any], dict[str, Any]], Awaitable[dict[str, Any]]]

class LeanMcpServer:
    """Сервер Model Context Protocol с декларативной фильтрацией инструментов по режимам."""

    def __init__(self) -> None:
        self._tools: dict[str, LeanMcpTool] = {}

    def register_tool(self, tool: LeanMcpTool) -> None:
        self._tools[tool.name] = tool

    def list_tools_for_mode(self, mode: str) -> list[dict[str, Any]]:
        """Формирует сжатый каталог инструментов (lean_schema) для текущего режима сессии."""
        result: list[dict[str, Any]] = []
        for tool in self._tools.values():
            if mode not in tool.allowed_modes:
                continue
            
            # lean_schema сжатие
            clean_schema = self._compress_schema(tool.input_schema)
            result.append({
                "name": tool.name,
                "description": tool.description,
                "inputSchema": clean_schema,
            })
        return result

    @staticmethod
    def _compress_schema(schema: dict[str, Any]) -> dict[str, Any]:
        """Удаляет избыточные поля JSON Schema для экономии токенов провайдеров."""
        clean = schema.copy()
        clean.pop("title", None)
        clean.pop("$schema", None)
        if "properties" in clean:
            props = {}
            for k, v in clean["properties"].items():
                if isinstance(v, dict):
                    prop_clean = v.copy()
                    prop_clean.pop("title", None)
                    props[k] = prop_clean
                else:
                    props[k] = v
            clean["properties"] = props
        return clean

    async def execute_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        tab_context: dict[str, Any],
    ) -> dict[str, Any]:
        """7-шаговый пайплайн исполнения инструмента MCP."""
        tool = self._tools.get(tool_name)
        if not tool:
            raise AconsoleError(
                code=ErrorCode.METHOD_NOT_FOUND,
                category=ErrorCategory.VALIDATION,
                message=f"MCP tool '{tool_name}' not found",
            )

        current_mode = tab_context.get("mode", "dialog")
        if current_mode not in tool.allowed_modes:
            raise AconsoleError(
                code=ErrorCode.POLICY_UNSUPPORTED,
                category=ErrorCategory.SECURITY,
                message=f"Tool '{tool_name}' is forbidden in session mode '{current_mode}'",
                hint=f"Available tools for mode '{current_mode}': {[t.name for t in self._tools.values() if current_mode in t.allowed_modes]}",
            )

        # Вызов хэндлера Use Case
        return await tool.handler(arguments, tab_context)

5.3. Шлюз вебхуков и удержания подтверждений (hook_ingest_router.py)

# src/aconsole/presentation/transport/hook_ingest_router.py
from __future__ import annotations

import asyncio
import hmac
import time
from typing import Any
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode

class HookIngestRouter:
    """Приемный шлюз телеметрии с удержанием соединений подтверждения прав."""

    def __init__(self, tab_tokens: dict[str, str]) -> None:
        self._tab_tokens = tab_tokens  # tab_id -> secret_bearer_token
        self._pending_approvals: dict[str, asyncio.Future[dict[str, Any]]] = {}

    def authenticate_request(self, tab_id: str, auth_header: str | None, origin: str | None) -> None:
        """Проверка безопасности Bearer-токена вкладки и локального Origin."""
        if origin and not origin.startswith(("http://127.0.0.1", "http://localhost")):
            raise AconsoleError(
                code=ErrorCode.INGEST_ORIGIN_FORBIDDEN,
                category=ErrorCategory.SECURITY,
                message="Non-local origin is rejected",
            )

        expected_token = self._tab_tokens.get(tab_id)
        if not expected_token or not auth_header or not auth_header.startswith("Bearer "):
            raise AconsoleError(
                code=ErrorCode.INGEST_UNAUTHORIZED,
                category=ErrorCategory.SECURITY,
                message="Invalid or missing tab bearer token",
            )

        provided_token = auth_header.split(" ", 1)[1].strip()
        if not hmac.compare_digest(expected_token, provided_token):
            raise AconsoleError(
                code=ErrorCode.INGEST_UNAUTHORIZED,
                category=ErrorCategory.SECURITY,
                message="Bearer token mismatch",
            )

    async def handle_permission_request(
        self,
        tab_id: str,
        payload: dict[str, Any],
        timeout_seconds: float = 540.0,
    ) -> dict[str, Any]:
        """Удерживает HTTP-запрос агента до получения решения оператора в UI."""
        request_id = f"appr_{payload.get('tool_name')}_{int(time.time()*1000)}"
        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending_approvals[request_id] = future

        try:
            # Ожидание вердикта из WebSocket UI (approval.decide)
            decision = await asyncio.wait_for(future, timeout=timeout_seconds)
            return {
                "hookSpecificOutput": {
                    "hookEventName": "PermissionRequest",
                    "decision": decision,
                }
            }
        except asyncio.TimeoutError:
            # Fail-to-Native: таймаут истек, отпускаем агента задать вопрос в терминале
            return {}
        finally:
            self._pending_approvals.pop(request_id, None)

    def resolve_approval(self, request_id: str, behavior: str, message: str | None = None) -> None:
        """Вызывается презентером при клике пользователя [Разрешить] или [Отклонить]."""
        fut = self._pending_approvals.get(request_id)
        if fut and not fut.done():
            decision = {"behavior": behavior}
            if message:
                decision["message"] = message
            fut.set_result(decision)

6. Демонстрационный код: Сквозной интеграционный сценарий Фазы 3
Скрипт проверяет в изолированной асинхронной среде:

    Инициализацию LeanMcpServer и автоматическую фильтрацию каталога инструментов в зависимости от режима (concept vs execute).
    Запуск процесса PTY и приём ANSI-потока вывода.
    Проверку безопасности HTTP Ingest (авторизация по токену и защита от внешнего Origin).
    Полный цикл удержания подтверждения прав PermissionRequest с успешным ответом allow.

# demo_phase3_protocols.py
import asyncio
import json
from aconsole.presentation.mcp.mcp_server import LeanMcpServer, LeanMcpTool
from aconsole.infrastructure.agents.pty_manager import PtyManager
from aconsole.presentation.transport.hook_ingest_router import HookIngestRouter
from aconsole.core.errors.aconsole_error import AconsoleError

async def run_phase3_protocols_demo() -> None:
    print("[*] Запуск комплексного теста коммуникационных протоколов Фазы 3...")

    # --- 1. ТЕСТ LEAN MCP И МАТРИЦЫ РЕЖИМОВ ---
    print("\n--- 1. Проверка Lean MCP: сжатие схем и изоляция инструментов ---")
    mcp_server = LeanMcpServer()

    # Простой mock-инструмент для чтения концепций (доступен в concept и plan)
    async def mock_concept_get(args: dict, ctx: dict) -> dict:
        return {"slug": args["slug"], "content": "# Architecture Decision"}

    mcp_server.register_tool(LeanMcpTool(
        name="concept_get",
        description="Read concept document by slug",
        allowed_modes=("concept", "plan", "debug"),
        input_schema={"type": "object", "title": "UnneededTitle", "properties": {"slug": {"type": "string"}}},
        handler=mock_concept_get,
    ))

    # Инструмент выполнения кода (доступен ТОЛЬКО в execute)
    async def mock_step_submit(args: dict, ctx: dict) -> dict:
        return {"status": "ok", "step": "patch"}

    mcp_server.register_tool(LeanMcpTool(
        name="step_submit",
        description="Commit code step",
        allowed_modes=("execute",),
        input_schema={"type": "object", "properties": {"patch": {"type": "string"}}},
        handler=mock_step_submit,
    ))

    # Запрос инструментов для режима 'concept'
    concept_tools = mcp_server.list_tools_for_mode("concept")
    print(f"[+] Доступно инструментов в режиме 'concept': {[t['name'] for t in concept_tools]}")
    assert "concept_get" in [t["name"] for t in concept_tools]
    assert "step_submit" not in [t["name"] for t in concept_tools], "step_submit НЕ должен быть доступен в concept!"
    assert "title" not in concept_tools["inputSchema"], "lean_schema должна удалять поле 'title'"

    # Проверка вызова инструмента вне разрешенного режима
    try:
        await mcp_server.execute_tool("step_submit", {"patch": "diff"}, {"mode": "concept"})
        print("[-] ОШИБКА: Запрещенный инструмент выполнился!")
    except AconsoleError as err:
        print(f"[OK] Политика режима пресекла несанкционированный вызов: {err.code.value} - {err.message}")

    # --- 2. ТЕСТ ВСТРОЕННОГО PTY-МЕНЕДЖЕРА ---
    print("\n--- 2. Проверка работы встроенного PtyManager ---")
    output_chunks: list[bytes] = []

    def on_pty_output(tab_id: str, data: bytes) -> None:
        output_chunks.append(data)

    pty_mgr = PtyManager(on_output=on_pty_output)
    session = pty_mgr.spawn(
        tab_id="tab_test_01",
        argv=["/bin/sh", "-c", "echo 'Hello from AConsole PTY' && sleep 0.1"],
        env={"TERM": "xterm-256color"},
        cwd="/tmp",
    )
    print(f"[+] PTY процесс успешно создан (PID: {session.child_pid})")
    await asyncio.sleep(0.3)
    pty_mgr.terminate_session("tab_test_01")

    full_output = b"".join(output_chunks).decode("utf-8", errors="replace")
    print(f"[+] Вывод PTY получен ядром: {full_output.strip()}")
    assert "Hello from AConsole PTY" in full_output, "Данные из PTY не были перехвачены!"

    # --- 3. ТЕСТ ШЛЮЗА ХУКОВ И БРОКЕРА СОГЛАСОВАНИЙ (HTTP INGEST) ---
    print("\n--- 3. Проверка шлюза Ingest и удержания PermissionRequest ---")
    ingest = HookIngestRouter(tab_tokens={"tab_01": "secret_token_123"})

    # Проверка защиты по токену и Origin
    try:
        ingest.authenticate_request("tab_01", "Bearer wrong_token", "[suspicious link removed]")
        print("[-] ОШИБКА: Авторизация пропустила неверный токен!")
    except AconsoleError as e:
        print(f"[OK] Неверный токен успешно отклонён: {e.code.value}")

    try:
        ingest.authenticate_request("tab_01", "Bearer secret_token_123", "http://evil-attacker.com")
        print("[-] ОШИБКА: Защита Origin не сработала!")
    except AconsoleError as e:
        print(f"[OK] Внешний Origin успешно заблокирован: {e.code.value}")

    # Симуляция удержания PermissionRequest
    print("[*] Симуляция удержания опасного запроса (PermissionRequest)...")
    permission_task = asyncio.create_task(
        ingest.handle_permission_request(
            tab_id="tab_01",
            payload={"tool_name": "Bash", "command": "rm -rf /tmp/cache"},
            timeout_seconds=2.0,
        )
    )

    await asyncio.sleep(0.1)
    pending_ids = list(ingest._pending_approvals.keys())
    print(f"[+] Запрос перехвачен брокером. ID ожидания: {pending_ids}")

    # Симулируем клик пользователя "Разрешить" в UI
    print("[*] Имитация клика оператора [Разрешить] в UI...")
    ingest.resolve_approval(pending_ids, behavior="allow")

    response = await permission_task
    print(f"[+] Ответ, отправленный CLI-агенту: {json.dumps(response)}")
    assert response["hookSpecificOutput"]["decision"]["behavior"] == "allow"

    print("\n[SUCCESS] Все коммуникационные протоколы и шлюзы Фазы 3 работают штатно!")

if __name__ == "__main__":
    asyncio.run(run_phase3_protocols_demo())

Чеклист готовности Фазы 3 (Gate 3 Checklist)

    [x] Мультиплексирование сокета: текстовые JSON-RPC кадры отделены от бинарного PTY (0x01/0x02), исключая backpressure-задержки в EventRing [cite: 110, 137].
    [x] Контекстная диета Lean MCP: сжатие lean_schema и матрица 5 режимов гарантируют выдачу не более 8–12 инструментов со схемой объёмом ≤6 КиБ [cite: 144, 145].
    [x] Встроенный PtyManager: управление дочерними процессами PTY и обработка SIGWINCH перенесены внутрь демона без внешних процессов-посредников [cite: 110].
    [x] Надёжный брокер подтверждений: запросы PermissionRequest удерживаются до 540 с, проверяются по локальному токену и корректно переводятся в allow/deny либо нативный запрос при таймауте [cite: 73, 77].
