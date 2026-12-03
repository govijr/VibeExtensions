"use strict";
const $ = (id) => document.getElementById(id);
const TTL = 120000;
const cache = new Map();
const views = {
  prs: { query: "", state: "open", limit: 30, scroll: 0 },
  issues: { query: "", state: "open", limit: 30, scroll: 0 },
};
let kind = "prs";
let version = 0;
let selected;
let opening = false;

function resource(path, force = false) {
  let entry = cache.get(path);
  if (entry?.pending) return entry.pending;
  if (!force && entry?.data && Date.now() - entry.at < TTL) return Promise.resolve(entry.data);
  if (!entry) { entry = {}; cache.set(path, entry); }
  const url = path + (force ? "&refresh=1" : "");
  entry.pending = fetch(url, { headers: { "X-GX-Panel": "github" } }).then(async (response) => {
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Couldn’t load GitHub activity.");
    entry.data = data;
    entry.at = Date.now();
    // Bound private activity retained for the lifetime of this panel.
    if (cache.size > 128) {
      for (const [key, value] of cache) {
        if (key !== path && !value.pending) { cache.delete(key); break; }
      }
    }
    return data;
  }).finally(() => { entry.pending = null; });
  return entry.pending;
}

function listPath(forKind = kind) {
  return "/items?" + new URLSearchParams({ kind: forKind, ...filterValues(forKind) });
}
function filterValues(forKind) {
  const view = views[forKind];
  return { query: view.query, state: view.state, limit: view.limit };
}
function label(forKind = kind) { return forKind === "prs" ? "Pull requests" : "Issues"; }
function icon(forKind, state, draft) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(svg.namespaceURI, "path");
  path.setAttribute("d", forKind === "prs" ? "M6 7v10m12 0v-7a4 4 0 0 0-4-4h-1m2-2-2 2 2 2M8 5a2 2 0 1 1-4 0 2 2 0 0 1 4 0ZM8 19a2 2 0 1 1-4 0 2 2 0 0 1 4 0ZM20 19a2 2 0 1 1-4 0 2 2 0 0 1 4 0Z" : "M20 12a8 8 0 1 1-16 0 8 8 0 0 1 16 0ZM12 8v4m0 4h.01");
  svg.append(path);
  const span = document.createElement("span");
  span.className = "row-icon " + (draft ? "draft" : String(state).toLowerCase());
  span.append(svg);
  return span;
}
function row(item, forKind) {
  const li = document.createElement("li");
  const button = document.createElement("button");
  button.type = "button";
  button.className = "row";
  button.title = item.title;
  const body = document.createElement("span");
  body.className = "row-body";
  const title = document.createElement("span");
  title.className = "row-title";
  title.textContent = item.title + " ";
  const number = document.createElement("span");
  number.className = "number";
  number.textContent = "#" + item.number;
  title.append(number);
  const info = document.createElement("span");
  info.className = "metadata";
  info.textContent = [item.repository.nameWithOwner, item.author?.login, item.isDraft ? "Draft" : null].filter(Boolean).join(" · ");
  const date = document.createElement("time");
  date.className = "metrics";
  date.dateTime = item.updatedAt;
  date.textContent = new Date(item.updatedAt).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  date.title = "Updated " + new Date(item.updatedAt).toLocaleString();
  body.append(title, info);
  button.append(icon(forKind, item.state, item.isDraft), body, date);
  button.addEventListener("click", () => showDetail(item, forKind));
  li.append(button);
  return li;
}

function paintList(data, forKind) {
  $("items").replaceChildren(...data.items.map((item) => row(item, forKind)));
  $("items").setAttribute("aria-label", label(forKind));
  $("summary").classList.remove("error");
  $("summary").title = "";
  $("summary").textContent = data.items.length + " " + label(forKind).toLowerCase() + " · " + data.repositories + " repositories";
  $("empty").hidden = data.items.length > 0;
  $("empty").classList.remove("error");
  $("empty").textContent = "No " + label(forKind).toLowerCase() + " match these filters.";
  $("more").hidden = data.items.length !== views[forKind].limit || views[forKind].limit >= 150;
}

async function load(force = false, restoreScroll = false) {
  const ticket = ++version;
  const forKind = kind;
  const path = listPath();
  const cached = cache.get(path)?.data;
  selected = null;
  $("list-view").hidden = false;
  $("detail-view").hidden = true;
  $("activity").hidden = false;
  if (cached) {
    paintList(cached, forKind);
    if (restoreScroll) window.scrollTo(0, views[forKind].scroll);
  } else {
    $("items").replaceChildren();
    $("summary").classList.remove("error");
    $("summary").textContent = "Loading " + label().toLowerCase() + "…";
    $("empty").hidden = true;
    $("more").hidden = true;
  }
  try {
    const data = await resource(path, force);
    if (ticket !== version) return;
    paintList(data, forKind);
    if (restoreScroll) window.scrollTo(0, views[forKind].scroll);
    // Warm the other tab without interrupting the visible list. Switching
    // while it loads joins the same request instead of starting it again.
    resource(listPath(forKind === "prs" ? "issues" : "prs")).catch(() => {});
  } catch (error) {
    if (ticket !== version) return;
    $("summary").classList.add("error");
    $("summary").textContent = cached ? "Couldn’t update · showing saved results" : "Couldn’t load GitHub activity";
    $("summary").title = error.message;
    if (!cached) {
      $("empty").hidden = false;
      $("empty").classList.add("error");
      $("empty").textContent = error.message + "\nUse Refresh to try again.";
    }
  } finally {
    if (ticket === version) $("activity").hidden = true;
  }
}

function paintDetail(item) {
  $("detail-repo").textContent = item.repository.nameWithOwner + " / #" + item.number;
  $("detail-title").textContent = item.title;
  const state = String(item.state).toLowerCase();
  const badge = document.createElement("span");
  badge.className = "badge " + state;
  badge.textContent = item.isDraft ? "Draft" : state.charAt(0).toUpperCase() + state.slice(1);
  const author = document.createElement("span");
  author.textContent = [item.author?.login, "Updated " + new Date(item.updatedAt).toLocaleDateString()].filter(Boolean).join(" · ");
  $("detail-meta").replaceChildren(badge, author);
  for (const label of item.labels || []) {
    const tag = document.createElement("span");
    tag.textContent = label.name;
    $("detail-meta").append(tag);
  }
  if (item.head && item.base) {
    const branch = document.createElement("span");
    branch.textContent = item.head + " → " + item.base;
    $("detail-meta").append(branch);
  }
  const body = $("detail-body");
  body.classList.toggle("formatted", Boolean(item.bodyHtml));
  if (item.bodyHtml) body.replaceChildren(formattedBody(item.bodyHtml));
  else body.textContent = item.body === undefined ? "" : item.body || "No description provided.";
  if (typeof enhanceDetail === "function") enhanceDetail(item);
}

function formattedBody(html) {
  // Parse in an inert template, then copy only presentation elements into
  // the live page. Never copy GitHub content's attributes or active media.
  const template = document.createElement("template");
  template.innerHTML = html;
  const allowed = new Set(["P", "H1", "H2", "H3", "H4", "H5", "H6", "UL", "OL", "LI", "PRE", "CODE", "BLOCKQUOTE", "STRONG", "B", "EM", "I", "DEL", "S", "BR", "HR", "TABLE", "THEAD", "TBODY", "TR", "TH", "TD", "DETAILS", "SUMMARY", "KBD"]);
  const blocked = new Set(["SCRIPT", "STYLE", "IFRAME", "OBJECT", "EMBED", "SVG", "MATH", "FORM", "INPUT", "BUTTON", "VIDEO", "AUDIO"]);
  function copy(node) {
    if (node.nodeType === Node.TEXT_NODE) return document.createTextNode(node.textContent);
    const fragment = document.createDocumentFragment();
    if (node.nodeType !== Node.ELEMENT_NODE || blocked.has(node.tagName)) return fragment;
    if (node.tagName === "IMG") {
      const image = document.createElement("button");
      image.type = "button";
      image.className = "attachment";
      image.textContent = node.getAttribute("alt") || "View attachment on GitHub";
      image.addEventListener("click", () => $("open-github").click());
      return image;
    }
    let element = allowed.has(node.tagName) ? document.createElement(node.tagName.toLowerCase()) : fragment;
    if (node.tagName === "A") {
      try {
        const url = new URL(node.getAttribute("href"), "https://github.com/");
        if (["http:", "https:"].includes(url.protocol) && !url.username && !url.password) {
          element = document.createElement("a");
          element.href = url.href;
          element.addEventListener("click", async (event) => {
            event.preventDefault();
            const current = selected;
            try { await openLink({ url: url.href }); }
            catch (error) {
              if (selected !== current) return;
              $("detail-status").classList.add("error");
              $("detail-status").textContent = error.message;
            }
          });
        }
      } catch (_) { /* Keep the label of an invalid link as plain text. */ }
    }
    for (const child of node.childNodes) element.append(copy(child));
    if (node.tagName === "TABLE") {
      const scroll = document.createElement("div");
      scroll.className = "table-scroll";
      scroll.append(element);
      return scroll;
    }
    return element;
  }
  const body = document.createDocumentFragment();
  for (const child of template.content.childNodes) body.append(copy(child));
  return body;
}

async function openLink(params) {
  const response = await fetch("/open", { method: "POST", headers: { "X-GX-Panel": "github", "Content-Type": "application/json" }, body: JSON.stringify(params) });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Couldn’t open GitHub.");
}

async function showDetail(item, forKind, force = false) {
  if (!selected) views[kind].scroll = window.scrollY;
  selected = { item, kind: forKind };
  const ticket = ++version;
  const path = "/detail?" + new URLSearchParams({ kind: forKind, repo: item.repository.nameWithOwner, number: item.number });
  const cached = cache.get(path)?.data;
  $("list-view").hidden = true;
  $("detail-view").hidden = false;
  $("back").querySelector("span").textContent = label(forKind);
  $("retry-detail").hidden = true;
  $("detail-status").classList.remove("error");
  paintDetail(cached || item);
  $("detail-status").textContent = cached ? "" : "Loading description…";
  window.scrollTo(0, 0);
  $("back").focus({ preventScroll: true });
  try {
    const data = await resource(path, force);
    if (ticket !== version) return;
    paintDetail(data);
    $("detail-status").textContent = "";
  } catch (error) {
    if (ticket !== version) return;
    $("detail-status").classList.add("error");
    $("detail-status").textContent = error.message;
    $("retry-detail").hidden = false;
  }
}

for (const tab of document.querySelectorAll("[data-kind]")) {
  tab.addEventListener("click", () => {
    if (kind === tab.dataset.kind) return;
    views[kind].scroll = window.scrollY;
    kind = tab.dataset.kind;
    $("query").value = views[kind].query;
    $("state").value = views[kind].state;
    for (const button of document.querySelectorAll("[data-kind]")) button.setAttribute("aria-pressed", String(button === tab));
    load(false, true);
  });
}
function applyFilters() {
  views[kind].query = $("query").value.trim();
  views[kind].state = $("state").value;
  views[kind].limit = 30;
  views[kind].scroll = 0;
  load();
}
document.querySelector(".filters").addEventListener("submit", (event) => { event.preventDefault(); applyFilters(); });
$("query").addEventListener("search", () => { if (!$("query").value) applyFilters(); });
$("state").addEventListener("change", applyFilters);
$("refresh").addEventListener("click", () => load(true));
$("more").addEventListener("click", () => { views[kind].limit = Math.min(150, views[kind].limit + 30); load(); });
$("back").addEventListener("click", () => load(false, true));
$("retry-detail").addEventListener("click", () => { if (selected) showDetail(selected.item, selected.kind, true); });
$("open-github").addEventListener("click", async () => {
  if (!selected || opening) return;
  const current = selected;
  opening = true;
  $("open-github").disabled = true;
  try {
    await openLink({ kind: current.kind, repo: current.item.repository.nameWithOwner, number: current.item.number });
  } catch (error) {
    if (selected !== current) return;
    $("detail-status").classList.add("error");
    $("detail-status").textContent = error.message;
  } finally {
    opening = false;
    $("open-github").disabled = false;
  }
});
document.addEventListener("keydown", (event) => { if (event.key === "Escape" && selected && !document.querySelector("dialog[open]")) load(false, true); });
load();
