#!/usr/bin/env python3
"""
Panel sprintu Azure DevOps w przeglądarce.

Start: dwuklik w panel.cmd albo `python panel.py`. Panel działa tylko na tym komputerze (127.0.0.1).
Konfiguracja z .env: ADO_ORG, ADO_PROJECT, ADO_TEAM, ADO_SP_HOURS (wzór: .env.example).

    python panel.py [--mode auto|inprocess|subprocess] [--no-browser] [--port N] [--verbose]
"""
import argparse
import os
import secrets
import shutil
import subprocess
import sys
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from ado_common import (ORG, PROJECT, TEAM, SP_HOURS, Ado, AzError, color, die,  # noqa: E402
                        make_executor, step)

KIND_PL = {"update": "zmiana", "create_story": "nowa story", "create_task": "nowy task", "clone": "klonowanie"}
STATUS_PL = {"pending": "czeka", "running": "w toku", "error": "błąd"}


def find_bundled_python(az_path):
    """Python wbudowany w Azure CLI na Windowsie: <CLI2>\\wbin\\az.cmd -> <CLI2>\\python.exe."""
    if not az_path or not az_path.lower().endswith(".cmd"):
        return None
    candidate = os.path.join(os.path.dirname(os.path.dirname(az_path)), "python.exe")
    return candidate if os.path.isfile(candidate) else None


def reexec_command(argv, current_exe, bundled, script):
    """Komenda ponownego uruchomienia panelu na Pythonie z Azure CLI albo None, gdy niepotrzebne."""
    if "--child" in argv or not bundled:
        return None
    if os.path.normcase(os.path.abspath(current_exe)) == os.path.normcase(os.path.abspath(bundled)):
        return None
    return [bundled, script, "--child"] + list(argv[1:])


def unsaved_lines(ops):
    return [f"{KIND_PL.get(o['kind'], o['kind'])} #{o['item_id']} ({STATUS_PL[o['status']]})"
            for o in ops if o["status"] in STATUS_PL]


def run_child(cmd):
    """Uruchamia panel pod Pythonem z Azure CLI i czeka; Ctrl+C dostaje też dziecko, więc tylko czekamy."""
    proc = subprocess.Popen(cmd)
    while True:
        try:
            return proc.wait()
        except KeyboardInterrupt:
            continue


def main():
    ap = argparse.ArgumentParser(description="Panel sprintu Azure DevOps")
    ap.add_argument("--mode", choices=("auto", "inprocess", "subprocess"), default="auto",
                    help="jak wołać Azure CLI (domyślnie auto: w procesie, a gdy nie działa - osobny proces)")
    ap.add_argument("--port", type=int, default=0, help="port (domyślnie wolny)")
    ap.add_argument("--no-browser", action="store_true", help="nie otwieraj przeglądarki")
    ap.add_argument("--verbose", action="store_true", help="pokaż wywoływane komendy az")
    ap.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()

    if not ORG or not PROJECT or not TEAM:
        die("Brak konfiguracji. Skopiuj .env.example jako .env obok panel.py i uzupełnij ADO_ORG, ADO_PROJECT, ADO_TEAM.")

    if not a.child and a.mode != "subprocess":
        bundled = find_bundled_python(shutil.which("az") or shutil.which("az.cmd"))
        cmd = reexec_command(sys.argv, sys.executable, bundled, os.path.abspath(__file__))
        if cmd:
            sys.exit(run_child(cmd))

    from panel.queue import WriteQueue
    from panel.server import AutoRefresher, make_server
    from panel.store import SprintStore

    ado = Ado(ORG, PROJECT, make_executor(a.mode, a.verbose))
    ado.ensure_login()
    try:
        step("Sprawdzam, kim jesteś...")
        me = ado.me()
        step(f"Wczytuję bieżący sprint zespołu {TEAM}...")
        store = SprintStore(ado, TEAM, me, SP_HOURS)
        store.refresh()
    except AzError as e:
        die("Błąd az:\n" + e.message[:800] + "\nJeśli to problem z logowaniem: az login --allow-no-subscriptions")
    except ValueError as e:
        die(str(e))

    queue = WriteQueue(ado, store, TEAM)
    queue.start()
    token = secrets.token_urlsafe(16)
    srv = make_server(store, queue, ado, TEAM, SP_HOURS, HERE, token, a.port)
    refresher = AutoRefresher(store, queue)
    refresher.start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/?t={token}"
    mode = getattr(ado.executor, "mode", "?")
    print()
    print(color(f"Panel działa: {url}", "32"))
    print(f"Azure CLI: {'w procesie (szybko)' if mode == 'inprocess' else 'osobny proces'}. "
          f"Zamknięcie: Ctrl+C w tym oknie.")
    if not a.no_browser:
        webbrowser.open(url)
    try:
        srv.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        print()
        step("Zamykam panel, kończę zapisy (do 30 s)...")
        refresher.stop()
        left = queue.stop(30)
        srv.server_close()
        lines = unsaved_lines(queue.ops())
        if lines:
            print(color("Nie zapisało się w Azure DevOps:", "31"))
            for line in lines:
                print("  " + line)
            print("Sprawdź te elementy w Azure DevOps.")
        elif left == 0:
            print(color("Wszystko zapisane.", "32"))


if __name__ == "__main__":
    main()
