"""Wspólny kod skryptów i panelu: konfiguracja z .env i wywołania Azure CLI."""
import json
import locale
import os
import shutil
import subprocess
import sys
import tempfile
import time

from utils import color, die, step

HERE = os.path.dirname(os.path.abspath(__file__))


def load_env():
    # zmienne systemowe wygrywają, potem .env z bieżącego folderu, potem .env obok skryptów
    for path in (os.path.join(os.getcwd(), ".env"), os.path.join(HERE, ".env")):
        if not os.path.isfile(path):
            continue
        with open(path, encoding="utf-8-sig") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip().removeprefix("export ").strip()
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
try:
    SP_HOURS = float(os.environ.get("ADO_SP_HOURS", "1").replace(",", ".") or 1)
except ValueError:
    SP_HOURS = 1.0

F_SP = "Microsoft.VSTS.Scheduling.StoryPoints"
F_EFFORT = "Microsoft.VSTS.Scheduling.Effort"
F_EST = "Microsoft.VSTS.Scheduling.OriginalEstimate"
F_REM = "Microsoft.VSTS.Scheduling.RemainingWork"
F_DONE = "Microsoft.VSTS.Scheduling.CompletedWork"
F_AC = "Microsoft.VSTS.Common.AcceptanceCriteria"
F_DESC = "System.Description"

STORY_TYPES = ("User Story", "Product Backlog Item")
CLOSED_STATES = ("Closed", "Removed", "Done")

DEFAULT_STATES = {
    "User Story": ["New", "Active", "Resolved", "Closed", "Removed"],
    "Task": ["New", "Active", "Closed", "Removed"],
}

def esc(text):
    return text.replace("'", "''")


def area_filter(team_areas, prefix=""):
    conditions = []
    for area in (team_areas or {}).get("values", []):
        op = "UNDER" if area.get("includeChildren") else "="
        conditions.append(f"{prefix}[System.AreaPath] {op} '{esc(area['value'])}'")
    return f" AND ({' OR '.join(conditions)})" if conditions else ""


class AzError(Exception):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


def az_path():
    az = shutil.which("az") or shutil.which("az.cmd")
    if not az:
        die("Nie znalazłam Azure CLI (az) w PATH.")
    return az


def win_cmdline(args):
    # az.cmd idzie przez cmd.exe: każdy argument w cudzysłowie, a " zamieniam na ”,
    # bo cmd.exe nie rozumie \" i wtedy & | < > w tekście psują komendę
    out = []
    for a in args:
        a = a.replace('"', "”").replace("\r", " ").replace("\n", " ")
        trailing = len(a) - len(a.rstrip("\\"))
        out.append('"' + a + "\\" * trailing + '"')
    return " ".join(out)


def kill_tree(proc):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            os.killpg(proc.pid, 9)
    except Exception:
        proc.kill()


def decode(data):
    # az.cmd odpala Pythona w trybie izolowanym (-I), więc nie da się mu wymusić UTF-8
    # i na Windowsie pisze w kodowaniu systemu (cp1250) - wtedy czytamy w tym kodowaniu
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode(locale.getpreferredencoding(False) or "cp1250", "replace")


def run_az(az, args, timeout=120):
    """Zwraca (kod, stdout, stderr); kod None, gdy minął limit czasu."""
    env = dict(os.environ, AZURE_EXTENSION_USE_DYNAMIC_INSTALL="no", AZURE_CORE_NO_COLOR="1")
    if os.name == "nt" and az.lower().endswith((".cmd", ".bat")):
        cmd, extra = win_cmdline([az] + args), {}
    else:
        cmd, extra = [az] + args, ({} if os.name == "nt" else {"start_new_session": True})
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            stdin=subprocess.DEVNULL, env=env, **extra)
    deadline = time.monotonic() + timeout
    # czekam po pół sekundy, bo inaczej Ctrl+C na Windowsie nie działa
    try:
        while True:
            try:
                out, err = proc.communicate(timeout=0.5)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() > deadline:
                    kill_tree(proc)
                    return None, "", ""
    except KeyboardInterrupt:
        kill_tree(proc)
        raise
    return proc.returncode, decode(out), decode(err)


class Ado:
    def __init__(self, org, project, verbose=False):
        self.org = org
        self.org_url = f"https://dev.azure.com/{org}"
        self.project = project
        self.verbose = verbose
        self.az = None
        self.areas = {}

    def _run_process(self, args, timeout):
        self.az = self.az or az_path()
        code, out, err = run_az(self.az, args, timeout)
        if code is None:
            raise AzError(f"az nie odpowiedział w {timeout:g} s: az {' '.join(args[:4])}...")
        if code != 0:
            raise AzError(err.strip() or f"az zwrócił kod {code}")
        try:
            return json.loads(out) if out.strip() else {}
        except ValueError:
            return out.strip()

    def run(self, args, timeout=120, org=True):
        args = list(args) + (["--org", self.org_url] if org else []) + ["--output", "json", "--only-show-errors"]
        if self.verbose:
            step("> az " + " ".join(args))
        return self._run_process(args, timeout)

    def invoke(self, area, resource, route, query=None, body=None, version="7.1", timeout=120):
        def args_for(ver):
            a = ["devops", "invoke", "--area", area, "--resource", resource, "--api-version", ver,
                 "--route-parameters"] + [f"{k}={v}" for k, v in route.items()]
            if query:
                a += ["--query-parameters"] + [f"{k}={v}" for k, v in query.items()]
            if body is not None:
                a += ["--http-method", "POST", "--in-file", tmp]
            return a

        tmp = None
        if body is not None:
            fd, tmp = tempfile.mkstemp(suffix=".json")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(body, fh)
        try:
            try:
                return self.run(args_for(version), timeout)
            except AzError as first:
                # część endpointów przyjmuje tylko wersję -preview
                if version.endswith("-preview"):
                    raise
                try:
                    return self.run(args_for(version + "-preview"), timeout)
                except AzError:
                    raise first from None
        finally:
            if tmp:
                os.remove(tmp)

    def ensure_login(self):
        az = az_path()
        code, _, _ = run_az(az, ["account", "show", "--output", "none", "--only-show-errors"], timeout=30)
        if code is None:
            die("`az account show` nie odpowiedział w 30 s. Sprawdź, czy działa ręcznie.")
        if code == 0:
            return
        if not sys.stdin.isatty():
            die("Brak sesji az. Zaloguj się: az login --allow-no-subscriptions")
        if input(color("Brak sesji az. Zalogować teraz? [T/n] ", "33")).strip().lower() not in ("", "t", "tak", "y"):
            die("Bez logowania nie da się pobrać danych.")
        if subprocess.run([az, "login", "--allow-no-subscriptions"]).returncode != 0:
            die("Logowanie się nie udało.")

    def me(self):
        res = self.run(["account", "show"], timeout=30, org=False) or {}
        return (res.get("user") or {}).get("name", "")

    def my_teams(self):
        try:
            res = self.invoke("core", "teams", {"projectId": self.project}, {"$mine": "true"},
                              version="7.1-preview", timeout=45)
        except AzError:
            return None
        return res.get("value", [])

    def iterations(self, team, timeframe):
        return self.run(["boards", "iteration", "team", "list", "--team", team,
                         "--timeframe", timeframe, "--project", self.project]) or []

    def current_iteration(self, team):
        res = self.iterations(team, "current")
        return res[0] if res else None

    def next_iteration(self, team):
        res = sorted(self.iterations(team, "future"),
                     key=lambda it: (it.get("attributes") or {}).get("startDate") or "9999")
        return res[0] if res else None

    def team_areas(self, team):
        if team not in self.areas:
            self.areas[team] = self.run(["boards", "area", "team", "list", "--team", team, "--project", self.project])
        return self.areas[team]

    def default_area(self, team):
        return (self.team_areas(team) or {}).get("defaultValue") or ""

    def wiql(self, query):
        return self.invoke("wit", "wiql", {"project": self.project}, body={"query": query})

    def batch(self, ids, fields):
        return self.invoke("wit", "workitemsbatch", {"project": self.project}, body={"ids": list(ids), "fields": fields})

    def batch_all(self, ids, fields):
        result = {}
        ids = list(ids)
        for i in range(0, len(ids), 200):
            for item in self.batch(ids[i:i + 200], fields).get("value", []):
                result[item["id"]] = item["fields"]
        return result

    def stories_with_tasks(self, team, iteration_path, extra=""):
        """Zwraca (lista ID story, {ID taska: ID story}) dla sprintu i obszarów zespołu."""
        wiql = (
            "SELECT [System.Id] FROM WorkItemLinks "
            "WHERE ([Source].[System.WorkItemType] IN ('User Story', 'Product Backlog Item') "
            f"AND [Source].[System.IterationPath] = '{esc(iteration_path)}'"
            f"{area_filter(self.team_areas(team), '[Source].')} "
            f"AND [Source].[System.State] <> 'Removed'{extra}) "
            "AND ([System.Links.LinkType] = 'System.LinkTypes.Hierarchy-Forward') "
            "AND ([Target].[System.WorkItemType] = 'Task') MODE (MayContain)"
        )
        relations = self.wiql(wiql).get("workItemRelations", [])
        story_ids = [r["target"]["id"] for r in relations if not r.get("rel")]
        parent_of = {r["target"]["id"]: r["source"]["id"] for r in relations if r.get("rel")}
        return story_ids, parent_of

    def states(self, wtype):
        try:
            res = self.invoke("wit", "workitemtypestates", {"project": self.project, "type": wtype})
            names = [v["name"] for v in res.get("value", []) if v.get("name")]
            if names:
                return names
        except AzError:
            pass
        return list(DEFAULT_STATES.get(wtype, DEFAULT_STATES["Task"]))

    def create(self, wtype, title, area, iteration, assigned, desc_html, fields):
        args = ["boards", "work-item", "create", "--type", wtype, "--title", title, "--project", self.project]
        if area:
            args += ["--area", area]
        if iteration:
            args += ["--iteration", iteration]
        if assigned:
            args += ["--assigned-to", assigned]
        if desc_html:
            args += ["--description", desc_html]
        if fields:
            args += ["--fields"] + [f"{k}={v}" for k, v in fields.items()]
        return self.run(args)["id"]

    def update(self, item_id, fields):
        return self.run(["boards", "work-item", "update", "--id", str(item_id), "--fields"]
                        + [f"{k}={v}" for k, v in fields.items()])

    def add_relation(self, item_id, rel, target_id):
        self.run(["boards", "work-item", "relation", "add", "--id", str(item_id),
                  "--relation-type", rel, "--target-id", str(target_id)])

    def get_item(self, item_id):
        return self.run(["boards", "work-item", "show", "--id", str(item_id), "--expand", "relations"])

    def story_board(self, team):
        """Tablica (Kanban) story zespołu: pole kolumny i kolumny ze stanem, który nadają."""
        route = {"project": self.project, "team": team}
        for board in self.invoke("work", "boards", route).get("value", []):
            detail = self.invoke("work", "boards", dict(route, id=board["id"]))
            columns = []
            for column in detail.get("columns", []):
                mapping = column.get("stateMappings") or {}
                state = next((mapping[t] for t in STORY_TYPES if t in mapping), None)
                if state:
                    columns.append({"name": column["name"], "state": state})
            if columns:
                return {"field": detail["fields"]["columnField"]["referenceName"], "columns": columns}
        return None

    def clone_story(self, team, story_id):
        """Kopia story z niezamkniętymi taskami w następnym sprincie. Oryginał bez zmian."""
        target = self.next_iteration(team)
        if not target:
            raise AzError("Zespół nie ma ustawionego następnego sprintu.")
        story = self.get_item(story_id)
        f = story["fields"]
        area = self.default_area(team)
        fields = {k: f[k] for k in (F_SP, "System.Tags", F_AC) if f.get(k) not in (None, "")}
        owner = (f.get("System.AssignedTo") or {}).get("uniqueName", "")
        new_id = self.create("User Story", f.get("System.Title", ""), area, target["path"], owner,
                             f.get(F_DESC) or "", fields)
        self.add_relation(new_id, "related", story_id)
        if f.get("System.Parent"):
            self.add_relation(new_id, "parent", f["System.Parent"])

        child_ids = [int(r["url"].rsplit("/", 1)[1]) for r in story.get("relations") or []
                     if r.get("rel") == "System.LinkTypes.Hierarchy-Forward"]
        task_fields = ["System.Title", "System.State", "System.AssignedTo", "System.WorkItemType", F_DESC]
        tasks = []
        for task_id, tf in sorted(self.batch_all(child_ids, task_fields).items()):
            if tf.get("System.WorkItemType") != "Task" or tf.get("System.State") in CLOSED_STATES:
                continue
            task_owner = (tf.get("System.AssignedTo") or {}).get("uniqueName", "")
            new_task = self.create("Task", tf.get("System.Title", ""), area, target["path"], task_owner,
                                   tf.get(F_DESC) or "", {})
            self.add_relation(new_task, "parent", new_id)
            tasks.append(new_task)
        return {"new_id": new_id, "tasks": tasks, "target": target["name"]}


# --- wspólny start skryptów

def add_args(parser):
    parser.add_argument("--org", default=ORG)
    parser.add_argument("--project", default=PROJECT)
    parser.add_argument("--team", default=TEAM, help="nazwa zespołu jak w Boards > Sprints (albo ADO_TEAM)")
    parser.add_argument("--verbose", action="store_true", help="pokaż wywoływane komendy az")


def connect(args, need_team=True):
    if not args.org or not args.project:
        die("Ustaw ADO_ORG i ADO_PROJECT w pliku .env (wzór: .env.example) albo podaj --org i --project.")
    if need_team and not args.team:
        die('Podaj zespół: ADO_TEAM="Nazwa" w pliku .env albo --team "Nazwa"')
    ado = Ado(args.org, args.project, verbose=args.verbose)
    ado.ensure_login()
    return ado


def run_script(main):
    try:
        main()
    except AzError as e:
        die(f"Błąd az:\n{e.message[:800]}\nJeśli to problem z logowaniem: az login --allow-no-subscriptions")
    except KeyboardInterrupt:
        die("\nPrzerwano (Ctrl+C).")
