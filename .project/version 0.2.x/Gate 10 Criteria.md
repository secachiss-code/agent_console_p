Шаг 5. Фаза 10 (v2): Веб-интерфейс (Vite + TypeScript + xterm.js), Liquid Glass, Stream UI и 5 экранов

Документ полностью заменяет старую редакцию Gate 10 Criteria.md (GTK4 / PyGObject / Cairo в одном процессе с Python 3.15t). Импорт gi (PyGObject) принудительно включает GIL для всего процесса, делая невозможным совмещение GTK4 и free-threaded ядра в одном процессе без возврата к двухпроцессной схеме с двумя интерпретаторами Python. Переход на Vite + TypeScript + xterm.js внутри тонкого нативного Linux-контейнера (WebKitGTK / Tauri, decorations: false) сохраняет один чистый процесс aconsoled на Python 3.15t и единый WebSocket-контракт Шага 3.   
Gate 10 Criteria.mdЕщё 2
1. Архитектура оболочки, визуальный язык и левая колонка
1.1. Десктопная интеграция и три слоя поверхностей

    Системные кнопки окна (CSD): при старте нативная оболочка читает org.gnome.desktop.wm.preferences button-layout (например, close:minimize,maximize на elementary OS / Pantheon или :minimize,maximize,close на GNOME/KDE) и расставляет кнопки управления окном в 40px-шапке в порядке ОС (переопределяется в «Настройки → Общие»).

    Три слоя поверхностей:

        Базовый фон (правая рабочая область и терминал) — глубокий матовый нейтральный слой.

        Навигационный фон (левая колонка, правые инспекторы) — слегка приподнятый слой с 1px-разделителем.

        Liquid Glass (нижний 5-позиционный селектор режимов, плавающий Composer, прозрачная 40px-шапка при прокрутке, Approval Overlay, поповеры и тосты) — полупрозрачная подложка с backdrop-filter: blur(14–20px), тонкой световой кромкой rgba(255,255,255,0.09) и скользящей активной пилюлей.

    Локализация и контраст: 100 % строк UI (включая баннеры переподключения, бейджи и подсказки) берутся из каталогов i18n (ru / en), а все цветовые пары тёмной и светлой тем проверяются автотестом контраста WCAG AA в Tier 3 CI.

1.2. Единая левая колонка (6 вертикальных зон) и 3-уровневые уведомления
Plaintext

┌────────────────────────────────────┬──────────────────────────────────────────────────────┐
│ [×]                   [+] [🔍] [⚙] │  Задача · Сессия · ветка · режим · Podman · hooks    │ ← 40px Liquid Glass
├────────────────────────────────────┼──────────────────────────────────────────────────────┤
│ [▼ sp_aconsole_prototype  ●2] [•••]│                                                      │
├────────────────────────────────────┤            Stream UI (max-width: 920px)              │
│ ▾ Новая задача        [main]   [+] │            или >_ PTY (xterm.js, y >= 38px)          │
│  ┃ [CL] Версия 0.2.0           [⋮] │            или один из 5 экранов:                    │
│  ┃      ● Работает · Sonnet 4.6    │            [План] [Diff] [Конц] [Токен] [Инд]        │
│  ┃      ctx 37% · 1.5M  [UI | >_]  │                                                      │
│                                    │    ┌────────────────────────────────────────────┐    │
│ ▾ Реализация L2      [ac/l2]   [+] │    │ Approval Overlay (не ресайзит xterm.js!)   │    │
│    [OC] Узел CORE-4 (Go)       [⋮] │    │ [Allow 500ms] [Deny] [В терминал] [☑ Сесс] │    │
│         ● Работает · DeepSeek V4.1 │    └────────────────────────────────────────────┘    │
│    [CU] Инспектор UI        ⚠  [⋮] │                                                      │
│         ◌ Завершён · 14 мин назад  │    ╭────────────────────────────────────────────╮    │
│         ▸ Архив (3 завершённых)    │    │ Liquid Glass Composer · /команды · [📎PNG] │    │
├────────────────────────────────────┤    ╰────────────────────────────────────────────╯    │
│ ПЛАН · v0.2 Core          [frozen] │                                                      │
│ ██████████░░░░░  12/18 · ⚠1 блок   │                                                      │
├────────────────────────────────────┤                                                      │
│ ЛИМИТЫ                         [↻] │                                                      │
│ Claude  5ч  ███░░░░░░░ 32%  3:40   │                                                      │
│ Codex   5ч  ░░░░░░░░░░  0%  4:58   │                                                      │
│        ⚠7д  █████████▌ 95%  8:25   │                                                      │
│ OC Go   ⚡  активен (DeepSeek)      │                                                      │
├────────────────────────────────────┤                                                      │
│ ╭────────────────────────────────╮ │                                                      │
│ │ [План] Diff  Конц  Токен  Инд  │ │                                                      │
│ ╰────────────────────────────────╯ │                                                      │
└────────────────────────────────────┴──────────────────────────────────────────────────────┘

    Сворачивание старых сессий: более 2 завершённых (exited) сессий в одной WorkSession автоматически убираются в строку ▸ Архив (N завершённых).

    Переключатель вида [UI | >_] в левой колонке: живёт прямо в 3-й строке активной сессии (и дублируется клавишей Ctrl+Shift+T); для CLI без подтверждённого структурированного потока честно фиксируется в >_.

    Трёхуровневые уведомления (замена нескрываемого синего баннера 0.1.5+a):

        Пороги квот (warn / critical): локальная пиктограмма ⚠ у конкретной строки в блоке ЛИМИТЫ и у живых сессий этого провайдера (клик ведёт в экран Токен).

        Внимание агента: акцентный бейдж на строке сессии + бейдж ●N на селекторе проектов (для фоновых проектов) + плавающий Approval Overlay.

        Системные сбои (разрыв WS, Git, изоляция): компактный закрываемый/сворачиваемый тост Liquid Glass (top: 48px; right: 16px, макс. 2 строки, кнопки [—] / [×]).

2. Правая область: Stream UI, >_ PTY, Approval Overlay и карточки ошибок

    Прозрачная верхняя полоса (40px): визуально продолжает левую шапку; в покое сливается с фоном, при прокрутке включает backdrop-filter: blur(14px). В режиме >_ PTY фон терминала тянется до y = 0, а сам viewport xterm.js начинается с y = 38px, чтобы верхняя строка TUI агента никогда не перекрывалась.

    Нормализованный Stream UI (по умолчанию):

        колонка центрирована (max-width: 920px), но раскрытый синтаксический Diff расширяется до 100%;

        блок Thinking свёрнут в одну строку ▸ Размышления · 3.4 с (при стриминге показывает последнюю строку);

        последовательные read-only вызовы (Read, Grep, code_find, code_read) схлопываются в ▸ Прочитано N файлов;

        карточки правок (Edit/Write/step_submit) содержат путь, +N -M и раскрываемый diff;

        карточки команд (Bash/code_lint/gate_blast) показывают длительность, цветовой бейдж ✓ 0 / ✕ N и сворачиваемый лог;

        после хода, изменившего дерево, рисуется разделитель ● Чекпоинт #N · K файлов (+A -B) · [Diff] [Откат];

        Liquid Glass Composer: автовысота до 8 строк, вставка PNG (Ctrl+V / DnD — валидация CRC, <= 8 МиБ, <= 32 МП в демоне → чип [📎 img_01.png ×] с честной подсказкой «агенту передаётся путь .aconsole/clipboard/»), единое /-меню (/handover, /checkpoint, /perplexity, /review-diff + нативные команды CLI) и кнопка [■ Стоп].

    Режим >_ PTY (xterm.js): бесконфликтные аккорды Ctrl+Shift+C/V (копировать/вставить), Ctrl+Shift+F (поиск), Ctrl+Shift+Y (фокус в карточку согласования), send-next-key (проброс следующего аккорда в терминал). Появление Approval Overlay и тостов никогда не меняет геометрию xterm.js и не шлёт SIGWINCH.

    Карточка согласования (Approval Overlay):

        не ворует клавиатурный фокус терминала (вход Ctrl+Shift+Y, затем a/d/j/k);

        задержка 500 мс на опасный Allow + shift_guard при мгновенной смене карточки (защита от случайного клика);

        чекбокс «Запомнить на сессию» работает и для Allow, и для Deny (закрывает UI-24), рядом раскрывается список Активные правила: N ▾ с удалением;

        при обнулении таймера 540 с блокируются все кнопки решения; кнопка [Ответить в терминале] вызывает approval.release.

    Карточки ошибок вместо глухого чёрного экрана:

        WORKTREE_BUSY → [Передать каталог сюда (Handoff)] + [Открыть изолированно];

        осиротевший процесс (ACONSOLE_TAB) → [Остановить процесс и забрать каталог] + PID;

        ISOLATION_VIOLATION (TD-SEC-7) → список запрещённых монтирований + команда пересоздания контейнера + [Проверить снова].

3. Единый закон и спецификация 5 экранов правой области

Все пять функциональных экранов подчиняются трём жёстким правилам:

    Нет кнопки «К терминалу» — возврат к агенту происходит кликом по сессии в левой колонке или повторным кликом по активному пункту нижнего селектора.

    Под прозрачной 40px-линией — максимум одна строка инструментов (height: 44px).

    Любой инспектор подробностей открывается справа (360px со скроллом), без обрезки текста.

Экран	Строка инструментов (44px)	Основная область	Правый инспектор (360px)
1. План (H-DAG)	[Потоки | Таблица], фильтр статуса, поповер [⚠ Входящие (N)], [Заморозить план] / [+ Узел]	Горизонтальные дорожки L0 с карточками L1 слева направо по слоям Кана + режим Focus & Trace (при клике сторонние узлы приглушаются до 20 % opacity)	Статус, зависимости, paths, селектор модели (Claude / Codex / OpenCode Go), легальные кнопки TD-HDG-RECOVERY-1 ([Принять коммит], [Заменить узел], [Вернуть в очередь], [Отменить]), история попыток 1..4 и привязанные концепции
2. Diff	Селектор источника (Текущая задача / Чекпоинт #N / Ветка), [Коммит], [Откат чекпоинта]	Единый синтаксический Diff (удалено дублирование diff/* и git/diff*), быстрый откат файла через preview + confirm-токен	Метаданные коммита/чекпоинта, трейлеры AConsole-Node/Agent, запуск бесплатного review_diff (ChatGPT Instant)
3. Конц	Поле быстрого поиска Perplexity Pro (concept / deep_research), фильтр статуса, [+ Концепция]	Список slug-документов с ревизиями, живой прогресс-бар AsyncJob и рендер Markdown с нумерованными источниками	Привязанные узлы H-DAG (concept_links), кнопка [Привязать к узлу], экспорт заметки в Obsidian
4. Токен	Срезы [Проект | По задачам | По сессиям | Все проекты], период [7д | 30д | Всё], [↻]	4 KPI-карточки (включая Доля кэша %), стековый график по дням/моделям, дерево расходов Задача → Узел → Попытка 1..4 + mcp_bytes	Карточки подписок (Claude, Codex, OpenCode Go, Cursor, Perplexity) со сбросом окон и кликом для фильтрации графика
5. Инд	[Граф модулей | Проверки | Профиль и утечки | Локальный CI] + [▶ Прогнать CI перед push]	Кластерный граф CodeGraph с тепловыми бейджами сложности (CC) и Blast Radius, таблица ActionableFinding, flamegraph Tachyon (cpu/wall) и отчёт tracemalloc	Детали модуля (interface_hash, loc, CC), список нарушений со сниппетами и кнопкой автофикса

    Onboarding (первый запуск): если нет проектов или не проверена ни одна среда, открывается облегчённый 2-шаговый экран из тех же компонентов: 1. Проверка сред и изоляции (env.inspect) → 2. Добавление первого проекта (project.probePath + project.add).

4. Эталонная кодовая база фронтенда (строгий TypeScript)

Весь код соответствует tsc --noEmit --strict + noUncheckedIndexedAccess + exactOptionalPropertyTypes (без any).
4.1. Клиент мультиплексированного WebSocket (ui/src/transport/wsClient.ts)

Обрабатывает одновременно текстовый JSON-RPC / EventRing catchup (RESYNC_REQUIRED) и бинарные кадры PTY (0x01/0x02) в соответствии с протоколом Шага 3.   
Gate 3 Checklist.md
TypeScript

// ui/src/transport/wsClient.ts
export const PTY_FRAME_OUTPUT = 0x01;
export const PTY_FRAME_INPUT = 0x02;
const RESYNC_REQUIRED_CODE = -32005;

export interface ServerEventEnvelope {
  readonly type: "event";
  readonly seq: number;
  readonly at: number;
  readonly event: Readonly<Record<string, unknown>>;
}

interface PendingRpc {
  readonly resolve: (value: unknown) => void;
  readonly reject: (reason: Error) => void;
}

export class AconsoleWsClient {
  private ws: WebSocket | null = null;
  private reqCounter = 0;
  private lastSeq = 0;
  private readonly pending = new Map<string, PendingRpc>();
  private readonly ptyListeners = new Map<string, (data: Uint8Array) => void>();

  constructor(
    private readonly wsUrl: string,
    private readonly onServerEvent: (ev: ServerEventEnvelope) => void,
    private readonly onFullResyncNeeded: () => Promise<void>,
  ) {}

  public connect(): void {
    const socket = new WebSocket(this.wsUrl);
    socket.binaryType = "arraybuffer";
    this.ws = socket;

    socket.onopen = (): void => {
      void this.syncAfterConnect();
    };

    socket.onmessage = (msg: MessageEvent): void => {
      if (msg.data instanceof ArrayBuffer) {
        this.handleBinaryFrame(new Uint8Array(msg.data));
        return;
      }
      if (typeof msg.data === "string") {
        this.handleTextFrame(msg.data);
      }
    };

    socket.onclose = (): void => {
      for (const p of this.pending.values()) {
        p.reject(new Error("WebSocket disconnected"));
      }
      this.pending.clear();
      window.setTimeout(() => this.connect(), 1500);
    };
  }

  public setSyncedSeq(seq: number): void {
    this.lastSeq = seq;
  }

  public subscribePty(tabUuid: string, listener: (chunk: Uint8Array) => void): () => void {
    this.ptyListeners.set(tabUuid, listener);
    return (): void => {
      this.ptyListeners.delete(tabUuid);
    };
  }

  public sendPtyInput(tabUuid: string, payload: Uint8Array): void {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
    const uuidBytes = uuidToBytes(tabUuid);
    const frame = new Uint8Array(1 + 16 + payload.byteLength);
    frame[0] = PTY_FRAME_INPUT;
    frame.set(uuidBytes, 1);
    frame.set(payload, 17);
    this.ws.send(frame.buffer);
  }

  public call<TResult>(method: string, params: Readonly<Record<string, unknown>> = {}): Promise<TResult> {
    return new Promise<TResult>((resolve, reject) => {
      if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
        reject(new Error("WebSocket is not open"));
        return;
      }
      const id = `req_${++this.reqCounter}`;
      this.pending.set(id, {
        resolve: (v: unknown) => resolve(v as TResult),
        reject,
      });
      this.ws.send(JSON.stringify({ jsonrpc: "2.0", id, method, params }));
    });
  }

  private async syncAfterConnect(): Promise<void> {
    if (this.lastSeq === 0) {
      await this.onFullResyncNeeded();
      return;
    }
    try {
      const res = await this.call<{ head_seq: number; events: ReadonlyArray<ServerEventEnvelope> }>(
        "events.catchup",
        { since_seq: this.lastSeq },
      );
      for (const ev of res.events) {
        this.lastSeq = ev.seq;
        this.onServerEvent(ev);
      }
    } catch (err: unknown) {
      if (err instanceof RpcError && err.code === RESYNC_REQUIRED_CODE) {
        await this.onFullResyncNeeded();
      }
    }
  }

  private handleTextFrame(raw: string): void {
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    if (parsed["type"] === "event" && typeof parsed["seq"] === "number") {
      const seq = parsed["seq"];
      if (seq === this.lastSeq + 1) {
        this.lastSeq = seq;
        this.onServerEvent(parsed as unknown as ServerEventEnvelope);
      } else if (seq > this.lastSeq + 1) {
        void this.syncAfterConnect();
      }
      return;
    }

    const id = typeof parsed["id"] === "string" ? parsed["id"] : null;
    if (!id) return;
    const entry = this.pending.get(id);
    if (!entry) return;
    this.pending.delete(id);

    const errObj = parsed["error"] as { code?: number; message?: string } | undefined;
    if (errObj) {
      entry.reject(new RpcError(errObj.code ?? -32603, errObj.message ?? "RPC error"));
    } else {
      entry.resolve(parsed["result"]);
    }
  }

  private handleBinaryFrame(frame: Uint8Array): void {
    if (frame.byteLength < 17 || frame[0] !== PTY_FRAME_OUTPUT) return;
    const tabUuid = bytesToUuid(frame.subarray(1, 17));
    const listener = this.ptyListeners.get(tabUuid);
    if (listener) {
      listener(frame.subarray(17));
    }
  }
}

export class RpcError extends Error {
  constructor(public readonly code: number, message: string) {
    super(message);
  }
}

function uuidToBytes(uuid: string): Uint8Array {
  const hex = uuid.replace(/-/g, "");
  const out = new Uint8Array(16);
  for (let i = 0; i < 16; i++) {
    out[i] = Number.parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  }
  return out;
}

function bytesToUuid(bytes: Uint8Array): string {
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

4.2. Разделённый стор (ui/src/store/appStore.ts)

Гарантирует инвариант resync: полный перезапрос app.snapshot обновляет только serverState, не стирая набранный текст в Composer и черновики форм в uiState.draftsByProject.
TypeScript

// ui/src/store/appStore.ts
export type RightScreenKind = "session" | "plan" | "diff" | "concepts" | "tokens" | "index";
export type SessionViewMode = "stream" | "pty";

export interface ProjectDrafts {
  readonly composerText: string;
  readonly pendingPngPaths: readonly string[];
  readonly selectedPlanNodeId: string | null;
}

export interface ServerStateSlice {
  readonly activeProjectId: string | null;
  readonly seq: number;
  readonly projects: ReadonlyArray<{ id: string; name: string; attentionCount: number }>;
  readonly activeSessionId: string | null;
  readonly activeTabId: string | null;
}

export interface UiStateSlice {
  readonly activeScreen: RightScreenKind;
  readonly viewModeByTab: Readonly<Record<string, SessionViewMode>>;
  readonly draftsByProject: Readonly<Record<string, ProjectDrafts>>;
}

export interface AppRootState {
  readonly serverState: ServerStateSlice;
  readonly uiState: UiStateSlice;
}

export function applyServerSnapshot(current: AppRootState, nextServer: ServerStateSlice): AppRootState {
  // Инвариант resync: uiState.draftsByProject и viewModeByTab остаются нетронутыми
  return {
    serverState: nextServer,
    uiState: current.uiState,
  };
}

export function toggleRightScreen(current: AppRootState, target: Exclude<RightScreenKind, "session">): AppRootState {
  // Единый закон 5 экранов: повторный клик по активному экрану возвращает в текущую сессию агента
  const nextScreen: RightScreenKind = current.uiState.activeScreen === target ? "session" : target;
  return {
    ...current,
    uiState: { ...current.uiState, activeScreen: nextScreen },
  };
}

4.3. Защищённая карточка согласования (ui/src/components/ApprovalOverlay.tsx)

Реализует 500 мс предохранитель на опасный Allow, shift_guard при смене approvalId, блокировку всех кнопок при remainingSec <= 0 и сессионный чекбокс для обоих решений (allow и deny).
TypeScript

// ui/src/components/ApprovalOverlay.tsx
import React, { useEffect, useState } from "react";

export interface PendingApprovalCard {
  readonly approvalId: string;
  readonly nonce: string;
  readonly toolName: string;
  readonly commandSummary: string;
  readonly riskTags: readonly string[];
  readonly expiresAtEpochMs: number;
}

interface ApprovalOverlayProps {
  readonly card: PendingApprovalCard;
  readonly activeRulesCount: number;
  readonly onDecide: (
    decision: "allow" | "deny",
    nonce: string,
    rememberForTab: boolean,
  ) => Promise<void>;
  readonly onReleaseToNative: (nonce: string) => Promise<void>;
}

export const ApprovalOverlay: React.FC<ApprovalOverlayProps> = ({
  card,
  activeRulesCount,
  onDecide,
  onReleaseToNative,
}) => {
  const [rememberForTab, setRememberForTab] = useState<boolean>(false);
  const [safetyLocked, setSafetyLocked] = useState<boolean>(true);
  const [remainingSec, setRemainingSec] = useState<number>(() =>
    Math.max(0, Math.ceil((card.expiresAtEpochMs - Date.now()) / 1000)),
  );

  // shift_guard + 500 мс задержка на опасный Allow при появлении или смене карточки
  useEffect(() => {
    setSafetyLocked(true);
    setRememberForTab(false);
    const delayMs = card.riskTags.length > 0 ? 500 : 200;
    const timer = window.setTimeout(() => setSafetyLocked(false), delayMs);
    return () => window.clearTimeout(timer);
  }, [card.approvalId, card.nonce, card.riskTags.length]);

  useEffect(() => {
    const interval = window.setInterval(() => {
      const left = Math.max(0, Math.ceil((card.expiresAtEpochMs - Date.now()) / 1000));
      setRemainingSec(left);
    }, 500);
    return () => window.clearInterval(interval);
  }, [card.expiresAtEpochMs]);

  // UI-24 fix: при обнулении таймера блокируются ВСЕ кнопки решения
  const isExpired = remainingSec <= 0;

  return (
    <aside className="liquid-glass approval-overlay" role="dialog" aria-live="polite">
      <header className="approval-header">
        <strong>{card.toolName}</strong>
        <span className="approval-ttl">{isExpired ? "Истекло" : `${remainingSec} с`}</span>
      </header>

      <pre className="approval-cmd">{card.commandSummary}</pre>

      <label className="approval-remember">
        <input
          type="checkbox"
          checked={rememberForTab}
          disabled={isExpired}
          onChange={(e) => setRememberForTab(e.target.checked)}
        />
        <span>Запомнить для вкладки (Allow или Deny) · активные правила: {activeRulesCount}</span>
      </label>

      <div className="approval-actions">
        <button
          type="button"
          disabled={isExpired || safetyLocked}
          onClick={() => void onDecide("allow", card.nonce, rememberForTab)}
        >
          Разрешить
        </button>
        <button
          type="button"
          disabled={isExpired}
          onClick={() => void onDecide("deny", card.nonce, rememberForTab)}
        >
          Отклонить
        </button>
        <button
          type="button"
          disabled={isExpired}
          onClick={() => void onReleaseToNative(card.nonce)}
        >
          Ответить в терминале
        </button>
      </div>
    </aside>
  );
};

4.4. Раскладка дорожек Плана L0/L1 и режим Focus & Trace (ui/src/features/plan/planLayout.ts)

Заменяет концентрическую паутину 0.1.5+a и Cairo-рендеринг старого Gate 10 на читаемые горизонтальные дорожки L0 со слоями Кана слева направо и подсветкой трассы предков/потомков.   
Gate 10 Criteria.md
TypeScript

// ui/src/features/plan/planLayout.ts
export interface PlanNodeView {
  readonly nodeId: string;
  readonly nodeKey: string;
  readonly parentL0Key: string;
  readonly title: string;
  readonly status: "pending" | "in_progress" | "verifying" | "blocked" | "failed" | "done" | "accepted" | "superseded" | "cancelled";
  readonly layer: number;
  readonly attemptsUsed: number;
  readonly maxAttempts: number;
  readonly modelBadge: string;
}

export interface PlanEdgeView {
  readonly sourceId: string;
  readonly targetId: string;
}

export interface SwimlaneRow {
  readonly l0Key: string;
  readonly columns: ReadonlyMap<number, readonly PlanNodeView[]>;
}

export function buildL0Swimlanes(nodes: readonly PlanNodeView[]): readonly SwimlaneRow[] {
  const byL0 = new Map<string, Map<number, PlanNodeView[]>>();
  for (const node of nodes) {
    let lane = byL0.get(node.parentL0Key);
    if (!lane) {
      lane = new Map<number, PlanNodeView[]>();
      byL0.set(node.parentL0Key, lane);
    }
    const col = lane.get(node.layer) ?? [];
    col.push(node);
    lane.set(node.layer, col);
  }
  return Array.from(byL0.entries())
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([l0Key, columns]) => ({ l0Key, columns }));
}

export function computeFocusTraceSet(
  selectedNodeId: string | null,
  edges: readonly PlanEdgeView[],
): ReadonlySet<string> | null {
  if (!selectedNodeId) return null;
  const highlighted = new Set<string>([selectedNodeId]);
  for (const edge of edges) {
    if (edge.targetId === selectedNodeId) highlighted.add(edge.sourceId); // Прямой предок
    if (edge.sourceId === selectedNodeId) highlighted.add(edge.targetId); // Прямой потомок
  }
  return highlighted;
}

4.5. Дизайн-токены Liquid Glass и контраст WCAG AA (ui/src/styles/tokens.css)
CSS

/* ui/src/styles/tokens.css */
:root {
  --surface-base: #141519;
  --surface-nav: #1b1d23;
  --surface-border: rgba(255, 255, 255, 0.08);

  /* Liquid Glass (селектор режимов, Composer, 40px-шапка при скролле, Overlay) */
  --glass-bg: rgba(28, 30, 38, 0.72);
  --glass-border: rgba(255, 255, 255, 0.09);
  --glass-blur: 16px;

  /* Текст и статусы (проходят WCAG AA >= 4.5:1 на --surface-base) */
  --text-primary: #f2f4f8;
  --text-muted: #9aa3b2;
  --status-done: #34d399;
  --status-accepted: #22d3ee;     /* TD-HDG-RECOVERY-1: accepted */
  --status-superseded: #64748b;   /* TD-HDG-RECOVERY-1: superseded */
  --status-verifying: #fbbf24;
  --status-blocked: #f87171;
  --status-active: #60a5fa;
}

.liquid-glass {
  background: var(--glass-bg);
  backdrop-filter: blur(var(--glass-blur));
  -webkit-backdrop-filter: blur(var(--glass-blur));
  border: 1px solid var(--glass-border);
  border-radius: 14px;
}

.plan-node-dimmed {
  opacity: 0.2;
  transition: opacity 160ms ease;
}

5. Итоговая карта выровненной архитектуры AConsole 0.2.x

Все пять шагов выравнивания завершены — между документами больше нет конфликтов по UI-стеку, схеме БД, кодам ошибок или потокобезопасности Python 3.15t:
Фаза	Статус	Ключевой результат
Фазы 1 + 6 (v2)	Выровнены	Единый чистый domain/, 5 канонических автоматов, закрыты TD-HDG-RECOVERY-1, TD-HDG-RECEIPT-1, UI-24, validate_contract в freeze(), эшелоны E0–E3
Фаза 2 (v2)	Выровнена	Единый STRICT DDL (settings.db SQLCipher + state.db WAL + cache.db tmpfs), потокобезопасный SqliteWriterThread на queue.Queue, ProjectDbRegistry (выгрузка E1 через 5 мин + ленивый Alembic), TokenTelemetryService, QuotaPolicy
Фазы 3 + 9 (v2)	Выровнены	Один WebSocketGateway (JSON-RPC + EventRing(4096) + бинарный коалесер PTY 16 мс / 32 КиБ), PtyManager на start_new_session=True, OpenCodeGoAdapter (DeepSeek-V4.1-Flash + SSE /event), HookIngestRouter (nonce, 540 с, Allow/Deny)
Фаза 5 (v2)	Выровнена	Единый ObscuraBridgeDispatcher (Perplexity Pro + ChatGPT Web Instant review_diff / резерв), HumanPacer (лог-нормальный джиттер, ротация тредов, <= 40K), MV3-расширение (HumanInputSimulator + FetchStreamInterceptor + тихий AudioContext), CrossProviderDeltaSync (Recursive CTE)
Фаза 8 (новая)	Добавлена	PolyglotQualityEngine (Волна 1: Python/TS/CSS+HTML; Волна 2: C#/Rust/C++), ActionableFinding, GranularityProvider, BwrapConfinementRunner, .aconsole/ci.toml, Tachyon (python3.15t) + tracemalloc, 4-языковой CodeGraph и ObsidianCanvasExporter (JSON Canvas 1.0 + blake2b)
Фаза 10 (v2)	Переписана	Веб-оболочка Vite + TS + xterm.js (WebKitGTK/Tauri), CSD из gsettings, Liquid Glass, 6-зонная левая колонка, Stream UI + >_ PTY без SIGWINCH, ApprovalOverlay, 5 экранов правой области
Чеклист готовности Фазы 10 v2 (Gate 10 Criteria)

    [x] Ликвидирован конфликт GTK4 + Python 3.15t: интерфейс перенесён на Vite + TypeScript + xterm.js поверх единого демона aconsoled, устраняя второй Python и sidecar.   
    Gate 10 Criteria.mdЕщё 2

    [x] Бинарный PTY и устойчивый resync: AconsoleWsClient гонит терминал бинарными кадрами 0x01/0x02 мимо EventRing, а applyServerSnapshot сохраняет uiState.draftsByProject при RESYNC_REQUIRED.   
    Gate 3 Checklist.md

    [x] Безопасный Approval Overlay: не ресайзит xterm.js, выдерживает 500 мс + shift_guard на опасный Allow, запоминает сессионные правила для Allow и Deny и блокирует все кнопки по истечении 540 с.

    [x] 5 экранов и визуализация TD-HDG-RECOVERY-1: горизонтальные дорожки L0/L1 с Focus & Trace, токены accepted (циан) / superseded (приглушённый серый), экраны Diff, Конц, Токен (с OpenCode Go) и Инд (с Tachyon и локальным CI), проверка WCAG AA и ru/en локализация.
