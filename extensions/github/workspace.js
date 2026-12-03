"use strict";
const $ = (id) => document.getElementById(id);
let kind = "prs";
let limit = 30;
let controller;

function row(item) {
  const li = document.createElement("li");
  const link = document.createElement("a");
  link.className = "row issue-link";
  const slug = item.repository.nameWithOwner;
  const resource = kind === "prs" ? "pull" : "issues";
  link.href = "https://github.com/" + slug.split("/").map(encodeURIComponent).join("/") + "/" + resource + "/" + Number(item.number);
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  const icon = document.createElement("span");
  icon.className = "row-icon";
  icon.textContent = kind === "prs" ? "⑂" : "◉";
  const body = document.createElement("span");
  const title = document.createElement("span");
  title.className = "row-title";
  title.textContent = "#" + item.number + " " + item.title;
  const info = document.createElement("span");
  info.className = "metadata";
  info.textContent = [slug, item.author?.login, item.isDraft ? "Draft" : null, ...(item.labels || []).map((label) => label.name)].filter(Boolean).join(" · ");
  const date = document.createElement("span");
  date.className = "metrics";
  date.textContent = new Date(item.updatedAt).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  body.append(title, info);
  link.append(icon, body, date);
  li.append(link);
  return li;
}

async function load() {
  controller?.abort();
  const request = new AbortController();
  controller = request;
  const params = new URLSearchParams({ kind, limit, query: $("query").value, state: $("state").value });
  $("summary").textContent = "Loading GitHub activity…";
  $("more").hidden = true;
  try {
    const response = await fetch("/items?" + params, { headers: { "X-GX-Panel": "github" }, signal: request.signal });
    const data = await response.json();
    if (request !== controller) return;
    if (!response.ok) throw new Error(data.error || "Couldn’t load GitHub activity.");
    $("items").replaceChildren(...data.items.map(row));
    $("summary").textContent = data.repositories + " repositories · " + (data.items.length ? data.items.length + " results" : "No matching results");
    $("more").hidden = data.items.length !== limit || limit >= 150;
  } catch (error) {
    if (request !== controller || error.name === "AbortError") return;
    $("items").replaceChildren();
    $("summary").textContent = error.message;
  }
}

function refresh() {
  limit = 30;
  load();
}
for (const tab of document.querySelectorAll("[data-kind]")) {
  tab.addEventListener("click", () => {
    kind = tab.dataset.kind;
    for (const button of document.querySelectorAll("[data-kind]")) button.setAttribute("aria-pressed", String(button === tab));
    $("items").replaceChildren();
    refresh();
  });
}
document.querySelector("form").addEventListener("submit", (event) => { event.preventDefault(); refresh(); });
$("state").addEventListener("change", refresh);
$("refresh").addEventListener("click", refresh);
$("more").addEventListener("click", () => { limit = Math.min(150, limit + 30); load(); });
load();
