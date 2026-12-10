#!/usr/bin/env python3
"""
Capacity zespołu w bieżącym sprincie: dostępne godziny każdej osoby vs zaplanowane Story Points.

Capacity    = godziny dziennie (ustawienia Capacity sprintu w Azure DevOps)
              x dni robocze sprintu - urlopy osoby - dni wolne zespołu.
Zaplanowane = suma Story Points story przypisanych do osoby w sprincie.
Obciążenie  = SP x ADO_SP_HOURS / capacity  (ADO_SP_HOURS = ile godzin to 1 SP, domyślnie 1).
Taski nie są liczone.

Konfiguracja: plik .env (patrz .env.example), zmienne środowiskowe albo --org / --project / --team.
Korzysta z tego samego logowania co sprint_stories.py (az login, bez PAT).

Użycie:
    python capacity.py                    # tabela w terminalu + raport HTML
    python capacity.py --no-html          # tylko terminal
    python capacity.py --html raport.html # własna nazwa pliku
    python capacity.py --sp-hours 6       # 1 SP = 6h (zamiast ADO_SP_HOURS)
"""
import argparse
import datetime as dt
import html
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ado_common import (ORG, PROJECT, TEAM, SP_HOURS, F_SP, F_EFFORT,  # noqa: E402
                        Ado, AzError, color, die, esc, num, fmt_h, plural, step)

DAY_NAMES = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
UNASSIGNED = "(nieprzypisane)"





def try_invoke(ado, area, resource, route):
    """Dla danych opcjonalnych (dni robocze, dni wolne): przy błędzie pusty wynik."""
    try:
        return ado.invoke(area, resource, route) or {}
    except AzError:
        return {}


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
    """Capacity zespołu w bieżącym sprincie: godziny osób vs Story Points (taski nie są liczone)."""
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
    tfv = ado.team_areas(team)
    conds = []
    for v in tfv.get("values", []):
        op = "UNDER" if v.get("includeChildren") else "="
        conds.append(f"[System.AreaPath] {op} '{esc(v['value'])}'")
    area_filter = f" AND ({' OR '.join(conds)})" if conds else ""
    wiql = (f"SELECT [System.Id] FROM workitems "
            f"WHERE [System.WorkItemType] IN ('User Story', 'Product Backlog Item') "
            f"AND [System.IterationPath] = '{esc(it['path'])}'{area_filter} AND [System.State] <> 'Removed'")
    ids = [w["id"] for w in ado.wiql(wiql).get("workItems", [])]

    fields = ["System.Id", "System.Title", "System.State", "System.AssignedTo", F_SP, F_EFFORT]
    for i in range(0, len(ids), 200):
        for w in ado.batch(ids[i:i + 200], fields)["value"]:
            f = w["fields"]
            who = f.get("System.AssignedTo") or {}
            name = who.get("displayName") or UNASSIGNED
            p = people.setdefault((who.get("uniqueName") or name).lower(),
                                  new_person(name, (who.get("uniqueName") or "").lower()))
            raw = f.get(F_SP) if f.get(F_SP) is not None else f.get(F_EFFORT)
            sp = num(raw)
            p["sp"] += sp
            if raw is None:
                p["no_sp"] += 1
            p["stories"].append({"id": w["id"], "title": f.get("System.Title", ""),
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
    ap = argparse.ArgumentParser(description="Capacity zespołu w bieżącym sprincie (Story Points vs godziny)")
    ap.add_argument("--org", default=ORG)
    ap.add_argument("--project", default=PROJECT)
    ap.add_argument("--team", default=TEAM, help="nazwa zespołu jak w Boards > Sprints (albo ADO_TEAM)")
    ap.add_argument("--sp-hours", type=float, default=SP_HOURS,
                    help="ile godzin to 1 SP (albo ADO_SP_HOURS, domyślnie 1)")
    ap.add_argument("--html", help="nazwa pliku raportu (domyślnie capacity-<sprint>.html)")
    ap.add_argument("--no-html", action="store_true", help="nie twórz raportu HTML")
    ap.add_argument("--verbose", action="store_true", help="pokaż wywoływane komendy az")
    a = ap.parse_args()
    if not a.org or not a.project:
        die("Ustaw ADO_ORG i ADO_PROJECT w pliku .env (wzór: .env.example) albo podaj --org i --project.")
    if not a.team:
        die('Podaj zespół: ADO_TEAM="Nazwa" w pliku .env albo --team "Nazwa"')
    if a.sp_hours <= 0:
        die("--sp-hours / ADO_SP_HOURS musi być większe od zera.")

    ado = Ado(a.org, a.project, verbose=a.verbose)
    ado.ensure_login()
    try:
        report = compute(ado, a.team, a.sp_hours, progress=step)
    except CapacityError as e:
        die(str(e))
    it, team, start, finish = report["iteration"], report["team"], report["start"], report["finish"]
    rows, s_ = report["rows"], report["summary"]
    k, conv = s_["k"], s_["conv"]
    tot_cap, tot_sp, tot_pct = s_["cap"], s_["sp"], s_["pct"]
    n_stories, n_no_sp = s_["stories"], s_["no_sp"]
    sprint_days = range(report["ndays"])

    # ---------------- terminal
    print()
    print(color(f"Capacity: {it['name']}  ({start:%d.%m} - {finish:%d.%m}, {len(sprint_days)} dni roboczych)"
                f"   Zespół: {team}   ({conv})", "36"))
    print()
    cols = ["Osoba", "h/dzień", "Dni", "Capacity", "Story", "SP", "Wolne", "Obciążenie"]
    table = [[p["name"], fmt_h(p["per_day"]), str(p["days"]), fmt_h(p["capacity"]) + "h", str(len(p["stories"])),
              fmt_h(p["sp"]), fmt_h(p["free"]) + "h", f"{p['pct']}%" if p["pct"] is not None else "-"]
             for p in rows]
    total_row = ["RAZEM", "", "", fmt_h(tot_cap) + "h", str(n_stories), fmt_h(tot_sp),
                 fmt_h(tot_cap - tot_sp * k) + "h", f"{tot_pct}%" if tot_pct is not None else "-"]
    widths = [max(len(c), *(len(r[i]) for r in table + [total_row])) for i, c in enumerate(cols)]

    def line(vals):
        return "  ".join(v.ljust(widths[i]) if i == 0 else v.rjust(widths[i]) for i, v in enumerate(vals))

    print(color(line(cols), "1"))
    print("  ".join("-" * w for w in widths))
    for p, r in zip(rows, table):
        print(color(line(r), load_level(p["pct"])[1]) if p["pct"] is not None and p["pct"] >= 85 else line(r))
    print("  ".join("-" * w for w in widths))
    print(color(line(total_row), "1"))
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
    if n_no_sp:
        print(color(f"Story bez Story Points: {n_no_sp} (liczone jako 0)", "33"))

    # ---------------- HTML
    if a.no_html:
        return
    fname = a.html or report_filename(report)
    base = f"https://dev.azure.com/{a.org}/{a.project}/_workitems/edit/"
    with open(fname, "w", encoding="utf-8") as fh:
        fh.write(render_html(report, base))
    print(f"Raport: {os.path.abspath(fname)}")


MONTHS = ["stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca", "lipca", "sierpnia",
          "września", "października", "listopada", "grudnia"]


def pl_date(d):
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def pl_range(a, b):
    if a.year == b.year and a.month == b.month:
        return f"{a.day}-{b.day} {MONTHS[b.month - 1]} {b.year}"
    if a.year == b.year:
        return f"{a.day} {MONTHS[a.month - 1]} - {b.day} {MONTHS[b.month - 1]} {b.year}"
    return f"{pl_date(a)} - {pl_date(b)}"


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
    try:
        main()
    except AzError as e:
        die(f"Błąd az:\n{e.message[:800]}\nJeśli to problem z logowaniem: az login --allow-no-subscriptions")
    except KeyboardInterrupt:
        die("\nPrzerwano (Ctrl+C).")
