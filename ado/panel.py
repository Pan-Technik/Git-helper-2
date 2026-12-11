"""Panel sprintu Azure DevOps. Start: dwuklik w panel.cmd albo `python panel.py`."""
import argparse
import os
import secrets
import sys
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from ado_common import ORG, PROJECT, SP_HOURS, TEAM, Ado, AzError  # noqa: E402
from utils import color, die, step  # noqa: E402

OP_NAMES = {"update": "zmiana", "create_story": "nowa story", "create_task": "nowy task", "clone": "klonowanie"}
STATUS_NAMES = {"pending": "czeka", "running": "w toku", "error": "błąd"}


def main():
    parser = argparse.ArgumentParser(description="Panel sprintu Azure DevOps")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    if not ORG or not PROJECT or not TEAM:
        die("Brak konfiguracji. Skopiuj .env.example jako .env i uzupełnij ADO_ORG, ADO_PROJECT, ADO_TEAM.")

    from panel.queue import WriteQueue
    from panel.server import make_server, start_auto_refresh
    from panel.store import SprintStore

    ado = Ado(ORG, PROJECT, verbose=args.verbose)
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
    server = make_server(store, queue, ado, TEAM, SP_HOURS, HERE, token, args.port)
    start_auto_refresh(store, queue)

    url = f"http://127.0.0.1:{server.server_address[1]}/?t={token}"
    print()
    print(color(f"Panel działa: {url}", "32"))
    print("Zamknięcie: Ctrl+C w tym oknie.")
    if not args.no_browser:
        webbrowser.open(url)

    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass

    print()
    step("Zamykam panel, kończę zapisy (do 30 s)...")
    queue.stop(30)
    server.server_close()
    unsaved = [f"{OP_NAMES.get(op['kind'], op['kind'])} #{op['item_id']} ({STATUS_NAMES[op['status']]})"
               for op in queue.list_ops() if op["status"] in STATUS_NAMES]
    if unsaved:
        print(color("Nie zapisało się w Azure DevOps:", "31"))
        for line in unsaved:
            print("  " + line)
    else:
        print(color("Wszystko zapisane.", "32"))


if __name__ == "__main__":
    main()
