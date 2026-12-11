"use strict";

// Lista story i tasków w zakładce "Mój sprint".

function renderHeader() {
  const sprint = app.data.sprint;
  $("sprintName").textContent = sprint.name || "Brak sprintu";
  document.title = (sprint.name || "Panel") + " - panel sprintu";

  if (!sprint.start) {
    $("sprintMeta").textContent = "";
    return;
  }
  const left = sprint.days_left === 0
    ? "ostatni dzień minął"
    : "zostało " + plural(sprint.days_left, "dzień roboczy", "dni robocze", "dni roboczych");
  $("sprintMeta").textContent = `${plDate(sprint.start)} - ${plDate(sprint.finish)}, ${left}`;
}

// Nie przerysowujemy listy, kiedy ktoś w niej coś wpisuje - zrobimy to po wyjściu z pola.
// Puste pole "Nowy task" nie blokuje, bo inaczej lista stałaby w miejscu przy dodawaniu tasków.
function editingInList() {
  const active = document.activeElement;
  if (!active || !$("stories").contains(active) || active.tagName !== "INPUT" || active.type !== "text") {
    return false;
  }
  return !(active.closest(".addtask") && active.value === "");
}

function renderLaterIfNeeded() {
  if (app.renderLater) {
    setTimeout(renderStories, 0);
  }
}

function renderStories() {
  if (!app.data) {
    return;
  }
  if (editingInList()) {
    app.renderLater = true;
    return;
  }
  app.renderLater = false;

  const box = $("stories");
  const focused = document.activeElement;
  const addTaskLabel = box.contains(focused) && focused.closest(".addtask") ? focused.getAttribute("aria-label") : null;
  box.textContent = "";

  if (!app.data.stories.length) {
    const text = app.mine
      ? "Nie masz w tym sprincie żadnych story ani tasków. Dodaj story albo przełącz na cały zespół."
      : "W tym sprincie nie ma jeszcze story.";
    box.append(el("p", {class: "empty"}, text));
    return;
  }

  const ops = opsByItem();
  for (const story of app.data.stories) {
    box.append(storyBlock(story, ops));
  }
  if (addTaskLabel) {
    focusAddTask(addTaskLabel);
  }
}

function opsByItem() {
  const ops = new Map();
  for (const op of app.ops) {
    ops.set(String(op.item_id), op);
  }
  return ops;
}

function statusDot(item, ops) {
  const op = ops.get(String(item.id));

  if (op && op.status === "error") {
    return dot("err", "Nie zapisało się: " + op.error, "błąd zapisu");
  }
  if (op && op.status === "running") {
    return dot("run", "Zapisuję", "zapisuję");
  }
  if (item.pending.length || item.temp || (op && op.status === "pending")) {
    return dot("wait", "Czeka na zapis", "czeka na zapis");
  }
  return el("span", {class: "dot"});
}

function dot(kind, title, label) {
  return el("span", {class: "dot " + kind, title, role: "img", "aria-label": label});
}

// ---- story

function storyBlock(story, ops) {
  const block = el("div", {class: "story"}, storyRow(story, ops));
  if (!app.collapsed.has(String(story.id))) {
    block.append(taskList(story, ops));
  }
  return block;
}

function storyRow(story, ops) {
  return el("div", {class: "srow"},
    toggleButton(story),
    storyTitle(story),
    spInput(story),
    columnSelect(story),
    stateSelect(story, "User Story"),
    progressBar(story),
    statusDot(story, ops));
}

function toggleButton(story) {
  const key = String(story.id);
  const open = !app.collapsed.has(key);

  const toggle = () => {
    if (open) {
      app.collapsed.add(key);
    } else {
      app.collapsed.delete(key);
    }
    renderStories();
  };

  return el("button", {type: "button", class: "toggle", "aria-expanded": open,
                       "aria-label": open ? "Zwiń" : "Rozwiń", onclick: toggle},
    open ? "▾" : "▸");
}

function storyTitle(story) {
  const saved = typeof story.id === "number";
  const edit = el("button", {type: "button", title: "Edytuj story", onclick: () => openStory(story)}, story.title);
  const clone = el("button", {type: "button", class: "clonebtn", title: "Sklonuj do następnego sprintu",
                              onclick: () => openStory(story, true)}, "Sklonuj");

  return el("div", {class: "stitle"},
    saved ? idLink(story.id) : el("span", {class: "id"}, "nowa"),
    edit,
    otherPerson(story),
    saved ? clone : null);
}

function idLink(id) {
  const url = itemUrl(id);
  if (!url) {
    return el("span", {class: "id"}, "#" + id);
  }
  return el("a", {class: "id", href: url, target: "_blank", rel: "noopener"}, "#" + id);
}

function otherPerson(item) {
  if (!item.assigned || item.assigned_me) {
    return null;
  }
  return el("span", {class: "who"}, item.assigned);
}

function spText(story) {
  return story.sp === null || story.sp === undefined ? "" : fmt(story.sp);
}

function spInput(story) {
  const input = el("input", {type: "text", inputmode: "decimal", class: "spin", value: spText(story),
                             placeholder: "-", "aria-label": "Story Points: " + story.title});

  input.addEventListener("keydown", (e) => blurOnEnter(e, spText(story)));
  input.addEventListener("blur", () => {
    if (input.value.trim() === "") {
      return;
    }
    const value = readNumber(input, "Wpisz liczbę");
    if (value === null) {
      return;
    }
    if (value !== Number(story.sp)) {
      change(story, {[FIELD.sp]: value});
    }
    renderLaterIfNeeded();
  });

  return el("span", {class: "sp"}, input, " SP");
}

function columnSelect(story) {
  const board = app.data.board;
  if (!board) {
    return el("span");
  }

  const names = board.columns.map((column) => column.name);
  if (story.column && !names.includes(story.column)) {
    names.unshift(story.column);
  }

  // kolumna na tablicy ustawia też stan story
  const onChange = (e) => {
    const column = board.columns.find((c) => c.name === e.target.value);
    change(story, {[board.field]: column.name, [FIELD.state]: column.state});
  };

  return el("select", {class: "state column", "aria-label": "Kolumna", title: "Kolumna na tablicy", onchange: onChange},
    names.map((name) => el("option", {value: name, selected: name === story.column}, name)));
}

function stateSelect(item, type) {
  const states = (app.data.states[type] || []).slice();
  if (item.state && !states.includes(item.state)) {
    states.unshift(item.state);
  }

  // tak samo jak Azure: zmiana stanu story przesuwa ją do pasującej kolumny
  const onChange = (e) => {
    const fields = {[FIELD.state]: e.target.value};
    const board = app.data.board;
    const column = board && type !== "Task" ? board.columns.find((c) => c.state === e.target.value) : null;
    if (column) {
      fields[board.field] = column.name;
    }
    change(item, fields);
  };

  return el("select", {class: "state", "aria-label": "Stan", title: "Stan", onchange: onChange},
    states.map((name) => el("option", {value: name, selected: name === item.state}, name)));
}

function progressBar(story) {
  const plan = story.progress.plan_h;
  const done = story.progress.done_h;
  const width = plan ? Math.min(done / plan, 1) * 100 : 0;
  const barClass = plan && done > plan ? "pbar over" : "pbar";

  return el("div", {class: "prog", title: "Zrobione godziny tasków / SP"},
    `${fmt(done)} / ${fmt(plan)} h`,
    el("span", {class: barClass}, el("i", {style: `width:${width.toFixed(0)}%`})));
}

// ---- taski

function taskList(story, ops) {
  const list = el("div", {class: "tasks"}, story.tasks.map((task) => taskRow(task, ops)));

  const input = el("input", {type: "text", placeholder: "Nowy task - wpisz tytuł i Enter",
                             "aria-label": "Nowy task w story " + story.title});
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && input.value.trim()) {
      addTask(story, input);
    }
  });

  list.append(el("div", {class: "addtask"}, input));
  return list;
}

function taskRow(task, ops) {
  const closed = CLOSED_STATES.includes(task.state);
  let rowClass = "trow";
  if (task.assigned_me) rowClass += " mine-task";
  if (closed) rowClass += " closed";

  const check = el("input", {type: "checkbox", class: "check", checked: closed, "aria-label": "Zamknięty: " + task.title});
  check.addEventListener("change", () => {
    change(task, {[FIELD.state]: check.checked ? closeState() : reopenState()});
  });

  return el("div", {class: rowClass},
    check,
    el("div", {class: "ttitle", title: task.title},
      typeof task.id === "number" ? idLink(task.id) : null,
      task.title,
      otherPerson(task)),
    stateSelect(task, "Task"),
    hoursCell(task),
    statusDot(task, ops));
}

function hoursCell(task) {
  const input = el("input", {type: "text", inputmode: "decimal", value: fmt(task.done),
                             "aria-label": "Zrobione godziny: " + task.title});

  input.addEventListener("keydown", (e) => blurOnEnter(e, fmt(task.done)));
  input.addEventListener("blur", () => {
    const value = readNumber(input, "Wpisz liczbę godzin, np. 2 albo 1,5");
    if (value === null) {
      return;
    }
    if (value !== Number(task.done)) {
      change(task, {[FIELD.done]: value});
    }
    renderLaterIfNeeded();
  });

  return el("div", {class: "done"},
    input,
    el("span", {}, "h"),
    plusButton(task, 0.5, "+0,5", "Dodaj pół godziny"),
    plusButton(task, 1, "+1", "Dodaj godzinę"));
}

function plusButton(task, hours, label, title) {
  return el("button", {type: "button", class: "plus", title, onclick: () => addHours(task, hours)}, label);
}

function addHours(task, hours) {
  const total = Math.round((Number(task.done) + hours) * 100) / 100;
  change(task, {[FIELD.done]: total});
}

function closeState() {
  const states = app.data.states.Task || [];
  if (states.includes("Closed")) return "Closed";
  if (states.includes("Done")) return "Done";
  return "Closed";
}

function reopenState() {
  const states = app.data.states.Task || [];
  if (states.includes("Active")) return "Active";
  return states.find((name) => !CLOSED_STATES.includes(name)) || "New";
}

// ---- pola liczbowe

function blurOnEnter(e, originalValue) {
  if (e.key === "Enter") {
    e.target.blur();
  }
  if (e.key === "Escape") {
    e.target.value = originalValue;
    e.target.removeAttribute("aria-invalid");
    e.target.blur();
  }
}

function readNumber(input, hint) {
  const value = parseHours(input.value);
  if (value === null) {
    input.setAttribute("aria-invalid", "true");
    input.title = hint;
    return null;
  }
  input.removeAttribute("aria-invalid");
  input.title = "";
  return value;
}

// ---- zapis

// zmiana jest widoczna od razu na liście, a zapis do Azure idzie w tle przez kolejkę panelu
async function change(item, fields) {
  applyLocally(item, fields);
  if (!editingInList()) {
    renderStories();
  }

  try {
    await api("POST", "/api/items/" + item.id, {fields});
    poll();
  } catch (e) {
    notice("Nie przyjęto zmiany: " + e.message, true);
    loadState();
  }
}

function applyLocally(item, fields) {
  const board = app.data.board;
  if (FIELD.done in fields) item.done = fields[FIELD.done];
  if (FIELD.state in fields) item.state = fields[FIELD.state];
  if (FIELD.sp in fields) item.sp = fields[FIELD.sp];
  if (board && board.field in fields) item.column = fields[board.field];

  for (const name of Object.keys(fields)) {
    if (!item.pending.includes(name)) {
      item.pending.push(name);
    }
  }
}

async function addTask(story, input) {
  const title = input.value.trim();
  input.value = "";

  // dane mogły się w międzyczasie odświeżyć, więc bierzemy aktualny obiekt story
  const current = app.data.stories.find((s) => s.id === story.id) || story;
  current.tasks.push({id: "nowy", title, state: "New", done: 0, assigned: "", assigned_me: true, pending: [], temp: true});
  renderStories();

  try {
    await api("POST", `/api/stories/${story.id}/tasks`, {title});
    notice("");
    poll();
  } catch (e) {
    notice("Nie dodano taska: " + e.message, true);
    loadState();
  }
}

// po przerysowaniu pole jest nowe, więc ustawiamy w nim kursor jeszcze raz - można od razu wpisać kolejny task
function focusAddTask(label) {
  const input = [...document.querySelectorAll(".addtask input")].find((i) => i.getAttribute("aria-label") === label);
  if (input) {
    input.focus();
  }
}
