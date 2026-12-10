import datetime as dt
import unittest

from fake_ado import FakeAdo
from ado_common import F_DONE, F_SP
from panel.store import SprintStore

ME = "szymon@firma.pl"
SZ = {"displayName": "Szymon Szulc", "uniqueName": "Szymon@firma.pl"}
AN = {"displayName": "Anna Nowak", "uniqueName": "anna@firma.pl"}


def build():
    a = FakeAdo()
    a.add(1, "User Story", **{"System.Title": "Moja", F_SP: 5, "System.AssignedTo": SZ, "System.State": "Active"})
    a.add(2, "User Story", **{"System.Title": "Anny z moim taskiem", F_SP: 3, "System.AssignedTo": AN})
    a.add(3, "User Story", **{"System.Title": "Cudza", F_SP: 8, "System.AssignedTo": AN})
    a.add(11, "Task", parent=1, **{"System.Title": "t11", F_DONE: 2, "System.AssignedTo": SZ})
    a.add(12, "Task", parent=1, **{"System.Title": "t12", F_DONE: 1.5, "System.AssignedTo": AN})
    a.add(21, "Task", parent=2, **{"System.Title": "t21", "System.AssignedTo": SZ})
    a.add(31, "Task", parent=3, **{"System.Title": "t31", "System.AssignedTo": AN})
    s = SprintStore(a, "Zespół", ME, 1)
    s.refresh()
    return a, s


class StoreTest(unittest.TestCase):
    def test_view_mine_filters(self):
        _, s = build()
        v = s.view(mine=True)
        self.assertEqual([st["id"] for st in v["stories"]], [1, 2])
        self.assertEqual([t["id"] for t in v["stories"][0]["tasks"]], [11, 12])
        self.assertTrue(v["stories"][0]["tasks"][0]["assigned_me"])
        self.assertFalse(v["stories"][0]["tasks"][1]["assigned_me"])
        self.assertEqual(len(s.view(mine=False)["stories"]), 3)

    def test_progress(self):
        _, s = build()
        st = s.view(mine=True)["stories"][0]
        self.assertEqual(st["progress"], {"done_h": 3.5, "plan_h": 5})

    def test_refresh_keeps_pending(self):
        a, s = build()
        s.set_local(11, {F_DONE: 4})
        a.items[11]["fields"][F_DONE] = 1
        s.refresh()
        t = s.view(mine=True)["stories"][0]["tasks"][0]
        self.assertEqual(t["done"], 4)
        self.assertEqual(t["pending"], [F_DONE])

    def test_clear_pending_keeps_newer_edit(self):
        _, s = build()
        s.set_local(11, {F_DONE: 3})
        s.set_local(11, {F_DONE: 5})          # nowsza zmiana, zanim zapis 3 się skończył
        s.clear_pending(11, {F_DONE: 3})      # zapis 3 zakończony
        t = s.view(mine=True)["stories"][0]["tasks"][0]
        self.assertEqual((t["done"], t["pending"]), (5, [F_DONE]))
        s.clear_pending(11, {F_DONE: 5})
        t = s.view(mine=True)["stories"][0]["tasks"][0]
        self.assertEqual((t["done"], t["pending"]), (5, []))

    def test_temp_ids(self):
        _, s = build()
        sid = s.add_temp_story({"System.Title": "Nowa", F_SP: 2})
        tid = s.add_temp_task(sid, {"System.Title": "nowy task"})
        self.assertEqual((sid, tid), ("tmp-1", "tmp-2"))
        s.replace_id(sid, 77)
        s.replace_id(tid, 78)
        st = next(x for x in s.view(mine=True)["stories"] if x["id"] == 77)
        self.assertEqual([t["id"] for t in st["tasks"]], [78])
        self.assertTrue(st["assigned_me"])

    def test_refresh_keeps_temp_items(self):
        _, s = build()
        sid = s.add_temp_story({"System.Title": "Nowa"})
        s.refresh()
        self.assertIn(sid, [x["id"] for x in s.view(mine=True)["stories"]])

    def test_version_increments(self):
        _, s = build()
        v0 = s.version
        s.set_local(11, {F_DONE: 1})
        self.assertGreater(s.version, v0)

    def test_sprint_days_left(self):
        _, s = build()
        sp = s.view(mine=True, today=dt.date(2026, 12, 10))["sprint"]
        self.assertEqual(sp["name"], "Sprint 42")
        self.assertEqual(sp["days_left"], 3)   # 10, 11, 14 grudnia (pn-pt)

    def test_states(self):
        _, s = build()
        self.assertEqual(s.view(mine=True)["states"]["Task"], ["New", "Active", "Closed", "Removed"])


if __name__ == "__main__":
    unittest.main()
