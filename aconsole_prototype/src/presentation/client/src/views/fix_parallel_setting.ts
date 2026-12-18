import type { FixSettings } from "../contracts/fix_batch";
import { messageOf } from "../store/project_state_follower";
import type { WsClient } from "../transport/ws_client";

/**
 * «Настройки → Агенты → Исправления замечаний»: how many fixes CLI agents make
 * at once. Only the agent spends the limits of a CLI account; the analyzers'
 * own safe fixes run beside them and are not counted.
 */
export function fixParallelSetting(doc: Document, client: WsClient): HTMLElement {
  const group = doc.createElement("fieldset");
  group.className = "settings-group";
  const legend = doc.createElement("legend");
  legend.textContent = "Исправления замечаний";
  const row = doc.createElement("label");
  row.className = "settings-field";
  const text = doc.createElement("span");
  text.className = "settings-field-text";
  const title = doc.createElement("span");
  title.textContent = "Агентов одновременно";
  const hint = doc.createElement("small");
  hint.textContent = "Сколько исправлений моделью идёт сразу во всех партиях проекта: каждое — своя сессия CLI " +
    "в своей копии. Больше — быстрее, но быстрее тратятся лимиты аккаунта CLI. Автоисправления " +
    "анализатором лимитов не тратят и идут рядом, сверх этого числа.";
  text.append(title, hint);
  const select = doc.createElement("select");
  select.setAttribute("aria-label", "Агентов одновременно");
  select.disabled = true;
  const status = doc.createElement("p");
  status.className = "settings-hint";
  status.setAttribute("role", "status");
  row.append(text, select);
  group.append(legend, row, status);
  const show = (settings: FixSettings): void => {
    if (select.options.length !== settings.model_max) {
      select.replaceChildren(...Array.from({ length: settings.model_max }, (_, index) => {
        const option = doc.createElement("option");
        option.value = String(index + 1);
        option.textContent = index === 0 ? "1 — по одному" : String(index + 1);
        return option;
      }));
    }
    select.value = String(settings.model_parallel);
    select.disabled = false;
    status.textContent = `Автоисправлений рядом — до ${settings.auto_extra}. Изменение действует сразу, ` +
      "уже идущие исправления не прерываются.";
  };
  select.addEventListener("change", () => {
    select.disabled = true;
    void client.request("fix.settings", { model_parallel: Number(select.value) }).then(
      (answer) => { show(answer as FixSettings); },
      (error: unknown) => { status.textContent = messageOf(error); select.disabled = false; });
  });
  void client.request("fix.settings", {}).then((answer) => { show(answer as FixSettings); },
    (error: unknown) => { status.textContent = messageOf(error); });
  return group;
}
