/** Russian words of fix states, stages and policies. */

export const ITEM_STATES: Readonly<Record<string, string>> = {
  queued: "в очереди", running: "выполняется", review: "ждёт решения",
  applied_pending_check: "применено · ждёт проверки", applied: "исправлено и подтверждено",
  applied_unconfirmed: "применено, не подтверждено", failed: "не удалось", conflict: "конфликт",
  skipped: "уже не было", cancelled: "остановлено", discarded: "отклонено",
};

export const BATCH_STATES: Readonly<Record<string, string>> = {
  running: "Выполняется", paused: "Пауза", review: "Ждёт решения", done: "Завершено",
  stopped: "Остановлено",
};

export const STAGE_ORDER: readonly (readonly [string, string])[] = [
  ["check", "Проверка свежего замечания"], ["safe", "Автоисправление анализатором"],
  ["wait", "Ожидание свободного агента"],
  ["copy", "Подготовка копии и контекста"], ["model", "Работа агента"],
  ["verify", "Проверка копии анализатором"], ["review", "Ожидает решения"],
  ["apply", "Применение к проекту"], ["confirm", "Подтверждение после индексации"],
];

export const METHOD_WORDS: Readonly<Record<string, string>> = {
  smart: "авто, затем агент", auto: "только автоисправление", model: "агент",
};

export const POLICY_WORDS: Readonly<Record<string, string>> = {
  review_model: "просмотр изменений агента", auto_single: "однофайловые — сразу",
  always_review: "всегда просмотр",
};

/** States whose change already reached the project. */
export const APPLIED = ["applied", "applied_pending_check", "applied_unconfirmed"];
/** States in which nothing is going on any more. */
export const FINAL = [...APPLIED, "failed", "conflict", "skipped", "cancelled", "discarded"];

export function seconds(ms: number): string {
  const total = Math.max(0, Math.round(ms / 1000));
  const minutes = Math.floor(total / 60);
  return minutes ? `${minutes} мин ${total % 60} с` : `${total} с`;
}

export function number(value: number | undefined): string {
  return (value ?? 0).toLocaleString("ru");
}
