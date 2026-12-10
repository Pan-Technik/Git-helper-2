#!/usr/bin/env python3
"""
Test: czy Azure CLI da się wywoływać w środku procesu (szybko), zamiast osobnym procesem (wolno).

Uruchom zwykłym Pythonem z folderu ado (tam, gdzie jest .env):
    python test_inprocess.py

Skrypt sam znajdzie Pythona wbudowanego w Azure CLI i uruchomi test pod nim.
Niczego nie zmienia w Azure DevOps - tylko czyta listę projektów.
"""
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def outer():
    from ado_common import ORG  # wczytuje też .env
    if not ORG:
        sys.exit("Brak ADO_ORG - uruchom w folderze z plikiem .env.")
    az = shutil.which("az") or shutil.which("az.cmd")
    if not az:
        sys.exit("Nie znalazłam az w PATH.")
    print(f"az: {az}")

    args = ["devops", "invoke", "--area", "core", "--resource", "projects",
            "--org", f"https://dev.azure.com/{ORG}", "--api-version", "7.1",
            "--output", "none", "--only-show-errors"]

    print("\n1) Osobny proces (tak jak teraz), 2 wywołania:")
    for i in (1, 2):
        t = time.monotonic()
        r = subprocess.run([az] + args, stdin=subprocess.DEVNULL, timeout=120)
        print(f"   wywołanie {i}: {time.monotonic() - t:.1f} s, kod {r.returncode}")

    bundled = os.path.join(os.path.dirname(os.path.dirname(az)), "python.exe")
    if not os.path.isfile(bundled):
        print(f"\nNie ma wbudowanego Pythona w {bundled} - wariant A niedostępny, panel użyje wariantu B.")
        return
    print(f"\n2) W środku procesu ({bundled}):")
    try:
        r = subprocess.run([bundled, os.path.abspath(__file__), "--inner"] + args,
                           stdin=subprocess.DEVNULL, timeout=180)
    except subprocess.TimeoutExpired:
        print("   Przekroczony limit 3 minut - wariant A u ciebie wisi, panel użyje wariantu B.")
        return
    print("\nWynik: " + ("wariant A DZIAŁA" if r.returncode == 0 else "wariant A NIE działa (panel użyje B)"))


def inner(args):
    t = time.monotonic()
    try:
        from azure.cli.core import get_default_cli
    except Exception as e:  # noqa: BLE001
        print(f"   import azure.cli.core nie działa: {e}")
        sys.exit(1)
    print(f"   start CLI (jednorazowo): {time.monotonic() - t:.1f} s")
    ok = True
    for i in (1, 2, 3):
        t = time.monotonic()
        try:
            cli = get_default_cli()
            with open(os.devnull, "w") as devnull:
                code = cli.invoke(args, out_file=devnull)
            res = cli.result.result if cli.result else None
            n = len(res.get("value", [])) if isinstance(res, dict) else "?"
            print(f"   wywołanie {i}: {time.monotonic() - t:.1f} s, kod {code}, projektów: {n}")
            ok = ok and code == 0
        except Exception as e:  # noqa: BLE001
            print(f"   wywołanie {i}: błąd {type(e).__name__}: {e}")
            ok = False
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--inner":
        inner(sys.argv[2:])
    else:
        outer()
