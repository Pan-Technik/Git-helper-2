import threading
import time
import unittest

from fake_ado import FakeAdo
from ado_common import AzError, F_AC, F_DONE, F_SP
from panel.store import SprintStore
from panel.queue import WriteQueue

SZ = {"displayName": "Szymon Szulc", "uniqueName": "szymon@firma.pl"}
AN = {"displayName": "Anna Nowak", "uniqueName": "anna@firma.pl"}


def wait_for(pred, timeout=3):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


class QueueTest(unittest.TestCase):
    def setUp(self):
        a = FakeAdo()
        a.add(1, "User Story", **{"System.Title": "Story", F_SP: 5, "System.AssignedTo": SZ,
                                  "System.Tags": "GCP", F_AC: "<ul><li>ok</li></ul>", "System.Parent": 900})
        a.add(5, "Task", parent=1, **{"System.Title": "Aktywny", "System.State": "Active", "System.AssignedTo": SZ})
        a.add(6, "Task", parent=1, **{"System.Title": "Zamknięty", "System.State": "Closed", "System.AssignedTo": SZ})
        a.add(7, "Task", parent=1, **{"System.Title": "Nowy", "System.State": "New", "System.AssignedTo": AN})
        self.ado = a
        self.store = SprintStore(a, "Zespół", "szymon@firma.pl", 1)
        self.store.refresh()
        self.q = WriteQueue(a, self.store, "Zespół")

    def tearDown(self):
        self.q.stop(1)

    def statuses(self):
        return [o["status"] for o in self.q.ops()]

    def test_coalesce_pending(self):
        for v in (1, 2, 3):
            self.q.update(5, {F_DONE: v})
        self.q.start()
        self.assertTrue(wait_for(self.q.idle))
        updates = [c for c in self.ado.calls if c[0] == "update"]
        self.assertEqual(updates, [("update", 5, {F_DONE: 3})])
        self.assertEqual(self.statuses(), ["done"])

    def test_edit_during_running(self):
        self.ado.gate = threading.Event()
        self.q.start()
        self.q.update(5, {F_DONE: 3})
        self.assertTrue(wait_for(lambda: self.statuses() == ["running"]))
        self.q.update(5, {F_DONE: 5})
        self.ado.gate.set()
        self.assertTrue(wait_for(self.q.idle))
        self.assertEqual(self.ado.items[5]["fields"][F_DONE], 5)
        self.assertEqual(self.statuses(), ["done", "done"])
        t = self.store.view(mine=False)["stories"][0]["tasks"][0]
        self.assertEqual((t["done"], t["pending"]), (5, []))

    def test_task_waits_for_story(self):
        _, sid = self.q.create_story({"title": "Nowa", "sp": 2, "tags": "a; b", "description": "opis", "ac": "", "parent": None})
        _, tid = self.q.create_task(sid, {"title": "Pod nową", "description": ""})
        self.q.update(tid, {F_DONE: 1})
        self.q.start()
        self.assertTrue(wait_for(self.q.idle))
        creates = [c for c in self.ado.calls if c[0] == "create"]
        self.assertEqual([c[1] for c in creates], ["User Story", "Task"])
        story_id = 1001
        self.assertIn(("add_relation", 1002, "parent", story_id), self.ado.calls)
        self.assertIn(("update", 1002, {F_DONE: 1}), self.ado.calls)
        self.assertEqual(creates[0][6], {F_SP: 2, "System.Tags": "a; b"})
        ids = [s["id"] for s in self.store.view(mine=True)["stories"]]
        self.assertIn(story_id, ids)

    def test_temp_id_used_after_creation(self):
        _, sid = self.q.create_story({"title": "Nowa"})
        self.q.start()
        self.assertTrue(wait_for(self.q.idle))
        _, tid = self.q.create_task(sid, {"title": "Później"})      # interfejs wciąż zna tylko tmp-1
        self.q.update(sid, {"System.State": "Active"})
        self.assertTrue(wait_for(self.q.idle))
        self.assertEqual([o["status"] for o in self.q.ops()], ["done", "done", "done"])
        self.assertIn(("update", 1001, {"System.State": "Active"}), self.ado.calls)
        self.assertIn(("add_relation", 1002, "parent", 1001), self.ado.calls)

    def test_error_and_retry(self):
        self.ado.fail["update"] = [AzError("ERROR: Please run 'az login' to setup account.")]
        self.q.update(5, {F_DONE: 2})
        self.q.update(7, {"System.State": "Active"})
        self.q.start()
        self.assertTrue(wait_for(self.q.idle))
        ops = self.q.ops()
        self.assertEqual([o["status"] for o in ops], ["error", "done"])
        self.assertIn("az login", ops[0]["error"])
        self.assertEqual(self.store.view(mine=False)["stories"][0]["tasks"][0]["pending"], [F_DONE])
        self.q.retry(ops[0]["id"])
        self.assertTrue(wait_for(self.q.idle))
        self.assertEqual(self.q.ops()[0]["status"], "done")
        self.assertEqual(self.store.view(mine=False)["stories"][0]["tasks"][0]["pending"], [])

    def test_clone(self):
        prev = self.q.clone_preview(1)
        self.assertEqual(prev["target"]["name"], "Sprint 43")
        self.assertEqual([t["id"] for t in prev["tasks"]], [5, 7])
        op_id = self.q.clone(1)
        self.q.start()
        self.assertTrue(wait_for(self.q.idle))
        creates = [c for c in self.ado.calls if c[0] == "create"]
        self.assertEqual([c[1] for c in creates], ["User Story", "Task", "Task"])
        self.assertTrue(all(c[3] == "P\\Sprint 43" for c in creates))
        self.assertEqual(creates[0][4], "szymon@firma.pl")
        self.assertEqual(creates[2][4], "anna@firma.pl")
        self.assertEqual(creates[0][6][F_SP], 5)
        new_id = next(o for o in self.q.ops() if o["id"] == op_id)["result"]["new_id"]
        self.assertIn(("add_relation", new_id, "related", 1), self.ado.calls)
        self.assertIn(("add_relation", new_id, "parent", 900), self.ado.calls)
        self.assertNotIn(1, [c[1] for c in self.ado.calls if c[0] == "update"])
        for c in creates[1:]:
            self.assertNotIn(F_DONE, c[6])

    def test_stop_reports_pending(self):
        self.ado.gate = threading.Event()
        self.q.start()
        self.q.update(5, {F_DONE: 1})
        self.q.update(7, {F_DONE: 1})
        self.assertTrue(wait_for(lambda: "running" in self.statuses()))
        self.assertEqual(self.q.stop(0.1), 2)
        self.ado.gate.set()


if __name__ == "__main__":
    unittest.main()
