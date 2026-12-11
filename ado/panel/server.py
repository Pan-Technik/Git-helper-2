import json
import os
import re
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import capacity
import plan
from ado_common import F_AC, F_DESC, F_DONE, F_SP, AzError

PANEL_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_FILES = {"/": ("index.html", "text/html"), "/index.html": ("index.html", "text/html"),
                "/style.css": ("style.css", "text/css")}
for _name in ("common", "sync", "sprint", "story", "capacity", "copilot", "main"):
    STATIC_FILES[f"/js/{_name}.js"] = (f"js/{_name}.js", "text/javascript")
EDITABLE_FIELDS = {"System.Title", "System.State", "System.Tags", F_DONE, F_SP, F_DESC, F_AC}
REPORT_NAME = re.compile(r"^capacity-[A-Za-z0-9_\-]+\.html$")


class BadRequest(Exception):
    pass


def parse_id(raw):
    return raw if raw.startswith("tmp-") else int(raw)


def capacity_json(report):
    rows = []
    for p in report["rows"]:
        row = {k: p[k] for k in ("name", "mail", "per_day", "days", "off", "capacity", "sp", "free", "pct")}
        row["stories"] = len(p["stories"])
        rows.append(row)
    return {"iteration": {"name": report["iteration"]["name"]}, "summary": report["summary"], "rows": rows}


def make_server(store, queue, ado, team, sp_hours, report_dir, token, port=0):
    work_item_url = f"https://dev.azure.com/{ado.org}/{ado.project}/_workitems/edit/"
    cache = {}

    def capacity_report(fresh=False):
        if fresh or "report" not in cache:
            cache["report"] = capacity.compute(ado, team, sp_hours)
        return cache["report"]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, status, body, content_type="application/json; charset=utf-8"):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, ensure_ascii=False, default=str)
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def read_json(self):
            length = int(self.headers.get("Content-Length") or 0)
            if not length:
                return {}
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8"))
            except ValueError:
                raise BadRequest("Niepoprawny JSON.") from None
            if not isinstance(data, dict):
                raise BadRequest("Oczekiwano obiektu JSON.")
            return data

        def has_token(self, query):
            given = self.headers.get("X-Panel-Token") or query.get("t", [""])[0]
            return secrets.compare_digest(given.encode(), token.encode())

        def is_local(self):
            # ochrona przed DNS rebinding
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            return host in ("127.0.0.1", "localhost")

        def do_GET(self):
            self.handle_request("GET")

        def do_POST(self):
            self.handle_request("POST")

        def handle_request(self, method):
            url = urllib.parse.urlsplit(self.path)
            path = urllib.parse.unquote(url.path)
            query = urllib.parse.parse_qs(url.query)
            try:
                if not self.is_local():
                    return self.send(403, {"error": "Panel działa tylko pod adresem 127.0.0.1."})
                if path == "/favicon.ico":
                    return self.send(204, b"")
                if method == "GET" and path in STATIC_FILES:
                    name, content_type = STATIC_FILES[path]
                    with open(os.path.join(PANEL_DIR, name), "rb") as fh:
                        return self.send(200, fh.read(), content_type + "; charset=utf-8")
                if not self.has_token(query):
                    return self.send(403, {"error": "Brak tokenu sesji - otwórz panel z adresu z terminala."})
                if method == "GET" and path.startswith("/report/"):
                    return self.send_report(path[len("/report/"):])
                if path.startswith("/api/"):
                    return self.api(method, path[len("/api/"):].strip("/").split("/"), query)
                return self.send(404, {"error": "Nie ma takiej strony."})
            except BadRequest as e:
                self.send(400, {"error": str(e)})
            except AzError as e:
                self.send(502, {"error": e.message.strip()[:800]})
            except (KeyError, ValueError) as e:
                self.send(400, {"error": f"Niepoprawne dane: {e}"})
            except Exception as e:
                self.send(500, {"error": f"{type(e).__name__}: {e}"})

        def send_report(self, name):
            path = os.path.join(report_dir, name)
            if not REPORT_NAME.match(name) or not os.path.isfile(path):
                return self.send(404, {"error": "Nie ma takiego raportu."})
            with open(path, "rb") as fh:
                self.send(200, fh.read(), "text/html; charset=utf-8")

        def api(self, method, parts, query):
            route = (method, parts[0] if parts else "", len(parts))

            if route == ("GET", "poll", 1):
                counts = queue.counts()
                return self.send(200, {"version": store.version, "ops_pending": counts["pending"],
                                       "ops_error": counts["error"]})
            if route == ("GET", "me", 1):
                return self.send(200, {"me": store.me, "base_url": work_item_url})
            if route == ("GET", "state", 1):
                return self.send(200, store.view(mine=query.get("mine", ["1"])[0] != "0"))
            if route == ("POST", "refresh", 1):
                store.refresh()
                return self.send(200, store.view(mine=self.read_json().get("mine", True)))
            if route == ("GET", "ops", 1):
                return self.send(200, {"ops": queue.list_ops()})

            if route == ("POST", "items", 2):
                fields = self.read_json().get("fields") or {}
                allowed = EDITABLE_FIELDS | ({store.board["field"]} if store.board else set())
                if not fields or not set(fields) <= allowed:
                    raise BadRequest("Można zmieniać tylko: " + ", ".join(sorted(allowed)))
                return self.send(200, {"op_id": queue.update(parse_id(parts[1]), fields)})

            if route == ("POST", "stories", 1):
                data = self.read_json()
                if not (data.get("title") or "").strip():
                    raise BadRequest("Story musi mieć tytuł.")
                op_id, tmp_id = queue.create_story(data)
                return self.send(200, {"op_id": op_id, "tmp_id": tmp_id})

            if route == ("POST", "stories", 3) and parts[2] == "tasks":
                data = self.read_json()
                if not (data.get("title") or "").strip():
                    raise BadRequest("Task musi mieć tytuł.")
                op_id, tmp_id = queue.create_task(parse_id(parts[1]), data)
                return self.send(200, {"op_id": op_id, "tmp_id": tmp_id})

            if route == ("GET", "stories", 3) and parts[2] == "clone-preview":
                return self.send(200, queue.clone_preview(parse_id(parts[1])))
            if route == ("POST", "stories", 3) and parts[2] == "clone":
                return self.send(200, {"op_id": queue.clone(parse_id(parts[1]))})

            if route == ("POST", "ops", 3) and parts[2] == "retry":
                return self.send(200, {"ok": queue.retry(int(parts[1]))})

            if route == ("GET", "copilot", 1):
                return self.send(200, {"text": plan.copilot_context(store.view(mine=True))})
            if route == ("POST", "plan", 2) and parts[1] in ("preview", "apply"):
                actions, errors = plan.parse(self.read_json().get("text") or "")
                lines, more_errors = plan.validate(actions, store)
                errors += more_errors
                if not actions and not errors:
                    errors.append("Nie znalazłam żadnej operacji. Wklej blok od Copilota.")
                if parts[1] == "apply" and not errors:
                    return self.send(200, {"lines": lines, "errors": [], "op_ids": plan.apply(actions, queue, store)})
                return self.send(200, {"lines": lines, "errors": errors})

            if route == ("GET", "capacity", 1):
                return self.send(200, capacity_json(capacity_report(query.get("fresh", ["0"])[0] == "1")))
            if route == ("POST", "capacity", 2) and parts[1] == "report":
                report = capacity_report(fresh=True)
                name = capacity.report_filename(report)
                path = os.path.join(report_dir, name)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(capacity.render_html(report, work_item_url))
                return self.send(200, {"path": os.path.abspath(path),
                                       "url": f"/report/{name}?t={urllib.parse.quote(token)}"})

            return self.send(404, {"error": "Nie ma takiego endpointu."})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server


def start_auto_refresh(store, queue, every=300, quiet=60):
    """Co `every` s odświeża dane z Azure, ale tylko gdy nic się nie zapisuje od `quiet` s."""
    def loop():
        last = time.monotonic()
        while True:
            time.sleep(5)
            now = time.monotonic()
            if now - last < every or not queue.idle() or now - queue.last_activity < quiet:
                continue
            try:
                store.refresh()
            except Exception:
                pass
            last = time.monotonic()

    threading.Thread(target=loop, name="auto-refresh", daemon=True).start()
