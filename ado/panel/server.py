"""Serwer HTTP panelu: jedna strona + JSON API. Tylko 127.0.0.1, API chronione tokenem sesji."""
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import capacity
from ado_common import F_AC, F_DESC, F_DONE, F_SP, AzError

HERE = os.path.dirname(os.path.abspath(__file__))
INDEX = os.path.join(HERE, "index.html")
EDITABLE = {"System.Title", "System.State", "System.Tags", F_DONE, F_SP, F_DESC, F_AC}
REPORT_RE = re.compile(r"^capacity-[A-Za-z0-9_\-]+\.html$")


def _item_id(raw):
    return raw if raw.startswith("tmp-") else int(raw)


class BadRequest(Exception):
    pass


def make_server(store, queue, ado, team, sp_hours, report_dir, token, port=0):
    base_url = f"https://dev.azure.com/{ado.org}/{ado.project}/_workitems/edit/"
    cap_cache = {}

    def capacity_report(fresh):
        if fresh or "report" not in cap_cache:
            cap_cache["report"] = capacity.compute(ado, team, sp_hours)
        return cap_cache["report"]

    class Handler(BaseHTTPRequestHandler):
        server_version = "PanelADO"

        def log_message(self, fmt, *args):  # cisza w terminalu
            pass

        # -------------------------------------------------- odpowiedzi
        def _send(self, status, body, ctype="application/json; charset=utf-8"):
            data = body if isinstance(body, bytes) else (
                body.encode("utf-8") if isinstance(body, str) else
                json.dumps(body, ensure_ascii=False, default=str).encode("utf-8"))
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if not n:
                return {}
            try:
                data = json.loads(self.rfile.read(n).decode("utf-8"))
            except ValueError:
                raise BadRequest("Niepoprawny JSON.") from None
            if not isinstance(data, dict):
                raise BadRequest("Oczekiwano obiektu JSON.")
            return data

        def _authorized(self, query=None):
            given = self.headers.get("X-Panel-Token") or ((query or {}).get("t") or [""])[0]
            return secrets.compare_digest(given.encode(), token.encode())

        def _local_host(self):
            """Ochrona przed DNS rebinding: przyjmujemy tylko Host wskazujący na ten komputer."""
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            return host in ("127.0.0.1", "localhost")

        # -------------------------------------------------- routing
        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def _dispatch(self, method):
            url = urllib.parse.urlsplit(self.path)
            path = urllib.parse.unquote(url.path)
            query = urllib.parse.parse_qs(url.query)
            try:
                if not self._local_host():
                    return self._send(403, {"error": "Panel działa tylko pod adresem 127.0.0.1."})
                if method == "GET" and path == "/favicon.ico":
                    self.send_response(204)
                    self.end_headers()
                    return None
                if method == "GET" and path in ("/", "/index.html"):
                    return self._index()
                if method == "GET" and path.startswith("/report/"):
                    if not self._authorized(query):
                        return self._send(403, {"error": "Brak tokenu sesji."})
                    return self._report_file(path[len("/report/"):])
                if not path.startswith("/api/"):
                    return self._send(404, {"error": "Nie ma takiej strony."})
                if not self._authorized():
                    return self._send(403, {"error": "Brak tokenu sesji - otwórz panel z adresu z terminala."})
                return self._api(method, path, query)
            except BadRequest as e:
                self._send(400, {"error": str(e)})
            except AzError as e:
                self._send(502, {"error": e.message.strip()[:800]})
            except (KeyError, ValueError) as e:
                self._send(400, {"error": f"Niepoprawne dane: {e}"})
            except Exception as e:  # noqa: BLE001
                self._send(500, {"error": f"{type(e).__name__}: {e}"})

        def _index(self):
            if not os.path.isfile(INDEX):
                return self._send(200, "<html><body>Brak index.html</body></html>", "text/html; charset=utf-8")
            with open(INDEX, "rb") as fh:
                self._send(200, fh.read(), "text/html; charset=utf-8")

        def _report_file(self, name):
            if not REPORT_RE.match(name):
                return self._send(404, {"error": "Nie ma takiego raportu."})
            full = os.path.join(report_dir, name)
            if not os.path.isfile(full):
                return self._send(404, {"error": "Nie ma takiego raportu."})
            with open(full, "rb") as fh:
                self._send(200, fh.read(), "text/html; charset=utf-8")

        def _api(self, method, path, query):
            parts = path.strip("/").split("/")[1:]   # bez "api"
            if method == "GET" and parts == ["poll"]:
                c = queue.counts()
                return self._send(200, {"version": store.version, "ops_pending": c["pending"],
                                        "ops_error": c["error"], "mode": getattr(ado.executor, "mode", "?")
                                        if hasattr(ado, "executor") else "test"})
            if method == "GET" and parts == ["me"]:
                return self._send(200, {"me": store.me, "base_url": base_url})
            if method == "GET" and parts == ["state"]:
                mine = query.get("mine", ["1"])[0] != "0"
                return self._send(200, store.view(mine=mine))
            if method == "POST" and parts == ["refresh"]:
                store.refresh()
                return self._send(200, store.view(mine=self._body().get("mine", True)))
            if method == "POST" and len(parts) == 2 and parts[0] == "items":
                fields = self._body().get("fields") or {}
                if not fields or not set(fields) <= EDITABLE:
                    raise BadRequest("Można zmieniać tylko: " + ", ".join(sorted(EDITABLE)))
                return self._send(200, {"op_id": queue.update(_item_id(parts[1]), fields)})
            if method == "POST" and parts == ["stories"]:
                data = self._body()
                if not (data.get("title") or "").strip():
                    raise BadRequest("Story musi mieć tytuł.")
                op_id, tmp = queue.create_story(data)
                return self._send(200, {"op_id": op_id, "tmp_id": tmp})
            if len(parts) == 3 and parts[0] == "stories":
                sid = _item_id(parts[1])
                if method == "POST" and parts[2] == "tasks":
                    data = self._body()
                    if not (data.get("title") or "").strip():
                        raise BadRequest("Task musi mieć tytuł.")
                    op_id, tmp = queue.create_task(sid, data)
                    return self._send(200, {"op_id": op_id, "tmp_id": tmp})
                if method == "GET" and parts[2] == "clone-preview":
                    return self._send(200, queue.clone_preview(sid))
                if method == "POST" and parts[2] == "clone":
                    return self._send(200, {"op_id": queue.clone(sid)})
            if method == "GET" and parts == ["ops"]:
                return self._send(200, {"ops": queue.ops()})
            if method == "POST" and len(parts) == 3 and parts[0] == "ops" and parts[2] == "retry":
                return self._send(200, {"ok": queue.retry(int(parts[1]))})
            if method == "GET" and parts == ["capacity"]:
                fresh = query.get("fresh", ["0"])[0] == "1"
                return self._send(200, _capacity_json(capacity_report(fresh)))
            if method == "POST" and parts == ["capacity", "report"]:
                report = capacity_report(True)
                name = capacity.report_filename(report)
                full = os.path.join(report_dir, name)
                with open(full, "w", encoding="utf-8") as fh:
                    fh.write(capacity.render_html(report, base_url))
                return self._send(200, {"path": os.path.abspath(full),
                                        "url": "/report/" + name + "?t=" + urllib.parse.quote(token)})
            return self._send(404, {"error": "Nie ma takiego endpointu."})

    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    return srv


def _capacity_json(report):
    return {"iteration": {"name": report["iteration"]["name"]}, "team": report["team"],
            "start": report["start"].isoformat(), "finish": report["finish"].isoformat(),
            "ndays": report["ndays"], "summary": report["summary"],
            "rows": [{k: p[k] for k in ("name", "mail", "per_day", "days", "off", "capacity", "sp", "free", "pct")}
                     | {"stories": len(p["stories"]), "no_sp": p["no_sp"]} for p in report["rows"]]}


class AutoRefresher:
    """Odświeża dane z Azure co `interval` s, ale tylko gdy kolejka stoi i od `quiet` s nic się nie działo."""

    def __init__(self, store, queue, interval=300, quiet=60):
        self.store, self.queue = store, queue
        self.interval, self.quiet = interval, quiet
        self.last_refresh = time.monotonic()
        self._stop = threading.Event()
        self.last_error = ""

    def tick(self):
        now = time.monotonic()
        if now - self.last_refresh < self.interval:
            return
        if not self.queue.idle() or now - self.queue.last_activity < self.quiet:
            return
        try:
            self.store.refresh()
            self.last_error = ""
        except Exception as e:  # noqa: BLE001 - odświeżanie w tle nie może zabić panelu
            self.last_error = str(e)
        self.last_refresh = time.monotonic()

    def run(self):
        while not self._stop.wait(5):
            self.tick()

    def start(self):
        threading.Thread(target=self.run, name="auto-refresh", daemon=True).start()

    def stop(self):
        self._stop.set()
