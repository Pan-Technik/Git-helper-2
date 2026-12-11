"""Format zmian, który pisze Copilot (albo człowiek), i tekst ze stanem sprintu dla Copilota."""
import os
import re

from ado_common import F_AC, F_DESC, F_DONE, F_SP
from utils import fmt_h, text_to_html, to_number

INSTRUCTION_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "copilot_instrukcja.md")

BRACKET = re.compile(r"\[\s*([^\]:]+?)\s*:\s*([^\]]*?)\s*\]")
SHORT_SP = re.compile(r"\[\s*(\d+(?:[.,]\d+)?)\s*sp\s*\]", re.I)
REF = re.compile(r"#\s*(\d+)")
KEYS = {
    "sp": "sp", "story points": "sp",
    "kolumna": "column", "column": "column",
    "stan": "state", "state": "state", "status": "state",
    "tytul": "title", "tytuł": "title", "title": "title",
    "tag": "tags", "tagi": "tags", "tags": "tags",
    "zrobione": "done", "done": "done",
    "parent": "parent", "rodzic": "parent",
}

LABELS = {"sp": "SP", "column": "kolumna", "state": "stan", "title": "tytuł", "tags": "tagi",
          "done": "zrobione", "parent": "rodzic"}


def describe(values):
    return ", ".join(f"{LABELS[k]}: {v}" for k, v in values.items())


def parse_brackets(text):
    values = {}
    m = SHORT_SP.search(text)
    if m:
        values["sp"] = m.group(1)
        text = SHORT_SP.sub("", text)
    for key, value in BRACKET.findall(text):
        name = KEYS.get(key.strip().lower())
        if name is None:
            raise ValueError(f"nieznane pole [{key}]")
        values[name] = value.strip()
    title = re.sub(r"\s{2,}", " ", BRACKET.sub("", text)).strip()
    return title, values


def parse(text):
    """Zwraca (akcje, błędy). Akcje: story, task, update, clone."""
    actions, errors = [], []
    last = None
    if "```" in text:
        # Copilot dopisuje komentarze wokół bloku - bierzemy tylko to, co w blokach kodu
        text = "\n".join(part for i, part in enumerate(text.split("```")) if i % 2 == 1)
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        low = line.lower()
        if not line or line.startswith("#") or low in ("text", "txt"):
            continue
        try:
            if low.startswith("story:"):
                title, values = parse_brackets(line[6:])
                last = {"kind": "story", "title": title, "values": values, "desc": [], "ac": [], "tasks": []}
                actions.append(last)
            elif re.match(r"^-?\s*task\s*:", low):
                if not actions or actions[-1]["kind"] != "story":
                    raise ValueError("'- Task:' musi być pod 'Story:' (do istniejącej story użyj 'Task do #ID:')")
                title, _ = parse_brackets(line.split(":", 1)[1])
                last = {"kind": "task", "title": title, "desc": []}
                actions[-1]["tasks"].append(last)
            elif low.startswith("task do"):
                head, title = line.split(":", 1)
                last = {"kind": "task", "story": int(REF.search(head).group(1)), "title": title.strip(), "desc": []}
                actions.append(last)
            elif low.startswith(("zmień", "zmien")):
                head, rest = line.split(":", 1)
                _, values = parse_brackets(rest)
                last = {"kind": "update", "id": int(REF.search(head).group(1)), "values": values, "desc": [], "ac": []}
                actions.append(last)
            elif low.startswith("sklonuj"):
                last = {"kind": "clone", "id": int(REF.search(line).group(1))}
                actions.append(last)
            elif low.startswith("opis:") and last and "desc" in last:
                last["desc"].append(line[5:].strip())
            elif low.startswith("ac:") and last and "ac" in last:
                last["ac"].append(line[3:].strip())
            else:
                raise ValueError(f"nie rozumiem: {line}")
        except (ValueError, AttributeError, IndexError) as e:
            errors.append(f"linia {n}: {e}")
    for a in actions:
        if a["kind"] in ("story", "task") and not a["title"]:
            errors.append(f"{a['kind']} bez tytułu")
    return actions, errors


def to_fields(values, board, states):
    """Wartości z nawiasów -> pola Azure DevOps. Kolumna ustawia też stan, tak jak tablica."""
    fields = {}
    if "title" in values:
        fields["System.Title"] = values["title"]
    if "sp" in values:
        fields[F_SP] = to_number(values["sp"])
    if "done" in values:
        fields[F_DONE] = to_number(values["done"])
    if "tags" in values:
        fields["System.Tags"] = "; ".join(t.strip() for t in re.split(r"[,;]", values["tags"]) if t.strip())
    if "state" in values:
        if states and values["state"] not in states:
            raise ValueError(f"nieznany stan '{values['state']}' (są: {', '.join(states)})")
        fields["System.State"] = values["state"]
    if "column" in values:
        column = next((c for c in (board or {}).get("columns", []) if c["name"].lower() == values["column"].lower()), None)
        if not column:
            names = ", ".join(c["name"] for c in (board or {}).get("columns", []))
            raise ValueError(f"nieznana kolumna '{values['column']}' (są: {names or 'brak tablicy'})")
        fields[board["field"]] = column["name"]
        fields.setdefault("System.State", column["state"])
    return fields


def is_none(value):
    return not value or value.strip().lower() in ("brak", "-", "nie", "none")


def apply(actions, queue, store):
    """Wrzuca akcje do kolejki zapisów panelu. Zwraca listę ID operacji."""
    op_ids = []
    board, states = store.board, store.states
    for a in actions:
        if a["kind"] == "story":
            v = a["values"]
            # "brak" znaczy, że świadomie nie ma parenta albo tagów
            tags = "" if is_none(v.get("tags")) else to_fields({"tags": v["tags"]}, board, {})["System.Tags"]
            parent = None if is_none(v.get("parent")) else int(v["parent"].lstrip("#"))
            data = {"title": a["title"], "sp": v.get("sp"), "tags": tags, "description": "\n".join(a["desc"]),
                    "ac": "\n".join(a["ac"]), "parent": parent}
            op_id, story_id = queue.create_story(data)
            op_ids.append(op_id)
            extra = {k: v[k] for k in ("column", "state") if k in v}
            if extra:
                op_ids.append(queue.update(story_id, to_fields(extra, board, states.get("User Story"))))
            for t in a["tasks"]:
                op_ids.append(queue.create_task(story_id, {"title": t["title"], "description": "\n".join(t["desc"])})[0])
        elif a["kind"] == "task":
            op_ids.append(queue.create_task(a["story"], {"title": a["title"], "description": "\n".join(a["desc"])})[0])
        elif a["kind"] == "update":
            is_task = store.items.get(a["id"], {}).get("type") == "Task"
            fields = to_fields(a["values"], board, states.get("Task" if is_task else "User Story"))
            if a["desc"]:
                fields[F_DESC] = text_to_html("\n".join(a["desc"]))
            if a["ac"]:
                fields[F_AC] = text_to_html("\n".join(a["ac"]))
            op_ids.append(queue.update(a["id"], fields))
        elif a["kind"] == "clone":
            op_ids.append(queue.clone(a["id"]))
    return op_ids


def validate(actions, store):
    """Sprawdza akcje bez zapisu. Zwraca (opisy do podglądu, błędy)."""
    lines, errors = [], []
    board, states = store.board, store.states

    def name(item_id):
        if item_id in store.items:
            return f"#{item_id} {store.items[item_id]['fields'].get('System.Title', '')}"
        return f"#{item_id} (spoza bieżącego sprintu)"

    for a in actions:
        try:
            if a["kind"] == "story":
                missing = [n for n in ("parent", "tags") if n not in a["values"]]
                if missing:
                    raise ValueError(f"story '{a['title']}': brak {' i '.join(LABELS[n] for n in missing)} (wpisz [parent: brak] / [tagi: brak], jeśli celowo)")
                parent = a["values"]["parent"]
                if not is_none(parent) and not parent.lstrip("#").isdigit():
                    raise ValueError(f"story '{a['title']}': parent musi być numerem ID, a jest: {parent}")
                extra = {k: a["values"][k] for k in ("column", "state") if k in a["values"]}
                to_fields(extra, board, states.get("User Story"))
                details = describe(a["values"])
                lines.append(f"Nowa story: {a['title']}" + (f" ({details})" if details else ""))
                lines += [f"    nowy task: {t['title']}" for t in a["tasks"]]
            elif a["kind"] == "task":
                lines.append(f"Nowy task w {name(a['story'])}: {a['title']}")
            elif a["kind"] == "update":
                is_task = store.items.get(a["id"], {}).get("type") == "Task"
                to_fields(a["values"], board, states.get("Task" if is_task else "User Story"))
                changes = [describe(a["values"])] if a["values"] else []
                changes += ["nowy opis"] * bool(a["desc"]) + ["nowe AC"] * bool(a["ac"])
                lines.append(f"Zmiana {name(a['id'])}: " + ", ".join(changes))
            elif a["kind"] == "clone":
                lines.append(f"Klon do następnego sprintu: {name(a['id'])}")
        except ValueError as e:
            errors.append(str(e))
    return lines, errors


def sprint_text(view):
    """Stan sprintu w zwięzłym tekście dla Copilota."""
    sp = view["sprint"]
    out = [f"Sprint: {sp['name']} ({sp['start']} - {sp['finish']})"]
    if view.get("board"):
        out.append("Kolumny story (kolumna -> stan): " +
                   ", ".join(f"{c['name']} -> {c['state']}" for c in view["board"]["columns"]))
    out.append("Stany story: " + ", ".join(view["states"].get("User Story", [])))
    out.append("Stany tasków: " + ", ".join(view["states"].get("Task", [])))
    out.append("")
    for s in view["stories"]:
        sp_txt = f"{fmt_h(s['sp'])} SP" if s["sp"] is not None else "bez SP"
        column = f" | {s['column']}" if s.get("column") else ""
        out.append(f"#{s['id']} [{s['state']}{column}] {sp_txt} - {s['title']} ({s['assigned'] or 'nieprzypisana'})")
        for t in s["tasks"]:
            out.append(f"    #{t['id']} [{t['state']}] zrobione {fmt_h(float(t['done'] or 0))}h - {t['title']}"
                       f" ({t['assigned'] or 'nieprzypisany'})")
    return "\n".join(out)


def copilot_context(view):
    with open(INSTRUCTION_FILE, encoding="utf-8") as fh:
        instruction = fh.read().strip()
    return f"{instruction}\n\n--- MÓJ BIEŻĄCY SPRINT ---\n{sprint_text(view)}\n--- KONIEC SPRINTU ---\n"
