"""Wspólny kod skryptów i panelu: konfiguracja z .env i wywołania Azure CLI."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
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
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


_cli_lock = threading.Lock()


class Ado:
    def __init__(self, org, project, verbose=False, fast=False):
        self.org = org
        self.org_url = f"https://dev.azure.com/{org}"
        self.project = project
        self.verbose = verbose
        # fast = Azure CLI wołane w tym samym procesie (działa tylko na Pythonie z Azure CLI)
        self.fast = fast
        self.az = None

    @property
    def mode(self):
        return "inprocess" if self.fast else "subprocess"

    def _run_fast(self, args):
        from azure.cli.core import get_default_cli
        with _cli_lock:
            cli = get_default_cli()
            err = io.StringIO()
            try:
                with contextlib.redirect_stderr(err):
                    code = cli.invoke(args, out_file=io.StringIO())
            except SystemExit as e:
                raise AzError(err.getvalue().strip() or f"az zakończył się kodem {e.code}") from None
        if code != 0:
            raise AzError(err.getvalue().strip() or f"az zwrócił kod {code}")
        result = cli.result.result if cli.result is not None else None
        return {} if result is None else result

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
        if self.fast:
            try:
                return self._run_fast(args)
            except AzError:
                raise
            except Exception as e:
                step(f"Szybki tryb nie działa ({type(e).__name__}: {e}), przechodzę na osobny proces.")
                self.fast = False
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
        return self.run(["boards", "area", "team", "list", "--team", team, "--project", self.project])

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
