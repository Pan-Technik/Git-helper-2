"""Azure DevOps w pamięci do testów: te same metody co ado_common.Ado."""
import re
import threading
import time

import helpers  # noqa: F401
from ado_common import AzError, F_DONE, F_SP


class FakeAdo:
    def __init__(self):
        self.org, self.project = "Org", "Proj"
        self.iteration = {"id": "it-1", "name": "Sprint 42", "path": "P\\Sprint 42",
                          "attributes": {"startDate": "2026-12-01T00:00:00Z", "finishDate": "2026-12-14T00:00:00Z"}}
        self.future = [{"id": "it-2", "name": "Sprint 43", "path": "P\\Sprint 43",
                        "attributes": {"startDate": "2026-12-15T00:00:00Z", "finishDate": "2026-12-28T00:00:00Z"}}]
        self.areas = {"defaultValue": "P\\Zespół", "values": [{"value": "P\\Zespół", "includeChildren": True}]}
        self.working_days = ["monday", "tuesday", "wednesday", "thursday", "friday"]
        self.team_days_off = []
        self.capacities = []
        self.items = {}          # id -> {"type", "fields", "parent", "related"}
        self.next_id = 1000
        self.calls = []          # (metoda, argumenty)
        self.fail = {}           # metoda -> lista wyjątków do rzucenia po kolei
        self.delay = 0.0
        self.gate = None         # threading.Event: gdy ustawione, update/create czekają na set()
        self.lock = threading.Lock()
        self.me_name = "szymon@firma.pl"

    # ---- pomocnicze do budowania danych
    def add(self, item_id, wtype, parent=None, **fields):
        f = {"System.Id": item_id, "System.WorkItemType": wtype, "System.IterationPath": self.iteration["path"],
             "System.AreaPath": "P\\Zespół", "System.State": "New"}
        f.update(fields)
        self.items[item_id] = {"type": wtype, "fields": f, "parent": parent, "related": []}
        return item_id

    def _maybe_fail(self, name):
        q = self.fail.get(name)
        if q:
            raise q.pop(0)

    def _wait(self):
        if self.gate is not None:
            self.gate.wait(5)
        if self.delay:
            time.sleep(self.delay)

    # ---- API jak w Ado
    def me(self):
        return self.me_name

    def ensure_login(self):
        pass

    def current_iteration(self, team):
        self.calls.append(("current_iteration", team))
        return self.iteration

    def next_iteration(self, team):
        self.calls.append(("next_iteration", team))
        return self.future[0] if self.future else None

    def team_areas(self, team):
        return self.areas

    def default_area(self, team):
        return self.areas.get("defaultValue", "")

    def states(self, wtype):
        return {"User Story": ["New", "Active", "Resolved", "Closed", "Removed"]}.get(
            wtype, ["New", "Active", "Closed", "Removed"])

    def invoke(self, area, resource, route, query=None, body=None, version="7.1", timeout=120):
        self.calls.append(("invoke", resource))
        self._maybe_fail("invoke_" + resource)
        if resource == "teamsettings":
            return {"workingDays": self.working_days}
        if resource == "teamdaysoff":
            return {"daysOff": self.team_days_off}
        if resource == "capacities":
            return {"teamMembers": self.capacities}
        raise AzError(f"FakeAdo: nieobsługiwany zasób {resource}")

    def _in_sprint(self, f, path):
        return f.get("System.IterationPath") == path and f.get("System.State") != "Removed"

    def wiql(self, query):
        self.calls.append(("wiql", query))
        path = re.search(r"\[System\.IterationPath\] = '([^']*)'", query).group(1).replace("''", "'")
        if "WorkItemLinks" in query:
            rels = []
            for sid, it in sorted(self.items.items()):
                if it["type"] == "User Story" and self._in_sprint(it["fields"], path):
                    rels.append({"rel": None, "source": None, "target": {"id": sid}})
                    for tid, t in sorted(self.items.items()):
                        if t["parent"] == sid and t["type"] == "Task":
                            rels.append({"rel": "System.LinkTypes.Hierarchy-Forward",
                                         "source": {"id": sid}, "target": {"id": tid}})
            return {"workItemRelations": rels}
        wtype = "Task" if "'Task'" in query else "User Story"
        return {"workItems": [{"id": i} for i, it in sorted(self.items.items())
                              if it["type"] == wtype and self._in_sprint(it["fields"], path)]}

    def batch(self, ids, fields):
        self.calls.append(("batch", list(ids)))
        return {"value": [{"id": i, "fields": {k: v for k, v in self.items[i]["fields"].items()}}
                          for i in ids if i in self.items]}

    def create(self, wtype, title, area, iteration, assigned, desc_html, fields):
        self._wait()
        self._maybe_fail("create")
        with self.lock:
            self.next_id += 1
            new_id = self.next_id
            self.calls.append(("create", wtype, title, iteration, assigned, desc_html, dict(fields or {})))
        f = {"System.Title": title, "System.AreaPath": area, "System.IterationPath": iteration,
             "System.Description": desc_html or None}
        if assigned:
            f["System.AssignedTo"] = {"displayName": assigned, "uniqueName": assigned}
        f.update(fields or {})
        self.add(new_id, wtype, **f)
        return new_id

    def update(self, item_id, fields):
        self._wait()
        self._maybe_fail("update")
        self.calls.append(("update", item_id, dict(fields)))
        self.items[item_id]["fields"].update(fields)
        return {"id": item_id}

    def add_relation(self, item_id, rel, target_id):
        self._maybe_fail("add_relation")
        self.calls.append(("add_relation", item_id, rel, target_id))
        if rel == "parent":
            self.items[item_id]["parent"] = target_id
        else:
            self.items[item_id]["related"].append(target_id)

    def count(self, name):
        return sum(1 for c in self.calls if c[0] == name)


def person(name, mail, per_day, days_off=()):
    return {"teamMember": {"displayName": name, "uniqueName": mail},
            "activities": [{"capacityPerDay": per_day, "name": "Development"}],
            "daysOff": [{"start": f"{d}T00:00:00Z", "end": f"{d}T00:00:00Z"} for d in days_off]}


def sample_capacity():
    """Dane jak w ręcznych testach: Szymon 6h, urlop 12-11; Anna 6h; dzień wolny zespołu 12-08."""
    a = FakeAdo()
    a.team_days_off = [{"start": "2026-12-08T00:00:00Z", "end": "2026-12-08T00:00:00Z"}]
    a.capacities = [person("Szymon Szulc", "szymon@firma.pl", 6, ["2026-12-11"]),
                    person("Anna Nowak", "anna@firma.pl", 6)]
    a.add(1, "User Story", **{"System.Title": "Duża", F_SP: 40,
                              "System.AssignedTo": {"displayName": "Szymon Szulc", "uniqueName": "Szymon@firma.pl"}})
    a.add(2, "User Story", **{"System.Title": "Mała", F_SP: 13,
                              "System.AssignedTo": {"displayName": "Szymon Szulc", "uniqueName": "szymon@firma.pl"}})
    a.add(3, "User Story", **{"System.Title": "Test", F_SP: 8,
                              "System.AssignedTo": {"displayName": "Anna Nowak", "uniqueName": "anna@firma.pl"}})
    a.add(4, "User Story", **{"System.Title": "Sierota", F_SP: 5})
    a.add(10, "Task", parent=1, **{"System.Title": "t1", F_DONE: 2})
    return a
