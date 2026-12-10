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
import json
import os
import re
import shutil
import subprocess
import sys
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
PARENT = os.environ.get("ADO_PARENT", "")
REMAINING = os.environ.get("ADO_REMAINING", "").lower() in ("1", "true", "tak", "yes")

STORY_TYPE = "User Story"
F_SP = "Microsoft.VSTS.Scheduling.StoryPoints"
F_EST = "Microsoft.VSTS.Scheduling.OriginalEstimate"
F_REM = "Microsoft.VSTS.Scheduling.RemainingWork"
F_AC = "Microsoft.VSTS.Common.AcceptanceCriteria"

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


# ---------------------------------------------------------------- az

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
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            os.killpg(proc.pid, 9)
    except Exception:
        proc.kill()


def run_az(az, args, timeout=120, show_stderr=True):
    """Uruchamia az, czeka w krótkich krokach (Ctrl+C działa). Zwraca (kod, stdout)."""
    env = dict(os.environ, AZURE_EXTENSION_USE_DYNAMIC_INSTALL="no", AZURE_CORE_NO_COLOR="1")
    if os.name == "nt" and az.lower().endswith((".cmd", ".bat")):
        cmd, extra = win_cmdline([az] + args), {}
    else:
        cmd, extra = [az] + args, ({} if os.name == "nt" else {"start_new_session": True})
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                            stderr=None if show_stderr else subprocess.DEVNULL, env=env, **extra)
    deadline = time.monotonic() + timeout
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
        raise
    return proc.returncode, out.decode("utf-8", "replace")


class Ado:
    def __init__(self, org, project, verbose=False):
        self.az = az_command()
        self.org_url = f"https://dev.azure.com/{org}"
        self.project = project
        self.verbose = verbose

    def run(self, args, timeout=120):
        full = args + ["--org", self.org_url, "--output", "json", "--only-show-errors"]
        if self.verbose:
            print(color("> az " + " ".join(args), "90"), file=sys.stderr, flush=True)
        code, out = run_az(self.az, full, timeout)
        if code is None:
            raise RuntimeError(f"az nie odpowiedział w {timeout} s")
        if code != 0:
            raise RuntimeError("az zwrócił błąd (szczegóły powyżej)")
        return json.loads(out) if out.strip() else {}

    def ensure_login(self):
        code, _ = run_az(self.az, ["account", "show", "--output", "none", "--only-show-errors"],
                         timeout=30, show_stderr=False)
        if code is None:
            die("`az account show` nie odpowiedział w 30 s. Sprawdź, czy działa ręcznie.")
        if code == 0:
            return
        if not sys.stdin.isatty():
            die("Brak sesji az. Zaloguj się: az login --allow-no-subscriptions")
        ans = input(color("Brak sesji az. Zalogować teraz? [T/n] ", "33")).strip().lower()
        if ans not in ("", "t", "tak", "y", "yes"):
            die("Bez logowania nie da się nic utworzyć.")
        if subprocess.run([self.az, "login", "--allow-no-subscriptions"]).returncode != 0:
            die("Logowanie się nie udało.")

    def me(self):
        code, out = run_az(self.az, ["account", "show", "--query", "user.name", "--output", "tsv"],
                           timeout=30, show_stderr=False)
        return out.strip() if code == 0 else ""

    def current_iteration(self, team):
        res = self.run(["boards", "iteration", "team", "list", "--team", team,
                        "--timeframe", "current", "--project", self.project])
        return res[0] if res else None

    def default_area(self, team):
        res = self.run(["boards", "area", "team", "list", "--team", team, "--project", self.project])
        return res.get("defaultValue") or ""

    def create(self, wtype, title, area, iteration, assigned, desc_html, fields):
        args = ["boards", "work-item", "create", "--type", wtype, "--title", title,
                "--project", self.project]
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

    def set_parent(self, child_id, parent_id):
        self.run(["boards", "work-item", "relation", "add", "--id", str(child_id),
                  "--relation-type", "parent", "--target-id", str(parent_id)])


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
        ado = Ado(a.org, a.project, a.verbose)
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
        except RuntimeError as e:
            die(str(e))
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
                ado.set_parent(sid, st["parent"])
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
                ado.set_parent(tid, sid)
    except (RuntimeError, KeyboardInterrupt) as e:
        print(color(f"\nPrzerwane: {e or 'Ctrl+C'}", "31"))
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
