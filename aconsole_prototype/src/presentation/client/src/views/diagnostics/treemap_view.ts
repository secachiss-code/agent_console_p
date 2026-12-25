import type { FindingGroup, GroupsPage } from "../../contracts/finding_group";
import type { DiagnosticsStore } from "../../store/diagnostics_store";
import { messageOf } from "../../store/project_state_follower";
import type { JsonValue, WsClient } from "../../transport/ws_client";
import { button, el, worst } from "./dom";
import { findings, plural } from "./labels";
import { squarify } from "./treemap_layout";

const CHILDREN = 100;
const WIDTH = 1000;
const HEIGHT = 560;
const LABEL_AREA = 0.012;

/**
 * The map of where findings gather: a rectangle per folder or file of the
 * present level, its area the number of findings, its colour the worst one.
 * A folder goes one level down, a file opens its findings in the list. The
 * table under the map names every child with exact numbers.
 */
export class TreemapView {
  readonly element: HTMLElement;
  private readonly doc: Document;
  private readonly crumbs: HTMLElement;
  private readonly map: HTMLElement;
  private readonly table: HTMLElement;
  private readonly note: HTMLElement;
  private parent = "";
  private request = 0;

  constructor(
    doc: Document, private readonly client: WsClient, private readonly sessionId: string,
    private readonly store: DiagnosticsStore,
  ) {
    this.doc = doc;
    this.element = el(doc, "section", "diag-treemap");
    this.element.setAttribute("aria-label", "Карта замечаний по папкам");
    const head = el(doc, "div", "diag-treemap-head");
    this.crumbs = el(doc, "nav", "diag-crumbs");
    this.crumbs.setAttribute("aria-label", "Уровень карты");
    this.note = el(doc, "span", "diag-muted");
    head.append(this.crumbs, this.note);
    this.map = el(doc, "div", "diag-treemap-map");
    this.map.setAttribute("role", "group");
    this.map.setAttribute("aria-label", "Папки и файлы, площадь — число замечаний");
    this.table = el(doc, "table", "diag-treemap-table");
    const unit = el(doc, "p", "diag-muted",
      "Площадь — число найденных замечаний, цвет — самая серьёзная важность внутри. " +
      "Это не доля проверенного кода.");
    this.element.append(head, this.map, unit, this.table);
  }

  async reload(): Promise<void> {
    const request = ++this.request;
    if (!this.parent && this.store.filters.path) this.parent = this.store.filters.path;
    let page: GroupsPage;
    try {
      page = await this.load(this.parent);
      if (request !== this.request) return;
      if (page.total === 0 && this.parent) {
        // The folder is gone: up to the nearest level that still has findings.
        const lost = this.parent;
        while (page.total === 0 && this.parent) {
          this.parent = this.parent.includes("/") ? this.parent.slice(0, this.parent.lastIndexOf("/")) : "";
          page = await this.load(this.parent);
        }
        if (request !== this.request) return;
        this.note.textContent = `Папки ${lost} больше нет в результатах; показан уровень выше.`;
      } else {
        this.note.textContent = "";
      }
    } catch (error) {
      if (request === this.request) this.map.replaceChildren(el(this.doc, "p", "diag-empty", messageOf(error)));
      return;
    }
    this.draw(page);
  }

  private load(parent: string): Promise<GroupsPage> {
    return this.client.request("analysis.groups", {
      session_id: this.sessionId, ...this.store.query({ path: "" }), group_by: "directory",
      parent, limit: CHILDREN,
    } as unknown as Record<string, JsonValue>) as Promise<GroupsPage>;
  }

  private draw(page: GroupsPage): void {
    const doc = this.doc;
    this.drawCrumbs(page);
    const items = page.items;
    if (!items.length) {
      this.map.replaceChildren(el(doc, "p", "diag-empty", "Замечаний нет."));
      this.table.replaceChildren();
      return;
    }
    const rects = squarify(items.map((item) => item.count), { x: 0, y: 0, w: WIDTH, h: HEIGHT });
    const tiles = items.map((item, index) => this.tile(item, rects[index]!, page.total));
    this.map.replaceChildren(...tiles);
    const shown = items.reduce((sum, item) => sum + item.count, 0);
    if (page.next_cursor) {
      this.map.append(el(doc, "p", "diag-muted",
        `Ещё ${plural(page.groups - items.length, "элемент", "элемента", "элементов")} ` +
        `(${findings(page.total - shown)}) — сузьте фильтр или откройте папку в списке.`));
    }
    this.drawTable(items);
  }

  private tile(item: FindingGroup, rect: { x: number; y: number; w: number; h: number },
    total: number): HTMLElement {
    const doc = this.doc;
    const path = item.path ?? "";
    const name = path.split("/").pop() ?? path;
    const tile = button(doc, "", () => { this.enter(item); }, "diag-tile");
    tile.dataset.severity = worst(item.errors, item.warnings);
    tile.dataset.leaf = String(item.leaf);
    tile.dataset.key = `tile:${item.path}`;
    tile.style.left = `${(rect.x / WIDTH) * 100}%`;
    tile.style.top = `${(rect.y / HEIGHT) * 100}%`;
    tile.style.width = `${(rect.w / WIDTH) * 100}%`;
    tile.style.height = `${(rect.h / HEIGHT) * 100}%`;
    const tip = `${item.path}${item.leaf ? "" : "/"} — ${findings(item.count)}: ошибок ${item.errors}, ` +
      `предупреждений ${item.warnings}, заметок ${item.notes}; файлов ${item.files}`;
    tile.title = tip;
    tile.setAttribute("aria-label", `${item.leaf ? "Файл" : "Папка"} ${tip}. ` +
      (item.leaf ? "Открыть замечания файла." : "Открыть папку."));
    if ((rect.w * rect.h) / (WIDTH * HEIGHT) >= LABEL_AREA && rect.w > 60 && rect.h > 28) {
      tile.append(el(doc, "span", "diag-tile-name", `${name}${item.leaf ? "" : "/"}`),
        el(doc, "span", "diag-tile-count", item.count.toLocaleString("ru")));
    }
    tile.dataset.share = String(total > 0 ? Math.round((item.count / total) * 100) : 0);
    return tile;
  }

  private enter(item: FindingGroup): void {
    if (item.leaf) {
      this.store.setFilters({ path: item.path ?? "" }, true);
      return;
    }
    this.parent = item.path ?? "";
    void this.reload();
  }

  private drawCrumbs(page: GroupsPage): void {
    const doc = this.doc;
    const parts = this.parent ? this.parent.split("/") : [];
    const items: HTMLElement[] = [];
    const level = (label: string, path: string, last: boolean): HTMLElement => {
      if (last) {
        const here = el(doc, "span", "diag-crumb", label);
        here.setAttribute("aria-current", "location");
        return here;
      }
      return button(doc, label, () => { this.parent = path; void this.reload(); }, "diag-crumb");
    };
    items.push(level("Проект", "", parts.length === 0));
    parts.forEach((part, index) => {
      items.push(el(doc, "span", "diag-crumb-sep", "›"));
      items.push(level(part, parts.slice(0, index + 1).join("/"), index === parts.length - 1));
    });
    items.push(el(doc, "span", "diag-crumb-total", findings(page.total)));
    if (this.parent) {
      items.push(button(doc, "Все замечания папки в списке", () => {
        this.store.setFilters({ path: this.parent }, true);
      }, "diag-crumb-list"));
    }
    this.crumbs.replaceChildren(...items);
  }

  private drawTable(items: readonly FindingGroup[]): void {
    const doc = this.doc;
    const head = el(doc, "tr");
    const columns = ["Папка или файл", "Всего", "Ошибки", "Предупр.", "Заметки", "Файлов"];
    for (const name of columns) {
      const cell = el(doc, "th", "", name);
      cell.scope = "col";
      head.append(cell);
    }
    const rows = items.map((item) => {
      const row = el(doc, "tr");
      const name = el(doc, "td");
      const path = item.path ?? "";
      const cut = path.lastIndexOf("/");
      const link = button(doc, "", () => { this.enter(item); }, "diag-link");
      link.title = path;
      link.setAttribute("aria-label", path);
      link.append(el(doc, "span", "diag-treemap-file", path.slice(cut + 1) + (item.leaf ? "" : "/")));
      if (cut > 0) link.append(el(doc, "span", "diag-treemap-dir", path.slice(0, cut)));
      name.append(link);
      row.append(name, ...[item.count, item.errors, item.warnings, item.notes, item.files]
        .map((value, index) => {
          const cell = el(doc, "td", "diag-num", value.toLocaleString("ru"));
          cell.dataset.label = columns[index + 1] ?? "";
          return cell;
        }));
      return row;
    });
    const caption = el(doc, "caption", "sr-only", "Дочерние элементы уровня карты");
    this.table.replaceChildren(caption, head, ...rows);
  }
}
