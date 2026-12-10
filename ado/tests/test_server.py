import http.client
import json
import os
import tempfile
import threading
import time
import unittest

from fake_ado import sample_capacity
from ado_common import F_DONE
from panel.store import SprintStore
from panel.queue import WriteQueue
from panel.server import make_server, AutoRefresher

TOKEN = "sekret"


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.ado = sample_capacity()
        self.store = SprintStore(self.ado, "Zespół", "szymon@firma.pl", 1)
        self.store.refresh()
        self.queue = WriteQueue(self.ado, self.store, "Zespół")
        self.queue.start()
        self.dir = tempfile.mkdtemp()
        with open(os.path.join(self.dir, ".env"), "w") as fh:
            fh.write("ADO_ORG=tajne\n")
        self.srv = make_server(self.store, self.queue, self.ado, "Zespół", 1, self.dir, TOKEN)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.port = self.srv.server_address[1]

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.queue.stop(1)

    def req(self, method, path, body=None, token=TOKEN, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Content-Type": "application/json"}
        if host:
            headers["Host"] = host
        if token:
            headers["X-Panel-Token"] = token
        c.request(method, path, json.dumps(body) if body is not None else None, headers)
        r = c.getresponse()
        data = r.read().decode("utf-8")
        c.close()
        try:
            return r.status, json.loads(data)
        except ValueError:
            return r.status, data

    def test_binds_localhost(self):
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")

    def test_requires_token(self):
        self.assertEqual(self.req("GET", "/api/state", token=None)[0], 403)
        self.assertEqual(self.req("GET", "/api/state", token="zly")[0], 403)

    def test_update_flow(self):
        st, body = self.req("POST", "/api/items/10", {"fields": {F_DONE: 3}})
        self.assertEqual(st, 200)
        op_id = body["op_id"]
        end = time.time() + 3
        while time.time() < end and not self.queue.idle():
            time.sleep(0.01)
        ops = self.req("GET", "/api/ops")[1]["ops"]
        self.assertEqual(next(o for o in ops if o["id"] == op_id)["status"], "done")
        state = self.req("GET", "/api/state?mine=0")[1]
        task = next(t for s in state["stories"] for t in s["tasks"] if t["id"] == 10)
        self.assertEqual(task["done"], 3)

    def test_rejects_unknown_fields(self):
        self.assertEqual(self.req("POST", "/api/items/10", {"fields": {"System.AreaPath": "X"}})[0], 400)

    def test_create_story_and_task(self):
        st, body = self.req("POST", "/api/stories", {"title": "Nowa", "sp": 3})
        self.assertEqual(st, 200)
        st, body2 = self.req("POST", f"/api/stories/{body['tmp_id']}/tasks", {"title": "Task"})
        self.assertEqual(st, 200)
        self.assertTrue(body2["tmp_id"].startswith("tmp-"))
        self.assertEqual(self.req("POST", "/api/stories", {"title": "  "})[0], 400)

    def test_poll(self):
        st, body = self.req("GET", "/api/poll")
        self.assertEqual(st, 200)
        self.assertEqual(set(body), {"version", "ops_pending", "ops_error", "mode"})

    def test_report_path_traversal(self):
        self.assertEqual(self.req("GET", "/report/../.env")[0], 404)
        self.assertEqual(self.req("GET", "/report/%2e%2e%2f.env")[0], 404)

    def test_report_generation(self):
        st, body = self.req("POST", "/api/capacity/report")
        self.assertEqual(st, 200)
        self.assertTrue(os.path.isfile(body["path"]))
        self.assertTrue(body["url"].startswith("/report/capacity-"))
        self.assertIn("t=" + TOKEN, body["url"])
        st, html = self.req("GET", body["url"], token=None)
        self.assertEqual(st, 200)
        self.assertIn("zespół zaplanowany", html)
        name = body["url"].split("?")[0]
        self.assertEqual(self.req("GET", name, token=None)[0], 403)   # bez tokenu w adresie

    def test_rejects_foreign_host(self):
        self.assertEqual(self.req("GET", "/api/state", host="evil.example:%d" % self.port)[0], 403)
        self.assertEqual(self.req("GET", "/", token=None, host="evil.example")[0], 403)
        self.assertEqual(self.req("GET", "/api/poll", host="localhost:%d" % self.port)[0], 200)

    def test_capacity_json(self):
        st, body = self.req("GET", "/api/capacity")
        self.assertEqual(st, 200)
        self.assertEqual(body["summary"]["sp"], 66)

    def test_capacity_json_has_mail(self):
        body = self.req("GET", "/api/capacity")[1]
        self.assertIn("szymon@firma.pl", [r["mail"] for r in body["rows"]])

    def test_favicon(self):
        self.assertEqual(self.req("GET", "/favicon.ico", token=None)[0], 204)

    def test_clone_preview(self):
        st, body = self.req("GET", "/api/stories/1/clone-preview")
        self.assertEqual(st, 200)
        self.assertEqual(body["target"]["name"], "Sprint 43")

    def test_me(self):
        st, body = self.req("GET", "/api/me")
        self.assertEqual(st, 200)
        self.assertEqual(body, {"me": "szymon@firma.pl", "base_url": "https://dev.azure.com/Org/Proj/_workitems/edit/"})

    def test_index_served(self):
        st, html = self.req("GET", "/", token=None)
        self.assertEqual(st, 200)
        self.assertIn("<html", html)


class AutoRefreshTest(unittest.TestCase):
    def test_refreshes_only_when_quiet(self):
        ado = sample_capacity()
        store = SprintStore(ado, "Zespół", "szymon@firma.pl", 1)
        store.refresh()
        queue = WriteQueue(ado, store, "Zespół")
        r = AutoRefresher(store, queue, interval=0.05, quiet=0.2)
        v = store.version
        r.tick()                         # zaraz po zmianie - bez odświeżenia
        self.assertEqual(store.version, v)
        queue.last_activity -= 1
        r.last_refresh -= 1
        r.tick()
        self.assertEqual(store.version, v + 1)


if __name__ == "__main__":
    unittest.main()
