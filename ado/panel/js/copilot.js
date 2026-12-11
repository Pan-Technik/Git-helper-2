"use strict";

// Zakładka Copilot: kopiowanie kontekstu i wykonywanie bloku, który odpisał Copilot.

async function copyContext() {
  const message = $("copyMsg");
  message.textContent = "Przygotowuję…";

  try {
    const context = await api("GET", "/api/copilot");
    await navigator.clipboard.writeText(context.text);
    message.textContent = "Skopiowane - wklej w czat Copilota.";
  } catch (e) {
    message.textContent = "Nie udało się skopiować: " + e.message;
  }
}

async function previewPlan() {
  try {
    showPlan(await api("POST", "/api/plan/preview", {text: $("planText").value}), false);
  } catch (e) {
    showPlan({errors: [e.message], lines: []}, false);
  }
}

async function applyPlan() {
  $("btnApply").disabled = true;

  try {
    const result = await api("POST", "/api/plan/apply", {text: $("planText").value});
    const ok = !result.errors.length;
    showPlan(result, ok);
    if (ok) {
      $("planText").value = "";
      poll();
    }
  } catch (e) {
    showPlan({errors: [e.message], lines: []}, false);
  }
}

function showPlan(result, applied) {
  const box = $("planResult");
  box.textContent = "";

  if (result.errors.length) {
    box.append(el("div", {class: "errors", role: "alert"},
      el("p", {}, "Popraw albo poproś Copilota o poprawkę:"),
      result.errors.map((error) => el("p", {}, error))));
    $("btnApply").disabled = true;
    return;
  }

  const hint = applied
    ? "Wysłane do zapisu - postęp widać u góry strony i w zakładce Mój sprint."
    : "Zostanie wykonane:";
  box.append(
    el("p", {class: "hint"}, hint),
    el("ul", {class: "planlist"}, result.lines.map((line) => el("li", {}, line))));
  $("btnApply").disabled = applied;
}
