import datetime as dt
import itertools
import threading

from ado_common import F_AC, F_DESC, F_DONE, F_EFFORT, F_SP, esc, num

FIELDS = ["System.Id", "System.WorkItemType", "System.Title", "System.State", "System.AssignedTo",
          "System.Tags", "System.Parent", F_DESC, F_AC, F_SP, F_EFFORT, F_DONE]


def assignee(fields):
    return fields.get("System.AssignedTo") or {}


class SprintStore:
    """Story i taski bieżącego sprintu trzymane w pamięci, razem z niezapisanymi zmianami."""

    def __init__(self, ado, team, me, sp_hours):
        self.ado = ado
        self.team = team
        self.me = (me or "").lower()
        self.sp_hours = sp_hours
        self.lock = threading.RLock()
        self.version = 0
        self.iteration = None
        self.area = ""
        self.states = {}
        self.items = {}    # id -> {"type", "fields", "story"}
        self.order = []    # kolejność story
        self.pending = {}  # id -> {pole: wartość}
        self.tmp_ids = itertools.count(1)

    def refresh(self):
        iteration = self.ado.current_iteration(self.team)
        if not iteration:
            raise ValueError(f"Zespół '{self.team}' nie ma ustawionego bieżącego sprintu.")

        areas = []
        for v in (self.ado.team_areas(self.team) or {}).get("values", []):
            op = "UNDER" if v.get("includeChildren") else "="
            areas.append(f"[Source].[System.AreaPath] {op} '{esc(v['value'])}'")
        area_filter = f" AND ({' OR '.join(areas)})" if areas else ""

        wiql = (
            "SELECT [System.Id] FROM WorkItemLinks "
            "WHERE ([Source].[System.WorkItemType] IN ('User Story', 'Product Backlog Item') "
            f"AND [Source].[System.IterationPath] = '{esc(iteration['path'])}'{area_filter} "
            "AND [Source].[System.State] <> 'Removed') "
            "AND ([System.Links.LinkType] = 'System.LinkTypes.Hierarchy-Forward') "
            "AND ([Target].[System.WorkItemType] = 'Task') MODE (MayContain)"
        )
        relations = self.ado.wiql(wiql).get("workItemRelations", [])
        story_ids = [r["target"]["id"] for r in relations if not r.get("rel")]
        parent_of = {r["target"]["id"]: r["source"]["id"] for r in relations if r.get("rel")}

        fetched = {}
        all_ids = list(dict.fromkeys(story_ids + list(parent_of)))
        for i in range(0, len(all_ids), 200):
            for w in self.ado.batch(all_ids[i:i + 200], FIELDS).get("value", []):
                fetched[w["id"]] = w["fields"]

        states = self.states or {t: self.ado.states(t) for t in ("User Story", "Task")}
        area = self.ado.default_area(self.team)

        with self.lock:
            # elementy jeszcze nieutworzone w Azure (tmp-...) zostają
            temp_items = {k: v for k, v in self.items.items() if isinstance(k, str)}
            temp_order = [k for k in self.order if isinstance(k, str)]
            self.items = {}
            for sid in story_ids:
                f = fetched.get(sid, {})
                self.items[sid] = {"type": f.get("System.WorkItemType", "User Story"), "fields": f, "story": None}
            for tid, sid in parent_of.items():
                self.items[tid] = {"type": "Task", "fields": fetched.get(tid, {}), "story": sid}
            self.items.update(temp_items)
            self.order = story_ids + temp_order
            self.iteration = iteration
            self.area = area
            self.states = states
            self.version += 1

    def fields(self, item_id):
        with self.lock:
            f = dict(self.items[item_id]["fields"])
            f.update(self.pending.get(item_id, {}))
            return f

    def set_local(self, item_id, fields):
        with self.lock:
            if item_id not in self.items:
                raise KeyError(item_id)
            self.pending.setdefault(item_id, {}).update(fields)
            self.version += 1

    def clear_pending(self, item_id, saved):
        # czyścimy tylko pola z tą samą wartością - nowsza zmiana zrobiona w trakcie zapisu zostaje
        with self.lock:
            if item_id not in self.items:
                return
            self.items[item_id]["fields"].update(saved)
            pending = self.pending.get(item_id, {})
            for key, value in saved.items():
                if pending.get(key) == value:
                    del pending[key]
            if not pending:
                self.pending.pop(item_id, None)
            self.version += 1

    def add_temp(self, wtype, fields, story=None):
        with self.lock:
            if story is not None and story not in self.items:
                raise KeyError(story)
            tmp_id = f"tmp-{next(self.tmp_ids)}"
            base = {"System.State": "New", "System.AssignedTo": {"displayName": self.me, "uniqueName": self.me}}
            if wtype == "Task":
                base[F_DONE] = 0
            base.update(fields)
            self.items[tmp_id] = {"type": wtype, "fields": base, "story": story}
            if story is None:
                self.order.append(tmp_id)
            self.version += 1
            return tmp_id

    def replace_id(self, tmp_id, real_id):
        with self.lock:
            if tmp_id not in self.items:
                return
            self.items[real_id] = self.items.pop(tmp_id)
            if tmp_id in self.pending:
                self.pending[real_id] = self.pending.pop(tmp_id)
            self.order = [real_id if x == tmp_id else x for x in self.order]
            for item in self.items.values():
                if item["story"] == tmp_id:
                    item["story"] = real_id
            self.version += 1

    def tasks_of(self, story_id):
        with self.lock:
            return [i for i, item in self.items.items() if item["story"] == story_id]

    def is_me(self, fields):
        return bool(self.me) and (assignee(fields).get("uniqueName") or "").lower() == self.me

    def task_view(self, task_id):
        f = self.fields(task_id)
        return {
            "id": task_id,
            "title": f.get("System.Title", ""),
            "state": f.get("System.State", ""),
            "done": f.get(F_DONE) or 0,
            "assigned": assignee(f).get("displayName", ""),
            "assigned_me": self.is_me(f),
            "pending": sorted(self.pending.get(task_id, {})),
            "temp": isinstance(task_id, str),
        }

    def story_view(self, story_id):
        f = self.fields(story_id)
        tasks = [self.task_view(t) for t in self.tasks_of(story_id)]
        sp = f.get(F_SP) if f.get(F_SP) is not None else f.get(F_EFFORT)
        return {
            "id": story_id,
            "title": f.get("System.Title", ""),
            "state": f.get("System.State", ""),
            "sp": sp,
            "tags": f.get("System.Tags") or "",
            "description": f.get(F_DESC) or "",
            "ac": f.get(F_AC) or "",
            "assigned": assignee(f).get("displayName", ""),
            "assigned_me": self.is_me(f),
            "tasks": tasks,
            "progress": {"done_h": sum(num(t["done"]) for t in tasks), "plan_h": num(sp) * self.sp_hours},
            "pending": sorted(self.pending.get(story_id, {})),
            "temp": isinstance(story_id, str),
        }

    def sprint_view(self, today):
        attrs = (self.iteration or {}).get("attributes") or {}
        start = attrs.get("startDate", "")[:10]
        finish = attrs.get("finishDate", "")[:10]
        days_left = 0
        if finish:
            day = max(today, dt.date.fromisoformat(start)) if start else today
            while day <= dt.date.fromisoformat(finish):
                days_left += day.weekday() < 5
                day += dt.timedelta(days=1)
        return {"name": (self.iteration or {}).get("name", ""), "start": start, "finish": finish,
                "days_left": days_left}

    def view(self, mine=True):
        with self.lock:
            stories = [self.story_view(sid) for sid in self.order if sid in self.items]
            if mine:
                stories = [s for s in stories if s["assigned_me"] or any(t["assigned_me"] for t in s["tasks"])]
            return {"sprint": self.sprint_view(dt.date.today()), "states": self.states,
                    "stories": stories, "version": self.version}
