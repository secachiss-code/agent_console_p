/** The few browser calls the companion uses. */
interface ChromeSender {
  readonly tab?: { readonly id?: number; readonly index: number; readonly windowId: number };
  readonly url?: string;
  /** The document that sent the message; it changes when the tab loads another page. */
  readonly documentId?: string;
  readonly frameId?: number;
}
interface ChromeArea {
  get(key: string | null): Promise<Record<string, unknown>>;
  set(items: Record<string, unknown>): Promise<void>;
  remove(key: string): Promise<void>;
}
interface ChromeDownload {
  readonly id: number;
  readonly url: string;
  /** The absolute path; it may be empty until the download is complete. */
  readonly filename: string;
  readonly state: "in_progress" | "interrupted" | "complete";
}
declare const chrome: {
  readonly runtime: {
    readonly id?: string;
    getManifest(): {
      readonly version_name: string;
      readonly content_scripts: readonly { readonly matches: string[]; readonly js: string[] }[];
    };
    reload(): void;
    sendMessage(message: unknown): Promise<unknown>;
    readonly onMessage: {
      addListener(listener: (message: unknown, sender: ChromeSender, reply: (value: unknown) => void) => boolean | void): void;
      removeListener(listener: unknown): void;
    };
    readonly onInstalled: { addListener(listener: () => void): void };
  };
  readonly storage: {
    readonly local: ChromeArea;
    readonly session: ChromeArea;
    readonly onChanged: { addListener(listener: (changes: Record<string, unknown>, area: string) => void): void };
  };
  readonly action: {
    setBadgeText(details: { text: string }): Promise<void>;
    setBadgeBackgroundColor(details: { color: string }): Promise<void>;
  };
  readonly tabs: {
    create(options: { url: string; active: boolean; index?: number; windowId?: number }): Promise<{ id?: number }>;
    query(filter: { url?: string[]; active?: boolean; lastFocusedWindow?: boolean }): Promise<{ id?: number }[]>;
    get(tab: number): Promise<{ readonly active: boolean }>;
    update(tab: number, change: { active?: boolean; url?: string }): Promise<unknown>;
    sendMessage(tab: number, message: unknown, options?: { documentId?: string; frameId?: number }): Promise<unknown>;
    readonly onRemoved: { addListener(listener: (tab: number) => void): void };
  };
  readonly downloads: {
    search(query: { id: number }): Promise<ChromeDownload[]>;
    readonly onCreated: { addListener(listener: (item: ChromeDownload) => void): void };
    readonly onChanged: {
      addListener(listener: (change: { readonly id: number; readonly state?: { readonly current?: string } }) => void): void;
    };
  };
  readonly scripting: { executeScript(options: { target: { tabId: number }; files: string[] }): Promise<unknown> };
};
