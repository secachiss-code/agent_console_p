/** One project known to the daemon, as `project.list` returns it. */
export interface ProjectEntry {
  readonly project_id: string;
  readonly name: string;
  readonly root: string;
  readonly current: boolean;
  readonly exists: boolean;
  readonly state: "closed" | "opening" | "open" | "warning" | "closing";
  readonly epoch: string | null;
  /** Agents or tasks work in it. */
  readonly busy: boolean;
  readonly closes_at_ms: number | null;
}

const STATES = ["closed", "opening", "open", "warning", "closing"] as const;

export function readProjects(raw: unknown): readonly ProjectEntry[] {
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((row: unknown) => {
    if (typeof row !== "object" || row === null) return [];
    const r = row as Record<string, unknown>;
    return typeof r["project_id"] === "string" && typeof r["root"] === "string"
      ? [{
          project_id: r["project_id"],
          name: typeof r["name"] === "string" ? r["name"] : r["root"],
          root: r["root"],
          current: r["current"] === true,
          exists: r["exists"] !== false,
          state: STATES.find((state) => state === r["state"]) ?? "closed",
          epoch: typeof r["epoch"] === "string" ? r["epoch"] : null,
          busy: r["busy"] === true,
          closes_at_ms: typeof r["closes_at_ms"] === "number" ? r["closes_at_ms"] : null,
        }]
      : [];
  });
}

/** Whether a browser can work in the project now. */
export function isOpen(project: ProjectEntry): boolean {
  return (project.state === "open" || project.state === "warning") && project.epoch !== null;
}

/** Projects with the same folder name are told apart by the parent folder. */
export function labelOf(project: ProjectEntry, all: readonly ProjectEntry[]): string {
  const twin = all.some((other) => other !== project && other.name === project.name);
  const parent = project.root.split("/").at(-2);
  return twin && parent ? `${project.name} (${parent})` : project.name;
}

export function remaining(closesAt: number, now: number = Date.now()): string {
  const seconds = Math.max(0, Math.ceil((closesAt - now) / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

/** Why the daemon did not take a request, for a person. */
export function explain(cause: unknown, projects: readonly ProjectEntry[]): string {
  const details = detailsOf(cause);
  if (details["reason"] === "limit") {
    const next = projects.filter((item) => item.closes_at_ms !== null)
      .sort((a, b) => (a.closes_at_ms ?? 0) - (b.closes_at_ms ?? 0))[0];
    return `Открыто проектов: ${String(details["limit"])}, это предел. ` + (next?.closes_at_ms
      ? `Ближайшим закроется «${next.name}», через ${remaining(next.closes_at_ms)}.`
      : "Закройте один из открытых проектов и повторите.");
  }
  if (details["reason"] === "closing") {
    return "Проект ещё закрывается. Повторите через несколько секунд.";
  }
  if (details["reason"] === "opening") return "Проект ещё открывается.";
  if (cause instanceof Error && cause.message) return cause.message;
  if (typeof cause === "object" && cause !== null && "message" in cause &&
    typeof cause.message === "string") return cause.message;
  return String(cause);
}

function detailsOf(cause: unknown): Record<string, unknown> {
  if (typeof cause !== "object" || cause === null) return {};
  const row = cause as Record<string, unknown>;
  for (const value of [row["data"], row["details"]]) {
    if (typeof value !== "object" || value === null) continue;
    const inner = (value as Record<string, unknown>)["details"];
    return (typeof inner === "object" && inner !== null ? inner : value) as Record<string, unknown>;
  }
  return {};
}
