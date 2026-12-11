"use strict";

// Wspólne rzeczy panelu: stan aplikacji, zapytania do serwera, budowanie elementów, formatowanie.

const TOKEN = new URLSearchParams(location.search).get("t") || "";

const FIELD = {
  title: "System.Title",
  state: "System.State",
  tags: "System.Tags",
  desc: "System.Description",
  done: "Microsoft.VSTS.Scheduling.CompletedWork",
  sp: "Microsoft.VSTS.Scheduling.StoryPoints",
  ac: "Microsoft.VSTS.Common.AcceptanceCriteria",
};

const CLOSED_STATES = ["Closed", "Done", "Removed"];

const MONTHS = ["stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca", "lipca",
                "sierpnia", "września", "października", "listopada", "grudnia"];

const app = {
  mine: true,          // tylko moje story czy cały zespół
  data: null,          // sprint z serwera
  version: -1,
  ops: [],             // kolejka zapisów
  lastPending: 0,
  collapsed: new Set(),
  renderLater: false,
  capacity: null,
  me: null,
  baseUrl: null,
  lastFocus: null,
};

function $(id) {
  return document.getElementById(id);
}

async function api(method, path, body) {
  const options = {
    method,
    headers: {"X-Panel-Token": TOKEN, "Content-Type": "application/json"},
  };
  if (body !== undefined) {
    options.body = JSON.stringify(body);
  }

  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.error || "Błąd " + response.status);
  }
  return data;
}

// el("p", {class: "hint"}, "tekst", innyElement) - atrybuty z "on" to zdarzenia
function el(tag, attrs, ...children) {
  const node = document.createElement(tag);

  for (const [name, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) {
      continue;
    }
    if (name === "class") {
      node.className = value;
    } else if (name.startsWith("on")) {
      node.addEventListener(name.slice(2), value);
    } else {
      node.setAttribute(name, value === true ? "" : value);
    }
  }

  for (const child of children.flat()) {
    if (child !== null && child !== undefined && child !== false) {
      node.append(child instanceof Node ? child : String(child));
    }
  }
  return node;
}

function fmt(value) {
  const rounded = Math.round((Number(value) || 0) * 100) / 100;
  return String(rounded).replace(".", ",");
}

function parseHours(text) {
  const number = Number(String(text).trim().replace(",", "."));
  if (!Number.isFinite(number) || number < 0 || number > 999) {
    return null;
  }
  return Math.round(number * 100) / 100;
}

function plDate(iso) {
  if (!iso) {
    return "";
  }
  const [, month, day] = iso.split("-").map(Number);
  return `${day} ${MONTHS[month - 1]}`;
}

function plural(n, one, few, many) {
  if (n === 1) {
    return `${n} ${one}`;
  }
  const isFew = [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100);
  return `${n} ${isFew ? few : many}`;
}

// Azure trzyma opis i AC jako HTML, a w formularzu edytujemy zwykły tekst
function htmlToText(html) {
  if (!html) {
    return "";
  }
  const div = document.createElement("div");
  div.innerHTML = html
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<\/(p|div|li)>/gi, "\n")
    .replace(/<li>/gi, "- ");
  return div.textContent.replace(/\n{3,}/g, "\n\n").trim();
}

function textToHtml(text) {
  const escape = (line) => line.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  return text.trim().split(/\r?\n/).map(escape).join("<br>");
}

function itemUrl(id) {
  if (!app.baseUrl || typeof id !== "number") {
    return null;
  }
  return app.baseUrl + id;
}

function notice(message, isError) {
  const box = $("notice");
  box.textContent = message;
  box.className = isError ? "notice err" : "notice";
  box.hidden = !message;
}
