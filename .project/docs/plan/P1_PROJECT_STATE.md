# P1 — Каталог анализаторов, живое состояние проекта и диагностика

Карточка реализации вне графа DAG-H 0.2.0. Описание устройства — [10_PROJECT_STATE.md](../10_PROJECT_STATE.md). Пути даны от `aconsole_prototype/`.

| Этап | Результат | Проверка |
|---|---|---|
| 1. Ревизии и контракты | Инвентарь, ревизия, пометка устаревших символов | `tests/acceptance/g7/test_live_inventory.py`, `tests/release/test_g2_persistence.py` |
| 2. Каталог и изоляция | TUF, атомарная установка, песочница | `tests/unit/infrastructure/test_extension_packages.py`, `test_extension_runner.py` |
| 3. Очередь и отчёты | Кеш, слияние правок, сбои, точка сравнения | `tests/unit/bootstrap/test_project_analysis.py`, `test_starter_extensions.py` |
| 4. Интерфейс | Расширения, диагностика, маячки | `src/presentation/client/tests/e2e/project_state.e2e.ts`, `tests/project_state_follower.test.ts` |
| 5. Доступ агента | Методы, навыки, заметка в запросе, отзыв | `tests/unit/bootstrap/test_project_access.py` и ручной запуск CLI |
| 6. Выпуск | Шаги `extension-packages`, `starter-extensions`, `candidate-e2e` в `scripts/ci.sh` | полный `scripts/ci.sh` |

Тестовый пакет `marks` с незнакомым ядру `id` проходит весь путь без правок ядра.

## Осталось за пределами кода

1. HTTPS-хостинг публичного каталога, боевые ключи и ответственный за `renew`. До этого `ACONSOLE_CATALOG_URL` в поставке не задан, и по критерию «публичный каталог» поставка не принята.
2. Проверка на хосте без distrobox: политика AppArmor может запретить Bubblewrap непривилегированные пространства имён.
3. Изолированный агент в терминале (`ACONSOLE_RUNTIME_PROFILE`) не стартует: `bwrap` с терминалом сам монтирует `/dev/console`, а инспектор монтирований его отклоняет. Так было и до этой карточки. Доступ изолированного CLI к состоянию проверен на той же среде через каналы.
