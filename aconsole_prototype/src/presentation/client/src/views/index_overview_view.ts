/** What the code index holds, shown while there is no search. */

interface Language { readonly language: string; readonly files: number; readonly lines: number }
interface IndexedFile { readonly path: string; readonly lines: number; readonly at_ms?: number }
export interface IndexOverview {
  readonly languages: readonly Language[];
  readonly symbols: readonly { readonly kind: string; readonly count: number }[];
  readonly recent: readonly IndexedFile[];
  readonly largest: readonly IndexedFile[];
}

const KINDS: Readonly<Record<string, string>> = {
  function: "функции", async_function: "асинхронные функции", class: "классы", method: "методы",
  import: "импорты", interface: "интерфейсы", type: "типы", struct: "структуры", enum: "перечисления",
};

export function renderIndexOverview(
  host: HTMLElement, overview: IndexOverview, skipped: readonly string[],
): void {
  const doc = host.ownerDocument;
  const el = (tag: string, name: string, text = "") => {
    const node = doc.createElement(tag);
    if (name) node.className = name;
    node.textContent = text;
    return node;
  };
  const number = (value: number) => value.toLocaleString("ru");
  const section = (title: string, rows: readonly (readonly [string, string])[]) => {
    const box = el("section", "index-overview-part");
    const list = el("dl", "");
    for (const [name, value] of rows) list.append(el("dt", "", name), el("dd", "", value));
    box.append(el("h3", "", title), list);
    return box;
  };
  const grid = el("div", "index-overview");
  grid.append(
    section("Языки", overview.languages.map(({ language, files, lines }) =>
      [language || "другое", `файлов: ${number(files)} · строк: ${number(lines)}`])),
    section("Символы", overview.symbols.map(({ kind, count }) => [KINDS[kind] ?? kind, number(count)])),
    section("Последние изменения", overview.recent.map(({ path, at_ms }) =>
      [path, at_ms === undefined ? "" : new Date(at_ms).toLocaleString("ru")])),
    section("Самые большие файлы", overview.largest.map(({ path, lines }) =>
      [path, `${number(lines)} строк`])),
  );
  if (skipped.length > 0) {
    grid.append(section("Не разобраны: ошибка синтаксиса", skipped.map((path) => [path, ""])));
  }
  host.replaceChildren(
    el("p", "usage-purpose", "Индекс обновляется сам, пока проект открыт. Ищите по тексту, "
      + "имени функции или части слова; для каждой строки показан символ, в котором она находится."),
    grid);
}
