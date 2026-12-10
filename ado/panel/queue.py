import html
import itertools
import threading
import time

from ado_common import F_AC, F_DESC, F_SP, AzError

CLOSED_STATES = ("Closed", "Removed", "Done")


def text_to_html(text):
    text = (text or "").strip()
    if not text or text.startswith("<"):
        return text
    return "<br>".join(html.escape(line, quote=False) for line in text.splitlines())


def clean_number(value):
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


class WriteQueue:
    """Zapisy do Azure DevOps w tle, po kolei, jeden wątek."""

    def __init__(self, ado, store, team):
        self.ado = ado
        self.store = store
        self.team = team
        self.ops = {}       # id -> operacja
        self.todo = []      # id operacji do zrobienia
        self.running = None
        self.op_ids = itertools.count(1)
        self.real_ids = {}  # tmp-... -> prawdziwe ID z Azure
        self.cond = threading.Condition()
        self.stopped = False
        self.last_activity = time.monotonic()

    # --- sterowanie

    def start(self):
        threading.Thread(target=self.worker, name="write-queue", daemon=True).start()

    def stop(self, timeout):
        deadline = time.monotonic() + timeout
        with self.cond:
            while (self.todo or self.running) and time.monotonic() < deadline:
                self.cond.wait(0.1)
            left = len(self.todo) + (1 if self.running else 0)
            self.stopped = True
            self.cond.notify_all()
        return left

    def idle(self):
        with self.cond:
            return not self.todo and self.running is None

    def real_id(self, item_id):
        return self.real_ids.get(item_id, item_id)

    # --- operacje

    def add_op(self, kind, item_id, **extra):
        with self.cond:
            op = {"id": next(self.op_ids), "kind": kind, "item_id": item_id,
                  "status": "pending", "error": "", "result": None, **extra}
            self.ops[op["id"]] = op
            self.todo.append(op["id"])
            self.last_activity = time.monotonic()
            self.cond.notify_all()
            return op["id"]

    def update(self, item_id, fields):
        item_id = self.real_id(item_id)
        fields = {k: clean_number(v) for k, v in fields.items()}
        self.store.set_local(item_id, fields)
        with self.cond:
            # kilka szybkich zmian tego samego elementu = jeden zapis
            for op_id in self.todo:
                op = self.ops[op_id]
                if op["kind"] == "update" and op["item_id"] == item_id:
                    op["fields"].update(fields)
                    self.last_activity = time.monotonic()
                    return op_id
        return self.add_op("update", item_id, fields=dict(fields))

    def create_story(self, data):
        fields = {"System.Title": data["title"].strip()}
        if data.get("sp") not in (None, ""):
            fields[F_SP] = clean_number(float(data["sp"]))
        if data.get("tags"):
            fields["System.Tags"] = data["tags"]
        if data.get("description"):
            fields[F_DESC] = text_to_html(data["description"])
        if data.get("ac"):
            fields[F_AC] = text_to_html(data["ac"])
        tmp_id = self.store.add_temp("User Story", fields)
        op_id = self.add_op("create_story", tmp_id, fields=fields, parent=data.get("parent"))
        return op_id, tmp_id

    def create_task(self, story_id, data):
        story_id = self.real_id(story_id)
        fields = {"System.Title": data["title"].strip()}
        if data.get("description"):
            fields[F_DESC] = text_to_html(data["description"])
        tmp_id = self.store.add_temp("Task", fields, story=story_id)
        op_id = self.add_op("create_task", tmp_id, fields=fields, story=story_id)
        return op_id, tmp_id

    def open_tasks(self, story_id):
        result = []
        for task_id in sorted(self.store.tasks_of(story_id), key=str):
            f = self.store.fields(task_id)
            if f.get("System.State") not in CLOSED_STATES:
                result.append((task_id, f))
        return result

    def clone_preview(self, story_id):
        story_id = self.real_id(story_id)
        target = self.ado.next_iteration(self.team)
        return {
            "target": {"name": target["name"], "path": target["path"]} if target else None,
            "tasks": [{"id": t, "title": f.get("System.Title", ""), "state": f.get("System.State", "")}
                      for t, f in self.open_tasks(story_id)],
        }

    def clone(self, story_id):
        return self.add_op("clone", self.real_id(story_id))

    def retry(self, op_id):
        with self.cond:
            op = self.ops.get(op_id)
            if not op or op["status"] != "error":
                return False
            op["status"] = "pending"
            op["error"] = ""
            self.todo.append(op_id)
            self.cond.notify_all()
            return True

    def list_ops(self):
        with self.cond:
            return [{k: v for k, v in op.items() if k != "fields"} for op in list(self.ops.values())[-200:]]

    def counts(self):
        with self.cond:
            statuses = [op["status"] for op in self.ops.values()]
        return {"pending": statuses.count("pending") + statuses.count("running"), "error": statuses.count("error")}

    # --- wątek roboczy

    def worker(self):
        while True:
            with self.cond:
                while not self.todo and not self.stopped:
                    self.cond.wait()
                if self.stopped:
                    return
                op = self.ops[self.todo.pop(0)]
                op["status"] = "running"
                self.running = op
            try:
                op["result"] = self.execute(op)
                status, error = "done", ""
            except AzError as e:
                status, error = "error", e.message.strip()[:500]
            except Exception as e:
                status, error = "error", f"{type(e).__name__}: {e}"
            with self.cond:
                op["status"] = status
                op["error"] = error
                self.running = None
                self.last_activity = time.monotonic()
                self.cond.notify_all()

    def execute(self, op):
        if op["kind"] == "update":
            return self.save_update(op)
        if op["kind"] == "create_story":
            return self.save_new("User Story", op, parent=op.get("parent"))
        if op["kind"] == "create_task":
            story = self.real_id(op["story"])
            if isinstance(story, str):
                raise AzError("Story dla tego taska nie została utworzona.")
            return self.save_new("Task", op, parent=story)
        if op["kind"] == "clone":
            return self.save_clone(op["item_id"])
        raise ValueError(op["kind"])

    def save_update(self, op):
        item_id = self.real_id(op["item_id"])
        if isinstance(item_id, str):
            raise AzError("Ten element nie został jeszcze utworzony w Azure.")
        with self.cond:
            fields = dict(op["fields"])
        self.ado.update(item_id, fields)
        self.store.clear_pending(item_id, fields)

    def save_new(self, wtype, op, parent=None):
        fields = dict(op["fields"])
        title = fields.pop("System.Title")
        description = fields.pop(F_DESC, "")
        iteration = (self.store.iteration or {}).get("path", "")
        new_id = self.ado.create(wtype, title, self.store.area, iteration, self.store.me, description, fields)
        self.real_ids[op["item_id"]] = new_id
        self.store.replace_id(op["item_id"], new_id)
        if parent:
            self.ado.add_relation(new_id, "parent", parent)
        return {"new_id": new_id}

    def save_clone(self, story_id):
        target = self.ado.next_iteration(self.team)
        if not target:
            raise AzError("Zespół nie ma ustawionego następnego sprintu.")
        f = self.store.fields(story_id)
        fields = {k: f[k] for k in (F_SP, "System.Tags", F_AC) if f.get(k) not in (None, "")}
        owner = (f.get("System.AssignedTo") or {}).get("uniqueName", "")
        new_id = self.ado.create("User Story", f.get("System.Title", ""), self.store.area, target["path"],
                                 owner, f.get(F_DESC) or "", fields)
        self.ado.add_relation(new_id, "related", story_id)
        if f.get("System.Parent"):
            self.ado.add_relation(new_id, "parent", f["System.Parent"])
        for _, tf in self.open_tasks(story_id):
            task_owner = (tf.get("System.AssignedTo") or {}).get("uniqueName", "")
            task_id = self.ado.create("Task", tf.get("System.Title", ""), self.store.area, target["path"],
                                      task_owner, tf.get(F_DESC) or "", {})
            self.ado.add_relation(task_id, "parent", new_id)
        return {"new_id": new_id, "target": target["name"]}
