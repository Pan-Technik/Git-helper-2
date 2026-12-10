"""
Wspólny kod skryptów i panelu Azure DevOps.

Dostęp do Azure DevOps tylko przez Azure CLI (`az boards`, `az devops invoke`) zalogowane `az login`.
Konfiguracja z pliku .env (patrz .env.example) albo zmiennych środowiskowych.
"""
import contextlib
import importlib.util
import io
import json
import os
import threading
import shutil
import subprocess
import sys
import tempfile
import time


# ---------------------------------------------------------------- konfiguracja

def load_env():
    """Wczytuje .env z bieżącego folderu i z folderu tego modułu (bez nadpisywania zmiennych systemowych).

    Kolejność ważności: zmienne systemowe > .env w bieżącym folderze > .env obok skryptów.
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


def env_float(name, default):
    raw = os.environ.get(name, "").replace(",", ".")
    try:
        return float(raw or default)
    except ValueError:
        die(f"{name} musi być liczbą (teraz: {os.environ.get(name)!r})")


SP_HOURS = env_float("ADO_SP_HOURS", 1)


# ---------------------------------------------------------------- drobiazgi

if os.name == "nt":
    os.system("")  # kolory ANSI w konsoli Windows
USE_COLOR = sys.stdout.isatty()


def color(text, code):
    return f"\033[{code}m{text}\033[0m" if USE_COLOR else text


def die(msg):
    print(color(msg, "31"), file=sys.stderr)
    sys.exit(1)


def step(msg):
    print(color(msg, "90"), file=sys.stderr, flush=True)


def esc(s):
    """Apostrof w WIQL."""
    return s.replace("'", "''")


def num(v):
    return float(v) if v is not None else 0.0


def fmt_h(v):
    return f"{v:g}"


def plural(n, one, few, many):
    if n == 1:
        return f"{n} {one}"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} {few}"
    return f"{n} {many}"


# ---------------------------------------------------------------- uruchamianie az

class AzError(Exception):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


def az_command():
    az = shutil.which("az") or shutil.which("az.cmd")
    if not az:
        die("Nie znalazłam Azure CLI (az) w PATH.")
    return az


def win_cmdline(args):
    """Linia poleceń dla az.cmd na Windowsie: każdy argument w cudzysłowie.

    cmd.exe nie rozumie \\" - zwykły cudzysłów w tekście zamieniam na typograficzny ”,
    dzięki temu znaki & | < > ^ w tytułach i opisach są bezpieczne.
    """
    out = []
    for a in args:
        a = a.replace('"', "”").replace("\r", " ").replace("\n", " ")
        trailing = len(a) - len(a.rstrip("\\"))
        out.append('"' + a + "\\" * trailing + '"')
    return " ".join(out)


def kill_tree(proc):
    """Zabija az razem z procesami potomnymi (na Windowsie az.cmd -> cmd.exe -> python.exe)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            os.killpg(proc.pid, 9)
    except Exception:  # noqa: BLE001
        proc.kill()


def run_az(az, args, timeout=120):
    """Uruchamia az i czeka w krótkich krokach (Ctrl+C działa także na Windowsie).

    Zwraca (kod, stdout, stderr) albo (None, "", "") po przekroczeniu czasu.
    """
    env = dict(os.environ, AZURE_EXTENSION_USE_DYNAMIC_INSTALL="no", AZURE_CORE_NO_COLOR="1")
    if os.name == "nt" and az.lower().endswith((".cmd", ".bat")):
        cmd, extra = win_cmdline([az] + args), {}
    else:
        cmd, extra = [az] + args, ({} if os.name == "nt" else {"start_new_session": True})
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            stdin=subprocess.DEVNULL, env=env, **extra)
    deadline = time.monotonic() + timeout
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


class SubprocessExecutor:
    """Każde polecenie az jako osobny proces (wolniej, ale zawsze działa)."""

    mode = "subprocess"

    def __init__(self, verbose=False):
        self.az = az_command()
        self.verbose = verbose

    def run(self, args, timeout=120):
        if self.verbose:
            step("> az " + " ".join(args))
        code, out, err = run_az(self.az, args, timeout)
        if code is None:
            raise AzError(f"az nie odpowiedział w {timeout:g} s przy: az {' '.join(args[:4])}...")
        if code != 0:
            raise AzError(err.strip() or f"az zwrócił kod {code}")
        try:
            return json.loads(out) if out.strip() else {}
        except ValueError:
            return out.strip()


_INPROC_LOCK = threading.Lock()


class InProcessExecutor:
    """Polecenia az w tym samym procesie (azure.cli.core) - działa tylko na Pythonie z Azure CLI.

    Szybkie (bez startu CLI), ale korzysta z wnętrzności Azure CLI. Wywołania po kolei, bo CLI
    nie jest bezpieczne wątkowo. Limit czasu nie jest tu egzekwowany.
    """

    mode = "inprocess"

    def __init__(self, verbose=False):
        self.verbose = verbose

    def run(self, args, timeout=120):
        from azure.cli.core import get_default_cli  # ImportError -> AutoExecutor przechodzi na subprocess
        if self.verbose:
            step("> az (w procesie) " + " ".join(args))
        with _INPROC_LOCK:
            cli = get_default_cli()
            err = io.StringIO()
            try:
                with contextlib.redirect_stderr(err):
                    code = cli.invoke(list(args), out_file=io.StringIO())
            except SystemExit as e:
                raise AzError(err.getvalue().strip() or f"az zakończył się kodem {e.code}") from None
        if code != 0:
            raise AzError(err.getvalue().strip() or f"az zwrócił kod {code}")
        res = cli.result.result if getattr(cli, "result", None) is not None else None
        return {} if res is None else res


class AutoExecutor:
    """Najpierw w procesie; przy nieoczekiwanym wyjątku na stałe przechodzi na osobny proces.

    AzError (błąd z Azure, np. brak sesji) nie powoduje przejścia - to nie wina sposobu wywołania.
    """

    def __init__(self, primary, fallback):
        self.primary = primary
        self.fallback = fallback
        self._fallen = False
        self.fallback_reason = ""

    @property
    def mode(self):
        return self.fallback.mode if self._fallen else self.primary.mode

    def run(self, args, timeout=120):
        if not self._fallen:
            try:
                return self.primary.run(args, timeout)
            except AzError:
                raise
            except Exception as e:  # noqa: BLE001
                self._fallen = True
                self.fallback_reason = f"{type(e).__name__}: {e}"
                step(f"Wywołania w procesie nie działają ({self.fallback_reason}) - przechodzę na osobny proces.")
        return self.fallback.run(args, timeout)


def make_executor(mode="auto", verbose=False):
    if mode == "subprocess":
        return SubprocessExecutor(verbose)
    if mode == "inprocess":
        return InProcessExecutor(verbose)
    try:
        available = importlib.util.find_spec("azure.cli.core") is not None
    except Exception:  # noqa: BLE001
        available = False
    if not available:
        return SubprocessExecutor(verbose)
    return AutoExecutor(InProcessExecutor(verbose), _LazySubprocess(verbose))


class _LazySubprocess:
    """SubprocessExecutor tworzony dopiero przy pierwszym użyciu (szukanie az w PATH)."""

    mode = "subprocess"

    def __init__(self, verbose):
        self.verbose = verbose
        self._ex = None

    def run(self, args, timeout=120):
        if self._ex is None:
            self._ex = SubprocessExecutor(self.verbose)
        return self._ex.run(args, timeout)


# ---------------------------------------------------------------- Azure DevOps

class Ado:
    """Operacje na Azure DevOps przez Azure CLI."""

    def __init__(self, org, project, executor=None, verbose=False):
        self.org = org
        self.org_url = f"https://dev.azure.com/{org}"
        self.project = project
        self.executor = executor or SubprocessExecutor(verbose)

    def run(self, args, timeout=120, org=True):
        full = list(args) + (["--org", self.org_url] if org else []) + ["--output", "json", "--only-show-errors"]
        return self.executor.run(full, timeout)

    def invoke(self, area, resource, route, query=None, body=None, version="7.1", timeout=120):
        def build(ver):
            args = ["devops", "invoke", "--area", area, "--resource", resource,
                    "--api-version", ver, "--route-parameters"] + [f"{k}={v}" for k, v in route.items()]
            if query:
                args += ["--query-parameters"] + [f"{k}={v}" for k, v in query.items()]
            return args

        tmp = None
        try:
            extra = []
            if body is not None:
                fd, tmp = tempfile.mkstemp(suffix=".json")
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(body, fh)
                extra = ["--http-method", "POST", "--in-file", tmp]
            try:
                return self.run(build(version) + extra, timeout)
            except AzError as first:
                if version.endswith("-preview"):
                    raise
                try:
                    # część endpointów przyjmuje tylko wersję -preview
                    return self.run(build(version + "-preview") + extra, timeout)
                except AzError:
                    raise first from None
        finally:
            if tmp:
                os.remove(tmp)

    def ensure_login(self):
        """Sprawdza sesję az. Bez sesji proponuje zalogowanie w tym samym terminalu."""
        az = az_command()
        code, _, _ = run_az(az, ["account", "show", "--output", "none", "--only-show-errors"], timeout=30)
        if code is None:
            die("`az account show` nie odpowiedział w 30 s. Sprawdź, czy działa ręcznie.")
        if code == 0:
            return
        if not sys.stdin.isatty():
            die("Brak sesji az. Zaloguj się: az login --allow-no-subscriptions")
        ans = input(color("Brak sesji az. Zalogować teraz? [T/n] ", "33")).strip().lower()
        if ans not in ("", "t", "tak", "y", "yes"):
            die("Bez logowania nie da się pobrać danych.")
        if subprocess.run([az, "login", "--allow-no-subscriptions"]).returncode != 0:
            die("Logowanie się nie udało.")

    def me(self):
        res = self.run(["account", "show"], timeout=30, org=False)
        return ((res or {}).get("user") or {}).get("name", "")

    def my_teams(self):
        try:
            res = self.invoke("core", "teams", {"projectId": self.project}, {"$mine": "true"},
                              version="7.1-preview", timeout=45)
        except AzError:
            return None
        return res.get("value", [])

    def current_iteration(self, team):
        res = self.run(["boards", "iteration", "team", "list", "--team", team,
                        "--timeframe", "current", "--project", self.project])
        return res[0] if res else None

    def next_iteration(self, team):
        res = self.run(["boards", "iteration", "team", "list", "--team", team,
                        "--timeframe", "future", "--project", self.project]) or []
        res = sorted(res, key=lambda it: ((it.get("attributes") or {}).get("startDate") or "9999"))
        return res[0] if res else None

    def team_areas(self, team):
        return self.run(["boards", "area", "team", "list", "--team", team, "--project", self.project])

    def default_area(self, team):
        return (self.team_areas(team) or {}).get("defaultValue") or ""

    def wiql(self, query):
        return self.invoke("wit", "wiql", {"project": self.project}, body={"query": query})

    def batch(self, ids, fields):
        return self.invoke("wit", "workitemsbatch", {"project": self.project},
                           body={"ids": list(ids), "fields": fields})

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
        args = ["boards", "work-item", "update", "--id", str(item_id), "--fields"]
        args += [f"{k}={v}" for k, v in fields.items()]
        return self.run(args)

    def add_relation(self, item_id, rel, target_id):
        self.run(["boards", "work-item", "relation", "add", "--id", str(item_id),
                  "--relation-type", rel, "--target-id", str(target_id)])
