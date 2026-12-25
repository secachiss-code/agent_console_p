/** A real daemon with its data in ``folder`` and ``browser`` instead of Chrome. */
import { execFileSync, spawn } from "node:child_process";
import { join, resolve } from "node:path";

const APP = resolve(import.meta.dirname, "../../../../..");

export async function startDaemon(
  folder: string, browser: string,
): Promise<{ readonly url: string; stop(): Promise<void> }> {
  let client = process.env["ACONSOLE_E2E_CLIENT"];
  if (client === undefined) {
    client = join(folder, "client");
    execFileSync("node_modules/.bin/vite", ["build", "--outDir", client, "--emptyOutDir"],
      { cwd: resolve(import.meta.dirname, "../.."), stdio: "ignore",
        // The random pause stays, but the tests do not wait twenty seconds for each question.
        env: { ...process.env, ACONSOLE_E2E_SEND_PAUSE_MS: process.env["ACONSOLE_E2E_SEND_PAUSE_MS"] ?? "2000" } });
  }
  const daemon = spawn(resolve(APP, "../.venv/bin/python"),
    [join(APP, "tests/e2e/project_state_daemon.py"), client], {
      stdio: ["pipe", "pipe", "inherit"],
      env: {
        ...process.env, PYTHON_GIL: "0", LD_LIBRARY_PATH: "", DISPLAY: ":0",
        ACONSOLE_WEB_BROWSER: browser, XDG_DATA_HOME: join(folder, "data"),
        PYTHONPATH: process.env["ACONSOLE_E2E_SITE"] ?? join(APP, "src"),
      },
    });
  const url = await new Promise<string>((ready, fail) => {
    let output = "";
    daemon.stdout.on("data", (chunk: Buffer) => {
      output += chunk.toString();
      const address = /listening at (http:\S+)/.exec(output)?.[1];
      if (address) ready(address);
    });
    daemon.once("exit", (code) => { fail(new Error(`Daemon exited with ${code}: ${output}`)); });
  });
  return {
    url,
    async stop() {
      if (daemon.exitCode !== null || daemon.signalCode !== null) return;
      const ended = new Promise((done) => daemon.once("exit", done));
      daemon.kill("SIGTERM");
      await ended;
    },
  };
}
