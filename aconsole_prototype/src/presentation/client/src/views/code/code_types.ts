/** Answers of ``workspace.readPanel`` for the screens of «Код». */
import type { JsonValue, WsClient } from "../../transport/ws_client";

export type RoleFilter = "source" | "test" | "ci" | "all";
export type CodeScreen = "overview" | "diff" | "git";
export type ChangeMode = "worktree" | "staged" | "head" | "commit" | "between" | "local";

export interface MapFile {
  readonly path: string; readonly language: string; readonly role: string;
  readonly lines: number; readonly metrics: string;
}
export interface Share { readonly language?: string; readonly role?: string; readonly files: number; readonly lines: number }
export interface ComplexFunction {
  readonly path: string; readonly qualname: string; readonly name: string;
  readonly line_start: number; readonly line_end: number; readonly complexity: number;
}
export interface CodeMap {
  readonly role: RoleFilter;
  readonly files: readonly MapFile[];
  readonly total: { readonly files: number; readonly lines: number };
  readonly shown: number;
  readonly languages: readonly Share[];
  readonly roles: readonly Share[];
  readonly coverage: readonly { readonly metrics: string; readonly files: number }[];
  readonly complex: readonly ComplexFunction[];
  readonly symbols?: readonly { readonly kind: string; readonly count: number }[];
  readonly recent?: readonly { readonly path: string; readonly change: string; readonly detected_at_ms: number }[];
}
export interface FunctionDetail {
  readonly qualname: string; readonly name: string; readonly line_start: number;
  readonly line_end: number; readonly complexity: number; readonly test: number;
  readonly points: readonly (readonly [string, number])[];
}
export interface FileDetail {
  readonly path: string; readonly language: string; readonly language_source: string;
  readonly language_detail: string; readonly role: string; readonly role_source: string;
  readonly role_detail: string; readonly lines: number; readonly inline_tests: number;
  readonly metrics: string; readonly functions: readonly FunctionDetail[]; readonly text: string;
  readonly state: { readonly state: string; readonly error: string } | null;
  readonly overrides: readonly { readonly pattern: string; readonly role: string }[];
}
export interface ChangedFile {
  readonly path: string; readonly status: string; readonly old_path?: string;
  readonly added?: number | null; readonly removed?: number | null; readonly binary?: boolean;
  readonly role?: string; readonly detected_at_ms?: number | null; readonly has_base?: boolean;
}
export interface ChangeList {
  readonly mode: ChangeMode; readonly repository: boolean;
  readonly files: readonly ChangedFile[]; readonly empty?: string;
}
export interface Patch { readonly path: string; readonly diff: string; readonly truncated?: boolean; readonly note?: string }
export interface GitRef {
  readonly name: string; readonly ref: string; readonly oid: string; readonly current: boolean;
  readonly remote: boolean; readonly upstream: string; readonly track: string; readonly at_ms: number | null;
}
export interface GitRow {
  readonly graph: string; readonly oid?: string; readonly parents?: readonly string[];
  readonly author?: string; readonly at_ms?: number | null; readonly refs?: readonly string[];
  readonly subject?: string;
}
export interface GitOverview {
  readonly repository: boolean; readonly empty?: boolean; readonly head?: string;
  readonly branch?: string; readonly detached?: boolean; readonly linked_worktree?: boolean;
  readonly merging?: boolean; readonly conflicts?: readonly string[];
  readonly refs?: readonly GitRef[]; readonly history?: readonly GitRow[];
}

/** What a comparison shows; ``target``/``base`` name commits or branches. */
export interface Comparison {
  readonly mode: ChangeMode; readonly target?: string; readonly base?: string; readonly parent?: number;
  readonly title?: string;
}

export async function readCode<T>(
  client: WsClient, sessionId: string, params: Record<string, JsonValue>,
): Promise<T> {
  const result = await client.request("workspace.readPanel", {
    session_id: sessionId, panel: "index", ...params,
  }) as { readonly data: T };
  return result.data;
}

export const ROLE_TITLES: Readonly<Record<string, string>> = {
  source: "Исходники", test: "Тесты", ci: "CI/CD", docs: "Документация", config: "Конфигурация",
  generated: "Сгенерированные", dependency: "Зависимости", other: "Другое",
};
export const SOURCE_TITLES: Readonly<Record<string, string>> = {
  extension: "по расширению", name: "по имени файла", shebang: "по первой строке", folder: "по каталогу",
  path: "по пути", tool: "по настройке тестов", override: "задано для проекта", default: "по умолчанию",
  unknown: "не определён",
};
export const STATUS_TITLES: Readonly<Record<string, string>> = {
  M: "изменён", A: "новый", D: "удалён", R: "переименован", C: "скопирован", "?": "не отслеживается",
  U: "конфликт", T: "сменил тип",
};

export function number(value: number): string { return value.toLocaleString("ru"); }

/** A stable colour per language, the same on the map, the legend and the cards. */
export function languageColor(language: string): string {
  const fixed: Record<string, number> = { python: 210, typescript: 195, rust: 25, csharp: 275, javascript: 50,
    markdown: 140, shell: 95, json: 330, toml: 300, yaml: 170, css: 260, html: 10 };
  let hue = fixed[language];
  if (hue === undefined) {
    hue = 0;
    for (const char of language) hue = (hue * 31 + char.charCodeAt(0)) % 360;
  }
  return `hsl(${hue} 55% 52%)`;
}

export function shortTime(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "";
  return new Date(ms).toLocaleString("ru", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

export function option(doc: Document, text: string, value: string): HTMLOptionElement {
  const node = doc.createElement("option");
  node.textContent = text;
  node.value = value;
  return node;
}
