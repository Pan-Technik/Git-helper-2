#!/usr/bin/env python3
"""
Zakłada User Story i Taski w Azure DevOps z prostego pliku tekstowego.

Logowanie z `az login` (bez PAT). Tylko biblioteka standardowa, nic nie trzeba instalować.
Konfiguracja: plik .env (patrz .env.example), zmienne środowiskowe albo parametry --org / --project / --team.

Format pliku (wcięcia dowolne, # to komentarz):

    Story: Migracja sekretów serwisu X [3sp] [tag: GCP, Backend] [parent: 123456]
      Opis: przeniesienie haseł z values.yaml
      Opis: druga linijka opisu
      AC: sekrety czytane z Secret Managera
      AC: brak haseł w repo
      - Task: dodać sekrety w GCP [4h]
        Opis: opis taska (opcjonalnie)
      - Task: podmienić Helm values [2,5h] [tag: Helm]

Użycie:
    python create_stories.py plan.txt              # podgląd + pytanie o potwierdzenie
    python create_stories.py plan.txt --remaining  # godziny także do Remaining Work
    python create_stories.py plan.txt --dry-run    # tylko podgląd, nic nie tworzy
"""
import argparse
import html
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ado_common import (ORG, PROJECT, TEAM, F_SP, F_EST, F_REM, F_AC,  # noqa: E402
                        Ado, AzError, color, die, step)

PARENT = os.environ.get("ADO_PARENT", "")
REMAINING = os.environ.get("ADO_REMAINING", "").lower() in ("1", "true", "tak", "yes")

STORY_TYPE = "User Story"



# ---------------------------------------------------------------- plik z planem

RE_SP = re.compile(r"\[\s*(\d+(?:[.,]\d+)?)\s*sp\s*\]", re.I)
RE_H = re.compile(r"\[\s*(\d+(?:[.,]\d+)?)\s*h\s*\]", re.I)
RE_TAG = re.compile(r"\[\s*tags?\s*:\s*([^\]]+)\]", re.I)
RE_PARENT = re.compile(r"\[\s*parent\s*:\s*#?(\d+)\s*\]", re.I)


def to_num(s):
    return float(s.replace(",", "."))


def parse_title(raw):
    """Wyciąga [3sp], [4h], [tag: a, b], [parent: 123] z tytułu."""
    item = {"sp": None, "hours": None, "tags": [], "parent": None, "desc": [], "ac": []}
    m = RE_SP.search(raw)
    if m:
        item["sp"] = to_num(m.group(1))
    m = RE_H.search(raw)
    if m:
        item["hours"] = to_num(m.group(1))
    for m in RE_TAG.finditer(raw):
        item["tags"] += [t.strip() for t in m.group(1).split(",") if t.strip()]
    m = RE_PARENT.search(raw)
    if m:
        item["parent"] = int(m.group(1))
    title = RE_PARENT.sub("", RE_TAG.sub("", RE_H.sub("", RE_SP.sub("", raw))))
    item["title"] = re.sub(r"\s{2,}", " ", title).strip()
    return item


def parse_plan(text):
    stories, errors = [], []
    last = None  # ostatnia story albo task - do niej trafia "Opis:"
    for n, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        low = s.lower()
        if low.startswith("story:"):
            last = parse_title(s[6:])
            last["tasks"] = []
            stories.append(last)
        elif re.match(r"^-?\s*task\s*:", low):
            if not stories:
                errors.append(f"linia {n}: Task przed pierwszą Story")
                continue
            last = parse_title(s.split(":", 1)[1])
            stories[-1]["tasks"].append(last)
        elif low.startswith("opis:"):
            if last is None:
                errors.append(f"linia {n}: Opis przed pierwszą Story")
                continue
            last["desc"].append(s[5:].strip())
        elif low.startswith("ac:"):
            if not stories:
                errors.append(f"linia {n}: AC przed pierwszą Story")
                continue
            stories[-1]["ac"].append(s[3:].strip())
        else:
            errors.append(f"linia {n}: nie rozumiem: {s}")
    for st in stories:
        if not st["title"]:
            errors.append("Story bez tytułu")
        for t in st["tasks"]:
            if not t["title"]:
                errors.append(f"Task bez tytułu w story: {st['title']}")
    return stories, errors


def html_lines(lines):
    return "<br>".join(html.escape(x, quote=False) for x in lines)


def html_list(lines):
    return "<ul>" + "".join(f"<li>{html.escape(x, quote=False)}</li>" for x in lines) + "</ul>"


# ---------------------------------------------------------------- main

def fmt_n(v):
    return f"{v:g}"


def main():
    ap = argparse.ArgumentParser(description="Zakłada User Story i Taski z pliku tekstowego")
    ap.add_argument("plan", help="plik z planem (UTF-8)")
    ap.add_argument("--org", default=ORG)
    ap.add_argument("--project", default=PROJECT)
    ap.add_argument("--team", default=TEAM, help="nazwa zespołu jak w Boards > Sprints (albo ADO_TEAM)")
    ap.add_argument("--iteration", help="ścieżka sprintu (domyślnie bieżący sprint zespołu)")
    ap.add_argument("--area", help="area path (domyślnie domyślny obszar zespołu)")
    ap.add_argument("--parent", type=int, default=int(PARENT) if PARENT.isdigit() else None,
                    help="domyślny parent (np. Feature) dla wszystkich story (albo ADO_PARENT)")
    ap.add_argument("--remaining", action="store_true", default=REMAINING,
                    help="godziny tasków także do Remaining Work (albo ADO_REMAINING=true)")
    ap.add_argument("--no-assign", action="store_true", help="nie przypisuj do mnie")
    ap.add_argument("--dry-run", action="store_true", help="tylko podgląd, nic nie twórz")
    ap.add_argument("--yes", "-y", action="store_true", help="nie pytaj o potwierdzenie")
    ap.add_argument("--verbose", action="store_true", help="pokaż wywoływane komendy az")
    a = ap.parse_args()

    with open(a.plan, encoding="utf-8-sig") as fh:
        stories, errors = parse_plan(fh.read())
    if errors:
        die("Błędy w pliku:\n  " + "\n  ".join(errors))
    if not stories:
        die("Plik nie zawiera żadnej Story.")
    for st in stories:
        if st["parent"] is None:
            st["parent"] = a.parent

    need_ctx = not a.dry_run or (a.team and a.org and a.project)
    iteration, area, me = a.iteration or "", a.area or "", ""
    ado = None
    if need_ctx:
        if not a.org or not a.project:
            die("Ustaw ADO_ORG i ADO_PROJECT w pliku .env (wzór: .env.example) albo podaj --org i --project.")
        if not a.team and not (a.iteration and a.area):
            die('Podaj zespół: ADO_TEAM="Nazwa" w pliku .env albo --team "Nazwa"\n'
                "(albo --iteration i --area ręcznie)")
        ado = Ado(a.org, a.project, verbose=a.verbose)
        try:
            ado.ensure_login()
            if not iteration:
                step(f"Bieżący sprint zespołu {a.team}...")
                it = ado.current_iteration(a.team)
                if not it:
                    die(f"Zespół '{a.team}' nie ma bieżącego sprintu. Podaj --iteration.")
                iteration = it["path"]
            if not area:
                step("Domyślny obszar zespołu...")
                area = ado.default_area(a.team)
            if not a.no_assign:
                me = ado.me()
        except AzError as e:
            die("Błąd az:\n" + e.message[:800])
        except KeyboardInterrupt:
            die("\nPrzerwano (Ctrl+C).")

    # podgląd
    print()
    print(color("Do utworzenia:", "1"))
    print(f"  Sprint:  {iteration or '(bez zmian)'}")
    print(f"  Obszar:  {area or '(domyślny)'}")
    print(f"  Osoba:   {me or '(nieprzypisane)'}")
    print()
    total_h, total_t = 0.0, 0
    for st in stories:
        extra = []
        if st["sp"] is not None:
            extra.append(f"{fmt_n(st['sp'])} SP")
        if st["tags"]:
            extra.append("tagi: " + ", ".join(st["tags"]))
        if st["parent"]:
            extra.append(f"parent #{st['parent']}")
        print(color(f"{STORY_TYPE}: {st['title']}", "36") + (f"  ({'; '.join(extra)})" if extra else ""))
        if st["desc"]:
            print(f"    opis: {len(st['desc'])} lin.")
        if st["ac"]:
            print(f"    AC: {len(st['ac'])} kryt.")
        for t in st["tasks"]:
            h = f"{fmt_n(t['hours'])}h" if t["hours"] is not None else "bez godzin"
            tags = f"  tagi: {', '.join(t['tags'])}" if t["tags"] else ""
            print(f"    - Task: {t['title']}  [{h}]{tags}")
            total_h += t["hours"] or 0
            total_t += 1
    print()
    hours_to = "Original Estimate" + (" + Remaining Work" if a.remaining else "")
    print(color(f"RAZEM: {len(stories)} story, {total_t} tasków, {fmt_n(total_h)}h ({hours_to})", "32"))

    if a.dry_run:
        print(color("Tryb --dry-run: nic nie utworzono.", "33"))
        return
    if not a.yes:
        ans = input(color("\nUtworzyć w Azure DevOps? [t/N] ", "33")).strip().lower()
        if ans not in ("t", "tak", "y", "yes"):
            print("Anulowano, nic nie utworzono.")
            return

    # tworzenie
    created = []  # (typ, id, tytuł)
    base = f"https://dev.azure.com/{a.org}/{a.project}/_workitems/edit/"
    try:
        for st in stories:
            fields = {}
            if st["sp"] is not None:
                fields[F_SP] = fmt_n(st["sp"])
            if st["tags"]:
                fields["System.Tags"] = "; ".join(st["tags"])
            if st["ac"]:
                fields[F_AC] = html_list(st["ac"])
            step(f"Story: {st['title']}...")
            sid = ado.create(STORY_TYPE, st["title"], area, iteration, me, html_lines(st["desc"]), fields)
            created.append(("Story", sid, st["title"]))
            if st["parent"]:
                ado.add_relation(sid, "parent", st["parent"])
            for t in st["tasks"]:
                tf = {}
                if t["hours"] is not None:
                    tf[F_EST] = fmt_n(t["hours"])
                    if a.remaining:
                        tf[F_REM] = fmt_n(t["hours"])
                if t["tags"]:
                    tf["System.Tags"] = "; ".join(t["tags"])
                step(f"  Task: {t['title']}...")
                tid = ado.create("Task", t["title"], area, iteration, me, html_lines(t["desc"]), tf)
                created.append(("Task", tid, t["title"]))
                ado.add_relation(tid, "parent", sid)
    except (AzError, KeyboardInterrupt) as e:
        print(color("\nPrzerwane: " + (e.message if isinstance(e, AzError) else "Ctrl+C"), "31"))
        if created:
            print(color("Zdążyło się utworzyć (sprawdź je, zanim odpalisz plik ponownie):", "33"))
            for kind, wid, title in created:
                print(f"  {kind} #{wid}  {title}  {base}{wid}")
        sys.exit(1)

    print()
    print(color("Utworzono:", "32"))
    for kind, wid, title in created:
        indent = "  " if kind == "Task" else ""
        print(f"{indent}{kind} #{wid}  {title}")
    first_story = next(w for k, w, _ in created if k == "Story")
    print(f"\nPierwsza story: {base}{first_story}")


if __name__ == "__main__":
    main()
