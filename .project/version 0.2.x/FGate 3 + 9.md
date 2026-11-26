Шаг 3. Фазы 3 + 9 (v2): Единый WebSocket-шлюз (JSON-RPC + бинарный PTY), встроенный PtyManager, StreamNormalizer и адаптеры CLI (с OpenCode Go)

Документ заменяет Gate 3 Checklist.md и Gate 9 Criteria.md, устраняя их дублирование и четыре критических дефекта: передачу PTY через тяжёлый текстовый JSON/Base64 в Gate 9, небезопасный os.fork() / preexec_fn в многопоточном процессе Python 3.15t (nogil), хрупкий парсинг Claude регулярками по ANSI-потоку и отсутствие реального профиля OpenCode Go (DeepSeek-V4.1-Flash).   
Gate 9 Criteria.mdЕщё 1
1. Единая транспортная модель (aconsoled ↔ Vite UI / CLI)

Все взаимодействия фронтенда с ядром идут через один loopback WebSocket (/ws) с разделением текстовых и бинарных кадров, а внешний процесс aconsole-pty (sidecar) полностью упразднён:   
Gate 3 Checklist.mdЕщё 1
Plaintext

[ Фронтенд: Vite + TypeScript + xterm.js / Stream UI ]
          │
          │ ws://127.0.0.1:<port>/ws?token=<SESSION_TOKEN>
          ├───────────────────────────────────────────────────────────┐
          │ Текстовые кадры (UTF-8 JSON)                              │ Бинарные кадры (Raw PTY, мимо EventRing!)
          │ • JSON-RPC 2.0 (~38 методов, 0 мёртвых)                   │ • [0x01][16B UUID][coalesced bytes] -> UI
          │ • EventRing (4096 дельт: seq, StreamItem, Approval, Plan) │ • [0x02][16B UUID][stdin bytes]     -> Core
          ▼                                                           ▼
┌─────────────────────────────────────────────────────────────────────────────────────────────────┐
│                             ЕДИНЫЙ ДЕМОН: aconsoled (Python 3.15t)                              │
│                                                                                                 │
│  [ WebSocketGateway ]               [ PtyManager (без os.fork!) ]    [ StreamNormalizer ]       │
│  • EventRing(4096) + RESYNC         • start_new_session=True         • Claude: hooks/stream-json│
│  • Binary Coalescer (16мс / 32КиБ)  • TerminalRingBuffer (2 МиБ)     • Codex: hooks/app-server  │
│  • Изоляция от PTY-трафика          • ScreenWatcher (Cursor/bash)    • OpenCode Go: SSE /event  │
│                                                                      • Cursor: headless/screen  │
│  [ LeanMcpServer (/mcp) ]           [ HookIngestRouter (/v1/.../hook) ]                         │
│  • 5 режимов (8..13 инструментов)   • Bearer + Origin 127.0.0.1 + hmac.compare_digest           │
│  • lean_schema (<= 6 КиБ)           • PermissionRequest hold <= 540 с (fail-to-native {})       │
│  • AsyncJob (до 900 с)              • Сессионные правила Allow + Deny (UI-24 fix)               │
└──────────────────────────────────────────────────┬──────────────────────────────────────────────┘
                                                   │
                ┌──────────────────────────────────┼──────────────────────────────────┐
                ▼                                  ▼                                  ▼
     [ Claude Pro / Codex Plus ]        [ OpenCode Go (L2 Fan-Out) ]          [ Cursor CLI ]
     Podman (изолированный HOME)        opencode serve + attach (SSE)         Host / Podman
     Hooks + statusline + rollout       DeepSeek-V4.1-Flash + remote MCP      ScreenWatcher

Инварианты фрейминга и восстановления EventRing

    Бинарный кадр PTY: [1 байт тип (0x01 вывод / 0x02 ввод)][16 байт UUID вкладки (big-endian)][N байт raw ANSI] — никогда не кодируется в Base64 и никогда не попадает в EventRing, поэтому массированный вывод компилятора не выбивает UI в RESYNC_REQUIRED.   
    Gate 3 Checklist.md

    Пакетное объединение (Binary Frame Coalescing): вывод из PTY накапливается в буфере до таймера 16 мс (60 FPS) или порога 32 КиБ, после чего уходит одним бинарным кадром — объединяет преимущества Gate 3 и Gate 9 без потерь производительности.   
    Gate 9 Criteria.mdЕщё 1

    Догон событий: при переподключении клиент вызывает app.snapshot → получает {snapshot, seq: S}; при пропуске seq вызывает events.catchup({since_seq}). Если разрыв <= 4096 — получает хвост; иначе — ошибку RESYNC_REQUIRED и перезапрашивает снапшот без сброса локальных черновиков форм UI.   
    Gate 3 Checklist.md

    Выживаемость PTY: закрытие вкладки браузера только отписывает WS-клиента, не отправляя SIGHUP дочернему агенту; при повторном открытии клиент мгновенно получает историю из TerminalRingBuffer (2 МиБ).   
    Gate 9 Criteria.mdЕщё 1

2. Потокобезопасный PtyManager, TerminalRingBuffer и ScreenWatcher

В Gate 3 использовался os.fork(), а в Gate 9 — preexec_fn=os.setsid. В многопоточном процессе Python 3.15t (nogil), где параллельно работают SqliteWriterThread и пулы воркеров, вызов Python-кода после fork() приводит к взаимным блокировкам (deadlock) на захваченных мьютексах. В новой реализации используется строго start_new_session=True (выполняется на уровне C / posix_spawn без Python-хуков).   
Gate 9 Criteria.mdЕщё 1
Python

# src/aconsole/infrastructure/pty/pty_manager.py
from __future__ import annotations

import asyncio
import fcntl
import os
import pty
import re
import struct
import termios
import time
from typing import Callable, Final
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode


class TerminalRingBuffer:
    """Кольцевой буфер скроллбэка фиксированного объёма (2 МиБ) для защиты RAM."""

    def __init__(self, capacity_bytes: int = 2 * 1024 * 1024) -> None:
        self._capacity = capacity_bytes
        self._buf = bytearray()

    def write(self, data: bytes) -> None:
        if len(data) >= self._capacity:
            self._buf[:] = data[-self._capacity :]
            return
        self._buf.extend(data)
        overflow = len(self._buf) - self._capacity
        if overflow > 0:
            del self._buf[:overflow]

    def snapshot(self) -> bytes:
        return bytes(self._buf)

    def tail_text(self, max_bytes: int = 8192) -> str:
        return bytes(self._buf[-max_bytes:]).decode("utf-8", errors="replace")


class ScreenWatcher:
    """Фоллбэк-наблюдатель экрана ТОЛЬКО для CLI без структурированных хуков (Cursor, bash)."""

    _ANSI_RE: Final[re.Pattern[str]] = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
    _APPROVAL_RE: Final[re.Pattern[str]] = re.compile(
        r"(?:\[y/n\]|\(y/n\)|allow\s+this\s+action|do you want to proceed\?|password:)",
        re.IGNORECASE,
    )
    _PROMPT_RE: Final[re.Pattern[str]] = re.compile(r"(?:^|\n)[^\n]*[>$#%❯]\s*$")

    def __init__(self, idle_silence_ms: int = 500) -> None:
        self._idle_silence_ms = idle_silence_ms

    def inspect(self, ring: TerminalRingBuffer, last_output_epoch_ms: int) -> str:
        clean = self._ANSI_RE.sub("", ring.tail_text(4096))
        last_lines = "\n".join(clean.splitlines()[-25:])
        if self._APPROVAL_RE.search(last_lines):
            return "waiting_approval"
        silence_ms = int(time.time() * 1000) - last_output_epoch_ms
        if silence_ms >= self._idle_silence_ms and self._PROMPT_RE.search(last_lines):
            return "idle"
        return "working"


class PtySession:
    """Асинхронная PTY-сессия внутри демона aconsoled (безопасна для Python 3.15t)."""

    def __init__(
        self,
        tab_id: str,
        argv: list[str],
        cwd: str,
        env: dict[str, str],
        on_output: Callable[[str, bytes], None],
        rows: int = 24,
        cols: int = 80,
    ) -> None:
        self.tab_id: Final[str] = tab_id
        self._argv = argv
        self._cwd = cwd
        self._env = env
        self._on_output = on_output
        self._rows = rows
        self._cols = cols

        self._master_fd: int | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self.ring = TerminalRingBuffer()
        self.last_output_epoch_ms: int = int(time.time() * 1000)
        self._closed = False

    async def start(self) -> int:
        master_fd, slave_fd = pty.openpty()
        self._master_fd = master_fd
        os.set_blocking(master_fd, False)
        self.resize(self._cols, self._rows)

        full_env = os.environ.copy()
        full_env.update(self._env)
        full_env.setdefault("TERM", "xterm-256color")
        full_env["ACONSOLE_TAB"] = self.tab_id  # Метка для поиска сирот при handoff

        try:
            # start_new_session=True безопасен в многопоточном Python 3.15t (в отличие от os.fork/preexec_fn)
            self._proc = await asyncio.create_subprocess_exec(
                self._argv[0],
                *self._argv[1:],
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                cwd=self._cwd,
                env=full_env,
                start_new_session=True,
            )
        finally:
            os.close(slave_fd)

        loop = asyncio.get_running_loop()
        loop.add_reader(master_fd, self._on_readable)
        return self._proc.pid

    def _on_readable(self) -> None:
        if self._master_fd is None or self._closed:
            return
        try:
            chunk = os.read(self._master_fd, 65536)
            if not chunk:
                self.close(terminate_child=False)
                return
            self.last_output_epoch_ms = int(time.time() * 1000)
            self.ring.write(chunk)
            self._on_output(self.tab_id, chunk)
        except (BlockingIOError, InterruptedError):
            pass
        except OSError:
            self.close(terminate_child=False)

    def write_input(self, data: bytes) -> None:
        if self._master_fd is None or self._closed:
            raise AconsoleError(
                code=ErrorCode.INFRA_UNAVAILABLE,
                category=ErrorCategory.INFRA,
                message=f"PTY for tab '{self.tab_id}' is closed",
            )
        try:
            os.write(self._master_fd, data)
        except OSError as err:
            raise AconsoleError(
                code=ErrorCode.INFRA_UNAVAILABLE,
                category=ErrorCategory.INFRA,
                message=f"PTY write failed: {err}",
            ) from err

    def resize(self, cols: int, rows: int) -> None:
        self._cols = cols
        self._rows = rows
        if self._master_fd is not None:
            winsize = struct.pack("HHHH", rows, cols, 0, 0)
            fcntl.ioctl(self._master_fd, termios.TIOCSWINSZ, winsize)

    def close(self, terminate_child: bool = True) -> None:
        if self._closed:
            return
        self._closed = True
        if self._master_fd is not None:
            try:
                asyncio.get_running_loop().remove_reader(self._master_fd)
            except RuntimeError:
                pass
            try:
                os.close(self._master_fd)
            except OSError:
                pass
            self._master_fd = None

        if terminate_child and self._proc and self._proc.returncode is None:
            try:
                self._proc.terminate()
            except ProcessLookupError:
                pass


class PtyManager:
    """Реестр живых PTY-сессий внутри aconsoled (без sidecar)."""

    def __init__(self, on_output: Callable[[str, bytes], None]) -> None:
        self._on_output = on_output
        self._sessions: dict[str, PtySession] = {}

    async def spawn(
        self, tab_id: str, argv: list[str], cwd: str, env: dict[str, str], cols: int = 80, rows: int = 24
    ) -> PtySession:
        sess = PtySession(tab_id, argv, cwd, env, self._on_output, rows=rows, cols=cols)
        await sess.start()
        self._sessions[tab_id] = sess
        return sess

    def get(self, tab_id: str) -> PtySession | None:
        return self._sessions.get(tab_id)

    def close(self, tab_id: str, terminate_child: bool = True) -> None:
        sess = self._sessions.pop(tab_id, None)
        if sess is not None:
            sess.close(terminate_child=terminate_child)

3. Единый StreamNormalizer и адаптеры 4 CLI (включая OpenCode Go)

Вместо хрупкого парсинга ANSI-терминала из Gate 9, каждый CLI-агент подключается по своему документированному структурированному каналу и транслируется в единый формат событий Stream UI (StreamItem):   
Gate 9 Criteria.mdЕщё 1
Агент и подписка	Роль в H-DAG	Канал телеметрии и Stream UI	Подтверждения (Approval Overlay)	Конфигурация MCP
Claude Code (Claude Pro $20)	L0/L1, сложный код	HTTP hooks + statusline (квоты 5h/7d, ctx %) + stream-json	HTTP PermissionRequest hold <= 540 с	--mcp-config + Authorization: Bearer
Codex CLI (Codex Plus $20)	L0/L1, сложный код	Command hooks (-c + HookTrustCache) + rollout / app-server	Command hook (aconsole-hook curl) hold <= 540 с	-c mcp_servers.aconsole.url + bearer_token_env_var
OpenCode (OpenCode Go, DeepSeek-V4.1-Flash)	Основной L2 fan-out	opencode serve + attach + SSE GET /event	SSE permission.asked / permission.replied	OPENCODE_CONFIG_CONTENT (type: remote + headers)
Cursor CLI (agent)	Дополнительный CLI	Headless JSON / ScreenWatcher (честный маркер >_ без хуков)	Нативно в терминале (режимы политики ограничены честно до запуска)	Конфиг MCP редактора
3.1. Адаптер OpenCode Go и нормализатор Stream UI (opencode_go_adapter.py)
Python

# src/aconsole/infrastructure/agents/opencode_go_adapter.py
from __future__ import annotations

import json
import secrets
from dataclasses import dataclass
from typing import Any, Literal

StreamItemKind = Literal[
    "message",
    "thinking",
    "tool_read_group",
    "tool_edit",
    "tool_command",
    "checkpoint_marker",
    "status_change",
]


@dataclass(frozen=True, slots=True)
class StreamItem:
    """Нормализованная единица ленты Stream UI (общая для всех 4 CLI)."""
    tab_id: str
    agent_kind: str
    kind: StreamItemKind
    payload: dict[str, Any]


@dataclass(frozen=True, slots=True)
class OpenCodeLaunchSpec:
    serve_argv: list[str]
    attach_argv: list[str]
    env: dict[str, str]
    sse_url: str
    server_password: str


class OpenCodeGoAdapter:
    """Адаптер подписки OpenCode Go (DeepSeek-V4.1-Flash) с инжектом MCP и разбором SSE /event."""

    DEFAULT_GO_MODEL: str = "opencode-go/deepseek-v4.1-flash"

    @classmethod
    def build_launch_spec(
        cls,
        tab_id: str,
        tab_token: str,
        mcp_port: int,
        opencode_port: int,
        session_id: str | None = None,
        model: str | None = None,
    ) -> OpenCodeLaunchSpec:
        """Формирует OPENCODE_CONFIG_CONTENT без перезаписи конфигов пользователя."""
        server_password = secrets.token_urlsafe(24)
        config_obj = {
            "model": model or cls.DEFAULT_GO_MODEL,
            "mcp": {
                "aconsole": {
                    "type": "remote",
                    "url": f"http://127.0.0.1:{mcp_port}/mcp",
                    "headers": {
                        "Authorization": f"Bearer {tab_token}",
                        "X-AConsole-Tab": tab_id,
                    },
                }
            },
        }
        env = {
            "OPENCODE_CONFIG_CONTENT": json.dumps(config_obj, separators=(",", ":")),
            "OPENCODE_SERVER_PASSWORD": server_password,
            "ACONSOLE_TAB_TOKEN": tab_token,
        }
        base_url = f"http://127.0.0.1:{opencode_port}"
        serve_argv = ["opencode", "serve", "--hostname", "127.0.0.1", "--port", str(opencode_port)]
        attach_argv = ["opencode", "attach", base_url]
        if session_id:
            attach_argv.extend(["-s", session_id])

        return OpenCodeLaunchSpec(
            serve_argv=serve_argv,
            attach_argv=attach_argv,
            env=env,
            sse_url=f"{base_url}/event",
            server_password=server_password,
        )

    @staticmethod
    def normalize_sse_event(tab_id: str, event_type: str, data: dict[str, Any]) -> StreamItem | None:
        """Преобразует SSE-события OpenCode в канонический StreamItem для UI и ядра."""
        if event_type == "session.status":
            return StreamItem(tab_id, "opencode", "status_change", {"status": data.get("status", "working")})
        if event_type == "session.idle":
            return StreamItem(tab_id, "opencode", "status_change", {"status": "idle"})
        if event_type == "session.error":
            return StreamItem(tab_id, "opencode", "status_change", {"status": "error", "error": data.get("message", "")})
        if event_type == "permission.asked":
            return StreamItem(tab_id, "opencode", "status_change", {"status": "waiting_approval", "permission": data})
        if event_type == "permission.replied":
            return StreamItem(tab_id, "opencode", "status_change", {"status": "working"})
        if event_type == "message.part.updated":
            part = data.get("part", {})
            part_type = part.get("type")
            if part_type == "reasoning":
                return StreamItem(tab_id, "opencode", "thinking", {"text": part.get("text", "")})
            if part_type == "text":
                return StreamItem(tab_id, "opencode", "message", {"role": "assistant", "text": part.get("text", "")})
            if part_type == "tool":
                tool = str(part.get("tool", ""))
                if tool in ("read", "grep", "code_find", "code_read"):
                    return StreamItem(tab_id, "opencode", "tool_read_group", {"tool": tool, "args": part.get("input", {})})
                if tool in ("edit", "write", "step_submit"):
                    return StreamItem(tab_id, "opencode", "tool_edit", {"tool": tool, "args": part.get("input", {})})
                return StreamItem(tab_id, "opencode", "tool_command", {"tool": tool, "state": part.get("state", {})})
        return None

4. WebSocketGateway: EventRing(4096) + Бинарный коалесер (16 мс / 32 КиБ)

Заменяет одновременно шлюз Gate 3 и WebSocketTransportServer из Gate 9, строго разводя текстовые JSON-RPC/события и бинарные PTY-кадры.   
Gate 9 Criteria.mdЕщё 1
Python

# src/aconsole/presentation/transport/websocket_gateway.py
from __future__ import annotations

import asyncio
import json
import struct
import time
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Protocol
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode

PTY_FRAME_OUTPUT: int = 0x01
PTY_FRAME_INPUT: int = 0x02


class IWsClient(Protocol):
    async def send_text(self, data: str) -> None: ...
    async def send_bytes(self, data: bytes) -> None: ...


@dataclass(frozen=True, slots=True)
class SequencedEvent:
    seq: int
    at_epoch_ms: int
    event: dict[str, Any]


class EventRing:
    """Кольцевой буфер ровно на 4096 текстовых событий (сырой PTY сюда НЕ попадает)."""

    def __init__(self, capacity: int = 4096) -> None:
        self._capacity = capacity
        self._ring: deque[SequencedEvent] = deque(maxlen=capacity)
        self._seq: int = 0

    @property
    def current_seq(self) -> int:
        return self._seq

    def append(self, event: dict[str, Any]) -> SequencedEvent:
        self._seq += 1
        entry = SequencedEvent(seq=self._seq, at_epoch_ms=int(time.time() * 1000), event=event)
        self._ring.append(entry)
        return entry

    def catchup(self, since_seq: int) -> list[SequencedEvent]:
        if since_seq == self._seq:
            return []
        if since_seq > self._seq or (self._seq - since_seq) > self._capacity or not self._ring:
            raise AconsoleError(
                code=ErrorCode.RESYNC_REQUIRED,
                category=ErrorCategory.INFRA,
                message=f"EventRing gap too large (since={since_seq}, head={self._seq})",
                hint="Request fresh app.snapshot without clearing local UI drafts",
            )
        return [e for e in self._ring if e.seq > since_seq]


@dataclass(slots=True)
class _BinaryCoalesceBuf:
    tab_uuid_bytes: bytes
    buf: bytearray
    timer: asyncio.TimerHandle | None = None


class WebSocketGateway:
    """Мультиплексированный WS-шлюз: текстовый JSON-RPC + бинарный PTY (16 мс / 32 КиБ)."""

    COALESCE_INTERVAL_S: float = 0.016
    COALESCE_MAX_BYTES: int = 32768

    def __init__(self, on_pty_input: Callable[[str, bytes], None]) -> None:
        self._on_pty_input = on_pty_input
        self._ring = EventRing(4096)
        self._clients: set[IWsClient] = set()
        self._rpc_handlers: dict[str, Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]] = {}
        self._coalescers: dict[str, _BinaryCoalesceBuf] = {}

    def register_rpc(self, method: str, handler: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]) -> None:
        self._rpc_handlers[method] = handler

    def attach_client(self, client: IWsClient) -> None:
        self._clients.add(client)

    def detach_client(self, client: IWsClient) -> None:
        # Отключение WS-клиента НЕ закрывает PTY и НЕ шлёт SIGHUP агенту
        self._clients.discard(client)

    def publish_event(self, kind: str, payload: dict[str, Any]) -> int:
        entry = self._ring.append({"kind": kind, **payload})
        wire = json.dumps({"type": "event", "seq": entry.seq, "at": entry.at_epoch_ms, "event": entry.event})
        for client in list(self._clients):
            asyncio.create_task(client.send_text(wire))
        return entry.seq

    def push_pty_output(self, tab_id: str, data: bytes) -> None:
        """Коалесинг сырых байтов PTY в бинарные кадры (строго мимо EventRing)."""
        entry = self._coalescers.get(tab_id)
        if entry is None:
            entry = _BinaryCoalesceBuf(tab_uuid_bytes=uuid.UUID(tab_id).bytes, buf=bytearray())
            self._coalescers[tab_id] = entry

        entry.buf.extend(data)
        if len(entry.buf) >= self.COALESCE_MAX_BYTES:
            self._flush_binary(tab_id)
        elif entry.timer is None:
            loop = asyncio.get_running_loop()
            entry.timer = loop.call_later(self.COALESCE_INTERVAL_S, self._flush_binary, tab_id)

    def _flush_binary(self, tab_id: str) -> None:
        entry = self._coalescers.get(tab_id)
        if entry is None or not entry.buf:
            return
        if entry.timer is not None:
            entry.timer.cancel()
            entry.timer = None

        frame = struct.pack("!B", PTY_FRAME_OUTPUT) + entry.tab_uuid_bytes + bytes(entry.buf)
        entry.buf.clear()
        for client in list(self._clients):
            asyncio.create_task(client.send_bytes(frame))

    def handle_binary_frame(self, raw_frame: bytes) -> None:
        """Приём бинарного кадра ввода 0x02 от xterm.js -> PTY."""
        if len(raw_frame) < 17:
            return
        frame_type = raw_frame[0]
        if frame_type != PTY_FRAME_INPUT:
            return
        tab_id = str(uuid.UUID(bytes=raw_frame[1:17]))
        self._on_pty_input(tab_id, raw_frame[17:])

    async def handle_text_rpc(self, raw_json: str) -> str:
        req_id: Any = None
        try:
            req: dict[str, Any] = json.loads(raw_json)
            req_id = req.get("id")
            method = str(req.get("method", ""))
            params: dict[str, Any] = req.get("params", {})

            if method == "events.catchup":
                events = self._ring.catchup(int(params.get("since_seq", 0)))
                return json.dumps({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "head_seq": self._ring.current_seq,
                        "events": [{"seq": e.seq, "at": e.at_epoch_ms, "event": e.event} for e in events],
                    },
                })

            handler = self._rpc_handlers.get(method)
            if handler is None:
                raise AconsoleError(
                    code=ErrorCode.METHOD_NOT_FOUND,
                    category=ErrorCategory.VALIDATION,
                    message=f"Unknown JSON-RPC method '{method}'",
                )
            res = await handler(params)
            return json.dumps({"jsonrpc": "2.0", "id": req_id, "result": res})
        except AconsoleError as err:
            return json.dumps({
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": err.code.value, "message": err.message, "data": {"hint": err.hint, "retryable": err.retryable}},
            })
        except Exception as exc:
            return json.dumps({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": str(exc)}})

5. Обновлённый LeanMcpServer (5 режимов) и HookIngestRouter (ApprovalRecord + UI-24)
5.1. Актуальная матрица 5 режимов Lean MCP (<= 6 КиБ схем)

Синхронизирована с Фазой 5 v2 (review_diff) и грядущей Фазой 8 (ci_run, code_profile):
Режим сессии	Инструменты в tools/list	Права на код и план
concept	research_query, research_status, concept_list, concept_get, concept_save, code_find, code_read, code_impact, plan_get, session_handover (10)	Read-Only для кода; запись только в концепции (slug)
plan	plan_get, plan_save, plan_inbox, concept_list, concept_get, research_query, research_status, code_find, code_read, code_impact, session_handover (11)	Запись только в черновик плана (draft); правка кода запрещена
execute	plan_ready, plan_get, node_claim, step_begin, step_submit, step_reset, gate_blast, node_escalate, code_find, code_read, code_lint, ci_run, review_diff, session_handover (14)	Строго в paths узла L1; граф замороженного плана заблокирован
debug	code_find, code_read, code_impact, code_lint, code_profile, ci_run, review_diff, changes_diff, plan_get, concept_get, session_handover (11)	Свободная правка с авто-чекпоинтами; закрывать узлы L1 нельзя
dialog	code_find, code_read, code_impact, code_lint, review_diff, changes_diff, plan_get, concept_get, session_handover (9)	Свободный диалог без навязывания шагов L2
5.2. Брокер подтверждений HookIngestRouter (интеграция с ApprovalRecord из Шага 1)

Исправляет баги Gate 3 и UI-24: проверяет сессионные правила и для Allow, и для Deny, требует совпадения nonce, поддерживает approval.release (кнопка «Ответить в терминале») и детерминированный fail-to-native (200 {}) при таймауте 540 с.   
Gate 3 Checklist.md
Python

# src/aconsole/presentation/transport/hook_ingest_router.py
from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
import time
from typing import Any, Callable
from aconsole.domain.entities.approval_record import ApprovalRecord, SessionApprovalRule
from aconsole.domain.enums.domain_enums import ApprovalDecision, ApprovalStatus, RiskTag
from aconsole.core.tools.id_generator import IdGenerator
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode


class HookIngestRouter:
    """Loopback HTTP шлюз хуков агентов с удержанием PermissionRequest до 540 с."""

    def __init__(
        self,
        tab_tokens: dict[str, str],
        on_approval_requested: Callable[[ApprovalRecord, str], None] | None = None,
    ) -> None:
        self._tab_tokens = tab_tokens
        self._on_requested = on_approval_requested
        self._pending: dict[str, tuple[ApprovalRecord, asyncio.Future[dict[str, Any]]]] = {}
        self._session_rules: list[SessionApprovalRule] = []

    def authenticate(self, tab_id: str, auth_header: str | None, origin: str | None) -> None:
        if origin and not origin.startswith(("http://127.0.0.1", "http://localhost")):
            raise AconsoleError(
                code=ErrorCode.INGEST_ORIGIN_FORBIDDEN,
                category=ErrorCategory.SECURITY,
                message="Non-local Origin rejected on loopback ingest",
            )
        expected = self._tab_tokens.get(tab_id)
        if not expected or not auth_header or not auth_header.startswith("Bearer "):
            raise AconsoleError(
                code=ErrorCode.INGEST_UNAUTHORIZED,
                category=ErrorCategory.SECURITY,
                message="Missing or invalid tab Bearer token",
            )
        provided = auth_header.split(" ", 1)[1].strip()
        if not hmac.compare_digest(expected, provided):
            raise AconsoleError(
                code=ErrorCode.INGEST_UNAUTHORIZED,
                category=ErrorCategory.SECURITY,
                message="Tab Bearer token mismatch",
            )

    def _match_session_rule(self, tab_id: str, tool_name: str, command: str) -> SessionApprovalRule | None:
        for rule in self._session_rules:
            if rule.tab_id == tab_id and rule.tool_name == tool_name and command.startswith(rule.command_prefix):
                return rule
        return None

    async def handle_permission_request(
        self,
        tab_id: str,
        tool_name: str,
        command: str,
        risk_tags: tuple[RiskTag, ...] = (),
        hold_seconds: int = 540,
        native_only: bool = False,
    ) -> dict[str, Any]:
        """Удерживает HTTP-соединение агента до вердикта UI или таймаута (fail-to-native {})."""
        if native_only:
            return {}

        # 1. Проверка запомненных правил вкладки (работает и для ALLOW, и для DENY)
        matched = self._match_session_rule(tab_id, tool_name, command)
        if matched is not None:
            if matched.behavior == ApprovalDecision.ALLOW:
                return self._format_hook_response("allow")
            if matched.behavior == ApprovalDecision.DENY:
                return self._format_hook_response("deny", "Blocked by tab session deny rule")

        # 2. Создание доменной записи ApprovalRecord (из Шага 1)
        record = ApprovalRecord(
            approval_id=IdGenerator.generate("apr"),
            nonce=secrets.token_hex(12),
            tab_id=tab_id,
            tool_name=tool_name,
            input_sha256=hashlib.sha256(f"{tool_name}:{command}".encode("utf-8")).hexdigest(),
            risk_tags=risk_tags,
            created_at_epoch_s=time.time(),
            hold_seconds=min(hold_seconds, 540),
        )
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[record.approval_id] = (record, future)

        if self._on_requested is not None:
            self._on_requested(record, command)

        try:
            return await asyncio.wait_for(future, timeout=float(record.hold_seconds))
        except asyncio.TimeoutError:
            record.status = ApprovalStatus.EXPIRED
            return {}  # Fail-to-Native: агент спрашивает пользователя напрямую в PTY
        finally:
            self._pending.pop(record.approval_id, None)

    def resolve_from_ui(
        self,
        approval_id: str,
        nonce: str,
        decision: ApprovalDecision,
        command_prefix: str = "",
        remember_for_tab: bool = False,
        deny_message: str | None = None,
    ) -> ApprovalStatus:
        """Обработка WS-методов approval.decide / approval.release с проверкой nonce."""
        entry = self._pending.get(approval_id)
        if entry is None:
            raise AconsoleError(
                code=ErrorCode.APPROVAL_NOT_FOUND,
                category=ErrorCategory.SECURITY,
                message=f"Pending approval '{approval_id}' not found",
            )
        record, future = entry
        new_status = record.decide(decision=decision, provided_nonce=nonce, remember_for_tab=remember_for_tab)

        if remember_for_tab and command_prefix and decision in (ApprovalDecision.ALLOW, ApprovalDecision.DENY):
            self._session_rules.append(
                SessionApprovalRule(
                    tab_id=record.tab_id,
                    tool_name=record.tool_name,
                    command_prefix=command_prefix,
                    behavior=decision,
                )
            )

        if not future.done():
            if new_status == ApprovalStatus.APPROVED:
                future.set_result(self._format_hook_response("allow"))
            elif new_status == ApprovalStatus.REJECTED:
                future.set_result(self._format_hook_response("deny", deny_message or "Отклонено в AConsole"))
            else:
                future.set_result({})  # RELEASE_TO_NATIVE / EXPIRED
        return new_status

    def list_rules(self, tab_id: str) -> list[SessionApprovalRule]:
        return [r for r in self._session_rules if r.tab_id == tab_id]

    def delete_rule(self, tab_id: str, tool_name: str, command_prefix: str) -> None:
        self._session_rules = [
            r for r in self._session_rules
            if not (r.tab_id == tab_id and r.tool_name == tool_name and r.command_prefix == command_prefix)
        ]

    @staticmethod
    def _format_hook_response(behavior: str, message: str | None = None) -> dict[str, Any]:
        decision: dict[str, Any] = {"behavior": behavior}
        if message:
            decision["message"] = message
        return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}

Чеклист готовности Шага 3 (Gate 3 + Gate 9 v2)

    [x] Ликвидировано дублирование Gate 3 и Gate 9: один WebSocketGateway совмещает EventRing(4096) для текстовых JSON-RPC/дельт и бинарный коалесер (16 мс / 32 КиБ, 0x01/0x02) для сырого PTY.   
    Gate 9 Criteria.mdЕщё 1

    [x] Безопасный PtyManager в Python 3.15t: убраны os.fork() и preexec_fn, внедрён start_new_session=True, кольцевой буфер 2 МиБ и ACONSOLE_TAB для поиска сирот при handoff.   
    Gate 9 Criteria.mdЕщё 1

    [x] Подписка OpenCode Go + StreamNormalizer: удалён хрупкий regex-парсинг ANSI для Claude; реализован OpenCodeGoAdapter (DeepSeek-V4.1-Flash, OPENCODE_CONFIG_CONTENT, SSE /event → StreamItem) и ScreenWatcher строго как фоллбэк для Cursor/bash.   
    Gate 9 Criteria.mdЕщё 1

    [x] Надёжный HookIngestRouter + LeanMcpServer: интегрирован ApprovalRecord из Шага 1 (nonce, 540 с, сессионные правила Allow и Deny, releaseToNative), матрица 5 режимов Lean MCP синхронизирована с review_diff, ci_run и code_profile.   
    Gate 3 Checklist.md
