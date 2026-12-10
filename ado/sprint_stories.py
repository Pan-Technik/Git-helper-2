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
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

def load_env():
    """Wczytuje .env z bieżącego folderu i z folderu skryptu (bez nadpisywania zmiennych systemowych).

    Kolejność ważności: zmienne systemowe > .env w bieżącym folderze > .env obok skryptu.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    for path in (os.path.join(os.getcwd(), ".env"), os.path.join(here, ".env")):
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8-sig") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                if key.startswith("export "):
                    key = key[7:].strip()
                val = val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                    val = val[1:-1]
                elif " #" in val:
                    val = val.split(" #", 1)[0].rstrip()
                os.environ.setdefault(key, val)


load_env()

ORG = os.environ.get("ADO_ORG", "")
PROJECT = os.environ.get("ADO_PROJECT", "")
TEAM = os.environ.get("ADO_TEAM", "")

F_EST = "Microsoft.VSTS.Scheduling.OriginalEstimate"
F_REM = "Microsoft.VSTS.Scheduling.RemainingWork"
F_DONE = "Microsoft.VSTS.Scheduling.CompletedWork"

if os.name == "nt":
    os.system("")  # włącza kolory ANSI w konsoli Windows
USE_COLOR = sys.stdout.isatty()


def color(text, code):
    return f"\033[{code}m{text}\033[0m" if USE_COLOR else text


def die(msg):
    print(color(msg, "31"), file=sys.stderr)
    sys.exit(1)


def az_command():
    """Azure CLI wywoływane tak samo jak z terminala (na Windowsie: az.cmd)."""
    az = shutil.which("az") or shutil.which("az.cmd")
    if not az:
        die("Nie znalazłam Azure CLI (az) w PATH.")
    return [az]


def kill_tree(proc):
    """Zabija az razem z procesami potomnymi (na Windowsie az.cmd -> cmd.exe -> python.exe)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            os.killpg(proc.pid, 9)
    except Exception:
        proc.kill()


def run_az(cmd, timeout, show_stderr=True):
    """Uruchamia az i czeka w krótkich krokach, żeby Ctrl+C działał także na Windowsie.

    stdout (JSON) jest przechwytywany, stderr leci prosto do terminala - widać ostrzeżenia,
    błędy i ewentualne pytania az. Zwraca (kod, stdout) albo (None, "") po przekroczeniu czasu.
    """
    env = dict(os.environ, AZURE_EXTENSION_USE_DYNAMIC_INSTALL="no", AZURE_CORE_NO_COLOR="1")
    extra = {} if os.name == "nt" else {"start_new_session": True}
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=None if show_stderr else subprocess.DEVNULL,
                            env=env, **extra)
    deadline = time.monotonic() + timeout
    out = b""
    try:
        while True:
            try:
                out, _ = proc.communicate(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() > deadline:
                    kill_tree(proc)
                    return None, ""
    except KeyboardInterrupt:
        kill_tree(proc)
        die("\nPrzerwano (Ctrl+C).")
    return proc.returncode, out.decode("utf-8", "replace")


class Ado:
    """Zapytania przez `az boards` i `az devops invoke` - to samo logowanie co działające `az boards`."""

    def __init__(self, org, project, verbose=False):
        self.az = az_command()
        self.org_url = f"https://dev.azure.com/{org}"
        self.project = project
        self.verbose = verbose

    def run(self, args, body=None, fail=True, timeout=120):
        cmd = self.az + args + ["--org", self.org_url, "--output", "json", "--only-show-errors"]
        tmp = None
        try:
            if body is not None:
                fd, tmp = tempfile.mkstemp(suffix=".json")
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(body, fh)
                cmd += ["--in-file", tmp]
            if self.verbose:
                print(color("> az " + " ".join(args), "90"), file=sys.stderr, flush=True)
            t0 = time.monotonic()
            code, out = run_az(cmd, timeout, show_stderr=fail or self.verbose)
            if self.verbose:
                print(color(f"  ({time.monotonic() - t0:.1f} s, kod {code})", "90"), file=sys.stderr, flush=True)
        finally:
            if tmp:
                os.remove(tmp)
        if code is None:
            if not fail:
                return None
            die(f"az nie odpowiedział w {timeout} s przy: az {' '.join(args)}\n"
                "Odpal tę komendę ręcznie i sprawdź, czy działa albo o coś pyta.")
        if code != 0:
            if not fail:
                return None
            die(f"Błąd przy: az {' '.join(args)} (szczegóły powyżej)\n"
                "Jeśli to problem z logowaniem: az login --allow-no-subscriptions")
        return json.loads(out) if out.strip() else {}

    def ensure_login(self):
        """Sprawdza sesję az (lokalnie, bez sieci). Bez sesji proponuje zalogowanie."""
        code, _ = run_az(self.az + ["account", "show", "--output", "none", "--only-show-errors"],
                         timeout=30, show_stderr=False)
        if code is None:
            die("`az account show` nie odpowiedział w 30 s. Sprawdź, czy działa ręcznie.")
        if code == 0:
            return
        if not sys.stdin.isatty():
            die("Brak sesji az. Zaloguj się: az login --allow-no-subscriptions")
        ans = input(color("Brak sesji az. Zalogować teraz? [T/n] ", "33")).strip().lower()
        if ans not in ("", "t", "tak", "y", "yes"):
            die("Bez logowania nie da się pobrać danych.")
        # logowanie w tym samym terminalu: widzisz przeglądarkę, MFA i wybór subskrypcji
        if subprocess.run(self.az + ["login", "--allow-no-subscriptions"]).returncode != 0:
            die("Logowanie się nie udało.")

    def invoke(self, area, resource, route, query=None, body=None, fail=True, version="7.1",
               timeout=120):
        def build(ver):
            args = ["devops", "invoke", "--area", area, "--resource", resource,
                    "--api-version", ver, "--route-parameters"] + [f"{k}={v}" for k, v in route.items()]
            if query:
                args += ["--query-parameters"] + [f"{k}={v}" for k, v in query.items()]
            if body is not None:
                args += ["--http-method", "POST"]
            return args
        res = self.run(build(version), body, fail=False, timeout=timeout)
        if res is None and not version.endswith("-preview"):
            # część endpointów przyjmuje tylko wersję -preview
            res = self.run(build(version + "-preview"), body, fail=False, timeout=timeout)
        if res is None and fail:
            return self.run(build(version), body, fail=True)  # pokaż oryginalny błąd
        return res

    def my_teams(self):
        res = self.invoke("core", "teams", {"projectId": self.project}, {"$mine": "true"},
                          fail=False, version="7.1-preview", timeout=45)
        return None if res is None else res.get("value", [])

    def current_iteration(self, team):
        res = self.run(["boards", "iteration", "team", "list", "--team", team,
                        "--timeframe", "current", "--project", self.project])
        return res[0] if res else None

    def team_areas(self, team):
        return self.run(["boards", "area", "team", "list", "--team", team, "--project", self.project])

    def wiql(self, query):
        return self.invoke("wit", "wiql", {"project": self.project}, body={"query": query})

    def batch(self, ids, fields):
        return self.invoke("wit", "workitemsbatch", {"project": self.project},
                           body={"ids": ids, "fields": fields})


def esc(s):
    return s.replace("'", "''")


def num(v):
    return float(v) if v is not None else 0.0


def fmt_h(v):
    return f"{v:g}"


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

    ado = Ado(a.org, a.project, a.verbose)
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
    main()
