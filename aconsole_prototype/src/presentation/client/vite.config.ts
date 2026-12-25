import { copyFile, readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { build } from "esbuild";
import { defineConfig, type Plugin } from "vite";

/** Content scripts cannot be modules, so each part of the companion is one plain file. */
function companion(): Plugin {
  let folder = "";
  return {
    name: "aconsole-companion",
    apply: "build",
    configResolved(config) { folder = resolve(config.root, config.build.outDir, "companion"); },
    async closeBundle() {
      await build({
        entryPoints: ["background", "bridge", "site", "overlay", "popup"].map((name) => resolve(import.meta.dirname, `companion/${name}.ts`)),
        outdir: folder, bundle: true, format: "iife", target: "chrome120",
        define: { ACONSOLE_SEND_PAUSE_MS: String(Number(process.env["ACONSOLE_E2E_SEND_PAUSE_MS"] ?? 20_000)) }, charset: "utf8", logLevel: "warning",
      });
      const read = async (name: string) =>
        JSON.parse(await readFile(resolve(import.meta.dirname, name), "utf8")) as Record<string, unknown>;
      const manifest = { ...await read("companion/manifest.json"), version: (await read("package.json"))["version"] };
      await writeFile(resolve(folder, "manifest.json"), JSON.stringify(manifest, null, 2));
      await copyFile(resolve(import.meta.dirname, "companion/popup.html"), resolve(folder, "popup.html"));
    },
  };
}

export default defineConfig({
  plugins: [companion()],
  server: {
    host: "127.0.0.1",
  },
  build: {
    outDir: "../../../pack/presentation",
    emptyOutDir: true,
  },
});
