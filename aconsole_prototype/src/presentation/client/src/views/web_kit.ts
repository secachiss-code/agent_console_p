import type { WebSkillView } from "../contracts/web";
import type { WebOptions } from "../contracts/web_work";
import type { JsonValue, WsClient } from "../transport/ws_client";
import { messageOf } from "../store/project_state_follower";

const ORIGINS: Readonly<Record<string, string>> = { personal: "ваш", project: "из проекта" };

/** Tools and skills of one session: they stay when another site answers. */
export class WebKit {
  readonly root: HTMLDetailsElement;
  private readonly summary: HTMLElement;
  private readonly tools: HTMLInputElement;
  private readonly list: HTMLElement;
  private readonly folder: HTMLElement;
  private readonly note: HTMLElement;
  private options: WebOptions = { tools: true, skills: [] };
  private skills: readonly WebSkillView[] = [];
  private drawn = "";

  constructor(private readonly doc: Document, private readonly client: WsClient,
    private readonly session: string, private readonly reload: () => Promise<unknown>) {
    this.root = this.el("details");
    this.root.className = "web-kit";
    this.summary = this.el("summary");
    this.tools = this.el("input");
    this.tools.type = "checkbox";
    this.tools.addEventListener("change", () => { void this.change({ tools: this.tools.checked }); });
    this.list = this.el("div");
    this.list.className = "web-kit-skills";
    this.folder = this.hint("");
    this.note = this.hint("");
    this.note.setAttribute("role", "status");
    this.root.append(this.summary, this.check("Модель может читать проект", this.tools),
      this.hint("Файлы, поиск по коду, проверки. Прочитанное уходит на сайт модели; файлы с секретами не передаются. Менять файлы модель не может."),
      this.text("strong", "Скиллы"), this.list, this.form(), this.folder, this.note);
    void this.read();
  }

  update(skills: readonly WebSkillView[], folder: string): void {
    this.skills = skills;
    this.folder.textContent = `Свои скиллы: ${folder}/<имя>/SKILL.md, скиллы проекта: .aconsole/skills/<имя>/SKILL.md.`;
    this.draw();
  }

  /** The daemon has the choice: a question may have added a skill to the session. */
  async read(): Promise<void> {
    await this.change({});
  }

  private async change(change: Readonly<Record<string, JsonValue>>): Promise<void> {
    try {
      this.options = await this.client.request("web.options",
        { session_id: this.session, ...change }) as WebOptions;
      this.note.textContent = "";
    } catch (error) {
      this.note.textContent = messageOf(error);
    }
    this.drawn = "";
    this.draw();
  }

  private draw(): void {
    const chosen = this.options.skills ?? [];
    const key = JSON.stringify([this.options, this.skills]);
    if (key === this.drawn) return;
    this.drawn = key;
    this.tools.checked = this.options.tools !== false;
    const names = this.skills.filter((item) => chosen.includes(item.id)).map((item) => item.title);
    this.summary.textContent = `Инструменты: ${this.tools.checked ? "включены" : "выключены"} · Скиллы: ${names.join(", ") || "нет"}`;
    this.list.replaceChildren(...this.skills.map((skill) => {
      const box = this.el("input");
      box.type = "checkbox";
      box.checked = chosen.includes(skill.id);
      box.addEventListener("change", () => {
        void this.change({ skills: box.checked ? [...chosen, skill.id] : chosen.filter((id) => id !== skill.id) });
      });
      const origin = ORIGINS[skill.origin ?? ""];
      const row = this.check(origin ? `${skill.title} (${origin})` : skill.title, box);
      row.title = skill.description;
      return row;
    }));
  }

  private form(): HTMLElement {
    const box = this.el("details");
    const title = this.el("input");
    const description = this.el("input");
    const text = this.el("textarea");
    text.rows = 6;
    const save = this.text("button", "Сохранить скилл");
    save.type = "button";
    save.addEventListener("click", () => {
      void (async () => {
        try {
          await this.client.request("web.saveSkill",
            { title: title.value, description: description.value, text: text.value });
          title.value = description.value = text.value = "";
          box.open = false;
          await this.reload();
          this.note.textContent = "Скилл сохранён: отметьте его в списке.";
        } catch (error) {
          this.note.textContent = messageOf(error);
        }
      })();
    });
    box.append(this.text("summary", "Добавить свой скилл"), this.field("Название скилла", title),
      this.field("Когда применять", description), this.field("Указания для модели", text), save);
    return box;
  }

  private check(label: string, control: HTMLInputElement): HTMLElement {
    const row = this.el("label");
    row.className = "web-auto";
    row.append(this.text("span", label), control);
    return row;
  }

  private field(label: string, control: HTMLElement): HTMLElement {
    const row = this.el("label");
    row.className = "web-field";
    row.append(this.text("span", label), control);
    return row;
  }

  private hint(text: string): HTMLElement {
    const node = this.text("p", text);
    node.className = "settings-hint";
    return node;
  }

  private text<K extends keyof HTMLElementTagNameMap>(tag: K, text: string): HTMLElementTagNameMap[K] {
    const node = this.el(tag);
    node.textContent = text;
    return node;
  }

  private el<K extends keyof HTMLElementTagNameMap>(tag: K): HTMLElementTagNameMap[K] {
    return this.doc.createElement(tag);
  }
}
