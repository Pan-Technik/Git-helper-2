"""Zrzuty ekranu panelu na danych testowych (ręcznie, w środowisku z Playwright).

    python ui_check.py [katalog_na_zrzuty] [ścieżka_do_chrome]
"""
import os
import sys
import tempfile
import threading
import time

from fake_ado import sample_capacity, person
from ado_common import AzError, F_DONE, F_SP
from panel.store import SprintStore
from panel.queue import WriteQueue
from panel.server import make_server
from playwright.sync_api import sync_playwright

OUT = sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp()
CHROME = sys.argv[2] if len(sys.argv) > 2 else None
SZ = {"displayName": "Szymon Szulc", "uniqueName": "szymon@firma.pl"}
AN = {"displayName": "Anna Nowak", "uniqueName": "anna@firma.pl"}


def data():
    a = sample_capacity()
    a.capacities.append(person("Piotr Wiśniewski", "piotr@firma.pl", 6))
    a.items.clear()
    a.add(101, "User Story", **{"System.Title": "Przeniesienie konfiguracji do menedżera sekretów", F_SP: 8,
                                "System.AssignedTo": SZ, "System.State": "Active", "System.Tags": "GCP; Backend",
                                "System.Description": "Przeniesienie haseł z values.yaml<br>Bez zmian w kodzie"})
    a.add(111, "Task", parent=101, **{"System.Title": "Dodać sekrety w GCP", F_DONE: 3, "System.AssignedTo": SZ, "System.State": "Closed"})
    a.add(112, "Task", parent=101, **{"System.Title": "Podmienić Helm values", F_DONE: 2.5, "System.AssignedTo": SZ, "System.State": "Active"})
    a.add(113, "Task", parent=101, **{"System.Title": "Review & testy na DEV", "System.AssignedTo": AN, "System.State": "New"})
    a.add(102, "User Story", **{"System.Title": "Pipeline CI dla nowego serwisu", F_SP: 3, "System.AssignedTo": SZ})
    a.add(121, "Task", parent=102, **{"System.Title": "Szablon pipeline'u", F_DONE: 4, "System.AssignedTo": SZ, "System.State": "Active"})
    a.add(103, "User Story", **{"System.Title": "Porządki w logowaniu", F_SP: 5, "System.AssignedTo": AN})
    a.add(131, "Task", parent=103, **{"System.Title": "Zebrać logi", "System.AssignedTo": SZ})
    a.add(104, "User Story", **{"System.Title": "Raporty miesięczne", F_SP: 13, "System.AssignedTo": AN})
    return a


def main():
    ado = data()
    store = SprintStore(ado, "Zespół Alfa", "szymon@firma.pl", 1)
    store.refresh()
    queue = WriteQueue(ado, store, "Zespół Alfa")
    queue.start()
    srv = make_server(store, queue, ado, "Zespół Alfa", 1, OUT, "tok")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/?t=tok"
    errors = []
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME) if CHROME else p.chromium.launch()
        pg = b.new_page(viewport={"width": 1100, "height": 760})
        pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(url)
        pg.wait_for_selector(".story")
        pg.screenshot(path=os.path.join(OUT, "1-sprint.png"), full_page=True)
        # edycja godzin + błąd zapisu
        ado.fail["update"] = [AzError("ERROR: Please run 'az login' to setup account.")]
        pg.click("text=+1 >> nth=1")
        time.sleep(2.5)
        pg.screenshot(path=os.path.join(OUT, "2-blad.png"), full_page=True)
        pg.click(".errors button")
        time.sleep(2.5)
        # nowy task
        pg.fill(".addtask input >> nth=0", "Nowy task z panelu")
        pg.keyboard.press("Enter")
        time.sleep(2.5)
        pg.screenshot(path=os.path.join(OUT, "3-po-zapisie.png"), full_page=True)
        # panel story
        pg.click(".stitle button >> nth=0")
        pg.click("text=Sklonuj do następnego sprintu")
        pg.wait_for_selector("text=Powstanie story")
        pg.screenshot(path=os.path.join(OUT, "4-story.png"))
        pg.keyboard.press("Escape")
        time.sleep(0.4)
        assert "open" not in pg.eval_on_selector("#drawer", "e => e.className"), "Escape nie zamknął panelu"
        # capacity
        pg.click("#tabCap")
        pg.wait_for_selector("table.cap")
        pg.screenshot(path=os.path.join(OUT, "5-capacity.png"), full_page=True)
        with pg.context.expect_page() as popup:
            pg.click("#btnReport")
        rep = popup.value
        rep.wait_for_load_state()
        rep.wait_for_selector("h1")
        assert "zespół zaplanowany" in rep.inner_text("h1"), rep.url
        print("raport otwarty:", rep.url.split("?")[0])
        rep.close()
        # telefon / wąsko
        pg.set_viewport_size({"width": 400, "height": 800})
        pg.click("#tabSprint")
        pg.screenshot(path=os.path.join(OUT, "6-waski.png"), full_page=True)
        b.close()
    srv.shutdown()
    print("zrzuty:", OUT)
    print("błędy JS:", errors or "brak")
    print("wywołania az:", [c for c in ado.calls if c[0] in ("update", "create", "add_relation")])


if __name__ == "__main__":
    main()
