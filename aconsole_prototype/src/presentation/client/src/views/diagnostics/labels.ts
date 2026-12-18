/** Short Russian titles of frequent rules; the rule code and message always stay visible. */
const RULES: Readonly<Record<string, string>> = {
  S603: "Проверка входных данных при запуске subprocess",
  S608: "Возможная SQL-инъекция",
  S105: "Возможные пароли в коде",
  S106: "Возможный пароль в аргументе",
  S107: "Возможный пароль по умолчанию",
  S108: "Использование временных файлов и каталогов",
  S607: "Запуск процесса по неполному пути",
  S101: "Использование assert",
  S110: "Подавление исключений",
  S112: "Подавление исключения в цикле",
  S310: "Проверка допустимых URL-схем",
  S311: "Генератор псевдослучайных чисел",
  S324: "Возможно небезопасное хэширование",
  S602: "Запуск через оболочку",
  S606: "Запуск процесса",
  V107: "Неиспользуемые переменные",
  V103: "Неиспользуемые функции",
  V104: "Неиспользуемые импорты",
  ISC004: "Неявная конкатенация строк",
  I001: "Порядок импортов",
  F401: "Неиспользуемый импорт",
  F841: "Неиспользуемая переменная",
  E501: "Слишком длинная строка",
};

export function ruleTitle(rule: string, sample = ""): string {
  return RULES[rule] ?? (sample ? clip(sample, 90) : rule);
}

export function clip(text: string, size: number): string {
  const line = text.replace(/\s+/g, " ").trim();
  return line.length <= size ? line : `${line.slice(0, size - 1)}…`;
}

export const SEVERITY: Readonly<Record<string, string>> = {
  error: "Ошибка", warning: "Предупреждение", info: "Заметка",
};

export const MARKS: Readonly<Record<string, string>> = {
  new: "Появилось во время сессии", worse: "Усилилось во время сессии",
  known: "Было до начала сессии", no_base: "Нет базы сравнения",
};

/** «1 замечание», «2 замечания», «5 замечаний». */
export function plural(count: number, one: string, few: string, many: string): string {
  const tens = count % 100;
  const ones = count % 10;
  const word = tens >= 11 && tens <= 14 ? many : ones === 1 ? one : ones >= 2 && ones <= 4 ? few : many;
  return `${count.toLocaleString("ru")} ${word}`;
}

export function findings(count: number): string {
  return plural(count, "замечание", "замечания", "замечаний");
}
