import type { WsClient } from "../../transport/ws_client";
import { messageOf } from "../../store/project_state_follower";
import { segmented } from "../../ui/glass";
import { afterPress } from "../../ui/press_gate";
import { button, el } from "../diagnostics/dom";
import { squarify } from "../diagnostics/treemap_layout";
import { band, CodeFileCard } from "./code_file_card";
import {
  type CodeMap, type MapFile, languageColor, number, option, readCode, type RoleFilter, ROLE_TITLES, shortTime,
} from "./code_types";

const WIDTH = 1000;
const HEIGHT = 600;
const TILES = 600;
const LABEL_AREA = 0.01;

/**
 * «Код → Обзор»: the project map right away. Area is the number of lines,
 * colour the language; the legend shows shares and filters. A file opens
 * its card beside the map, or in place of it on a narrow panel.
 */
export class CodeMapView {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private readonly counts: HTMLElement;
  private readonly legend: HTMLElement;
  private readonly map: HTMLElement;
  private readonly side: HTMLElement;
  private readonly complex: HTMLElement;
  private readonly tables: HTMLElement;
  private readonly report: HTMLSelectElement;
  private expanded = false;
  private readonly card: CodeFileCard;
  private readonly find: HTMLInputElement;
  private role: RoleFilter = "source";
  private language = "";
  private data: CodeMap | null = null;
  private request = 0;

  constructor(doc: Document, private readonly client: WsClient, private readonly sessionId: string) {
    this.doc = doc;
    this.element = el(doc, "section", "code-overview");
    this.element.setAttribute("aria-label", "Обзор проекта");
    const tools = el(doc, "div", "code-tools");
    tools.append(segmented<RoleFilter>(doc, "Назначение файлов",
      [["source", "Исходники"], ["test", "Тесты"], ["ci", "CI/CD"], ["all", "Все"]],
      this.role, (role) => { this.role = role; this.language = ""; void this.reload(); }));
    this.counts = el(doc, "span", "diag-muted code-counts");
    tools.append(this.counts);
    const body = el(doc, "div", "code-overview-body");
    const mapCard = el(doc, "section", "code-map-card");
    mapCard.setAttribute("aria-label", "Карта проекта");
    this.legend = el(doc, "div", "code-legend");
    this.legend.setAttribute("role", "group");
    this.legend.setAttribute("aria-label", "Языки: доля строк, нажатие — фильтр");
    this.find = el(doc, "input", "code-find");
    this.find.type = "search";
    this.find.placeholder = "Найти на карте по пути";
    this.find.setAttribute("aria-label", "Найти на карте по пути");
    this.find.addEventListener("input", () => { this.drawMap(); });
    this.map = el(doc, "div", "code-map");
    this.map.setAttribute("role", "group");
    this.map.setAttribute("aria-label", "Файлы: площадь — строки, цвет — язык");
    const heading = el(doc, "div", "code-map-heading");
    heading.append(el(doc, "h3", "", "Карта проекта"), this.find);
    mapCard.append(heading, this.map, this.legend);
    this.side = el(doc, "div", "code-side");
    this.complex = el(doc, "section", "code-complex");
    this.card = new CodeFileCard(doc, client, sessionId, () => { this.closeFile(); }, () => { void this.reload(); });
    this.card.element.hidden = true;
    this.side.append(this.complex, this.card.element);
    body.append(mapCard, this.side);
    this.tables = el(doc, "section", "code-tables");
    this.report = el(doc, "select");
    this.report.setAttribute("aria-label", "Показатели проекта");
    const reportHeading = el(doc, "div", "code-report-heading");
    reportHeading.append(el(doc, "h3", "", "Статистика"), this.report);
    this.tables.append(reportHeading);
    this.report.addEventListener("change", () => {
      if (this.data) this.drawTables(this.data);
    });
    this.map.append(el(doc, "p", "diag-loading", "Загрузка карты…"));
    this.complex.append(el(doc, "h3", "", "Сложные функции"), el(doc, "p", "diag-loading", "Загрузка…"));
    this.element.append(tools, body, this.tables);
  }

  /** Background refreshes keep the filter, the chosen file and the scroll. */
  async reload(): Promise<void> {
    const request = ++this.request;
    try {
      const data = await readCode<CodeMap>(this.client, this.sessionId, { view: "map", role: this.role });
      if (request !== this.request) return;
      afterPress(this.doc, "code-map", () => {
        this.data = data;
        this.draw();
      });
    } catch (error) {
      if (request === this.request) this.map.replaceChildren(el(this.doc, "p", "diag-empty", messageOf(error)));
    }
  }

  openFile(path: string, line?: number): void {
    this.element.dataset.detail = "open";
    this.complex.hidden = true;
    this.card.element.hidden = false;
    this.markChosen(path);
    void this.card.open(path, line);
  }

  private closeFile(): void {
    delete this.element.dataset.detail;
    this.card.path = "";
    this.card.element.hidden = true;
    this.complex.hidden = false;
    this.markChosen("");
    this.map.querySelector<HTMLElement>(".code-tile")?.focus();
  }

  private draw(): void {
    const data = this.data;
    if (data === null) return;
    this.drawLegend(data);
    this.drawMap();
    this.drawComplex(data);
    this.drawTables(data);
  }

  private drawLegend(data: CodeMap): void {
    const doc = this.doc;
    const total = data.total.lines || 1;
    const chips: HTMLElement[] = data.languages.slice(0, 8).map((share) => {
      const name = share.language ?? "";
      const chip = button(doc, "", () => {
        this.language = this.language === name ? "" : name;
        this.drawLegend(data);
        this.drawMap();
      }, "code-chip");
      chip.setAttribute("aria-pressed", String(this.language === name));
      const dot = el(doc, "span", "code-dot");
      dot.style.background = languageColor(name);
      chip.append(dot, el(doc, "span", "", name || "другое"),
        el(doc, "span", "diag-num", `${Math.round((share.lines / total) * 100)}%`));
      return chip;
    });
    const rest = data.languages.slice(8).reduce((sum, share) => sum + share.lines, 0);
    if (rest > 0) chips.push(el(doc, "span", "diag-muted", `Другие языки ${Math.round((rest / total) * 100)}%`));
    const notes = data.coverage.filter((row) => row.metrics !== "ok" && row.files > 0).map((row) =>
      row.metrics === "syntax_error" ? `с ошибкой разбора: ${row.files}` : `без расчёта сложности: ${row.files}`);
    if (notes.length) chips.push(el(doc, "span", "diag-muted", notes.join(" · ")));
    this.legend.replaceChildren(...chips);
  }

  private drawMap(): void {
    const doc = this.doc;
    const data = this.data;
    if (data === null) return;
    const needle = this.find.value.trim().toLowerCase();
    const files = data.files.filter((file) => (!this.language || file.language === this.language)
      && (!needle || file.path.toLowerCase().includes(needle))).slice(0, TILES);
    this.counts.textContent = `${number(data.total.files)} файлов · ${number(data.total.lines)} строк` +
      (files.length < data.total.files ? ` · на карте ${number(files.length)}` : "");
    if (!files.length) {
      this.map.replaceChildren(el(doc, "p", "diag-empty", data.files.length
        ? "Нет файлов под фильтром." : "Индекс ещё не знает файлов этой группы."));
      return;
    }
    // Keep files in size order within each language so the legend reads as regions.
    const groups = new Map<string, MapFile[]>();
    for (const file of files) {
      const group = groups.get(file.language);
      if (group) group.push(file);
      else groups.set(file.language, [file]);
    }
    const areas = [...groups.values()].map((members) => {
      const sizes = members.map((file) => Math.max(1, file.lines));
      return { members, sizes, total: sizes.reduce((sum, size) => sum + size, 0) };
    }).sort((a, b) => b.total - a.total);
    const regions = squarify(areas.map((area) => area.total), { x: 0, y: 0, w: WIDTH, h: HEIGHT });
    const tiles = areas.flatMap(({ members, sizes }, index) => {
      const rects = squarify(sizes, regions[index]!);
      return members.map((file, at) => this.tile(file, rects[at]!));
    });
    this.map.replaceChildren(...tiles);
    this.markChosen(this.card.path);
  }

  private tile(file: MapFile, rect: { x: number; y: number; w: number; h: number }): HTMLElement {
    const doc = this.doc;
    const tile = button(doc, "", () => { this.openFile(file.path); }, "code-tile");
    tile.dataset.path = file.path;
    tile.style.left = `${(rect.x / WIDTH) * 100}%`;
    tile.style.top = `${(rect.y / HEIGHT) * 100}%`;
    tile.style.width = `${(rect.w / WIDTH) * 100}%`;
    tile.style.height = `${(rect.h / HEIGHT) * 100}%`;
    tile.style.setProperty("--tile", languageColor(file.language));
    const name = file.path.split("/").pop() ?? file.path;
    tile.title = `${file.path} — ${number(file.lines)} строк, ${file.language || "язык не определён"}, ` +
      `${ROLE_TITLES[file.role] ?? file.role}`;
    tile.setAttribute("aria-label", tile.title);
    if ((rect.w * rect.h) / (WIDTH * HEIGHT) >= LABEL_AREA) {
      tile.append(el(doc, "span", "code-tile-name", name), el(doc, "span", "code-tile-lines", `${number(file.lines)} строк`));
    }
    return tile;
  }

  /** Exact numbers beside the map: languages, roles, symbols, recent changes, largest files. */
  private drawTables(data: CodeMap): void {
    const doc = this.doc;
    const total = data.total.lines || 1;
    const languages = data.languages.map((share) => [share.language || "другое", share.files, share.lines,
      `${Math.round((share.lines / total) * 100)}%`] as const);
    const roleTotal = data.roles.reduce((sum, share) => sum + share.lines, 0) || 1;
    const roles = data.roles.map((share) => [ROLE_TITLES[share.role ?? ""] ?? share.role ?? "", share.files,
      share.lines, `${Math.round((share.lines / roleTotal) * 100)}%`] as const);
    const words: Record<string, string> = { function: "функции", async_function: "асинхронные функции",
      class: "классы", method: "методы", interface: "интерфейсы", type: "типы", struct: "структуры",
      enum: "перечисления" };
    const symbols = (data.symbols ?? []).map((row) => [words[row.kind] ?? row.kind, row.count] as const);
    const recent = data.recent ?? [];
    const changes: Record<string, string> = { added: "новый", modified: "изменён", removed: "удалён" };
    const largest = data.files.slice(0, 10);

    const reports: {
      title: string;
      head: string[];
      rows: readonly (readonly (string | number)[])[];
      open?: (index: number) => void;
    }[] = [
      { title: "Языки", head: ["Язык", "Файлов", "Строк", "Доля"], rows: languages, open: (index) => {
        this.language = data.languages[index]?.language ?? "";
        this.drawLegend(data);
        this.drawMap();
      } },
      { title: "Назначение файлов (весь проект)", head: ["Назначение", "Файлов", "Строк", "Доля"], rows: roles },
      { title: "Символы", head: ["Вид", "Количество"], rows: symbols },
      { title: "Последние изменения", head: ["Файл", "Изменение", "Обнаружено"],
        rows: recent.map((row) => [row.path, changes[row.change] ?? row.change, shortTime(row.detected_at_ms)]),
        open: (index) => { const row = recent[index]; if (row && row.change !== "removed") this.openFile(row.path); } },
      { title: "Самые большие файлы", head: ["Файл", "Строк", "Язык"],
        rows: largest.map((file) => [file.path, file.lines, file.language || "—"]),
        open: (index) => { const file = largest[index]; if (file) this.openFile(file.path); } },
    ];
    if (!this.report.options.length) {
      reports.forEach(({ title }) => this.report.append(option(doc, title, title)));
    }
    const { title, head, rows, open } = reports[this.report.selectedIndex] ?? reports[0]!;
    const box = el(doc, "div", "code-table-card");
    this.tables.querySelector(".code-table-card")?.remove();
    this.tables.append(box);
    if (!rows.length) {
      box.append(el(doc, "p", "diag-muted", "Нет данных."));
      return;
    }
    const grid = el(doc, "table", "code-table");
    grid.setAttribute("aria-label", title);
    const tr = el(doc, "tr");
    for (const name of head) tr.append(el(doc, "th", "", name));
    grid.append(el(doc, "thead"));
    grid.tHead?.append(tr);
    const tbody = el(doc, "tbody");
    rows.forEach((row, index) => {
      const line = el(doc, "tr");
      row.forEach((cell, at) => {
        const td = el(doc, "td", typeof cell === "number" ? "diag-num" : at === 0 ? "code-table-name" : "",
          typeof cell === "number" ? number(cell) : cell);
        td.dataset.label = head[at] ?? "";
        if (at === 0 && open) {
          const text = String(cell);
          const link = button(doc, text.split("/").slice(-2).join("/"), () => { open(index); }, "diag-link");
          link.title = text;
          td.replaceChildren(link);
        }
        line.append(td);
      });
      tbody.append(line);
    });
    grid.append(tbody);
    box.append(grid);
  }

  private markChosen(path: string): void {
    this.map.querySelectorAll<HTMLElement>(".code-tile").forEach((tile) => {
      tile.setAttribute("aria-current", String(tile.dataset.path === path));
    });
  }

  private drawComplex(data: CodeMap): void {
    const doc = this.doc;
    const title = el(doc, "h3", "", "Сложные функции");
    if (!data.complex.length) {
      this.complex.replaceChildren(title, el(doc, "p", "diag-muted", "Функций с расчётом сложности нет."));
      return;
    }
    const list = el(doc, "ol", "code-complex-list");
    const preview = 5;
    for (const fn of data.complex) {
      const item = el(doc, "li");
      const pick = button(doc, "", () => { this.openFile(fn.path, fn.line_start); }, "code-complex-item");
      pick.dataset.band = band(fn.complexity);
      const location = `${fn.path}:${fn.line_start}`;
      pick.title = `${fn.qualname} — ${location}`;
      const score = el(doc, "span", "diag-num code-complexity", String(fn.complexity));
      score.setAttribute("aria-label", `Сложность ${fn.complexity}`);
      pick.append(el(doc, "span", "code-complex-name", fn.qualname),
        el(doc, "span", "diag-place", location.split("/").pop()), score);
      item.append(pick);
      list.append(item);
    }
    this.complex.replaceChildren(title, list);
    if (list.children.length <= preview) return;
    const toggle = button(doc, "", () => {
      this.expanded = !this.expanded;
      update();
    }, "code-more");
    const update = (): void => {
      list.querySelectorAll("li").forEach((row, index) => {
        row.hidden = !this.expanded && index >= preview;
      });
      toggle.setAttribute("aria-expanded", String(this.expanded));
      toggle.textContent = this.expanded ? "Свернуть" : `Показать все (${list.children.length})`;
    };
    update();
    this.complex.append(toggle);
  }
}
