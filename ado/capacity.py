#!/usr/bin/env python3
"""
Capacity zespołu w bieżącym sprincie: dostępne godziny każdej osoby vs zaplanowana praca.

Capacity = godziny dziennie (z Azure DevOps, ustawienia Capacity sprintu)
           x dni robocze sprintu - dni wolne osoby - dni wolne zespołu.
Zaplanowane = Original Estimate tasków w sprincie (gdy brak: Remaining + Completed).

Konfiguracja: plik .env (patrz .env.example), zmienne środowiskowe albo --org / --project / --team.
Korzysta z tego samego logowania co sprint_stories.py (az login, bez PAT).

Użycie:
    python capacity.py                    # tabela w terminalu + raport HTML
    python capacity.py --no-html          # tylko terminal
    python capacity.py --html raport.html # własna nazwa pliku
"""
import argparse
import datetime as dt
import html
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sprint_stories import (ORG, PROJECT, TEAM, F_EST, F_REM, F_DONE,  # noqa: E402
                            Ado, color, die, esc, num, fmt_h)

DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
UNASSIGNED = "(nieprzypisane)"


def step(msg):
    print(color(msg, "90"), file=sys.stderr, flush=True)


def to_date(s):
    return dt.date.fromisoformat(s[:10])


def date_range(start, end):
    d = start
    while d <= end:
        yield d
        d += dt.timedelta(days=1)


def days_off_set(entries):
    out = set()
    for e in entries or []:
        if e.get("start") and e.get("end"):
            out.update(date_range(to_date(e["start"]), to_date(e["end"])))
    return out


def as_list(res, key):
    if isinstance(res, list):
        return res
    if isinstance(res, dict):
        return res.get(key) or res.get("value") or []
    return []


def plural(n, one, few, many):
    if n == 1:
        return f"{n} {one}"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} {few}"
    return f"{n} {many}"


def load_level(pct):
    if pct is None:
        return "brak", "90"
    if pct > 100:
        return "przeciążenie", "31"
    if pct >= 85:
        return "pełne", "33"
    return "ok", "32"


def main():
    ap = argparse.ArgumentParser(description="Capacity zespołu w bieżącym sprincie")
    ap.add_argument("--org", default=ORG)
    ap.add_argument("--project", default=PROJECT)
    ap.add_argument("--team", default=TEAM, help="nazwa zespołu jak w Boards > Sprints (albo ADO_TEAM)")
    ap.add_argument("--html", help="nazwa pliku raportu (domyślnie capacity-<sprint>.html)")
    ap.add_argument("--no-html", action="store_true", help="nie twórz raportu HTML")
    ap.add_argument("--verbose", action="store_true", help="pokaż wywoływane komendy az")
    a = ap.parse_args()
    if not a.org or not a.project:
        die("Ustaw ADO_ORG i ADO_PROJECT w pliku .env (wzór: .env.example) albo podaj --org i --project.")
    if not a.team:
        die('Podaj zespół: ADO_TEAM="Nazwa" w pliku .env albo --team "Nazwa"')

    ado = Ado(a.org, a.project, a.verbose)
    ado.ensure_login()
    team = a.team
    route_team = {"project": a.project, "team": team}

    step(f"Bieżący sprint zespołu {team}...")
    it = ado.current_iteration(team)
    if not it:
        die(f"Zespół '{team}' nie ma ustawionego bieżącego sprintu.")
    attrs = it.get("attributes") or {}
    if not attrs.get("startDate") or not attrs.get("finishDate"):
        die(f"Sprint {it['name']} nie ma ustawionych dat - nie da się policzyć capacity.")
    start, finish = to_date(attrs["startDate"]), to_date(attrs["finishDate"])

    step("Dni robocze zespołu...")
    settings = ado.invoke("work", "teamsettings", route_team, fail=False) or {}
    working = {DAY_NAMES.index(d.lower()) for d in settings.get("workingDays", []) if d.lower() in DAY_NAMES}
    if not working:
        working = {0, 1, 2, 3, 4}

    step("Dni wolne zespołu...")
    route_it = dict(route_team, iterationId=it["id"])
    team_off = days_off_set((ado.invoke("work", "teamdaysoff", route_it, fail=False) or {}).get("daysOff"))

    sprint_days = [d for d in date_range(start, finish) if d.weekday() in working and d not in team_off]

    step("Capacity osób...")
    cap_res = ado.invoke("work", "capacities", route_it)
    people = {}  # klucz: uniqueName (mail) albo nazwa
    for m in as_list(cap_res, "teamMembers"):
        who = m.get("teamMember") or {}
        name = who.get("displayName") or who.get("uniqueName") or "?"
        key = (who.get("uniqueName") or name).lower()
        per_day = sum(num(x.get("capacityPerDay")) for x in m.get("activities", []))
        off = days_off_set(m.get("daysOff"))
        days = [d for d in sprint_days if d not in off]
        people[key] = {"name": name, "per_day": per_day, "days": len(days), "off": len(sprint_days) - len(days),
                       "capacity": per_day * len(days), "planned": 0.0, "remaining": 0.0, "done": 0.0, "tasks": []}

    step("Taski w sprincie...")
    tfv = ado.team_areas(team)
    conds = []
    for v in tfv.get("values", []):
        op = "UNDER" if v.get("includeChildren") else "="
        conds.append(f"[System.AreaPath] {op} '{esc(v['value'])}'")
    area_filter = f" AND ({' OR '.join(conds)})" if conds else ""
    wiql = (f"SELECT [System.Id] FROM workitems WHERE [System.WorkItemType] = 'Task' "
            f"AND [System.IterationPath] = '{esc(it['path'])}'{area_filter} AND [System.State] <> 'Removed'")
    ids = [w["id"] for w in ado.wiql(wiql).get("workItems", [])]

    fields = ["System.Id", "System.Title", "System.State", "System.AssignedTo", F_EST, F_REM, F_DONE]
    for i in range(0, len(ids), 200):
        for w in ado.batch(ids[i:i + 200], fields)["value"]:
            f = w["fields"]
            who = f.get("System.AssignedTo") or {}
            name = who.get("displayName") or UNASSIGNED
            key = (who.get("uniqueName") or name).lower()
            p = people.setdefault(key, {"name": name, "per_day": 0.0, "days": 0, "off": 0, "capacity": 0.0,
                                        "planned": 0.0, "remaining": 0.0, "done": 0.0, "tasks": []})
            est, rem, done = num(f.get(F_EST)), num(f.get(F_REM)), num(f.get(F_DONE))
            planned = est if f.get(F_EST) is not None else rem + done
            p["planned"] += planned
            p["remaining"] += rem
            p["done"] += done
            p["tasks"].append({"id": w["id"], "title": f.get("System.Title", ""), "state": f.get("System.State", ""),
                               "planned": planned, "remaining": rem})

    for p in people.values():
        p["free"] = p["capacity"] - p["planned"]
        p["pct"] = round(100 * p["planned"] / p["capacity"]) if p["capacity"] > 0 else None
    # najpierw najbardziej obciążeni, potem osoby bez capacity, nieprzypisane na końcu
    rows = sorted(people.values(), key=lambda p: (p["name"] == UNASSIGNED, p["pct"] is None,
                                                  -(p["pct"] or 0), p["name"].lower()))
    tot = {k: sum(p[k] for p in rows) for k in ("capacity", "planned", "remaining", "done")}
    tot_pct = round(100 * tot["planned"] / tot["capacity"]) if tot["capacity"] else None
    unassigned = next((p for p in rows if p["name"] == UNASSIGNED), None)

    # ---------------- terminal
    print()
    print(color(f"Capacity: {it['name']}  ({start:%d.%m} - {finish:%d.%m}, {len(sprint_days)} dni roboczych)"
                f"   Zespół: {team}", "36"))
    print()
    cols = ["Osoba", "h/dzień", "Dni", "Capacity", "Zaplanowane", "Wolne", "Obciążenie"]
    table = []
    for p in rows:
        pct = f"{p['pct']}%" if p["pct"] is not None else "-"
        table.append([p["name"], fmt_h(p["per_day"]), str(p["days"]), fmt_h(p["capacity"]) + "h",
                      fmt_h(p["planned"]) + "h", fmt_h(p["free"]) + "h", pct])
    total_row = ["RAZEM", "", "", fmt_h(tot["capacity"]) + "h", fmt_h(tot["planned"]) + "h",
                 fmt_h(tot["capacity"] - tot["planned"]) + "h", f"{tot_pct}%" if tot_pct is not None else "-"]
    widths = [max(len(c), *(len(r[i]) for r in table + [total_row])) for i, c in enumerate(cols)]

    def line(vals):
        return "  ".join(v.ljust(widths[i]) if i == 0 else v.rjust(widths[i]) for i, v in enumerate(vals))

    print(color(line(cols), "1"))
    print("  ".join("-" * w for w in widths))
    for p, r in zip(rows, table):
        _, c = load_level(p["pct"])
        print(color(line(r), c) if p["pct"] is not None and p["pct"] >= 85 else line(r))
    print("  ".join("-" * w for w in widths))
    print(color(line(total_row), "1"))
    print()
    over = [p["name"] for p in rows if p["pct"] is not None and p["pct"] > 100]
    if over:
        print(color("Przeciążeni: " + ", ".join(over), "31"))
    no_cap = [p["name"] for p in rows if p["capacity"] == 0 and p["planned"] > 0 and p["name"] != UNASSIGNED]
    if no_cap:
        print(color("Mają taski, ale zero capacity w sprincie: " + ", ".join(no_cap), "33"))
    if unassigned:
        print(color(f"Nieprzypisane taski: {len(unassigned['tasks'])} ({fmt_h(unassigned['planned'])}h)", "33"))

    # ---------------- HTML
    if a.no_html:
        return
    fname = a.html or "capacity-" + "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in it["name"]) + ".html"
    base = f"https://dev.azure.com/{a.org}/{a.project}/_workitems/edit/"
    with open(fname, "w", encoding="utf-8") as fh:
        fh.write(render_html(it, team, start, finish, len(sprint_days), rows, tot, tot_pct, base))
    print(f"Raport: {os.path.abspath(fname)}")


def render_html(it, team, start, finish, ndays, rows, tot, tot_pct, base):
    e = lambda s: html.escape(str(s))  # noqa: E731
    now = dt.datetime.now().strftime("%d.%m.%Y %H:%M")
    body = []
    for p in rows:
        level, _ = load_level(p["pct"])
        pct = p["pct"]
        bar = min(pct, 150) / 1.5 if pct is not None else 0
        pct_txt = f"{pct}%" if pct is not None else ("-" if p["name"] == UNASSIGNED else "brak capacity")
        tasks = "".join(
            f"<tr><td><a href='{e(base)}{t['id']}'>#{t['id']}</a></td><td>{e(t['title'])}</td>"
            f"<td>{e(t['state'])}</td><td class='n'>{fmt_h(t['planned'])}h</td>"
            f"<td class='n'>{fmt_h(t['remaining'])}h</td></tr>"
            for t in sorted(p["tasks"], key=lambda t: -t["planned"]))
        details = (f"<details><summary>{plural(len(p['tasks']), 'task', 'taski', 'tasków')}"
                   f" &middot; {fmt_h(p['planned'])}h</summary><table class='tasks'>"
                   f"<tr><th>ID</th><th>Task</th><th>Stan</th><th>Plan</th><th>Pozostało</th></tr>"
                   f"{tasks}</table></details>") if p["tasks"] else "<span class='muted'>brak tasków</span>"
        off = (f" <span class='muted'>(urlop: {plural(p['off'], 'dzień', 'dni', 'dni')})</span>"
               if p["off"] else "")
        if p["name"] == UNASSIGNED:
            avail = "<span class='muted'>-</span>"
        elif p["per_day"] == 0:
            avail = "<span class='muted'>nie ustawiono w Capacity</span>"
        else:
            avail = f"{fmt_h(p['per_day'])}h &times; {plural(p['days'], 'dzień', 'dni', 'dni')}{off}"
        body.append(
            f"<tr class='{level}'><td class='who'>{e(p['name'])}</td>"
            f"<td class='n'>{avail}</td>"
            f"<td class='n'>{fmt_h(p['capacity'])}h</td><td class='n'>{fmt_h(p['planned'])}h</td>"
            f"<td class='n'>{fmt_h(p['free'])}h</td>"
            f"<td><div class='bar'><div class='fill' style='width:{bar:.0f}%'></div>"
            f"<div class='mark'></div></div><span class='pct'>{pct_txt}</span></td></tr>"
            f"<tr class='sub'><td></td><td colspan='5'>{details}</td></tr>")
    tot_txt = f"{tot_pct}%" if tot_pct is not None else "-"
    return f"""<!DOCTYPE html>
<html lang="pl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Capacity - {e(it['name'])} - {e(team)}</title>
<style>
body{{font-family:Segoe UI,system-ui,sans-serif;margin:2rem auto;max-width:1100px;padding:0 1rem;color:#1f2328}}
h1{{font-size:1.4rem;margin:0 0 .25rem}} .meta{{color:#59636e;margin-bottom:1.5rem}}
.cards{{display:flex;gap:1rem;flex-wrap:wrap;margin-bottom:1.5rem}}
.card{{border:1px solid #d1d9e0;border-radius:8px;padding:.75rem 1rem;min-width:150px}}
.card b{{display:block;font-size:1.4rem}} .card span{{color:#59636e;font-size:.85rem}}
table{{border-collapse:collapse;width:100%}} th,td{{padding:.45rem .6rem;text-align:left;vertical-align:top}}
th{{border-bottom:2px solid #d1d9e0;font-size:.85rem;color:#59636e}}
tr:not(.sub) td{{border-top:1px solid #eef1f4}} .n{{text-align:right;white-space:nowrap}}
.who{{font-weight:600}} .muted{{color:#8b949e;font-size:.85rem}}
.bar{{position:relative;display:inline-block;width:180px;height:12px;background:#eef1f4;border-radius:6px;vertical-align:middle}}
.fill{{height:100%;border-radius:6px;background:#2da44e}}
.mark{{position:absolute;left:66.7%;top:-3px;bottom:-3px;border-left:2px solid #1f2328}}
.pct{{margin-left:.5rem;font-weight:600}}
.pełne .fill{{background:#d4a72c}} .przeciążenie .fill{{background:#cf222e}} .przeciążenie .pct{{color:#cf222e}}
.brak .fill{{background:#8b949e}}
.sub td{{padding-top:0}} details summary{{cursor:pointer;color:#0969da;font-size:.85rem}}
.tasks{{width:auto;margin:.4rem 0 .6rem;font-size:.85rem}} .tasks td,.tasks th{{padding:.2rem .5rem;border:0}}
tfoot td{{border-top:2px solid #d1d9e0;font-weight:700}}
.legend{{color:#59636e;font-size:.8rem;margin-top:1rem}}
</style></head><body>
<h1>Capacity zespołu {e(team)}</h1>
<div class="meta">{e(it['name'])} &middot; {start:%d.%m.%Y} - {finish:%d.%m.%Y} &middot; {ndays} dni roboczych &middot; stan na {now}</div>
<div class="cards">
<div class="card"><b>{fmt_h(tot['capacity'])}h</b><span>capacity zespołu</span></div>
<div class="card"><b>{fmt_h(tot['planned'])}h</b><span>zaplanowane (Original Estimate)</span></div>
<div class="card"><b>{tot_txt}</b><span>obciążenie</span></div>
<div class="card"><b>{fmt_h(tot['done'])}h / {fmt_h(tot['remaining'])}h</b><span>zrobione / pozostało</span></div>
</div>
<table>
<thead><tr><th>Osoba</th><th class="n">Dostępność</th><th class="n">Capacity</th><th class="n">Zaplanowane</th><th class="n">Wolne</th><th>Obciążenie</th></tr></thead>
<tbody>{''.join(body)}</tbody>
<tfoot><tr><td>Razem</td><td></td><td class="n">{fmt_h(tot['capacity'])}h</td><td class="n">{fmt_h(tot['planned'])}h</td>
<td class="n">{fmt_h(tot['capacity'] - tot['planned'])}h</td><td>{tot_txt}</td></tr></tfoot>
</table>
<p class="legend">Capacity = godziny dziennie &times; dni robocze sprintu bez dni wolnych (osoby i zespołu), z ustawień Capacity w Azure DevOps.
Zaplanowane = Original Estimate tasków w sprincie (gdy brak: pozostało + zrobione). Pionowa kreska na pasku = 100%.
Kolory: zielony &lt; 85%, żółty 85-100%, czerwony &gt; 100%.</p>
</body></html>
"""


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        die("\nPrzerwano (Ctrl+C).")
