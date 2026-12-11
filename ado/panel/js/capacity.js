"use strict";

// Zakładka Capacity: tabela obciążenia zespołu i raport HTML dla managera.

async function loadCapacity(fresh) {
  $("capLead").textContent = "Liczę capacity…";
  try {
    app.capacity = await api("GET", "/api/capacity" + (fresh ? "?fresh=1" : ""));
    renderCapacity();
  } catch (e) {
    $("capLead").textContent = "Nie udało się policzyć capacity: " + e.message;
  }
}

function renderCapacity() {
  const capacity = app.capacity;
  const summary = capacity.summary;
  const pct = summary.pct === null ? "-" : summary.pct + "%";

  $("capLead").textContent = `${capacity.iteration.name}: zespół ma ${fmt(summary.cap)} h, `
    + `zaplanowane ${fmt(summary.sp)} SP w ${plural(summary.stories, "story", "story", "story")}, `
    + `czyli ${pct} (${summary.conv}).`;

  const people = capacity.rows.filter((person) => person.name !== "(nieprzypisane)");
  const planned = people.filter((person) => person.capacity > 0).sort((a, b) => b.pct - a.pct);
  const missing = people.filter((person) => person.capacity === 0).map((person) => person.name);

  const box = $("capTable");
  box.textContent = "";
  box.append(capacityTable(planned, summary, pct));
  if (missing.length) {
    box.append(el("p", {class: "notice"}, "Bez ustawionego capacity: " + missing.join(", ") + "."));
  }
}

function capacityTable(people, summary, pct) {
  // skala paska od 150% do 300%, żeby kreska 100% nie stała na samym brzegu
  const highest = Math.max(100, ...people.map((person) => person.pct));
  const scale = Math.min(Math.max(150, Math.ceil(highest / 50) * 50), 300);

  const head = el("tr", {},
    el("th", {}, "Osoba"),
    el("th", {class: "num avail"}, "Dostępność"),
    el("th", {class: "num"}, "Capacity"),
    el("th", {class: "num"}, "SP"),
    el("th", {}, "Obciążenie (kreska = 100%)"));

  const foot = el("tr", {},
    el("td", {}, "Zespół"),
    el("td", {class: "avail"}),
    el("td", {class: "num"}, fmt(summary.cap) + " h"),
    el("td", {class: "num"}, fmt(summary.sp)),
    el("td", {}, pct));

  return el("table", {class: "cap"},
    el("thead", {}, head),
    el("tbody", {}, people.map((person) => capacityRow(person, scale))),
    el("tfoot", {}, foot));
}

function capacityRow(person, scale) {
  const mark = 100 / scale;
  const under = Math.min(person.pct, 100) / scale * 100;
  const over = Math.max(Math.min(person.pct, scale) - 100, 0) / scale * 100;
  const isMe = Boolean(app.me) && person.mail === app.me.toLowerCase();

  let rowClass = "";
  if (person.pct > 100) rowClass += "over ";
  if (isMe) rowClass += "me";

  const bar = el("span", {class: "cbar"},
    el("i", {class: "u", style: `width:${under}%`}),
    el("i", {class: "o", style: `left:${mark * 100}%;width:${over}%`}));

  return el("tr", {class: rowClass.trim(), title: isMe ? "To ty" : null},
    el("td", {}, person.name),
    el("td", {class: "num avail"}, `${fmt(person.per_day)} h × ${plural(person.days, "dzień", "dni", "dni")}`),
    el("td", {class: "num"}, fmt(person.capacity) + " h"),
    el("td", {class: "num"}, fmt(person.sp)),
    el("td", {class: "load", style: `--mark:${mark}`}, bar, el("span", {class: "pct"}, person.pct + "%")));
}

async function makeReport() {
  // okno otwieramy od razu, bo po await przeglądarka potraktuje je jak popup
  const win = window.open("about:blank", "_blank");
  $("reportMsg").textContent = "Generuję raport…";

  try {
    const report = await api("POST", "/api/capacity/report");
    if (win) {
      win.location = report.url;
    } else {
      window.open(report.url, "_blank");
    }
    $("reportMsg").textContent = "Raport zapisany: " + report.path;
    loadCapacity(false);
  } catch (e) {
    if (win) {
      win.close();
    }
    $("reportMsg").textContent = "Nie udało się wygenerować raportu: " + e.message;
  }
}
