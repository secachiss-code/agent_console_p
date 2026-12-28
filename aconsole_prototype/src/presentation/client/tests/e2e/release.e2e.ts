import { expect, test, type WebSocketRoute } from "@playwright/test";

const PROJECT = "prj_e2e_release";
const EPOCH = "epoch-e2e";
const WORK_PANELS = ["plan", "diff", "concepts", "tokens", "index", "web"] as const;

interface RpcFrame {
  readonly jsonrpc: string;
  readonly id?: number;
  readonly method?: string;
  readonly params?: Readonly<Record<string, unknown>>;
  readonly result?: unknown;
}

interface SessionRow {
  readonly session_id: string;
  readonly project_id: string;
  readonly title: string;
  readonly status: string;
}

interface SocketState {
  readonly ws: WebSocketRoute;
  readonly requests: RpcFrame[];
  closed: boolean;
}

test("installed-shape client loads a snapshot and every work panel", async ({
  page,
}) => {
  const sockets: SocketState[] = [];
  let latestSeq = 7;
  let sessions: readonly SessionRow[] = [
    session("ses-alpha", "Alpha"),
    session("ses-beta", "Beta"),
  ];
  let resyncOnReconnect = false;

  await page.routeWebSocket(/\/ws(?:\?.*)?$/, (ws) => {
    const state: SocketState = { ws, requests: [], closed: false };
    sockets.push(state);
    const index = sockets.length;
    if (index > 1) {
      latestSeq = 9;
      sessions = [session("ses-alpha", "Alpha updated"), session("ses-gamma", "Gamma")];
      resyncOnReconnect = true;
    }
    ws.onClose(() => {
      state.closed = true;
    });
    ws.onMessage((message) => {
      const frame = JSON.parse(message.toString()) as RpcFrame;
      state.requests.push(frame);
      if (frame.method === "app.snapshot" && frame.id !== undefined) {
        ws.send(
          JSON.stringify({
            jsonrpc: "2.0",
            id: frame.id,
            result: {
              epoch: EPOCH,
              snapshot: { seq: latestSeq, sessions, nodes: [] },
            },
          }),
        );
        return;
      }
      if (frame.method === "events.catchup" && frame.id !== undefined) {
        const since = Number(frame.params?.["since_seq"] ?? 0);
        if (resyncOnReconnect && since < latestSeq) {
          resyncOnReconnect = false;
          ws.send(
            JSON.stringify({
              jsonrpc: "2.0",
              id: frame.id,
              result: { resync_required: true, latest_seq: latestSeq },
            }),
          );
          return;
        }
        ws.send(
          JSON.stringify({
            jsonrpc: "2.0",
            id: frame.id,
            result: { epoch: EPOCH, latest_seq: latestSeq, events: [] },
          }),
        );
      }
    });
    ws.send(
      JSON.stringify({
        jsonrpc: "2.0",
        method: "events.hello",
        params: { project_id: PROJECT, epoch: EPOCH },
      }),
    );
  });

  await page.addInitScript(
    ([projectId]) => {
      (window as unknown as { __ACONSOLE_BOOTSTRAP__: unknown })
        .__ACONSOLE_BOOTSTRAP__ = {
        wsUrl: "ws://127.0.0.1:4173/ws",
        projectId,
        autoReconnect: true,
        reconnectDelayMs: 100,
        requestTimeoutMs: 5_000,
        helloTimeoutMs: 5_000,
      };
    },
    [PROJECT],
  );

  await page.goto("/");
  await expect(page.locator('[data-role="connection"]')).toHaveText(
    "Связь: Готово",
  );
  const sessionButtons = page.locator('[data-role="session-list"] .client-session-button');
  await expect(sessionButtons).toHaveCount(2);
  await expect(sessionButtons.first()).toHaveText("Alpha");

  await page.getByRole("button", { name: "Alpha", exact: true }).click();
  await expect(page.locator('[data-view="shell"]')).toBeVisible();
  await expect(page.locator('section[data-panel="terminal"]')).toHaveJSProperty("hidden", false);
  for (const panel of WORK_PANELS) {
    const button = page.locator(`button.shell-tab[data-panel="${panel}"]`);
    await button.click();
    await expect(button).toHaveAttribute("aria-pressed", "true");
    const host = page.locator(`section[data-panel="${panel}"]`);
    await expect(host).toHaveJSProperty("hidden", false);
    await expect(host).toHaveAttribute("data-active", "true");
  }

  const planTab = page.locator('button.shell-tab[data-panel="plan"]');
  await planTab.focus();
  await page.keyboard.press("Enter");
  await expect(
    page.locator('section[data-panel="plan"]'),
  ).toHaveJSProperty("hidden", false);
  await page.keyboard.press("Enter");
  await expect(
    page.locator('section[data-panel="terminal"]'),
  ).toHaveJSProperty("hidden", false);
  await expect(page.locator('[data-view="shell"]')).toHaveAttribute(
    "data-panel",
    "terminal",
  );

  expect(sockets[0]?.requests.map((frame) => frame.method)).toEqual([
    "app.snapshot",
    "events.catchup",
  ]);
  expect(sockets[0]?.requests[1]?.params?.["since_seq"]).toBe(7);

  sockets[0]?.ws.close();
  await expect
    .poll(() => sockets.length, { timeout: 5_000 })
    .toBeGreaterThanOrEqual(2);
  await expect(page.locator('[data-role="session-list"] .client-session-button')).toHaveCount(2);
  await expect(
    page.getByRole("button", { name: "Alpha updated", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Gamma", exact: true }),
  ).toBeVisible();
  const reconnected = sockets[1];
  expect(reconnected?.requests.map((frame) => frame.method)).toEqual([
    "events.catchup",
    "app.snapshot",
    "events.catchup",
  ]);
  expect(reconnected?.requests[0]?.params?.["since_seq"]).toBe(7);
  expect(reconnected?.requests[2]?.params?.["since_seq"]).toBe(9);
});

test("approval arming, focus, geometry, and PNG receipt stay in the browser", async ({
  page,
}) => {
  await page.goto("/tests/e2e/harness.html");
  const result = await page.evaluate(async () => {
    const overlayModule = await import("/src/views/approval_overlay.ts");
    const composerModule = await import("/src/views/composer_view.ts");

    const root = document.createElement("div");
    const terminal = document.createElement("div");
    terminal.tabIndex = 0;
    const geometry = { cols: 120, rows: 40 };
    (terminal as unknown as { cols: number }).cols = geometry.cols;
    (terminal as unknown as { rows: number }).rows = geometry.rows;
    (terminal as unknown as { geometry: typeof geometry }).geometry = geometry;
    document.body.append(root, terminal);
    terminal.focus();

    let now = 0;
    const timers: { handler: () => void; due: number }[] = [];
    const calls: { method: string; params: Readonly<Record<string, unknown>> }[] = [];
    const overlay = new overlayModule.ApprovalOverlay(root, {
      now: () => now,
      wallNow: () => now,
      setTimeout: (handler: () => void, delay: number) => {
        const entry = { handler, due: now + delay };
        timers.push(entry);
        return entry;
      },
      clearTimeout: (handle: unknown) => {
        const index = timers.indexOf(handle as { handler: () => void; due: number });
        if (index >= 0) {
          timers.splice(index, 1);
        }
      },
      rpc: {
        request: async (method: string, params: Readonly<Record<string, unknown>>) => {
          calls.push({ method, params });
          return { applied: true };
        },
      },
    });
    const runDue = (): void => {
      for (const timer of [...timers]) {
        if (timer.due <= now) {
          timers.splice(timers.indexOf(timer), 1);
          timer.handler();
        }
      }
    };
    const card = {
      approval_id: "apr-e2e",
      nonce: "nonce-e2e",
      tool_name: "Bash",
      command_summary: "rm -rf build",
      dangerous: true,
    };
    overlay.showApproval(card, terminal);
    const focused = document.activeElement === terminal;
    const initialDisabled = overlay.allowButton?.disabled === true;
    overlay.allow();
    const earlyCalls = calls.length;
    now = 500;
    runDue();
    const armedDisabled = overlay.allowButton?.disabled ?? true;
    const geometryPreserved =
      terminal.cols === geometry.cols && terminal.rows === geometry.rows;
    overlay.allowButton?.click();
    const afterCalls = calls.length;
    const sentNonce = calls[0]?.params?.["nonce"];

    overlay.showApproval({ ...card, approval_id: "apr-next", nonce: "nonce-next" }, terminal);
    const staleButton = overlay.allowButton;
    staleButton?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    const staleIgnored = calls.length === afterCalls;
    overlay.destroy();

    const composerRoot = document.createElement("div");
    document.body.append(composerRoot);
    const composer = new composerModule.ComposerView(composerRoot, {
      upload: async (_blob: Blob, sessionId: string) => ({
        attachment_id: "att-e2e",
        session_id: sessionId,
        width: 1,
        height: 1,
        size_bytes: 68,
      }),
    });
    composer.setText("keep this draft");
    const png = new Uint8Array([137, 80, 78, 71, 13, 10, 26, 10]);
    const valid = new File([png], "valid.png", { type: "image/png" });
    await composer.attach(valid, "ses-e2e");
    const chipText = composer.chips[0]?.textContent ?? "";
    const draftAfterValid = composer.text;
    const invalid = new File([new Uint8Array([1, 2, 3])], "bad.gif", {
      type: "image/gif",
    });
    await composer.attach(invalid, "ses-e2e");
    const chipCountAfterInvalid = composer.chips.length;
    const draftAfterInvalid = composer.text;

    return {
      focused,
      initialDisabled,
      earlyCalls,
      armedDisabled,
      geometryPreserved,
      afterCalls,
      sentNonce,
      staleIgnored,
      chipCount: composer.chips.length,
      chipText,
      draftAfterValid,
      chipCountAfterInvalid,
      draftAfterInvalid,
      lastRefusal: composer.lastRefusal?.reason ?? null,
    };
  });

  expect(result.focused).toBe(true);
  expect(result.initialDisabled).toBe(true);
  expect(result.earlyCalls).toBe(0);
  expect(result.armedDisabled).toBe(false);
  expect(result.geometryPreserved).toBe(true);
  expect(result.afterCalls).toBe(1);
  expect(result.sentNonce).toBe("nonce-e2e");
  expect(result.staleIgnored).toBe(true);
  expect(result.chipCount).toBe(1);
  expect(result.chipText).toContain("att-e2e");
  expect(result.draftAfterValid).toBe("keep this draft");
  expect(result.chipCountAfterInvalid).toBe(1);
  expect(result.draftAfterInvalid).toBe("keep this draft");
  expect(result.lastRefusal).toBe("unsupported-mime");
});

test("five panel renderers show their confirmed result", async ({ page }) => {
  await page.goto("/tests/e2e/harness.html");
  const text = await page.evaluate(async () => {
    const plan = await import("/src/views/plan_view.ts");
    const diff = await import("/src/views/diff_view.ts");
    const concept = await import("/src/views/concept_view.ts");
    const tokens = await import("/src/views/token_view.ts");
    const index = await import("/src/views/index_view.ts");

    const planRoot = document.createElement("div");
    const diffRoot = document.createElement("div");
    const conceptRoot = document.createElement("div");
    const tokenRoot = document.createElement("div");
    const indexRoot = document.createElement("div");
    document.body.append(planRoot, diffRoot, conceptRoot, tokenRoot, indexRoot);

    new plan.PlanView(planRoot).render(
      {
        plan_id: "pln-e2e",
        nodes: [
          { node_id: "n1", node_key: "L1-A", level: 1, status: "accepted", title: "Accepted node" },
          { node_id: "n2", node_key: "L1-B", level: 1, status: "superseded", title: "Superseded node" },
        ],
        edges: [["n1", "n2"]],
      },
      "n1",
    );
    new diff.DiffView(diffRoot).showDiff(
      { checkpointId: "cp-e2e", ref: "refs/aconsole/checkpoints/e2e", generation: 1 },
      {
        checkpoint_id: "cp-e2e",
        checkpoint_ref: "refs/aconsole/checkpoints/e2e",
        diff: "--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-old\n+new\n",
      },
    );
    new concept.ConceptView(conceptRoot).showConcept({
      project_id: "prj-e2e",
      slug: "release-concept",
      currentRevision: 2,
      title: "Release concept",
      body: "confirmed body",
      sources: [{ label: "source", url: "https://example.invalid/source" }],
    });
    new tokens.UsageView(tokenRoot).renderUsage(
      { dimension: "provider", projectId: "prj-e2e" },
      {
        rows: [
          { provider_id: "codex", input_tokens: 100, cache_read_tokens: 25, output_tokens: 10 },
        ],
      },
    );
    new index.IndexView(indexRoot).renderIndexMatches(
      [
        { path: "src/a.py", symbol_name: "alpha", line: 3, snippet: "def alpha()" },
        { path: "src/b.py", symbol_name: "beta", line: 8, snippet: "def beta()" },
      ],
      {
        status: "failed",
        findings: [
          { tool: "ruff", rule: "E501", severity: "error", path: "src/a.py", line: 3, message: "line too long" },
        ],
      },
    );
    return {
      plan: planRoot.textContent,
      diff: diffRoot.textContent,
      concept: conceptRoot.textContent,
      tokens: tokenRoot.textContent,
      index: indexRoot.textContent,
    };
  });

  expect(text.plan).toContain("Accepted node");
  expect(text.plan).toContain("Superseded node");
  expect(text.diff).toContain("+new");
  expect(text.concept).toContain("Release concept");
  expect(text.concept).toContain("confirmed body");
  expect(text.tokens).toContain("codex");
  expect(text.tokens).toContain("25");
  expect(text.index).toContain("alpha");
  expect(text.index).toContain("beta");
  expect(text.index).toContain("line too long");
});

function session(sessionId: string, title: string): SessionRow {
  return {
    session_id: sessionId,
    project_id: PROJECT,
    title,
    status: "active",
  };
}
