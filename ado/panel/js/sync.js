"use strict";

// Pobieranie sprintu z panelu i pilnowanie kolejki zapisów do Azure.

const OP_NAMES = {update: "Zmiana", create_story: "Nowa story", create_task: "Nowy task", clone: "Klonowanie"};

let pollBusy = false;

async function loadState() {
  try {
    showSprint(await api("GET", "/api/state?mine=" + (app.mine ? 1 : 0)));
  } catch (e) {
    notice("Nie udało się wczytać danych: " + e.message, true);
  }
}

async function refresh() {
  const button = $("btnRefresh");
  button.disabled = true;
  button.textContent = "Odświeżam…";

  try {
    showSprint(await api("POST", "/api/refresh", {mine: app.mine}));
    notice("");
  } catch (e) {
    notice("Nie udało się odświeżyć: " + e.message, true);
  } finally {
    button.disabled = false;
    button.textContent = "Odśwież";
  }
}

function showSprint(data) {
  app.data = data;
  app.version = data.version;
  renderHeader();
  renderStories();
}

async function loadOps() {
  try {
    app.ops = (await api("GET", "/api/ops")).ops;
  } catch (e) {
    return; // następny poll spróbuje jeszcze raz
  }
  renderErrors();
  renderStories();
}

async function poll() {
  if (pollBusy) {
    return;
  }
  pollBusy = true;

  try {
    const status = await api("GET", "/api/poll");
    renderSaved(status);
    if (status.version !== app.version) {
      await loadState();
    }
    // jeszcze jedno pobranie po skończonych zapisach, żeby zgasły kropki przy story
    if (status.ops_pending || status.ops_error || app.lastPending) {
      await loadOps();
    }
    app.lastPending = status.ops_pending + status.ops_error;
    notice("");
  } catch (e) {
    notice("Brak połączenia z panelem - czy okno z panelem w terminalu jest otwarte?", true);
  } finally {
    pollBusy = false;
  }
}

function renderSaved(status) {
  const label = $("saved");

  if (status.ops_error) {
    label.textContent = plural(status.ops_error, "błąd zapisu", "błędy zapisu", "błędów zapisu");
    label.className = "saved err";
  } else if (status.ops_pending) {
    label.textContent = "Zapisuję " + status.ops_pending + "…";
    label.className = "saved busy";
  } else {
    label.textContent = "Wszystko zapisane";
    label.className = "saved";
  }
}

function renderErrors() {
  const box = $("errors");
  box.textContent = "";

  const failed = app.ops.filter((op) => op.status === "error");
  if (!failed.length) {
    return;
  }
  box.append(el("div", {class: "errors", role: "alert"}, failed.map(errorLine)));
}

function errorLine(op) {
  const name = OP_NAMES[op.kind] || op.kind;
  return el("p", {},
    `${name} #${op.item_id}: ${op.error} `,
    el("button", {type: "button", onclick: () => retry(op.id)}, "Ponów"));
}

async function retry(opId) {
  try {
    await api("POST", `/api/ops/${opId}/retry`);
    poll();
  } catch (e) {
    notice(e.message, true);
  }
}
