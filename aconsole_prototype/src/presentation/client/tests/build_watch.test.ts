// @vitest-environment happy-dom
import { describe, expect, it, vi } from "vitest";
import { BuildWatch } from "../src/store/build_watch";

function page(script: string, served: string): { win: Window; reload: ReturnType<typeof vi.fn> } {
  document.head.innerHTML = `<script type="module" crossorigin src="${script}"></script>`;
  const reload = vi.fn();
  const win = {
    document, location: { href: "http://127.0.0.1:8765/", reload },
    fetch: vi.fn(async () => new Response(`<script type="module" crossorigin src="${served}"></script>`)),
    setInterval: vi.fn(), addEventListener: vi.fn(),
  } as unknown as Window;
  return { win, reload };
}

describe("BuildWatch", () => {
  it("reloads a page whose script is not the one the daemon serves", async () => {
    const { win, reload } = page("/assets/index-old.js", "/assets/index-new.js");
    new BuildWatch(win).start();
    await vi.waitFor(() => { expect(reload).toHaveBeenCalledOnce(); });
  });

  it("keeps a page that runs the served build", async () => {
    const { win, reload } = page("/assets/index-same.js", "/assets/index-same.js");
    new BuildWatch(win).start();
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(reload).not.toHaveBeenCalled();
  });
});
