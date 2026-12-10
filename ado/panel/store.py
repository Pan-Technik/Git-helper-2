"""Dane bieżącego sprintu w pamięci panelu: story, taski i niezapisane zmiany."""
import datetime as dt
import itertools
import threading

from ado_common import F_AC, F_DESC, F_DONE, F_EFFORT, F_SP, esc, num

STORY_TYPES = ("User Story", "Product Backlog Item")
FIELDS = ["System.Id", "System.WorkItemType", "System.Title", "System.State", "System.AssignedTo",
          "System.Tags", "System.Parent", F_DESC, F_AC, F_SP, F_EFFORT, F_DONE]


def _who(f):
    return f.get("System.AssignedTo") or {}


class SprintStore:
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
        self.items = {}      # id -> {"type": str, "fields": dict, "story": id|None}
        self.order = []      # kolejność story
        self.pending = {}    # id -> {pole: wartość}
        self._tmp = itertools.count(1)
        self.loaded_at = None

    # ------------------------------------------------------------ odczyt z Azure
    def refresh(self):
        it = self.ado.current_iteration(self.team)
        if not it:
            raise ValueError(f"Zespół '{self.team}' nie ma ustawionego bieżącego sprintu.")
        areas = self.ado.team_areas(self.team) or {}
        conds = []
        for v in areas.get("values", []):
            op = "UNDER" if v.get("includeChildren") else "="
            conds.append(f"[Source].[System.AreaPath] {op} '{esc(v['value'])}'")
        area_filter = f" AND ({' OR '.join(conds)})" if conds else ""
        types = ", ".join(f"'{t}'" for t in STORY_TYPES)
        wiql = (f"SELECT [System.Id] FROM WorkItemLinks "
                f"WHERE ([Source].[System.WorkItemType] IN ({types}) "
                f"AND [Source].[System.IterationPath] = '{esc(it['path'])}'{area_filter} "
                f"AND [Source].[System.State] <> 'Removed') "
                f"AND ([System.Links.LinkType] = 'System.LinkTypes.Hierarchy-Forward') "
                f"AND ([Target].[System.WorkItemType] = 'Task') MODE (MayContain)")
        rels = self.ado.wiql(wiql).get("workItemRelations", [])
        order = [r["target"]["id"] for r in rels if not r.get("rel")]
        parent_of = {r["target"]["id"]: r["source"]["id"] for r in rels if r.get("rel")}
        ids = list(dict.fromkeys(order + list(parent_of)))
        fetched = {}
        for i in range(0, len(ids), 200):
            for w in self.ado.batch(ids[i:i + 200], FIELDS).get("value", []):
                fetched[w["id"]] = w["fields"]
        states = self.states or {t: self.ado.states(t) for t in ("User Story", "Task")}
        area = self.ado.default_area(self.team)

        with self.lock:
            temp = {k: v for k, v in self.items.items() if isinstance(k, str)}
            temp_order = [k for k in self.order if isinstance(k, str)]
            self.items = {}
            for sid in order:
                f = fetched.get(sid, {})
                self.items[sid] = {"type": f.get("System.WorkItemType", "User Story"), "fields": f, "story": None}
            for tid, sid in parent_of.items():
                self.items[tid] = {"type": "Task", "fields": fetched.get(tid, {}), "story": sid}
            self.items.update(temp)
            self.order = order + temp_order
            self.iteration, self.area, self.states = it, area, states
            self.loaded_at = dt.datetime.now()
            self.version += 1

    # ------------------------------------------------------------ zmiany lokalne
    def fields(self, item_id):
        """Pola elementu z nałożonymi niezapisanymi zmianami."""
        with self.lock:
            f = dict(self.items[item_id]["fields"])
            f.update(self.pending.get(item_id, {}))
            return f

    def set_local(self, item_id, fields, pending=True):
        with self.lock:
            if item_id not in self.items:
                raise KeyError(item_id)
            if pending:
                self.pending.setdefault(item_id, {}).update(fields)
            else:
                self.items[item_id]["fields"].update(fields)
            self.version += 1

    def clear_pending(self, item_id, saved):
        """Zapis `saved` (pole -> wartość) dotarł do Azure. Nowsze lokalne zmiany zostają."""
        with self.lock:
            if item_id not in self.items:
                return
            self.items[item_id]["fields"].update(saved)
            p = self.pending.get(item_id, {})
            for k, v in saved.items():
                if k in p and p[k] == v:
                    del p[k]
            if not p:
                self.pending.pop(item_id, None)
            self.version += 1

    def _new_tmp(self):
        return f"tmp-{next(self._tmp)}"

    def _mine_assignee(self):
        return {"displayName": self.me, "uniqueName": self.me} if self.me else None

    def add_temp_story(self, data):
        with self.lock:
            tid = self._new_tmp()
            f = {"System.State": "New", "System.AssignedTo": self._mine_assignee()}
            f.update(data)
            self.items[tid] = {"type": "User Story", "fields": f, "story": None}
            self.order.append(tid)
            self.version += 1
            return tid

    def add_temp_task(self, story_id, data):
        with self.lock:
            if story_id not in self.items:
                raise KeyError(story_id)
            tid = self._new_tmp()
            f = {"System.State": "New", "System.AssignedTo": self._mine_assignee(), F_DONE: 0}
            f.update(data)
            self.items[tid] = {"type": "Task", "fields": f, "story": story_id}
            self.version += 1
            return tid

    def replace_id(self, tmp_id, real_id):
        with self.lock:
            if tmp_id not in self.items:
                return
            item = self.items.pop(tmp_id)
            item["fields"]["System.Id"] = real_id
            self.items[real_id] = item
            if tmp_id in self.pending:
                self.pending[real_id] = self.pending.pop(tmp_id)
            self.order = [real_id if x == tmp_id else x for x in self.order]
            for it in self.items.values():
                if it["story"] == tmp_id:
                    it["story"] = real_id
            self.version += 1

    def remove(self, item_id):
        with self.lock:
            self.items.pop(item_id, None)
            self.pending.pop(item_id, None)
            self.order = [x for x in self.order if x != item_id]
            self.version += 1

    def tasks_of(self, story_id):
        with self.lock:
            return [i for i, it in self.items.items() if it["story"] == story_id]

    # ------------------------------------------------------------ widok dla interfejsu
    def _is_me(self, f):
        return bool(self.me) and (_who(f).get("uniqueName") or "").lower() == self.me

    def view(self, mine=True, today=None):
        today = today or dt.date.today()
        with self.lock:
            stories = []
            for sid in self.order:
                if sid not in self.items:
                    continue
                f = self.fields(sid)
                tasks = []
                done_total = 0.0
                for tid, it in self.items.items():
                    if it["story"] != sid:
                        continue
                    tf = self.fields(tid)
                    done = num(tf.get(F_DONE))
                    done_total += done
                    tasks.append({"id": tid, "title": tf.get("System.Title", ""), "state": tf.get("System.State", ""),
                                  "done": tf.get(F_DONE) if tf.get(F_DONE) is not None else 0,
                                  "assigned": _who(tf).get("displayName", ""), "assigned_me": self._is_me(tf),
                                  "pending": sorted(self.pending.get(tid, {})), "temp": isinstance(tid, str)})
                raw_sp = f.get(F_SP) if f.get(F_SP) is not None else f.get(F_EFFORT)
                st = {"id": sid, "title": f.get("System.Title", ""), "state": f.get("System.State", ""),
                      "sp": raw_sp, "tags": f.get("System.Tags") or "", "description": f.get(F_DESC) or "",
                      "ac": f.get(F_AC) or "", "assigned": _who(f).get("displayName", ""),
                      "assigned_me": self._is_me(f), "tasks": tasks,
                      "progress": {"done_h": done_total, "plan_h": num(raw_sp) * self.sp_hours},
                      "pending": sorted(self.pending.get(sid, {})), "temp": isinstance(sid, str)}
                if mine and not (st["assigned_me"] or any(t["assigned_me"] for t in tasks)):
                    continue
                stories.append(st)
            it = self.iteration or {}
            attrs = it.get("attributes") or {}
            start, finish = attrs.get("startDate", "")[:10], attrs.get("finishDate", "")[:10]
            days_left = 0
            if finish:
                d, end = max(today, dt.date.fromisoformat(start) if start else today), dt.date.fromisoformat(finish)
                while d <= end:
                    days_left += d.weekday() < 5
                    d += dt.timedelta(days=1)
            return {"sprint": {"name": it.get("name", ""), "path": it.get("path", ""), "start": start,
                               "finish": finish, "days_left": days_left},
                    "states": self.states, "stories": stories, "version": self.version,
                    "loaded_at": self.loaded_at.isoformat(timespec="seconds") if self.loaded_at else None}
