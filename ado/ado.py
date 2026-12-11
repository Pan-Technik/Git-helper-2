"""Copilot -> Azure DevOps przez schowek.

    python ado.py kontekst          # kopiuje instrukcję + twój sprint do schowka (wklej w Copilota)
    python ado.py apply [plik]      # wykonuje blok od Copilota (ze schowka albo z pliku)
"""
import argparse
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import plan  # noqa: E402
from ado_common import SP_HOURS, add_args, connect, run_script  # noqa: E402
from panel.queue import WriteQueue  # noqa: E402
from panel.store import SprintStore  # noqa: E402
from utils import color, die, step  # noqa: E402

POWERSHELL = ["powershell", "-NoProfile", "-Command"]
OP_NAMES = {"update": "zmiana", "create_story": "nowa story", "create_task": "nowy task", "clone": "klon"}
UTF8 = "[Console]::OutputEncoding=[Console]::InputEncoding=[Text.Encoding]::UTF8; "


def read_clipboard():
    if os.name != "nt":
        die("Schowek działa tylko na Windowsie. Podaj plik: python ado.py apply plik.txt")
    out = subprocess.run(POWERSHELL + [UTF8 + "Get-Clipboard -Raw"], capture_output=True)
    return out.stdout.decode("utf-8", "replace")


def write_clipboard(text):
    if os.name != "nt":
        return False
    script = UTF8 + "Set-Clipboard -Value ([Console]::In.ReadToEnd())"
    return subprocess.run(POWERSHELL + [script], input=text.encode("utf-8")).returncode == 0


def load_sprint(args):
    ado = connect(args)
    step(f"Wczytuję sprint zespołu {args.team}...")
    store = SprintStore(ado, args.team, ado.me(), SP_HOURS)
    store.refresh()
    return ado, store


def cmd_context(args):
    _, store = load_sprint(args)
    text = plan.copilot_context(store.view(mine=not args.all))
    if write_clipboard(text):
        print(color("Skopiowane do schowka - wklej w czat Copilota.", "32"))
    else:
        print(text)


def cmd_apply(args):
    if args.file:
        with open(args.file, encoding="utf-8-sig") as fh:
            text = fh.read()
    else:
        text = read_clipboard()
    actions, errors = plan.parse(text)
    if errors:
        die("Nie da się tego wykonać:\n  " + "\n  ".join(errors))
    if not actions:
        die("Nie znalazłam żadnej operacji. Skopiuj blok od Copilota i spróbuj jeszcze raz.")

    ado, store = load_sprint(args)
    lines, errors = plan.validate(actions, store)
    if errors:
        die("Nie da się tego wykonać:\n  " + "\n  ".join(errors))
    print()
    print(color("Do zrobienia:", "1"))
    for line in lines:
        print("  " + line)
    if args.dry_run:
        print(color("\nTryb --dry-run: nic nie zmieniono.", "33"))
        return
    if not args.yes and input(color("\nWykonać w Azure DevOps? [t/N] ", "33")).strip().lower() not in ("t", "tak", "y"):
        print("Anulowano.")
        return

    queue = WriteQueue(ado, store, args.team)
    queue.start()
    op_ids = set(plan.apply(actions, queue, store))
    while not queue.idle():
        time.sleep(0.5)
    queue.stop(0)

    base = f"https://dev.azure.com/{args.org}/{args.project}/_workitems/edit/"
    failed = False
    print()
    for op in queue.list_ops():
        if op["id"] not in op_ids:
            continue
        item = (op.get("result") or {}).get("new_id") or queue.real_id(op["item_id"])
        name = OP_NAMES.get(op["kind"], op["kind"])
        if op["status"] == "done":
            print(color(f"OK   {name:<11} #{item}", "32") + f"  {base}{item}")
        else:
            failed = True
            print(color(f"BŁĄD {name:<11} #{item}: {op['error']}", "31"))
    if failed:
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(description="Copilot -> Azure DevOps przez schowek")
    add_args(parser)
    sub = parser.add_subparsers(dest="command", required=True)
    context = sub.add_parser("kontekst", help="instrukcja + sprint do schowka")
    context.add_argument("--all", action="store_true", help="cały zespół zamiast tylko twoich story")
    apply = sub.add_parser("apply", help="wykonaj blok od Copilota")
    apply.add_argument("file", nargs="?", help="plik z blokiem (domyślnie schowek)")
    apply.add_argument("--dry-run", action="store_true", help="tylko podgląd")
    apply.add_argument("--yes", "-y", action="store_true", help="bez pytania o potwierdzenie")
    args = parser.parse_args()
    if args.command == "kontekst":
        cmd_context(args)
    else:
        cmd_apply(args)


if __name__ == "__main__":
    run_script(main)
