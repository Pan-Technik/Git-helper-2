#!/usr/bin/env python3
"""Capacity zespołu w bieżącym sprincie: godziny osób vs zaplanowane Story Points (taski nie są liczone).

    python capacity.py [--no-html] [--html raport.html] [--sp-hours 6]
"""
import argparse
import datetime as dt
import html
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ado_common import (F_EFFORT, F_SP, SP_HOURS, AzError, add_args, area_filter,  # noqa: E402
                        connect, esc, run_script)
from utils import (color, date_range, die, fmt_h, num, pl_date, pl_range, plural,  # noqa: E402
                   print_table, step, to_date)

DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
UNASSIGNED = "(nieprzypisane)"


def try_invoke(ado, area, resource, route):
    try:
        return ado.invoke(area, resource, route) or {}
    except AzError:
        return {}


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


def load_level(pct):
    if pct is None:
        return "brak", "90"
    if pct > 100:
        return "przeciążenie", "31"
    if pct >= 85:
        return "pełne", "33"
    return "ok", "32"


def new_person(name, mail=""):
    return {"name": name, "mail": mail, "per_day": 0.0, "days": 0, "off": 0, "capacity": 0.0,
            "sp": 0.0, "stories": [], "no_sp": 0}


class CapacityError(Exception):
    pass


def compute(ado, team, sp_hours, progress=lambda msg: None):
    route_team = {"project": ado.project, "team": team}

    progress(f"Bieżący sprint zespołu {team}...")
    it = ado.current_iteration(team)
    if not it:
        raise CapacityError(f"Zespół '{team}' nie ma ustawionego bieżącego sprintu.")
    attrs = it.get("attributes") or {}
    if not attrs.get("startDate") or not attrs.get("finishDate"):
        raise CapacityError(f"Sprint {it['name']} nie ma ustawionych dat - nie da się policzyć capacity.")
    start, finish = to_date(attrs["startDate"]), to_date(attrs["finishDate"])

    progress("Dni robocze zespołu...")
    settings = try_invoke(ado, "work", "teamsettings", route_team)
    working = {DAY_NAMES.index(d.lower()) for d in settings.get("workingDays", []) if d.lower() in DAY_NAMES}
    if not working:
        working = {0, 1, 2, 3, 4}

    progress("Dni wolne zespołu...")
    route_it = dict(route_team, iterationId=it["id"])
    team_off = days_off_set(try_invoke(ado, "work", "teamdaysoff", route_it).get("daysOff"))
    sprint_days = [d for d in date_range(start, finish) if d.weekday() in working and d not in team_off]

    progress("Capacity osób...")
    people = {}  # klucz: uniqueName (mail) albo nazwa
    for m in as_list(ado.invoke("work", "capacities", route_it), "teamMembers"):
        who = m.get("teamMember") or {}
        name = who.get("displayName") or who.get("uniqueName") or "?"
        p = people.setdefault((who.get("uniqueName") or name).lower(),
                              new_person(name, (who.get("uniqueName") or "").lower()))
        p["per_day"] = sum(num(x.get("capacityPerDay")) for x in m.get("activities", []))
        off = days_off_set(m.get("daysOff"))
        p["days"] = len([d for d in sprint_days if d not in off])
        p["off"] = len(sprint_days) - p["days"]
        p["capacity"] = p["per_day"] * p["days"]

    progress("Story w sprincie...")
    wiql = ("SELECT [System.Id] FROM workitems "
            "WHERE [System.WorkItemType] IN ('User Story', 'Product Backlog Item') "
            f"AND [System.IterationPath] = '{esc(it['path'])}'{area_filter(ado.team_areas(team))} "
            "AND [System.State] <> 'Removed'")
    ids = [w["id"] for w in ado.wiql(wiql).get("workItems", [])]

    fields = ["System.Id", "System.Title", "System.State", "System.AssignedTo", F_SP, F_EFFORT]
    for item_id, f in ado.batch_all(ids, fields).items():
        who = f.get("System.AssignedTo") or {}
        name = who.get("displayName") or UNASSIGNED
        p = people.setdefault((who.get("uniqueName") or name).lower(),
                              new_person(name, (who.get("uniqueName") or "").lower()))
        raw = f.get(F_SP) if f.get(F_SP) is not None else f.get(F_EFFORT)
        sp = num(raw)
        p["sp"] += sp
        if raw is None:
            p["no_sp"] += 1
        p["stories"].append({"id": item_id, "title": f.get("System.Title", ""),
                             "state": f.get("System.State", ""), "sp": None if raw is None else sp})

    k = sp_hours
    for p in people.values():
        p["planned_h"] = p["sp"] * k
        p["free"] = p["capacity"] - p["planned_h"]
        p["pct"] = round(100 * p["planned_h"] / p["capacity"]) if p["capacity"] > 0 else None
    rows = sorted(people.values(), key=lambda p: (p["name"] == UNASSIGNED, p["pct"] is None,
                                                  -(p["pct"] or 0), p["name"].lower()))
    tot_cap = sum(p["capacity"] for p in rows)
    tot_sp = sum(p["sp"] for p in rows)
    tot_pct = round(100 * tot_sp * k / tot_cap) if tot_cap else None
    n_stories = sum(len(p["stories"]) for p in rows)
    n_no_sp = sum(p["no_sp"] for p in rows)
    conv = f"1 SP = {fmt_h(k)}h"

    summary = {"cap": tot_cap, "sp": tot_sp, "pct": tot_pct, "stories": n_stories, "no_sp": n_no_sp,
               "k": k, "conv": conv}
    return {"iteration": it, "team": team, "start": start, "finish": finish, "ndays": len(sprint_days),
            "rows": rows, "summary": summary}


def report_filename(report):
    name = report["iteration"]["name"]
    return "capacity-" + "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in name) + ".html"


def main():
    parser = argparse.ArgumentParser(description="Capacity zespołu w bieżącym sprincie (Story Points vs godziny)")
    add_args(parser)
    parser.add_argument("--sp-hours", type=float, default=SP_HOURS, help="ile godzin to 1 SP (albo ADO_SP_HOURS)")
    parser.add_argument("--html", help="nazwa pliku raportu (domyślnie capacity-<sprint>.html)")
    parser.add_argument("--no-html", action="store_true", help="nie twórz raportu HTML")
    args = parser.parse_args()
    if args.sp_hours <= 0:
        die("--sp-hours / ADO_SP_HOURS musi być większe od zera.")

    ado = connect(args)
    try:
        report = compute(ado, args.team, args.sp_hours, progress=step)
    except CapacityError as e:
        die(str(e))
    rows, s = report["rows"], report["summary"]

    print()
    print(color(f"Capacity: {report['iteration']['name']}  ({report['start']:%d.%m} - {report['finish']:%d.%m}, "
                f"{report['ndays']} dni roboczych)   Zespół: {args.team}   ({s['conv']})", "36"))
    print()
    pct = lambda v: f"{v}%" if v is not None else "-"  # noqa: E731
    table = [[p["name"], fmt_h(p["per_day"]), str(p["days"]), fmt_h(p["capacity"]) + "h", str(len(p["stories"])),
              fmt_h(p["sp"]), fmt_h(p["free"]) + "h", pct(p["pct"])] for p in rows]
    total = ["RAZEM", "", "", fmt_h(s["cap"]) + "h", str(s["stories"]), fmt_h(s["sp"]),
             fmt_h(s["cap"] - s["sp"] * s["k"]) + "h", pct(s["pct"])]
    colors = [load_level(p["pct"])[1] if p["pct"] is not None and p["pct"] >= 85 else None for p in rows]
    print_table(["Osoba", "h/dzień", "Dni", "Capacity", "Story", "SP", "Wolne", "Obciążenie"], table,
                right=set(range(1, 8)), total=total, row_colors=colors)
    print()

    over = [p["name"] for p in rows if p["pct"] is not None and p["pct"] > 100]
    if over:
        print(color("Przeciążeni: " + ", ".join(over), "31"))
    no_cap = [p["name"] for p in rows if p["capacity"] == 0 and p["stories"] and p["name"] != UNASSIGNED]
    if no_cap:
        print(color("Mają story, ale zero capacity w sprincie: " + ", ".join(no_cap), "33"))
    unassigned = next((p for p in rows if p["name"] == UNASSIGNED), None)
    if unassigned:
        print(color(f"Nieprzypisane story: {len(unassigned['stories'])} ({fmt_h(unassigned['sp'])} SP)", "33"))
    if s["no_sp"]:
        print(color(f"Story bez Story Points: {s['no_sp']} (liczone jako 0)", "33"))

    if args.no_html:
        return
    fname = args.html or report_filename(report)
    with open(fname, "w", encoding="utf-8") as fh:
        fh.write(render_html(report, f"https://dev.azure.com/{args.org}/{args.project}/_workitems/edit/"))
    print(f"Raport: {os.path.abspath(fname)}")


def hours_pl(h):
    if h == int(h):
        return plural(int(h), "godzinę", "godziny", "godzin")
    return f"{fmt_h(h)} godziny"


def render_html(report, base):
    it, team, start, finish = report["iteration"], report["team"], report["start"], report["finish"]
    ndays, rows, s = report["ndays"], report["rows"], report["summary"]
    e = lambda x: html.escape(str(x))  # noqa: E731
    k = s["k"]
    now = dt.datetime.now()
    people = [p for p in rows if p["name"] != UNASSIGNED and p["capacity"] > 0]
    no_cap = [p for p in rows if p["name"] != UNASSIGNED and p["capacity"] == 0]
    unassigned = next((p for p in rows if p["name"] == UNASSIGNED), None)
    pct = s["pct"]

    # nagłówek: jedno zdanie, które odpowiada na pytanie
    if pct is None:
        headline = f"{e(it['name'])}: brak ustawionego capacity"
    elif pct > 100:
        headline = f"{e(it['name'])}: zespół zaplanowany ponad capacity ({pct}%)"
    else:
        headline = f"{e(it['name'])}: zespół zaplanowany na {pct}%"

    lead = (f"Sprint zespołu {e(team)} trwa {pl_range(start, finish)}, to {plural(ndays, 'dzień roboczy', 'dni robocze', 'dni roboczych')}. "
            f"Zespół ma w tym czasie {hours_pl(s['cap'])}. ")
    if pct is not None:
        lead += (f"Zaplanowaliśmy {fmt_h(s['sp'])} SP w {plural(s['stories'], 'story', 'story', 'story')}, "
                 f"czyli {pct}% dostępnego czasu (liczymy 1 SP = {fmt_h(k)} h).")

    # do uwagi: konkretne fakty, od najważniejszych
    notes = []
    for p in people:
        if p["pct"] > 100:
            notes.append(f"<b>{e(p['name'])}</b> ma {fmt_h(p['sp'])} SP przy {fmt_h(p['capacity'])} h capacity, "
                         f"czyli o {fmt_h(-p['free'])} h więcej, niż ma czasu.")
    for p in people:
        if 85 <= p["pct"] <= 100:
            notes.append(f"{e(p['name'])} jest na {p['pct']}%, praktycznie bez zapasu.")
    if any(p["pct"] > 100 for p in people):
        spare = sorted((p for p in people if p["free"] > 0), key=lambda p: -p["free"])[:2]
        if spare:
            notes.append("Najwięcej wolnego czasu: " + ", ".join(
                f"{e(p['name'])} ({fmt_h(p['free'])} h)" for p in spare) + ".")
    for p in no_cap:
        if p["stories"]:
            notes.append(f"{e(p['name'])} ma w sprincie {plural(len(p['stories']), 'story', 'story', 'story')}, "
                         f"ale nie ma ustawionego capacity.")
    if unassigned and unassigned["stories"]:
        ids = ", ".join(f"<a href='{e(base)}{st['id']}'>#{st['id']}</a>" for st in unassigned["stories"])
        notes.append(f"Bez przypisanej osoby: {ids} ({fmt_h(unassigned['sp'])} SP).")
    no_sp = [st for p in rows for st in p["stories"] if st["sp"] is None]
    if no_sp:
        ids = ", ".join(f"<a href='{e(base)}{st['id']}'>#{st['id']}</a>" for st in no_sp)
        notes.append(f"Bez Story Points: {ids}. W wyliczeniach liczę je jako 0.")
    notes_html = ("<ul class='notes'>" + "".join(f"<li>{n}</li>" for n in notes) + "</ul>") if notes \
        else "<p>Nic nie wymaga uwagi.</p>"

    # tabela z jedną linią 100% przez wszystkie wiersze
    max_pct = max([p["pct"] for p in people] + [100])
    scale = min(max(150, -(-max_pct // 50) * 50), 300)
    mark = 100 / scale * 100
    trs = []
    for p in sorted(people, key=lambda p: -p["pct"]):
        under = min(p["pct"], 100) / scale * 100
        over = max(min(p["pct"], scale) - 100, 0) / scale * 100
        avail = f"{fmt_h(p['per_day'])} h &times; {plural(p['days'], 'dzień', 'dni', 'dni')}"
        if p["off"]:
            avail += f"<span class='off'>urlop {plural(p['off'], 'dzień', 'dni', 'dni')}</span>"
        cls = " class='over'" if p["pct"] > 100 else ""
        trs.append(
            f"<tr{cls}><th scope='row'>{e(p['name'])}</th><td class='avail'>{avail}</td>"
            f"<td class='num'>{fmt_h(p['capacity'])} h</td><td class='num'>{fmt_h(p['sp'])}</td>"
            f"<td class='load'><span class='bar'><i class='u' style='width:{under:.1f}%'></i>"
            f"<i class='o' style='left:{mark:.1f}%;width:{over:.1f}%'></i></span>"
            f"<span class='pct'>{p['pct']}%</span></td></tr>")
    if no_cap:
        names = ", ".join(e(p["name"]) for p in no_cap)
        missing = f"<p class='small'>Bez ustawionego capacity w tym sprincie: {names}.</p>"
    else:
        missing = ""

    # lista story po osobach
    groups = []
    for p in sorted(rows, key=lambda p: (p["name"] == UNASSIGNED, p["name"].lower())):
        if not p["stories"]:
            continue
        items = "".join(
            f"<tr><td class='id'><a href='{e(base)}{st['id']}'>#{st['id']}</a></td><td>{e(st['title'])}</td>"
            f"<td class='state'>{e(st['state'])}</td>"
            f"<td class='num'>{fmt_h(st['sp']) if st['sp'] is not None else '<span class=warn>brak</span>'}</td></tr>"
            for st in sorted(p["stories"], key=lambda st: -(st["sp"] or 0)))
        groups.append(f"<tbody><tr class='who'><th colspan='4'>{e(p['name'])} "
                      f"<span>{fmt_h(p['sp'])} SP</span></th></tr>{items}</tbody>")

    return f"""<!DOCTYPE html>
<html lang="pl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(it['name'])} - capacity zespołu {e(team)}</title>
<style>
:root{{--ink:#1d2433;--soft:#5b6475;--rule:#d9dde3;--fill:#4a6fa5;--over:#b42318;--track:#eef1f5}}
*{{box-sizing:border-box}}
body{{margin:0;background:#fff;color:var(--ink);font:16px/1.6 Georgia,Cambria,"Times New Roman",serif}}
main{{max-width:46rem;margin:3rem auto 4rem;padding:0 1.25rem}}
h1{{font-size:1.75rem;line-height:1.25;font-weight:normal;margin:0 0 1rem}}
h2{{font:600 1rem/1.4 "Segoe UI",system-ui,sans-serif;margin:2.5rem 0 .75rem}}
p{{margin:0 0 1rem}} a{{color:var(--fill)}} b{{font-weight:bold}}
.notes{{margin:0;padding-left:1.2rem}} .notes li{{margin:.35rem 0}}
.warn{{color:var(--over)}}
table{{width:100%;border-collapse:collapse;font:14px/1.4 "Segoe UI",system-ui,sans-serif;font-variant-numeric:tabular-nums}}
thead th{{text-align:left;font-weight:600;color:var(--soft);padding:0 .5rem .5rem;border-bottom:1px solid var(--ink)}}
tbody th,tbody td{{padding:.55rem .5rem;text-align:left;vertical-align:middle}}
tbody th{{font-weight:600}}
.num{{text-align:right!important;white-space:nowrap}}
.avail{{color:var(--soft);white-space:nowrap}} .off{{display:block;font-size:12px}}
.capacity tfoot td{{border-top:1px solid var(--ink);padding:.55rem .5rem;font-weight:600}}
.load{{width:15rem;position:relative}}
.load::before{{content:"";position:absolute;left:calc(.5rem + (100% - 4.2rem) * {mark / 100:.4f});top:0;bottom:0;border-left:1px dashed var(--ink)}}
thead .load::before{{display:none}}
.bar{{position:relative;display:inline-block;width:calc(100% - 3.7rem);height:.6rem;background:var(--track);vertical-align:middle}}
.bar i{{position:absolute;top:0;bottom:0;left:0}} .bar .u{{background:var(--fill)}} .bar .o{{background:var(--over)}}
.pct{{display:inline-block;width:3.2rem;text-align:right}}
tr.over th,tr.over .pct{{color:var(--over)}}
.mark-label{{position:absolute;left:calc(.5rem + (100% - 4.2rem) * {mark / 100:.4f});transform:translateX(-50%);font-weight:normal}}
.small{{font:13px/1.5 "Segoe UI",system-ui,sans-serif;color:var(--soft);margin-top:.75rem}}
.stories tr.who th{{padding:1.25rem .5rem .35rem;border-bottom:1px solid var(--rule);font-size:14px}}
.stories tr.who span{{font-weight:normal;color:var(--soft);margin-left:.5rem}}
.stories td{{padding:.3rem .5rem;border-bottom:1px solid var(--track)}}
.stories .id{{width:5rem}} .stories .state{{color:var(--soft);width:6rem}}
footer{{margin-top:3rem;font:13px/1.5 "Segoe UI",system-ui,sans-serif;color:var(--soft)}}
@media (max-width:40rem){{.avail{{display:none}} .load{{width:9rem}}}}
@media print{{main{{margin:0;max-width:none}} a{{color:inherit;text-decoration:none}}
  .bar,.bar i{{-webkit-print-color-adjust:exact;print-color-adjust:exact}} .stories{{break-before:page}}}}
</style></head><body><main>
<h1>{headline}</h1>
<p>{lead}</p>
<h2>Do uwagi</h2>
{notes_html}
<h2>Obciążenie osób</h2>
<table class="capacity">
<thead><tr><th>Osoba</th><th>Dostępność</th><th class="num">Capacity</th><th class="num">SP</th>
<th class="load">Obciążenie<span class="mark-label">100%</span></th></tr></thead>
<tbody>{''.join(trs)}</tbody>
<tfoot><tr><td>Zespół</td><td></td><td class="num">{fmt_h(s['cap'])} h</td><td class="num">{fmt_h(s['sp'])}</td>
<td>{f"{pct}%" if pct is not None else "-"}</td></tr></tfoot>
</table>
{missing}
<h2>Story w sprincie</h2>
<table class="stories">{''.join(groups) or "<tbody><tr><td>Brak story w sprincie.</td></tr></tbody>"}</table>
<footer>
<p>Capacity to godziny dziennie z ustawień Capacity w Azure DevOps razy dni robocze sprintu, bez urlopów i dni wolnych zespołu.
Zaplanowane to suma Story Points story przypisanych do osoby. Taski nie są liczone.</p>
<p>Stan z {pl_date(now.date())}, godz. {now:%H:%M}.</p>
</footer>
</main></body></html>
"""


if __name__ == "__main__":
    run_script(main)
