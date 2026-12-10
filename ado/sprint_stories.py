#!/usr/bin/env python3
"""
Story z bieżącego sprintu zespołu + suma godzin z tasków pod nimi.

Logowanie z `az login` (bez PAT). Tylko biblioteka standardowa, nic nie trzeba instalować.

Konfiguracja: plik .env (patrz .env.example), zmienne środowiskowe
albo parametry --org / --project / --team.

Użycie:
    python sprint_stories.py
    python sprint_stories.py --team "Nazwa zespołu"
    python sprint_stories.py --mine
    python sprint_stories.py --tasks
    python sprint_stories.py --csv sprint.csv
"""
import argparse
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ado_common import (ORG, PROJECT, TEAM, F_EST, F_REM, F_DONE,  # noqa: E402,F401
                        Ado, AzError, color, die, esc, num, fmt_h)


def main():
    ap = argparse.ArgumentParser(description="Story z bieżącego sprintu + suma godzin tasków")
    ap.add_argument("--org", default=ORG)
    ap.add_argument("--project", default=PROJECT)
    ap.add_argument("--team", default=TEAM,
                    help="nazwa zespołu, jak w Boards > Sprints (domyślnie ADO_TEAM albo wykrycie)")
    ap.add_argument("--mine", action="store_true", help="tylko story przypisane do ciebie")
    ap.add_argument("--tasks", action="store_true", help="pokaż taski pod każdą story")
    ap.add_argument("--csv", help="zapisz wynik do pliku CSV (średniki, pod Excela)")
    ap.add_argument("--verbose", action="store_true", help="pokaż wywoływane komendy az")
    a = ap.parse_args()
    if not a.org or not a.project:
        die("Podaj organizację i projekt: skopiuj .env.example jako .env i uzupełnij,\n"
            "albo użyj --org i --project.")

    ado = Ado(a.org, a.project, verbose=a.verbose)
    ado.ensure_login()

    def step(msg):
        print(color(msg, "90"), file=sys.stderr, flush=True)

    # zespół
    team = a.team
    if not team:
        step("Szukam twojego zespołu...")
        teams = ado.my_teams()
        if teams is None:
            die("Nie udało się ustalić twojego zespołu. Podaj go przez --team \"Nazwa\"\n"
                "albo ustaw na stałe w pliku .env: ADO_TEAM=\"Nazwa\"\n"
                "Nazwę znajdziesz w Azure DevOps: Boards > Sprints, lista w lewym górnym rogu.")
        if len(teams) == 1:
            team = teams[0]["name"]
        else:
            print(color("Należysz do kilku zespołów (albo żadnego). Podaj --team albo ustaw ADO_TEAM, np.:", "33"))
            for t in teams:
                print(f'  python sprint_stories.py --team "{t["name"]}"')
            if teams:
                print(f'  albo w pliku .env: ADO_TEAM="{teams[0]["name"]}"')
            return

    # bieżący sprint
    step(f"Bieżący sprint zespołu {team}...")
    it = ado.current_iteration(team)
    if not it:
        die(f"Zespół '{team}' nie ma ustawionego bieżącego sprintu.")

    # area paths zespołu
    step("Obszary zespołu...")
    tfv = ado.team_areas(team)
    conds = []
    for v in tfv.get("values", []):
        op = "UNDER" if v.get("includeChildren") else "="
        conds.append(f"[Source].[System.AreaPath] {op} '{esc(v['value'])}'")
    area_filter = f" AND ({' OR '.join(conds)})" if conds else ""
    mine_filter = " AND [Source].[System.AssignedTo] = @Me" if a.mine else ""

    # story + taski (parent -> child)
    wiql = f"""
SELECT [System.Id] FROM WorkItemLinks
WHERE ([Source].[System.WorkItemType] IN ('User Story', 'Product Backlog Item')
       AND [Source].[System.IterationPath] = '{esc(it['path'])}'{area_filter}{mine_filter})
  AND ([System.Links.LinkType] = 'System.LinkTypes.Hierarchy-Forward')
  AND ([Target].[System.WorkItemType] = 'Task')
MODE (MayContain)
"""
    step("Pobieram story i taski...")
    rels = ado.wiql(wiql).get("workItemRelations", [])

    story_ids = [r["target"]["id"] for r in rels if not r.get("rel")]
    if not story_ids:
        print(color(f"Brak story w sprincie {it['name']}.", "33"))
        return
    task_map = {}
    for r in rels:
        if r.get("rel"):
            task_map.setdefault(r["source"]["id"], []).append(r["target"]["id"])

    all_ids = list(dict.fromkeys(story_ids + [t for ts in task_map.values() for t in ts]))

    # szczegóły, paczki po 200
    fields = ["System.Id", "System.Title", "System.State", "System.AssignedTo",
              "System.WorkItemType", F_EST, F_REM, F_DONE]
    items = {}
    step(f"Szczegóły {len(all_ids)} elementów...")
    for i in range(0, len(all_ids), 200):
        res = ado.batch(all_ids[i:i + 200], fields)
        for w in res["value"]:
            items[w["id"]] = w["fields"]

    # zestawienie
    rows = []
    for sid in story_ids:
        s = items.get(sid, {})
        tids = task_map.get(sid, [])
        ts = [items.get(t, {}) for t in tids]
        rows.append({
            "ID": sid,
            "Stan": s.get("System.State", ""),
            "Tytuł": s.get("System.Title", ""),
            "Osoba": (s.get("System.AssignedTo") or {}).get("displayName", ""),
            "Taski": len(tids),
            "Estymata": sum(num(t.get(F_EST)) for t in ts),
            "Pozostało": sum(num(t.get(F_REM)) for t in ts),
            "Zrobione": sum(num(t.get(F_DONE)) for t in ts),
        })

    # wydruk
    dates = ""
    attrs = it.get("attributes") or {}
    if attrs.get("startDate") and attrs.get("finishDate"):
        sd, fd = attrs["startDate"][:10], attrs["finishDate"][:10]
        dates = f"  ({sd[8:10]}.{sd[5:7]} - {fd[8:10]}.{fd[5:7]})"
    print()
    print(color(f"Sprint: {it['name']}{dates}   Zespół: {team}", "36"))
    print()

    def short(t, n=55):
        return t if len(t) <= n else t[:n - 3] + "..."

    cols = ["ID", "Stan", "Tytuł", "Osoba", "Taski", "Estymata", "Pozostało", "Zrobione"]
    table = [[str(r["ID"]), r["Stan"], short(r["Tytuł"]), short(r["Osoba"], 25), str(r["Taski"]),
              fmt_h(r["Estymata"]), fmt_h(r["Pozostało"]), fmt_h(r["Zrobione"])] for r in rows]
    widths = [max(len(c), *(len(row[i]) for row in table)) for i, c in enumerate(cols)]
    right = {0, 4, 5, 6, 7}

    def line(vals):
        return "  ".join(v.rjust(widths[i]) if i in right else v.ljust(widths[i])
                         for i, v in enumerate(vals))

    print(color(line(cols), "1"))
    print("  ".join("-" * w for w in widths))
    for row in table:
        print(line(row))
    print()

    if a.tasks:
        for sid in story_ids:
            tids = task_map.get(sid, [])
            if not tids:
                continue
            print(color(f"#{sid} {items.get(sid, {}).get('System.Title', '')}", "1"))
            for t in tids:
                f = items.get(t, {})
                print(f"   #{t:<8} {f.get('System.State', ''):<12} pozostało {fmt_h(num(f.get(F_REM))):>5}h  "
                      f"{f.get('System.Title', '')}")
        print()

    tot = lambda k: sum(r[k] for r in rows)
    print(color(
        f"RAZEM: {len(rows)} story, {tot('Taski')} tasków | estymata {fmt_h(tot('Estymata'))}h | "
        f"pozostało {fmt_h(tot('Pozostało'))}h | zrobione {fmt_h(tot('Zrobione'))}h", "32"))

    no_tasks = [f"#{r['ID']}" for r in rows if r["Taski"] == 0]
    if no_tasks:
        print(color("Bez tasków: " + ", ".join(no_tasks), "33"))

    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=cols, delimiter=";")
            w.writeheader()
            for r in rows:
                w.writerow({**r, **{k: fmt_h(r[k]).replace(".", ",") for k in ("Estymata", "Pozostało", "Zrobione")}})
        print(f"Zapisano: {a.csv}")


if __name__ == "__main__":
    try:
        main()
    except AzError as e:
        die(f"Błąd az:\n{e.message[:800]}\nJeśli to problem z logowaniem: az login --allow-no-subscriptions")
    except KeyboardInterrupt:
        die("\nPrzerwano (Ctrl+C).")
