"use strict";

// Start panelu: zakładki, przyciski, skróty klawiszowe i odpytywanie serwera.

const TABS = [
  {tab: "tabSprint", view: "viewSprint", name: "sprint"},
  {tab: "tabCap", view: "viewCap", name: "cap"},
  {tab: "tabCopilot", view: "viewCopilot", name: "copilot"},
];

function setTab(name) {
  for (const t of TABS) {
    $(t.tab).setAttribute("aria-selected", t.name === name);
    $(t.view).hidden = t.name !== name;
  }
  if (name === "cap" && !app.capacity) {
    loadCapacity(false);
  }
}

function setMine(mine) {
  app.mine = mine;
  $("btnMine").setAttribute("aria-pressed", mine);
  $("btnAll").setAttribute("aria-pressed", !mine);
  loadState();
}

function onKeyDown(e) {
  if (e.key === "Escape" && $("drawer").classList.contains("open")) {
    closeDrawer();
  }

  const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement.tagName);
  if (!typing && e.key.toLowerCase() === "r" && !e.ctrlKey && !e.metaKey) {
    refresh();
  }
}

function bindEvents() {
  $("btnMine").onclick = () => setMine(true);
  $("btnAll").onclick = () => setMine(false);
  $("btnRefresh").onclick = refresh;
  $("btnNewStory").onclick = () => openStory(null);

  $("tabSprint").onclick = () => setTab("sprint");
  $("tabCap").onclick = () => setTab("cap");
  $("tabCopilot").onclick = () => setTab("copilot");

  $("btnReport").onclick = makeReport;
  $("btnCapRefresh").onclick = () => loadCapacity(true);

  $("btnCopyContext").onclick = copyContext;
  $("btnPreview").onclick = previewPlan;
  $("btnApply").onclick = applyPlan;
  $("planText").addEventListener("input", () => {
    $("btnApply").disabled = true;   // po zmianie tekstu trzeba znowu zrobić podgląd
  });

  document.addEventListener("keydown", onKeyDown);
  // lista czekała, aż skończysz wpisywać - teraz można ją przerysować
  document.addEventListener("focusout", () => {
    setTimeout(() => {
      if (app.renderLater && !editingInList()) {
        renderStories();
      }
    }, 0);
  });
}

async function start() {
  if (!TOKEN) {
    notice("Brak tokenu sesji w adresie. Otwórz panel z adresu wypisanego w terminalu.", true);
  }
  bindEvents();

  try {
    const me = await api("GET", "/api/me");
    app.me = me.me;
    app.baseUrl = me.base_url;
  } catch (e) {
    // panel działa i bez tego, tylko bez linków do Azure i bez wyróżnienia ciebie w capacity
  }

  await loadState();
  poll();
  setInterval(poll, 2000);
}

start();
