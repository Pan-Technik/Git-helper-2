"""Kolejka zapisów do Azure DevOps: jeden wątek, operacje po kolei, interfejs nie czeka."""
import html
import itertools
import threading
import time
from collections import OrderedDict

from ado_common import F_AC, F_DESC, F_SP, AzError

CLOSED_STATES = ("Closed", "Removed", "Done")
KEEP_OPS = 200


def text_to_html(text):
    """Zwykły tekst z formularza -> HTML dla Azure (nowe linie jako <br>). HTML zostawiamy bez zmian."""
    text = (text or "").strip()
    if not text or text.startswith("<"):
        return text
    return "<br>".join(html.escape(line, quote=False) for line in text.splitlines())


def _clean(v):
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


class WriteQueue:
    def __init__(self, ado, store, team):
        self.ado = ado
        self.store = store
        self.team = team
        self._ops = OrderedDict()
        self._ids = itertools.count(1)
        self._cv = threading.Condition()
        self._todo = []          # op_id w kolejności
        self._running = None
        self._stop = False
        self._thread = None
        self.id_map = {}         # tymczasowe ID -> prawdziwe
        self.last_activity = time.monotonic()

    # ------------------------------------------------------------ cykl życia
    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._worker, name="write-queue", daemon=True)
            self._thread.start()

    def stop(self, timeout):
        """Czeka do `timeout` s na dokończenie kolejki. Zwraca liczbę niezapisanych operacji."""
        end = time.monotonic() + timeout
        with self._cv:
            while (self._todo or self._running) and time.monotonic() < end:
                self._cv.wait(0.05)
            left = len(self._todo) + (1 if self._running else 0)
            self._stop = True
            self._cv.notify_all()
        return left

    def idle(self):
        with self._cv:
            return not self._todo and self._running is None

    # ------------------------------------------------------------ operacje
    def _add(self, kind, item_id, **extra):
        op = {"id": next(self._ids), "kind": kind, "item_id": item_id, "status": "pending",
              "error": "", "result": None, "created": time.time(), **extra}
        self._ops[op["id"]] = op
        while len(self._ops) > KEEP_OPS:
            oldest = next(iter(self._ops))
            if self._ops[oldest]["status"] in ("pending", "running"):
                break
            self._ops.popitem(last=False)
        self._todo.append(op["id"])
        self.last_activity = time.monotonic()
        self._cv.notify_all()
        return op

    def update(self, item_id, fields):
        item_id = self._real(item_id)   # interfejs może jeszcze używać tymczasowego ID
        fields = {k: _clean(v) for k, v in fields.items()}
        self.store.set_local(item_id, fields)
        with self._cv:
            for op_id in self._todo:
                op = self._ops[op_id]
                if op["kind"] == "update" and op["item_id"] == item_id and op["status"] == "pending":
                    op["fields"].update(fields)
                    self.last_activity = time.monotonic()
                    return op["id"]
            return self._add("update", item_id, fields=dict(fields))["id"]

    def create_story(self, data):
        fields = {"System.Title": data["title"].strip()}
        if data.get("sp") not in (None, ""):
            fields[F_SP] = _clean(float(data["sp"]))
        if data.get("tags"):
            fields["System.Tags"] = data["tags"]
        if data.get("description"):
            fields[F_DESC] = text_to_html(data["description"])
        if data.get("ac"):
            fields[F_AC] = text_to_html(data["ac"])
        tmp = self.store.add_temp_story(fields)
        with self._cv:
            op = self._add("create_story", tmp, fields=fields, parent=data.get("parent") or None)
        return op["id"], tmp

    def create_task(self, story_id, data):
        fields = {"System.Title": data["title"].strip()}
        if data.get("description"):
            fields[F_DESC] = text_to_html(data["description"])
        story_id = self._real(story_id)
        tmp = self.store.add_temp_task(story_id, fields)
        with self._cv:
            op = self._add("create_task", tmp, fields=fields, story=story_id)
        return op["id"], tmp

    def clone_preview(self, story_id):
        story_id = self._real(story_id)
        target = self.ado.next_iteration(self.team)
        tasks = []
        for tid in self.store.tasks_of(story_id):
            f = self.store.fields(tid)
            if f.get("System.State") not in CLOSED_STATES:
                tasks.append({"id": tid, "title": f.get("System.Title", ""), "state": f.get("System.State", "")})
        return {"target": {"name": target["name"], "path": target["path"]} if target else None,
                "tasks": sorted(tasks, key=lambda t: str(t["id"]))}

    def clone(self, story_id):
        with self._cv:
            return self._add("clone", self._real(story_id))["id"]

    def ops(self):
        with self._cv:
            return [{k: v for k, v in op.items() if k not in ("fields",)} | {"fields": list(op.get("fields", {}))}
                    for op in self._ops.values()]

    def counts(self):
        with self._cv:
            st = [op["status"] for op in self._ops.values()]
        return {"pending": st.count("pending") + st.count("running"), "error": st.count("error")}

    def retry(self, op_id):
        with self._cv:
            op = self._ops.get(op_id)
            if not op or op["status"] != "error":
                return False
            op["status"], op["error"] = "pending", ""
            self._todo.append(op_id)
            self._cv.notify_all()
            return True

    # ------------------------------------------------------------ wątek roboczy
    def _real(self, item_id):
        return self.id_map.get(item_id, item_id)

    def _worker(self):
        while True:
            with self._cv:
                while not self._todo and not self._stop:
                    self._cv.wait()
                if self._stop:
                    return
                op = self._ops[self._todo.pop(0)]
                op["status"] = "running"
                self._running = op
            try:
                op["result"] = self._execute(op)
                status, error = "done", ""
            except AzError as e:
                status, error = "error", e.message.strip()[:500]
            except Exception as e:  # noqa: BLE001
                status, error = "error", f"{type(e).__name__}: {e}"
            with self._cv:
                op["status"], op["error"] = status, error
                self._running = None
                self.last_activity = time.monotonic()
                self._cv.notify_all()

    def _execute(self, op):
        kind = op["kind"]
        it = self.store.iteration or {}
        me = self.store.me
        if kind == "update":
            item_id = self._real(op["item_id"])
            if isinstance(item_id, str):
                raise AzError("Ten element nie został jeszcze utworzony w Azure (sprawdź błąd tworzenia).")
            with self._cv:
                fields = dict(op["fields"])
            self.ado.update(item_id, fields)
            self.store.clear_pending(item_id, fields)
            return None
        if kind == "create_story":
            f = dict(op["fields"])
            title, desc = f.pop("System.Title"), f.pop(F_DESC, "")
            new_id = self.ado.create("User Story", title, self.store.area, it.get("path", ""), me, desc, f)
            self.id_map[op["item_id"]] = new_id
            self.store.replace_id(op["item_id"], new_id)
            if op.get("parent"):
                self.ado.add_relation(new_id, "parent", op["parent"])
            return {"new_id": new_id}
        if kind == "create_task":
            story = self._real(op["story"])
            if isinstance(story, str):
                raise AzError("Story dla tego taska nie została utworzona (sprawdź błąd tworzenia story).")
            f = dict(op["fields"])
            title, desc = f.pop("System.Title"), f.pop(F_DESC, "")
            new_id = self.ado.create("Task", title, self.store.area, it.get("path", ""), me, desc, f)
            self.id_map[op["item_id"]] = new_id
            self.store.replace_id(op["item_id"], new_id)
            self.ado.add_relation(new_id, "parent", story)
            return {"new_id": new_id}
        if kind == "clone":
            return self._clone(self._real(op["item_id"]))
        raise ValueError(f"Nieznana operacja {kind}")

    def _clone(self, story_id):
        target = self.ado.next_iteration(self.team)
        if not target:
            raise AzError("Zespół nie ma ustawionego następnego sprintu.")
        f = self.store.fields(story_id)
        fields = {}
        for k in (F_SP, "System.Tags", F_AC):
            if f.get(k) not in (None, ""):
                fields[k] = f[k]
        who = (f.get("System.AssignedTo") or {}).get("uniqueName", "")
        new_id = self.ado.create("User Story", f.get("System.Title", ""), self.store.area, target["path"],
                                 who, f.get(F_DESC) or "", fields)
        self.ado.add_relation(new_id, "related", story_id)
        if f.get("System.Parent"):
            self.ado.add_relation(new_id, "parent", f["System.Parent"])
        created = []
        for tid in sorted(self.store.tasks_of(story_id), key=str):
            tf = self.store.fields(tid)
            if tf.get("System.State") in CLOSED_STATES:
                continue
            twho = (tf.get("System.AssignedTo") or {}).get("uniqueName", "")
            nt = self.ado.create("Task", tf.get("System.Title", ""), self.store.area, target["path"],
                                 twho, tf.get(F_DESC) or "", {})
            self.ado.add_relation(nt, "parent", new_id)
            created.append(nt)
        return {"new_id": new_id, "tasks": created, "target": target["name"]}
