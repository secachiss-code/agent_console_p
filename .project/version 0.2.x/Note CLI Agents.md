техническая спецификация подсистемы CLI-агентов AConsole 0.2.x
(Claude Code, Codex CLI, OpenCode CLI, Cursor CLI / SDK)
1. Архитектурный манифест интеграции CLI-агентов
В AConsole 0.2.x интеграция нейросетевых агентов опирается на принцип Runtime-First Delegation [cite: 192]: оркестратор не подменяет агента вызовами «сырого» REST API, а разворачивает полноценную изолированную среду выполнения (Container/Sandbox Runtime) [cite: 192, 205, 231]. Это сохраняет оригинальное качество рассуждений, работу нативных промптов, специализированных fast-apply моделей и механизмов внутреннего поиска [cite: 192, 198, 204].

                               ┌────────────────────────────────────────────────────────┐
                               │       AConsole Presentation Layer (Web UI / GTK4)      │
                               │  • Единый Stream UI (Markdown, Thinking, ToolCall)     │
                               │  • Запасной эмулятор >_ PTY (xterm.js / VTE)           │
                               │  • Approval Overlay (Карточка согласования рисков)     │
                               └───────────────────────────▲────────────────────────────┘
                                                           │ WebSocket JSON-RPC / IPC [cite: 111]
┌──────────────────────────────────────────────────────────▼─────────────────────────────────────────────────────────┐
│                                       aconsoled Core Engine (Python 3.15t)                                         │
│                                                                                                                    │
│  ┌─────────────────────────┐  ┌─────────────────────────┐  ┌─────────────────────────┐  ┌────────────────────────┐  │
│  │    ClaudeCodeAdapter    │  │      CodexAdapter       │  │     OpenCodeAdapter     │  │     CursorAdapter      │  │
│  │ • HTTP Hooks Ingest     │  │ • CLI `-c` Hook Config  │  │ • Server-Client (SSE)   │  │ • Cursor SDK Bridge    │  │
│  │ • Statusline Wrapper    │  │ • Rollout JSONL Tail    │  │ • OPENCODE_CONFIG_ENV   │  │ • Connect/Protobuf RPC │  │
│  │ • stream-json (NDJSON)  │  │ • SQLite (state_5.db)   │  │ • /api/event streaming  │  │ • ScreenProbe Fallback │  │
│  └────────────┬────────────┘  └────────────┬────────────┘  └────────────┬────────────┘  └────────────┬───────────┘  │
│               │                            │                            │                            │              │
│               ▼                            ▼                            ▼                            ▼              │
│  ┌──────────────────────────────────────────────────────────────────────────────────────────────────────────────┐  │
│  │                                 Единый реестр инструментов ядра (Unified aconsole-mcp)                       │  │
│  │            Streamable HTTP (127.0.0.1:<port>/mcp, Bearer-auth, JSON Schema 2020-12, RFC 3339) [cite: 80]              │  │
│  │            12 канонических тулов: node_claim, step_begin, step_submit, gate_blast, code_lint... [cite: 147, 148]            │  │
│  └──────────────────────────────────────────────────────────────────────────────────────────────────────────────┘  │
│                                                           │                                                        │
│  ┌────────────────────────────────────────────────────────▼─────────────────────────────────────────────────────┐  │
│  │                            Context Compiler & Prompt Cache Optimizer                                         │  │
│  │   Генерация нативных файлов памяти: CLAUDE.md [cite: 201] | AGENTS.md [cite: 201] | .cursor/rules/*.mdc [cite: 201] | .opencode/commands [cite: 167]     │  │
│  └──────────────────────────────────────────────────────────────────────────────────────────────────────────────┘  │
└───────────────────────────────────────────────────────────┬────────────────────────────────────────────────────────┘
                                                            │ podman exec / sandbox confinement [cite: 6, 140]
                 ┌───────────────────┬──────────────────────┴─────────────┬────────────────────┐
                 ▼                   ▼                                    ▼                    ▼
        ┌─────────────────┐ ┌─────────────────┐                  ┌─────────────────┐ ┌───────────────────┐
        │  agent-claude   │ │   agent-codex   │                  │ agent-opencode  │ │   agent-cursor    │
        │ (Distrobox Pod) │ │ (Distrobox Pod) │                  │ (Distrobox Pod) │ │  (Distrobox Pod)  │
        └─────────────────┘ └─────────────────┘                  └─────────────────┘ └───────────────────┘

2. Сводная матрица возможностей 4 CLI-агентов (AgentCapabilities)
Параметр / Агент
	
1. Claude Code CLI [cite: 89, 194]
	
2. OpenAI Codex CLI [cite: 90, 195]
	
3. OpenCode CLI [cite: 91, 167]
	
4. Cursor CLI / SDK [cite: 91, 168, 198]
Бинарник / Пакет [cite: 232, 233]
	
@anthropic-ai/claude-code (claude) [cite: 232]
	
@openai/codex (codex) [cite: 232]
	
opencode (Go/TS binary) [cite: 230, 233]
	
agent / cursor-sdk (Python) [cite: 185, 233]
Эталонный контейнер [cite: 6, 85, 207]
	
agent-claude
	
agent-codex
	
agent-opencode
	
agent-cursor
Способ конфигурации [cite: 58, 60, 167, 168]
	
--settings <tab>/settings.json [cite: 58]
	
Аргументы командной строки -c [cite: 60]
	
Переменная OPENCODE_CONFIG_CONTENT [cite: 167]
	
~/.cursor/mcp.json + .cursor/rules [cite: 168]
Интерактивный TUI [cite: 83, 117]
	
Да (Ink/React, crossterm) [cite: 2, 232]
	
Да (ratatui, crossterm) [cite: 2, 230]
	
Да (TUI клиент через attach) [cite: 91]
	
Да (agent) / Нет (для pure SDK) [cite: 187, 233]
Headless / Stream Mode [cite: 117, 190]
	
-p --output-format stream-json [cite: 194]
	
--quiet --approval-mode full-auto [cite: 195]
	
opencode serve + HTTP API [cite: 117]
	
LocalAgentOptions + run.stream() [cite: 186, 202]
Перехват подтверждений [cite: 74, 112]
	
HTTP PermissionRequest (удержание) [cite: 74]
	
Command-hook aconsole-hook (curl) [cite: 74, 79]
	
SSE permission.asked / replied [cite: 167]
	
Terminal ScreenProbe / [y/n] [cite: 168, 214]
Снятие квот и лимитов [cite: 75, 90, 199]
	
statusline.sh (5h / 7d окна, epoch s) [cite: 75]
	
Rollout JSONL (token_count) / app-server [cite: 75, 90]
	
Не поддерживается (unknown) [cite: 167, 169]
	
agent.get_usage() / ScreenProbe [cite: 169, 199]
Возобновление сессии [cite: 58, 60, 167, 168]
	
--resume <uuid> [cite: 58]
	
codex resume <id> [cite: 60]
	
opencode attach -s <id> [cite: 91]
	
agent --resume <chatId> [cite: 168]
Создание ответвления [cite: 58, 60]
	
--resume <id> --fork-session [cite: 58]
	
codex fork <id> [cite: 60]
	
Не поддерживается [cite: 166]
	
Не поддерживается [cite: 166]
Файл системного контекста [cite: 196, 201]
	
CLAUDE.md (в корне worktree) [cite: 196, 201]
	
AGENTS.md / CODEX.md [cite: 196, 201]
	
.opencode/commands/*.md [cite: 167, 220]
	
.cursor/rules/*.mdc (динамический) [cite: 196, 201]
3. Детальная спецификация адаптеров по агентам
3.1. Claude Code CLI (agent-claude)
Механика запуска и параметры окружения
Процесс запускается внутри контейнера с принудительным включением режима синхронного вывода терминала [cite: 2, 89]:

podman exec -it --detach-keys='' \
  --user sas \
  --workdir /workspace/worktrees/<project>/<tab_slug> \
  -e TERM=xterm-256color \
  -e COLORTERM=truecolor \
  -e VTE_VERSION=7600 \
  -e CLAUDE_CODE_FORCE_SYNC_OUTPUT=1 \
  -e ACONSOLE_TAB="tab_019a3b4c" \
  -e ACONSOLE_TAB_TOKEN="tok_sec_99182a" \
  -e ACONSOLE_PORT="8765" \
  agent-claude claude \
    --session-id "550e8400-e29b-41d4-a716-446655440000" \
    --settings "/home/sas/.aconsole/run/tab_019a3b4c/settings.json" \
    --mcp-config "/home/sas/.aconsole/run/tab_019a3b4c/mcp.json" \
    --strict-mcp-config

(При возобновлении или форке добавляются флаги --resume <session_id> и --fork-session) [cite: 58, 89].
Конфигурация инжектируемых хуков (settings.json)
Генерируется ядром перед стартом вкладки (пользовательский ~/.claude/settings.json не мутирует) [cite: 76, 89]:

{
  "hooks": {
    "PermissionRequest": [{
      "hooks": [{
        "type": "http",
        "url": "[suspicious link removed]",
        "headers": {"Authorization": "Bearer tok_sec_99182a"},
        "timeout": 600
      }]
    }],
    "Notification":     [{"hooks": [{"type": "http", "url": "[suspicious link removed]", "timeout": 5}]}],
    "SessionStart":     [{"hooks": [{"type": "http", "url": "[suspicious link removed]", "timeout": 5}]}],
    "UserPromptSubmit": [{"hooks": [{"type": "http", "url": "[suspicious link removed]", "timeout": 5}]}],
    "PreToolUse":       [{"hooks": [{"type": "http", "url": "[suspicious link removed]", "timeout": 5}]}],
    "PostToolUse":      [{"hooks": [{"type": "http", "url": "[suspicious link removed]", "timeout": 5}]}],
    "Stop":             [{"hooks": [{"type": "http", "url": "[suspicious link removed]", "timeout": 5}]}],
    "StopFailure":      [{"hooks": [{"type": "http", "url": "[suspicious link removed]", "timeout": 5}]}]
  },
  "statusLine": {
    "type": "command",
    "command": "/home/sas/.aconsole/bin/statusline.sh",
    "refreshInterval": 5
  },
  "permissions": {
    "allow": ["mcp__aconsole__*"]
  }
}

Скрипт-обёртка статусной строки (statusline.sh)
Сохраняет вывод пользовательской строки состояния и транслирует JSON телеметрии в ядро [cite: 77, 89]:

#!/bin/sh
# Читаем stdin от Claude Code
INPUT=$(cat)
# Асинхронно отправляем JSON телеметрии в Ingest HTTP ядра
echo "$INPUT" | curl -sS -m 2 -H "Content-Type: application/json" \
  --data-binary @- "http://127.0.0.1:${ACONSOLE_PORT}/v1/tabs/${ACONSOLE_TAB}/claude/statusline" >/dev/null 2>&1 &

# Если у пользователя была настроена своя статусная строка — исполняем её
if [ -n "$ACONSOLE_USER_STATUSLINE" ] && [ -x "$ACONSOLE_USER_STATUSLINE" ]; then
    echo "$INPUT" | "$ACONSOLE_USER_STATUSLINE"
else
    # По умолчанию выводим модель и стоимость
    echo "$INPUT" | jq -r '"[\(.model.display_name // "Claude")] Cost: $\(.cost.total_cost_usd // 0 | tostring)"' 2>/dev/null
fi

Парсинг телеметрии квот (5h / 7d Sliding Windows)
Из пейлоада statusline ядро извлекает скользящие лимиты без парсинга закрытых API [cite: 75, 89]:

{
  "session_id": "550e8400-e29b-41d4-a716-446655440000",
  "context_window": {"used_percentage": 34.5},
  "cost": {"total_cost_usd": 0.42},
  "rate_limits": {
    "five_hour": {"used_percentage": 76.0, "resets_at": 1795711200},
    "seven_day": {"used_percentage": 31.2, "resets_at": 1796143200}
  }
}

3.2. OpenAI Codex CLI (agent-codex)
Запуск и декларативная конфигурация через флаги -c
Codex настраивается динамически на каждый вызов без изменения ~/.codex/config.toml [cite: 60, 90]:

podman exec -it --detach-keys='' \
  --user sas \
  --workdir /workspace/worktrees/<project>/<tab_slug> \
  -e ACONSOLE_TAB="tab_019a3b4c" \
  -e ACONSOLE_TAB_TOKEN="tok_sec_99182a" \
  agent-codex codex \
    -c 'mcp_servers.aconsole.url="http://127.0.0.1:8765/mcp"' \
    -c 'mcp_servers.aconsole.bearer_token_env_var=ACONSOLE_TAB_TOKEN' \
    -c 'mcp_servers.aconsole.tool_timeout_sec=60' \
    -c 'notify=["/home/sas/.aconsole/bin/aconsole-notify","codex"]' \
    -c 'hooks.PermissionRequest=[{hooks=[{type="command",command="/home/sas/.aconsole/bin/aconsole-hook codex",timeout=600}]}]' \
    -c 'hooks.SessionStart=[{hooks=[{type="command",command="/home/sas/.aconsole/bin/aconsole-hook codex",timeout=5}]}]' \
    -c 'hooks.Stop=[{hooks=[{type="command",command="/home/sas/.aconsole/bin/aconsole-hook codex",timeout=5}]}]' \
    -c 'hooks.state={"/home/sas/.aconsole/bin/aconsole-hook"={trusted_hash="sha256_verified_hash"}}' \
    -c tui.notification_method="bel" \
    -c tui.notification_condition="always"

Двухпроходная верификация доверия хукам (HookTrustCache)
Хуки Codex требуют предварительного одобрения через системный app-server (иначе они блокируются средой безопасности) [cite: 60, 90]:

    Ядро запускает временный фоновый экземпляр codex app-server через stdin/stdout [cite: 60, 165].
    Отправляет JSON-RPC запрос hooks/list [cite: 60, 90].
    Получает currentHash для бинарника /home/sas/.aconsole/bin/aconsole-hook [cite: 60, 90].
    Кэширует пару (codex_version, script_hash) и подставляет в конфигурацию -c hooks.state [cite: 60, 90].

Парсинг потока сессий (rollout-*.jsonl)
Наблюдатель ядра в режиме реального времени читает хвост активного файла сессии ~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl (ограничение считывания до 256 КиБ) [cite: 90, 163]:

    Событие task_started / turn_started → смена статуса на working [cite: 163].
    Событие event_msg (payload.type == "token_count") → извлечение использованных токенов (cached_tokens, reasoning_tokens, total_tokens) и остатка окон primary (5 часов) и secondary (7 дней) [cite: 75, 90, 199].
    Событие task_complete / turn_complete → перевод в статус idle [cite: 163].

3.3. OpenCode CLI (agent-opencode)
Архитектура разделения процессов «Сервер + Клиент»
OpenCode изолирует сетевое взаимодействие с моделью от эмулятора интерфейса [cite: 91, 167]:

    Фоновый демон в контейнере:

opencode serve --hostname 127.0.0.1 --port 4096 --password "$OPENCODE_SERVER_PASSWORD"

    Интерактивный TUI в VTE/PTY:

opencode attach [suspicious link removed] -s "ses_opencode_01"

Декларативная инъекция конфигурации (OPENCODE_CONFIG_CONTENT)
Ядро пробрасывает параметры центрального MCP-сервера через переменную окружения без записи файлов на диск [cite: 91, 167]:

{
  "$schema": "https://opencode.ai/config.v2.json",
  "mcp": {
    "aconsole": {
      "type": "remote",
      "url": "http://127.0.0.1:8765/mcp",
      "headers": {
        "Authorization": "Bearer tok_sec_99182a"
      }
    }
  }
}

Потоковая телеметрия Server-Sent Events (/api/event)
Адаптер ядра OpenCodeAdapter держит постоянное HTTP-соединение с [suspicious link removed] и парсит входящие SSE-кадры [cite: 91, 167]:

    event: session.status (data: {"status": "busy"}) → трансляция события в ленту, статус working [cite: 167].
    event: session.idle → статус idle [cite: 167].
    event: permission.asked → формирование карточки согласования в ApprovalBook, статус waiting_approval [cite: 167].
    event: permission.replied → снятие оверлея, возврат в статус working [cite: 167].

3.4. Cursor Agent CLI & Cursor Python SDK (agent-cursor)
Двухконтурная архитектура
В зависимости от сценария AConsole задействует один из двух режимов [cite: 198, 202]:

    Интерактивный терминальный режим: запуск бинарника agent (или cursor-agent) внутри PTY с подгрузкой .cursor/rules/*.mdc и конфигурации ~/.cursor/mcp.json [cite: 168, 201].
    Программный режим Free-Threaded SDK: использование библиотеки cursor-sdk, связывающейся с локальным демоном Cursor SDK Bridge по протоколу Connect/Protobuf RPC [cite: 185, 198].

Интеграция через cursor-sdk (Python 3.15t)

# src/aconsole/infrastructure/agents/cursor/cursor_sdk_adapter.py
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import AsyncIterator
from cursor_sdk import Agent, LocalAgentOptions  # type: ignore
from aconsole.domain.enums.plan_enums import AgentKind
from aconsole.infrastructure.pty.stream_adapters import AgentParsedEvent

class CursorSdkHarness:
    """Адаптер прямого управления агентом через Cursor SDK Bridge."""

    def __init__(self, model: str = "auto-smart") -> None:
        self._model = model

    async def execute_task(
        self,
        prompt: str,
        worktree_path: Path,
        stream_callback: Callable[[AgentParsedEvent], None],
    ) -> None:
        # Привязка локального агента к физическому каталогу изолированного worktree
        options = LocalAgentOptions(cwd=str(worktree_path))

        loop = asyncio.get_running_loop()

        def _run_sync_stream() -> None:
            with Agent.create(model=self._model, local=options) as agent:
                run = agent.send(prompt)
                for event in run.stream():
                    ev_type = getattr(event, "type", "unknown")
                    if ev_type == "thinking":
                        stream_callback(AgentParsedEvent(
                            agent_type=AgentKind.CURSOR.value,
                            event_type="thinking",
                            payload={"text": getattr(event, "text", "")},
                        ))
                    elif ev_type == "tool_call":
                        stream_callback(AgentParsedEvent(
                            agent_type=AgentKind.CURSOR.value,
                            event_type="tool_call",
                            payload={"name": getattr(event, "name", "tool")},
                        ))
                    elif ev_type == "assistant":
                        stream_callback(AgentParsedEvent(
                            agent_type=AgentKind.CURSOR.value,
                            event_type="text",
                            payload={"content": getattr(event, "text", "")},
                        ))

        # Исполнение в пуле потоков без блокировки asyncio loop ядра
        await loop.run_in_executor(None, _run_sync_stream)

Запасной контур терминального перехвата (ScreenProbe / Sidecar)
Поскольку в чистом терминальном CLI у Cursor отсутствуют внешние вебхуки жизненного цикла, статус вкладки определяется гибридным наблюдателем [cite: 91, 168]:

    Детекция working: перехват нажатия Enter в строке ввода PTY [cite: 168].
    Детекция idle: получение терминального символа BEL (\x07) или таймаут затишья вывода ≥400 мс при наличии промпта ввода [cite: 168].
    Детекция waiting_approval: сканирование последних 5 строк виртуального экрана VTE на наличие паттернов [y/n], Allow once, Run command? [cite: 168, 214].

4. Унифицированный базовый интерфейс адаптера и защита рантайма
4.1. Защита от переполнения буфера asyncio.StreamReader (32 МиБ)
При генерации агентом крупных блоков кода или диффов стандартный буфер asyncio.StreamReader (лимит 64 КиБ) падает с ошибкой LimitOverrunError [cite: 195]. Все адаптеры инициализируют чтение с лимитом 32 МиБ [cite: 195]:

# src/aconsole/infrastructure/agents/base_process_adapter.py
from __future__ import annotations

import asyncio
import os
import signal
from abc import ABC, abstractmethod
from pathlib import Path
from typing import AsyncIterator
from aconsole.infrastructure.pty.stream_adapters import AgentParsedEvent

class BaseCliHarness(ABC):
    """
    Базовый асинхронный процессный адаптер запуска CLI-агентов.
    Обеспечивает выделение новой группы процессов (setsid) и защиту от утечек дескрипторов.
    """

    BUFFER_LIMIT_BYTES = 32 * 1024 * 1024  # 32 МиБ буфер строки JSON/ANSI

    def __init__(self, binary_path: str) -> None:
        self.binary_path = binary_path
        self._process: asyncio.subprocess.Process | None = None

    @abstractmethod
    def build_command(self, prompt: str, session_id: str | None) -> list[str]:
        """Формирует список аргументов командной строки запуска конкретного CLI."""
        ...

    @abstractmethod
    def parse_output_line(self, raw_line: str) -> AgentParsedEvent | None:
        """Транслирует строку вывода агента в типизированное доменное событие."""
        ...

    async def execute(
        self,
        prompt: str,
        worktree_path: Path,
        env_overrides: dict[str, str],
        session_id: str | None = None,
    ) -> AsyncIterator[AgentParsedEvent]:
        cmd = self.build_command(prompt, session_id)
        
        full_env = os.environ.copy()
        full_env.update(env_overrides)
        # Отключаем интерактивные блокировки и цветной мусор
        full_env.update({"CI": "true", "TERM": "dumb", "NO_COLOR": "1"})

        # Запуск строго в собственной сессии процессов (setsid)
        self._process = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(worktree_path),
            env=full_env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            limit=self.BUFFER_LIMIT_BYTES,
        )

        try:
            assert self._process.stdout is not None
            while True:
                line_bytes = await self._process.stdout.readline()
                if not line_bytes:
                    break
                line_str = line_bytes.decode("utf-8", errors="replace").strip()
                if not line_str:
                    continue

                event = self.parse_output_line(line_str)
                if event is not None:
                    yield event

            await self._process.wait()

        except asyncio.CancelledError:
            # Атомарное уничтожение дерева дочерних процессов воркера (тесты, линтеры)
            self.terminate_process_group()
            raise

    def terminate_process_group(self) -> None:
        """Посылает SIGTERM всей группе процессов дочернего процесса."""
        if self._process and self._process.returncode is None:
            try:
                pgid = os.getpgid(self._process.pid)
                os.killpg(pgid, signal.SIGTERM)
            except ProcessLookupError:
                pass

5. Компилятор нативного контекста и гарантия KV-Cache Hit (Context Compiler)
Чтобы модель не теряла контекст, не сканировала репозиторий «вслепую» (расходуя до 40% квоты на grep/find) и попадала в Prompt Cache провайдера с эффективностью 85–95%, ядро перед стартом шага генерирует в корне worktree нативный файл памяти [cite: 151, 159, 199, 201]:

# src/aconsole/application/compiler/context_compiler.py
from __future__ import annotations

from pathlib import Path
from aconsole.domain.enums.plan_enums import AgentKind

class ContextCompiler:
    """Компилирует граф задач и архитектурные инварианты в нативный формат целевого агента."""

    @staticmethod
    def compile_native_memory(
        agent_kind: AgentKind,
        worktree_path: Path,
        node_key: str,
        node_objective: str,
        allowed_paths: list[str],
        invariants_text: str,
        ast_skeletons: str,
    ) -> None:
        # Статический блок инвариантов формируется ПЕРВЫМ для обеспечения KV-Cache Hit
        static_header = (
            f"# ARCHITECTURAL INVARIANTS & POLICIES\n"
            f"{invariants_text.strip()}\n\n"
            f"# NEIGHBOR CONTRACTS (LOD d=1 AST Skeletons)\n"
            f"{ast_skeletons.strip()}\n"
        )

        dynamic_footer = (
            f"\n# CURRENT EXECUTION SCOPE: {node_key}\n"
            f"Objective: {node_objective}\n"
            f"Allowed Paths: {', '.join(allowed_paths)}\n"
            f"Rule: Modifications outside Allowed Paths result in immediate SCOPE_VIOLATION.\n"
        )

        full_content = static_header + dynamic_footer

        if agent_kind == AgentKind.CLAUDE:
            # Claude Code нативно считывает CLAUDE.md из корня репозитория
            (worktree_path / "CLAUDE.md").write_text(full_content, encoding="utf-8")

        elif agent_kind == AgentKind.CODEX:
            # Codex ориентируется на файл инструкций AGENTS.md
            (worktree_path / "AGENTS.md").write_text(full_content, encoding="utf-8")

        elif agent_kind == AgentKind.CURSOR:
            # Cursor компилирует динамические правила в каталог .cursor/rules/*.mdc
            rules_dir = worktree_path / ".cursor" / "rules"
            rules_dir.mkdir(parents=True, exist_ok=True)
            globs_str = ", ".join(allowed_paths) if allowed_paths else "**/*"
            mdc_payload = (
                f"---\n"
                f"description: AConsole Task Execution Rules for {node_key}\n"
                f"globs: {globs_str}\n"
                f"alwaysApply: true\n"
                f"---\n\n"
                f"{full_content}"
            )
            (rules_dir / f"aconsole_{node_key}.mdc").write_text(mdc_payload, encoding="utf-8")

        elif agent_kind == AgentKind.OPENCODE:
            # OpenCode сохраняет глобальные инструкции в .opencode/commands/task.md
            cmd_dir = worktree_path / ".opencode" / "commands"
            cmd_dir.mkdir(parents=True, exist_ok=True)
            (cmd_dir / "context.md").write_text(full_content, encoding="utf-8")

6. Резюме архитектурной приемки спецификации

    Исключение несовместимостей (Fail-Closed): при попытке запуска Cursor в режиме автоматического разрешения allow без подтверждения в UI диалог [+] блокирует старт до переключения проекта в режим ask [cite: 121, 122].
    Безопасность процессов: все CLI-процессы запускаются в изолированных группах setsid [cite: 196]. При отмене задачи ядро посылает сигнал SIGTERM через os.killpg, предотвращая появление осиротевших процессов-компиляторов и фоновых тестовых серверов в контейнерах [cite: 55, 196].
    Ликвидация дублирования инструментов: все 4 агента взаимодействуют с планом, графом кода и базой знаний исключительно через единый центральный сервер aconsole-mcp (Streamable HTTP, заголовок Authorization: Bearer <ACONSOLE_TAB_TOKEN>) [cite: 35, 36, 80].
    Контекстная изоляция: параллельные агенты разводятся по независимым каталогам git worktree, исключая повреждение общих файлов [cite: 10, 196].
