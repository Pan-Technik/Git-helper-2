"""Story z bieżącego sprintu zespołu + suma godzin z tasków pod nimi.

    python sprint_stories.py [--mine] [--tasks] [--csv plik.csv] [--team "Nazwa"]
"""
import argparse
import csv
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ado_common import F_DONE, F_EST, F_REM, add_args, connect, run_script  # noqa: E402
from utils import color, die, fmt_h, num, print_table, shorten, step  # noqa: E402

FIELDS = ["System.Id", "System.Title", "System.State", "System.AssignedTo", "System.WorkItemType", F_EST, F_REM, F_DONE]
HOURS = {"Estymata": F_EST, "Pozostało": F_REM, "Zrobione": F_DONE}


def pick_team(ado):
    step("Szukam twojego zespołu...")
    teams = ado.my_teams()
    if teams is None:
        die('Nie udało się ustalić twojego zespołu. Ustaw ADO_TEAM="Nazwa" w pliku .env albo podaj --team "Nazwa".')
    if len(teams) == 1:
        return teams[0]["name"]
    print(color("Należysz do kilku zespołów (albo żadnego). Podaj --team albo ustaw ADO_TEAM, np.:", "33"))
    for team in teams:
        print(f'  python sprint_stories.py --team "{team["name"]}"')
    return None


def main():
    parser = argparse.ArgumentParser(description="Story z bieżącego sprintu + suma godzin tasków")
    add_args(parser)
    parser.add_argument("--mine", action="store_true", help="tylko story przypisane do ciebie")
    parser.add_argument("--tasks", action="store_true", help="pokaż taski pod każdą story")
    parser.add_argument("--csv", help="zapisz wynik do pliku CSV (średniki, pod Excela)")
    args = parser.parse_args()

    ado = connect(args, need_team=False)
    team = args.team or pick_team(ado)
    if not team:
        return

    step(f"Bieżący sprint zespołu {team}...")
    iteration = ado.current_iteration(team)
    if not iteration:
        die(f"Zespół '{team}' nie ma ustawionego bieżącego sprintu.")

    step("Pobieram story i taski...")
    mine = " AND [Source].[System.AssignedTo] = @Me" if args.mine else ""
    story_ids, parent_of = ado.stories_with_tasks(team, iteration["path"], mine)
    if not story_ids:
        print(color(f"Brak story w sprincie {iteration['name']}.", "33"))
        return
    tasks = {sid: [t for t, s in parent_of.items() if s == sid] for sid in story_ids}
    items = ado.batch_all(story_ids + list(parent_of), FIELDS)

    rows = []
    for sid in story_ids:
        story = items.get(sid, {})
        task_fields = [items.get(t, {}) for t in tasks[sid]]
        row = {"ID": sid, "Stan": story.get("System.State", ""), "Tytuł": story.get("System.Title", ""),
               "Osoba": (story.get("System.AssignedTo") or {}).get("displayName", ""), "Taski": len(tasks[sid])}
        for name, field in HOURS.items():
            row[name] = sum(num(t.get(field)) for t in task_fields)
        rows.append(row)

    attrs = iteration.get("attributes") or {}
    dates = ""
    if attrs.get("startDate") and attrs.get("finishDate"):
        start, finish = attrs["startDate"][:10], attrs["finishDate"][:10]
        dates = f"  ({start[8:10]}.{start[5:7]} - {finish[8:10]}.{finish[5:7]})"
    print()
    print(color(f"Sprint: {iteration['name']}{dates}   Zespół: {team}", "36"))
    print()

    cols = ["ID", "Stan", "Tytuł", "Osoba", "Taski"] + list(HOURS)
    table = [[str(r["ID"]), r["Stan"], shorten(r["Tytuł"], 55), shorten(r["Osoba"], 25), str(r["Taski"])]
             + [fmt_h(r[h]) for h in HOURS] for r in rows]
    print_table(cols, table, right={0, 4, 5, 6, 7})
    print()

    if args.tasks:
        for sid in story_ids:
            if not tasks[sid]:
                continue
            print(color(f"#{sid} {items.get(sid, {}).get('System.Title', '')}", "1"))
            for t in tasks[sid]:
                f = items.get(t, {})
                print(f"   #{t:<8} {f.get('System.State', ''):<12} pozostało {fmt_h(num(f.get(F_REM))):>5}h  "
                      f"{f.get('System.Title', '')}")
        print()

    total = {h: fmt_h(sum(r[h] for r in rows)) for h in HOURS}
    print(color(f"RAZEM: {len(rows)} story, {sum(r['Taski'] for r in rows)} tasków | estymata {total['Estymata']}h | "
                f"pozostało {total['Pozostało']}h | zrobione {total['Zrobione']}h", "32"))
    no_tasks = [f"#{r['ID']}" for r in rows if r["Taski"] == 0]
    if no_tasks:
        print(color("Bez tasków: " + ", ".join(no_tasks), "33"))

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.DictWriter(fh, fieldnames=cols, delimiter=";")
            writer.writeheader()
            for r in rows:
                writer.writerow({**r, **{h: fmt_h(r[h]).replace(".", ",") for h in HOURS}})
        print(f"Zapisano: {args.csv}")


if __name__ == "__main__":
    run_script(main)
