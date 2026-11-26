# DAG-H исправлений AConsole 0.2.0

План охватывает SQLite, запуск PTY и проверок, а также D01, D14, K03, P01, T01 и T02. Это исполнимое дополнение к действующему релизному DAG. Вершины с существующим ID уточняют одноимённую карточку. Новые R ID декомпозируют исправления и имеют собственные доказательства. Исходный снимок состояния и результаты повторных прогонов приведены в карточке R30. [Релизный DAG-H](../03_DAG_H.md) · [Исходные проверки](ACCEPTANCE.md#r30)

## Что определяет порядок

- В ограниченной среде локальная доставка по socketpair вернула EPERM. Вне песочницы socketpair и два минимальных контроля asyncio прошли. В том же разрешённом окружении текущие D11, D12 и S05 прошли 7/7. Начальная работа требуется в квалификации среды и покрытии границ жизненного цикла, замена платформы asyncio по этим результатам не нужна.
- Параллельный D03 независимо воспроизвёл обращение к SQLCipher connection из другого потока. План сериализует оба входа Alembic, затем вводит явную транзакцию settings. Runbook сначала подтверждает, что глобальная прокси передала другой Config.
- При закрытии текущего пула D13 waiter остался заблокирован после возврата занятого соединения. Исправление синхронизирует lifecycle и ожидание на одном Condition.
- Прогон нынешнего S05 подтверждает старую fixture точного коммита. Реальный запуск PTY, Analysis и Verifier должен получить отдельное подтверждение ОС через общий launcher и живые пользовательские entry points.

## Архитектура и состав

| L0 | Гарантия | Типизированные карточки L1 |
|---|---|---|
| G2 и среда | Работающий local wakeup, один владелец записи, конечное ожидание аренды, транзакционный settings upgrade и получение ключа | [SQLite и CI](SQLITE.md) |
| G4/G8/G9 | Применённая политика файловой системы, окружения и сети, общий deadline, проверка точного OID | [Изоляция и запуск](ISOLATION.md) |
| G2/G3/G5/G9 | Ограниченный кэш, очищенный экспорт, wire payload, повтор потока и JSON-RPC | [Базовые компоненты](FOUNDATIONS.md) |
| G2/G3/G4/G5/G8/G9 | Независимые регрессии, общая ревизия и зарегистрированные доказательства | [Приёмка](ACCEPTANCE.md) |

```mermaid
flowchart LR
    E["Квалификация среды R01–R02"] --> W["Writer R03–R06/R38"]
    E --> L["Управление процессами R25"]
    A["Контроль D03 R30"] --> M["Общий Alembic gate R09–R12"]
    K["Keyring R08 → D01"] --> S["Открытие settings R26 → R31"]
    M --> S
    D["Фабрики D04"] --> W
    D --> P["Read pool R07"]
    B["Политика, helper, профиль R13–R16 / R36"] --> X["Изолятор R17"]
    L --> X
    X --> PT["PTY R23/R18/R24/R32/R33"]
    X --> CI["Analysis R19"]
    X --> V["Verifier R34/R21/R37"]
    L --> G["Точный checkout R20"] --> V
    W --> T["Целевые регрессии R28"]
    P --> T
    S --> T
    PT --> T
    CI --> T
    V --> T
    F["Кэш, экспорт, PTY wire, EventRing, RPC"] --> T
    T --> Q["Журнал и дашборд R29"]
```

L1 отвечает за одну операцию в одном целевом файле. Каждый раздел содержит входы, логику и кодовое ядро, типы и тестовый контракт. L2 выполняет три последовательных шага.

1. Применить типизированную правку в целевом файле, адаптировать импорты и сохранить существующий API там, где карточка не меняет контракт.
2. Независимо проверить normal entry point, ошибочный вход, отмену и релевантные гонки. Тесты потоков синхронизировать барьерами или событиями, время ограничивать внешним watchdog. На живых тестах подтверждать факт работы backend, сохранять exit codes.
3. Привязать состояние к ревизии, команде, профилю среды и evidence. Следующая вершина открывается после подтверждения непосредственных предшественников. Работы по общему пути всегда сериализуются.

Целевые классы следуют локальному `check_granularity.py`: один публичный класс на файл вне оговорённых DTO/Protocol/Enum модулей, до 200 строк, строго типизированные границы без произвольных приведений. В примерах несколько логически связанных типов можно объявить приватно и дать им публичные алиасы по принятому в проекте образцу. Если локальная правка по одному файлу не помещается в гранулярность или при работе выявится дополнительная обязательная зависимость, добавить отдельную атомарную вершину и явное ребро. Тест входит в L2 и хранится по пути из карточки.

## Реестр L1

45 вершин, 56 внутренних рёбер, 13 слоёв от 0 до 12. Оценка правок 545 мин. Нижняя оценка критического пути 155 мин. Отдельно учитываются окружение, время тестов, написание fixture и внешняя приёмка. Приоритет — начать R01, D04 и R13 параллельно с малыми карточками слоя 0.

| Слой | ID | Задача | Входит из | Открывает внутри плана | Правка, мин |
|---:|---|---|---|---|---:|
| 0 | [D04](SQLITE.md#d04) | Фабрики соединений проекта | — | [R03](SQLITE.md#r03), [R07](SQLITE.md#r07) | 15 |
| 0 | [K03](FOUNDATIONS.md#k03) | Очистка экспорта | — | [R28](ACCEPTANCE.md#r28) | 15 |
| 0 | [P01](FOUNDATIONS.md#p01) | Бинарный кадр PTY | — | [R28](ACCEPTANCE.md#r28) | 10 |
| 0 | [R01](SQLITE.md#r01) | Контроль доставки asyncio | — | [R02](SQLITE.md#r02), [R30](ACCEPTANCE.md#r30) | 10 |
| 0 | [R08](SQLITE.md#r08) | Зависимость keyring | — | [D01](SQLITE.md#d01) | 5 |
| 0 | [R13](ISOLATION.md#r13) | Политика target | — | [R14](ISOLATION.md#r14), [R15](ISOLATION.md#r15) | 15 |
| 0 | [R22](FOUNDATIONS.md#r22) | Проверка tmpfs каталога | — | [D14](FOUNDATIONS.md#d14) | 15 |
| 0 | [T01](FOUNDATIONS.md#t01) | Кольцо событий и resync | — | [R28](ACCEPTANCE.md#r28) | 15 |
| 0 | [T02](FOUNDATIONS.md#t02) | Декодер JSON-RPC | — | [R27](FOUNDATIONS.md#r27) | 15 |
| 1 | [D01](SQLITE.md#d01) | Получение ключа settings | [R08](SQLITE.md#r08) | [R26](SQLITE.md#r26), [R35](SQLITE.md#r35) | 10 |
| 1 | [D14](FOUNDATIONS.md#d14) | Кэш с лимитом 64 МиБ | [R22](FOUNDATIONS.md#r22) | [R28](ACCEPTANCE.md#r28) | 15 |
| 1 | [R02](SQLITE.md#r02) | Проверка среды CI | [R01](SQLITE.md#r01) | [R25](ISOLATION.md#r25), [R35](SQLITE.md#r35), [R38](SQLITE.md#r38) | 10 |
| 1 | [R07](SQLITE.md#r07) | Закрытие read pool | [D04](SQLITE.md#d04) | [R28](ACCEPTANCE.md#r28) | 15 |
| 1 | [R14](ISOLATION.md#r14) | Проверка фактической среды | [R13](ISOLATION.md#r13) | [R15](ISOLATION.md#r15), [R16](ISOLATION.md#r16) | 15 |
| 1 | [R27](FOUNDATIONS.md#r27) | Клиентский id JSON-RPC | [T02](FOUNDATIONS.md#t02) | [R28](ACCEPTANCE.md#r28) | 10 |
| 1 | [R30](ACCEPTANCE.md#r30) | Снимок исходных сбоев | [R01](SQLITE.md#r01) | [R09](SQLITE.md#r09) | 10 |
| 2 | [R09](SQLITE.md#r09) | Общая блокировка Alembic | [R30](ACCEPTANCE.md#r30) | [R10](SQLITE.md#r10), [R11](SQLITE.md#r11) | 10 |
| 2 | [R16](ISOLATION.md#r16) | Наблюдение из helper | [R14](ISOLATION.md#r14) | [R17](ISOLATION.md#r17), [R36](ISOLATION.md#r36) | 15 |
| 2 | [R25](ISOLATION.md#r25) | Завершение дочерней группы | [R02](SQLITE.md#r02) | [R17](ISOLATION.md#r17), [R20](ISOLATION.md#r20) | 15 |
| 2 | [R35](SQLITE.md#r35) | SQLCipher lane | [D01](SQLITE.md#d01), [R02](SQLITE.md#r02) | [R28](ACCEPTANCE.md#r28) | 10 |
| 2 | [R38](SQLITE.md#r38) | Доставка исхода на владеющий loop | [R02](SQLITE.md#r02) | [R05](SQLITE.md#r05) | 10 |
| 3 | [R05](SQLITE.md#r05) | Подключение доставки writer | [R38](SQLITE.md#r38) | [R03](SQLITE.md#r03) | 10 |
| 3 | [R10](SQLITE.md#r10) | Блокировка settings upgrade | [R09](SQLITE.md#r09) | [R12](SQLITE.md#r12) | 10 |
| 3 | [R11](SQLITE.md#r11) | Блокировка state upgrade | [R09](SQLITE.md#r09) | [R12](SQLITE.md#r12) | 5 |
| 3 | [R20](ISOLATION.md#r20) | Получение точного OID | [R25](ISOLATION.md#r25) | [R21](ISOLATION.md#r21) | 15 |
| 3 | [R36](ISOLATION.md#r36) | Профиль Linux runtime | [R16](ISOLATION.md#r16) | [R15](ISOLATION.md#r15) | 10 |
| 4 | [R03](SQLITE.md#r03) | Терминальный отказ writer | [D04](SQLITE.md#d04), [R05](SQLITE.md#r05) | [R04](SQLITE.md#r04) | 15 |
| 4 | [R12](SQLITE.md#r12) | Атомарный DDL settings | [R10](SQLITE.md#r10), [R11](SQLITE.md#r11) | [R26](SQLITE.md#r26) | 15 |
| 4 | [R15](ISOLATION.md#r15) | План запуска bubblewrap | [R13](ISOLATION.md#r13), [R14](ISOLATION.md#r14), [R36](ISOLATION.md#r36) | [R17](ISOLATION.md#r17) | 15 |
| 5 | [R04](SQLITE.md#r04) | Транзакция writer | [R03](SQLITE.md#r03) | [R06](SQLITE.md#r06) | 15 |
| 5 | [R17](ISOLATION.md#r17) | Допуск изолированного запуска | [R15](ISOLATION.md#r15), [R16](ISOLATION.md#r16), [R25](ISOLATION.md#r25) | [R19](ISOLATION.md#r19), [R23](ISOLATION.md#r23), [R34](ISOLATION.md#r34) | 15 |
| 5 | [R26](SQLITE.md#r26) | Открытие мигрированных settings | [D01](SQLITE.md#d01), [R12](SQLITE.md#r12) | [R31](SQLITE.md#r31) | 15 |
| 6 | [R06](SQLITE.md#r06) | Закрытие writer | [R04](SQLITE.md#r04) | [R28](ACCEPTANCE.md#r28) | 15 |
| 6 | [R19](ISOLATION.md#r19) | CI в AnalysisTarget | [R17](ISOLATION.md#r17) | [R28](ACCEPTANCE.md#r28) | 15 |
| 6 | [R23](ISOLATION.md#r23) | DTO запуска PTY | [R17](ISOLATION.md#r17) | [R18](ISOLATION.md#r18) | 5 |
| 6 | [R31](SQLITE.md#r31) | Удаление сырого входа Alembic | [R26](SQLITE.md#r26) | [R28](ACCEPTANCE.md#r28) | 10 |
| 6 | [R34](ISOLATION.md#r34) | Launcher для verifier profile | [R17](ISOLATION.md#r17) | [R21](ISOLATION.md#r21) | 15 |
| 7 | [R18](ISOLATION.md#r18) | Выделение PTY через launcher | [R23](ISOLATION.md#r23) | [R24](ISOLATION.md#r24) | 15 |
| 7 | [R21](ISOLATION.md#r21) | Проверка в VerifierTarget | [R20](ISOLATION.md#r20), [R34](ISOLATION.md#r34) | [R37](ISOLATION.md#r37) | 15 |
| 8 | [R24](ISOLATION.md#r24) | Запуск PtySession | [R18](ISOLATION.md#r18) | [R32](ISOLATION.md#r32) | 15 |
| 8 | [R37](ISOLATION.md#r37) | Удаление старого checkout S05 | [R21](ISOLATION.md#r21) | [R28](ACCEPTANCE.md#r28) | 5 |
| 9 | [R32](ISOLATION.md#r32) | Удаление старого PTY spawn | [R24](ISOLATION.md#r24) | [R33](ISOLATION.md#r33) | 5 |
| 10 | [R33](ISOLATION.md#r33) | Удаление старого PTY DTO | [R32](ISOLATION.md#r32) | [R28](ACCEPTANCE.md#r28) | 5 |
| 11 | [R28](ACCEPTANCE.md#r28) | Целевой прогон регрессий | [D14](FOUNDATIONS.md#d14), [K03](FOUNDATIONS.md#k03), [P01](FOUNDATIONS.md#p01), [R06](SQLITE.md#r06), [R07](SQLITE.md#r07), [R19](ISOLATION.md#r19), [R27](FOUNDATIONS.md#r27), [R31](SQLITE.md#r31), [R33](ISOLATION.md#r33), [R35](SQLITE.md#r35), [R37](ISOLATION.md#r37), [T01](FOUNDATIONS.md#t01) | [R29](ACCEPTANCE.md#r29) | 15 |
| 12 | [R29](ACCEPTANCE.md#r29) | Регистрация доказательств | [R28](ACCEPTANCE.md#r28) | — | 10 |

## Связь с релизным DAG

Таблица задаёт добавочные условия приёмки canonical ID. Она применяется вместе с исходными зависимостями из `plan/vertices.tsv`. Стрелка идёт от исправления к канонической карточке и затем к её прямым потребителям. Вершины с исходным ID уже представлены в реестре выше и сохраняют канонические gate membership и потребителей. Для R ID в журнале используются отдельные отчёты дополнения. R29 проверяет готовность родительских карточек перед обновлением канонических статусов. [TSV](../plan/vertices.tsv) · [Журнал](../plan/progress.jsonl) · [Дашборд](../plan/DASHBOARD.md)

| Исправление или новая реализация | Приёмка canonical ID | Прямой выход или точка дальнейшей сборки |
|---|---|---|
| R08 → D01 | D01 | D02. R26 использует проверенный D01. |
| D04 | D04 | D05, D11, D13, D24. D15 получает две типизированные фабрики. |
| R04 | D11 | D12. |
| R06 | D12 | D15 и его E1 lifecycle. |
| R07 | D13 | D15. |
| R31 | D03 | D15, D23, W15. В D03 сохраняются штатные D02/B07. В B01 подать менеджер migrated_settings из R26. |
| D14 | D14 | D15, I12. |
| R13, R36 | S01 | S02. |
| R17 | S02 | S05, P03, I16, I17. Факт live проверки нужен отдельно. |
| R37 | S05 | I15. Сохраняется штатный вход S03, покрывающий доверенный Git. |
| R33 | P03 | P04, P08 и уже существующие PTY lifecycle проверки. |
| R19 | I18 | B04, T12, W14. |
| K03 | K03 | K04, K10. Обе карточки собирают payload только через redactor. |
| P01 | P01 | P07, W06. |
| T01 | T01 | T04, W01, W05. Эпоха потока передаётся при handshake W01 и проверяется W05. |
| T02 | T02 | T03, T05. |
| R27 | W05 | Асинхронная корреляция ответов и catchup в браузере. |
| R28 → R29 | G2/G3/G4/G5/G8/G9 | Штатные полные ворота и единый кандидат G10. |

Места сборки B01, B04, D15, I15, K04, K10, P13, T04, T05, W01, W05 и W06 остаются в соответствующих карточках релиза. В этом плане их контракты выступают точками передачи. Acceptance-код для существующих публичных входов запускает settings context manager, SqliteWriterThread/SqliteReadPool, PtySession, RunCiProfile и IndependentGateVerifier. Сетевой launcher агенту и полную сборку ещё отсутствующих пользовательских сценариев принимают их собственные релизные карточки.

## Условия завершения

- Все выходы R28 подтверждены на одном неизменяемом кандидате. Доказательства включают отсутствие зависшего waiter, однопоточную affinity SQLCipher, атомарный откат и независимый checkout.
- Live runner подтверждает FS/net/env для трёх типов запуска. Отказ из-за недоступного backend учитывается как успешный тест fail-closed и как незавершённая положительная живая приёмка.
- Типизированные wire fixtures и ограничения размера пройдены Python и TypeScript там, где контракт пересекает границу браузера. Model/role, candidate и ссылки на evidence согласованы с журналом.
- После дописывания записей канонический генератор воспроизводимо собирает карточки и дашборд. На исходном снимке в журнале приняты A01 и G0.
