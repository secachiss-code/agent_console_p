import type { FixItem } from "../../contracts/finding_fix";
import type { FixModels, FixProfiles } from "../../contracts/fix_batch";
import { messageOf } from "../../store/project_state_follower";
import type { WsClient } from "../../transport/ws_client";
import { button, el } from "./dom";

/** A new attempt of one fix with a chosen CLI and model; the old attempt stays in history. */
export class FixRetryDialog {
  private readonly dialog: HTMLDialogElement;

  constructor(private readonly doc: Document, host: HTMLElement, private readonly client: WsClient,
    private readonly done: () => void) {
    this.dialog = el(doc, "dialog", "fix-dialog");
    this.dialog.setAttribute("aria-label", "Повторить исправление");
    host.append(this.dialog);
  }

  async open(item: FixItem): Promise<void> {
    const doc = this.doc;
    const form = el(doc, "form", "fix-dialog-form");
    const profile = el(doc, "select");
    profile.setAttribute("aria-label", "Инструмент");
    const model = el(doc, "input");
    model.setAttribute("list", "fix-retry-models");
    model.placeholder = "По умолчанию CLI";
    model.setAttribute("aria-label", "Модель");
    model.value = item.model ?? "";
    const models = el(doc, "datalist");
    models.id = "fix-retry-models";
    const note = el(doc, "p", "diag-muted");
    note.setAttribute("role", "status");
    const error = el(doc, "p", "fix-error");
    error.setAttribute("role", "alert");
    const start = el(doc, "button", "diag-primary", "Повторить");
    start.type = "submit";
    const actions = el(doc, "div", "fix-dialog-actions");
    actions.append(button(doc, "Отмена", () => { this.dialog.close(); }), start);
    form.append(el(doc, "h3", "", "Повторить с другой моделью"),
      el(doc, "p", "diag-muted", `${item.target.rule} · ${item.target.path}:${item.target.line}`),
      label(doc, "Инструмент", profile), label(doc, "Модель", model), models, note, error, actions);
    this.dialog.replaceChildren(form);
    const loadModels = async (): Promise<void> => {
      models.replaceChildren();
      if (!profile.value) return;
      const asked = profile.value;
      try {
        const answer = await this.client.request("fix.models", { profile_id: asked }) as FixModels;
        if (asked !== profile.value) return;
        models.append(...(answer.items ?? []).map((one) => {
          const option = el(doc, "option");
          option.value = one.model_id;
          option.label = one.title ?? one.model_id;
          return option;
        }));
        note.textContent = answer.reason ?? (answer.items?.length ? `моделей: ${answer.items.length}` : "");
      } catch (failure) {
        note.textContent = messageOf(failure);
      }
    };
    profile.addEventListener("change", () => { void loadModels(); });
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      start.disabled = true;
      void this.client.request("fix.control", { action: "retry", fix_id: item.fix_id,
        profile_id: profile.value, model: model.value.trim() }).then(() => {
        this.dialog.close();
        this.done();
      }, (failure: unknown) => {
        error.textContent = messageOf(failure);
        start.disabled = false;
      });
    });
    this.dialog.showModal();
    try {
      const profiles = (await this.client.request("fix.profiles", {}) as FixProfiles).items;
      profile.replaceChildren(...profiles.filter((one) => one.found).map((one) => {
        const option = el(doc, "option", "", `${one.profile_id} · ${one.kind}`);
        option.value = one.profile_id;
        return option;
      }));
      if (item.profile_id) profile.value = item.profile_id;
      await loadModels();
    } catch (failure) {
      error.textContent = messageOf(failure);
    }
  }
}

function label(doc: Document, text: string, control: HTMLElement): HTMLElement {
  const row = el(doc, "label", "fix-field");
  row.append(el(doc, "span", "fix-field-label", text), control);
  return row;
}
