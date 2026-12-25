"""Validate the 0.2.x implementation DAG and render its Markdown views."""
import argparse
import csv
import json
import re
from collections import defaultdict
from graphlib import TopologicalSorter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FIELDS = ["id", "gate", "depends", "path", "title", "code", "complexity", "minutes", "fixture", "action", "expected"]
STATES = {
    "implementing": ("pending", "failed"),
    "implemented": ("implementing",),
    "testing": ("implemented", "failed"),
    "failed": ("testing",),
    "done": ("testing",),
    "blocked": ("pending", "implementing", "implemented", "testing", "failed"),
    "pending": ("blocked",),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load():
    with (ROOT / "vertices.tsv").open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source, delimiter="|", quoting=csv.QUOTE_NONE)
        require(reader.fieldnames == FIELDS, "Unexpected vertex fields")
        rows = list(reader)
    cards = {}
    for row in rows:
        require(set(row) == set(FIELDS) and all(row.values()), f"Incomplete card {row}")
        key = row["id"]
        require(re.fullmatch(r"[A-Z][0-9]{2}", key) and key not in cards, f"Bad ID {key}")
        require(row["gate"] in {f"G{i}" for i in range(11)}, f"Unknown gate in {key}")
        require(1 <= int(row["minutes"]) <= 15, f"Split vertex {key}")
        path = Path(row["path"].removeprefix("@"))
        require(not path.is_absolute() and ".." not in path.parts, f"Out-of-scope path in {key}")
        cards[key] = row
    graph = {
        key: [] if row["depends"] == "–" else row["depends"].split(",")
        for key, row in cards.items()
    }
    for key, deps in graph.items():
        require(len(set(deps)) == len(deps) and all(dep in cards for dep in deps),
                f"Bad dependency in {key}")
    for number in range(11):
        gate = f"G{number}"
        graph[gate] = [key for key, row in cards.items() if row["gate"] == gate]
        require(graph[gate], f"Empty gate {gate}")
    graph["G10"].extend(f"G{i}" for i in range(10))
    order = list(TopologicalSorter(graph).static_order())
    return cards, graph, order


def replay(cards, graph):
    records = defaultdict(list)
    states = dict.fromkeys(graph, "pending")
    owners = defaultdict(dict)
    all_owners = defaultdict(set)
    for line_no, line in enumerate((ROOT / "progress.jsonl").read_text().splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        key, status = row["id"], row["status"]
        actor = row["model"].strip().casefold()
        role = row["role"]
        label = f"progress.jsonl:{line_no} ({key})"
        require(key in graph and actor and row["evidence"].strip(), f"{label}: missing evidence")
        require(re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", row["utc"]),
                f"{label}: use UTC timestamp")
        require(status in STATES and states[key] in STATES[status], f"{label}: invalid transition")
        if status in {"implementing", "implemented", "testing", "done"}:
            require(all(states[dep] == "done" for dep in graph[key]), f"{label}: unmet dependency")
        if role in {"implementation", "test"}:
            other_role = "test" if role == "implementation" else "implementation"
            require(actor not in all_owners[other_role], f"{label}: roles require different models")
            all_owners[role].add(actor)
        if status in {"implementing", "implemented"}:
            require(role == "implementation", f"{label}: expected implementation role")
            owners[key].setdefault(role, set()).add(actor)
        if status in {"testing", "failed", "done"}:
            require(role == "test" and actor not in owners[key].get("implementation", ()),
                    f"{label}: test requires a different model")
            owners[key].setdefault(role, set()).add(actor)
        require(not (owners[key].get("test", set()) & owners[key].get("implementation", set())),
                f"{label}: an identity has both roles")
        if key not in cards and status == "implemented":
            require("candidate" in row, f"{label}: gate requires candidate tree or build ID")
        states[key] = status
        records[key].append(row)
    return states, records


def path_for(card):
    path = card["path"]
    return "aconsole_prototype/" + (path[1:] if path.startswith("@") else "src/" + path)


def test_for(card):
    gate = card["gate"].lower()
    if card["path"].endswith(".ts"):
        return f"aconsole_prototype/src/presentation/client/tests/{gate}/{card['id']}.test.ts"
    return f"aconsole_prototype/tests/acceptance/{gate}/test_{card['id'].lower()}.py"


def card_link(key, cards):
    if key not in cards:
        return f"[{key}](../04_TEST_DESIGN.md#{key.lower()})"
    gate = cards[key]["gate"]
    return f"[{key}]({gate}.md#{key.lower()})"


def render(cards, graph, order, states, records):
    files = {}
    reference_path = ROOT.parent / "05_REFERENCE_IMPLEMENTATIONS.md"
    references = json.loads((ROOT / "reference-map.json").read_text(encoding="utf-8"))
    anchors = {
        heading.lower().replace(" ", "-")
        for heading in re.findall(r"^## (.+)$", reference_path.read_text(encoding="utf-8"), re.MULTILINE)
    }
    require(all(key.upper() in cards and anchor in anchors for key, anchor in references.items()),
            "Invalid implementation reference")
    depth = {}
    finish = {}
    parent = {}
    for key in order:
        deps = graph[key]
        depth[key] = max((depth[dep] + 1 for dep in deps), default=0)
        parent[key] = max(deps, key=lambda dep: (finish[dep], dep), default=None)
        finish[key] = (finish[parent[key]] if parent[key] else 0) + (
            int(cards[key]["minutes"]) if key in cards else 0
        )
    chain = []
    cursor = "G10"
    while cursor:
        chain.append(cursor)
        cursor = parent[cursor]
    chain.reverse()

    for gate in (f"G{number}" for number in range(11)):
        content = [
            f"# {gate} — карточки реализации",
            "",
            "L0 — ворота. Каждый заголовок L1 имеет один целевой файл и одну задачу.",
            "L2 каждой карточки — применить фрагмент, запустить проверку, зафиксировать результат.",
            "Пути указаны от корня репозитория. Фрагменты задают ядро правки и используют соседние контракты.",
        ]
        for key in order:
            if key not in cards or cards[key]["gate"] != gate:
                continue
            card = cards[key]
            links = ", ".join(card_link(dep, cards) for dep in graph[key]) or "старт"
            extension = Path(card["path"]).suffix
            language = "bash" if card["id"] == "B10" else {".ts": "ts", ".sh": "bash", ".toml": "toml", ".json": "json"}.get(extension, "python")
            content.extend([
                "", f"## {key}", "", f"**{card['title']}.**", "",
                f"- Целевой файл — `{path_for(card)}`.",
                f"- Предшественники — {links}.",
                f"- Оценка работы — {card['minutes']} мин на правку. Время, дополнительная память — {card['complexity']}.",
                "", f"```{language}", card["code"], "```", "",
                f"Независимый тест — `{test_for(card)}`.", "",
                f"1. Вход — {card['fixture']}.",
                f"2. Действие — {card['action']}.",
                f"3. Ожидается — {card['expected']}.",
            ])
            if key.lower() in references:
                anchor = references[key.lower()]
                content.extend([
                    "",
                    f"[Фрагменты, входные данные и регрессии для {key}](../{reference_path.name}#{anchor}).",
                ])
        files[ROOT / f"{gate}.md"] = "\n".join(content) + "\n"

    def status_for(key):
        if states[key] == "pending":
            if all(states[dep] == "done" for dep in graph[key]):
                return "ready"
            return "waiting"
        return states[key]

    content = [
        "# Дашборд AConsole 0.2.x",
        "",
        "Снимок генерируется из vertices.tsv и журнала progress.jsonl.",
        "Базовый CI ядра уже прошёл. В дашборде учитываются работы по релизному плану.",
        "",
        (
            f"Готово **{sum(states[key] == 'done' for key in cards)} / {len(cards)}** карточек, "
            f"**{sum(states[key] == 'done' for key in graph if key not in cards)} / 11** ворот."
        ),
        "",
        f"Сумма оценок правок **{sum(int(row['minutes']) for row in cards.values())} мин**. "
        f"Нижняя оценка критического пути **{finish['G10']} мин** без ожидания, тестов и внешних прогонов.",
        "",
        " → ".join(card_link(key, cards) for key in chain),
        "",
        "| Ворота | Завершено L1 | Статус | Непройденные группы |",
        "|---|---:|---|---|",
    ]
    for number in range(11):
        key = f"G{number}"
        leaves = [dep for dep in graph[key] if dep in cards]
        groups = ", ".join(dep for dep in graph[key] if dep not in cards and states[dep] != "done")
        content.append(f"| {card_link(key, cards)} | {sum(states[d] == 'done' for d in leaves)}/{len(leaves)} | {status_for(key)} | {groups or '—'} |")
    content += [
        "", "| Слой | Вершина | Задача | Статус | Ждёт | Последнее доказательство |",
        "|---:|---|---|---|---|---|",
    ]
    for key in sorted(order, key=lambda key: (depth[key], key)):
        waiting = ", ".join(dep for dep in graph[key] if states[dep] != "done")
        last = records[key][-1] if records[key] else None
        evidence = "—" if not last else f"{last['utc']} {last['model']} {last['evidence']}"
        evidence = evidence.replace("|", "&#124;").replace("\n", " ")
        title = cards[key]["title"] if key in cards else "Прогон ворот"
        content.append(f"| {depth[key]} | {card_link(key, cards)} | {title} | {status_for(key)} | {waiting or '—'} | {evidence} |")
    files[ROOT / "DASHBOARD.md"] = "\n".join(content) + "\n"
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["render", "check"])
    args = parser.parse_args()
    cards, graph, order = load()
    states, records = replay(cards, graph)
    files = render(cards, graph, order, states, records)
    for path, content in files.items():
        if args.mode == "render":
            path.write_text(content, encoding="utf-8")
        else:
            require(path.is_file() and path.read_text(encoding="utf-8") == content,
                    f"Stale view {path.name}. Run plan.py render.")
    print(f"{len(cards)} implementation vertices, {len(graph) - len(cards)} gates, "
          f"{sum(map(len, graph.values()))} edges, {sum(map(len, records.values()))} progress entries")


if __name__ == "__main__":
    main()
