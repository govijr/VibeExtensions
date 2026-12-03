"use strict";
let contextData = {};
let detailMode = "summary";
let filesPage = 0;
let filesBusy = false;
let dialogAction;
let actionBusy = false;
const commentDrafts = new Map();
function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}
function actionButton(text, run, disabled = false, title = "") {
  const button = node("button", "button", text);
  button.type = "button"; button.disabled = disabled; button.title = title;
  button.addEventListener("click", run);
  return button;
}
function itemParams(current = selected) {
  return { kind: current.kind, repo: current.item.repository.nameWithOwner, number: current.item.number };
}
function detailKey(current = selected) { return JSON.stringify(itemParams(current)); }
function setMode(mode) {
  detailMode = mode;
  $("summary-pane").hidden = mode !== "summary";
  $("changes-pane").hidden = mode !== "changes";
  $("summary-tab").setAttribute("aria-pressed", String(mode === "summary"));
  $("changes-tab").setAttribute("aria-pressed", String(mode === "changes"));
  if (mode === "changes" && !filesPage) loadFiles();
}
let enhancedKey;
function enhanceDetail(item) {
  if (!selected) return;
  const current = selected;
  const key = detailKey();
  current.item = { ...current.item, ...item };
  if (key !== enhancedKey) {
    enhancedKey = key; contextData = {}; filesPage = 0; filesBusy = false;
    $("changed-files").replaceChildren(); $("more-files").hidden = true;
    $("comment-body").value = commentDrafts.get(key) || "";
    $("comment-status").textContent = "";
    $("timeline").textContent = "Loading activity…";
    setMode("summary");
  }
  $("changes-tab").hidden = current.kind !== "prs";
  $("diff-total").textContent = item.additions == null ? "" : `+${item.additions} −${item.deletions}`;
  renderActions();
  resource("/context?" + new URLSearchParams(itemParams(current))).then(data => {
    if (selected !== current) return;
    contextData = data; renderActions(); renderChecks(); renderTimeline();
  }).catch(error => {
    if (selected !== current) return;
    $("timeline").textContent = error.message;
    $("checks-card").textContent = "Couldn’t load activity. Use Refresh below to retry.";
  });
}
function renderActions() {
  const current = selected;
  if (!current) return;
  const item = current.item;
  const open = String(item.state).toLowerCase() === "open";
  const repo = contextData.repository || {};
  const viewer = contextData.viewer?.login;
  const write = repo.permissions?.push || repo.permissions?.admin || repo.permissions?.maintain;
  const author = viewer && viewer === item.author?.login;
  const bar = $("item-actions"); bar.replaceChildren();
  bar.append(actionButton("Refresh", refreshDetail));
  bar.append(actionButton("Edit", () => compose("edit"), !write && !author, "Edit the title and description"));
  if (item.state !== "merged") bar.append(actionButton(open ? "Close" : "Reopen", () => compose(open ? "close" : "reopen"), !write && !author));
  if (current.kind === "prs") {
    bar.append(actionButton("Request review", () => compose("request_review"), !write || !open));
    bar.append(actionButton("Review ▾", () => compose("review"), !viewer || author || !open || item.isDraft, author ? "You cannot approve your own pull request" : "Approve, comment, or request changes"));
    const merge = actionButton("Merge ▾", () => compose("merge"), !write || !open || item.isDraft || !item.sha, item.isDraft ? "Draft pull requests cannot be merged" : "Choose a merge method and confirm");
    merge.classList.add("primary"); bar.append(merge);
  }
}
function renderChecks() {
  const card = $("checks-card"); card.replaceChildren();
  if (selected.kind !== "prs") { card.hidden = true; return; }
  card.hidden = false;
  const reviewers = selected.item.requestedReviewers || [];
  card.append(node("div", "review-line", reviewers.length ? "Review requested · " + reviewers.map(v => v.login).join(", ") : "No reviewers requested"));
  const checks = [...(contextData.checks?.check_runs || []).map(c => ({ name:c.name, state:c.conclusion || c.status, url:c.html_url })), ...(contextData.statuses?.statuses || []).map(c => ({ name:c.context, state:c.state, url:c.target_url }))];
  const failures = checks.filter(c => ["failure", "error", "timed_out", "cancelled", "action_required"].includes(c.state));
  const pending = checks.filter(c => ["pending", "queued", "in_progress", "waiting", "requested"].includes(c.state));
  const summary = node("details", "check-details");
  summary.append(node("summary", failures.length ? "error" : "", checks.length ? `${failures.length ? failures.length + " failing" : pending.length ? pending.length + " pending" : "All passing"} checks · ${checks.length} total` : "No checks reported"));
  for (const c of checks) {
    const line = node("div", "check-line"); line.append(node("span", "", c.name + " · " + c.state));
    if (c.url) line.append(actionButton("Details ↗", () => openLink({url:c.url}).catch(showError)));
    summary.append(line);
  }
  for (const key of ["checks", "statuses"]) if (contextData[key]?.error) summary.append(node("p", "muted", `Couldn’t load ${key}: ${contextData[key].error}`));
  card.append(summary);
  if (selected.item.mergeable === false) card.append(node("p", "error", "This pull request has merge conflicts."));
}
function renderTimeline() {
  const filter = $("activity-filter").value;
  const entries = [];
  for (const type of ["comments", "reviews", "commits"]) {
    const values = contextData[type];
    if (values?.error) { entries.push({type, date:"", error:values.error}); continue; }
    for (const value of values || []) entries.push({type, value, date:value.created_at || value.submitted_at || value.commit?.author?.date || ""});
  }
  entries.sort((a,b) => a.date.localeCompare(b.date));
  const timeline = $("timeline"); timeline.replaceChildren();
  for (const entry of entries.filter(e => filter === "all" || e.type === filter)) {
    if (entry.error) { timeline.append(node("p", "muted", `Couldn’t load ${entry.type}: ${entry.error}`)); continue; }
    const v = entry.value;
    const card = node("article", "activity-card " + entry.type);
    const author = v.user?.login || v.author?.login || v.commit?.author?.name || "GitHub";
    const heading = node("div", "activity-heading", author + (entry.type === "reviews" ? " · " + v.state.replaceAll("_", " ").toLowerCase() : entry.type === "commits" ? " committed" : " commented"));
    const time = node("time", "muted", new Date(entry.date).toLocaleString()); heading.append(time); card.append(heading);
    if (entry.type === "commits") card.append(node("p", "", v.commit?.message.split("\n")[0] + " · " + v.sha.slice(0,7)));
    else {
      const body = node("div", "description formatted");
      if (v.body_html) body.append(formattedBody(v.body_html)); else body.textContent = v.body || "";
      card.append(body);
    }
    timeline.append(card);
  }
  if (!timeline.childNodes.length) timeline.append(node("p", "muted", "No activity yet."));
}
async function loadFiles() {
  if (!selected || filesBusy) return;
  const current = selected; filesBusy = true;
  $("more-files").hidden = true;
  const status = node("p", "muted", "Loading changes…"); $("changed-files").append(status);
  try {
    const page = filesPage + 1;
    const files = await resource("/files?" + new URLSearchParams({...itemParams(current), page}));
    if (selected !== current) return;
    filesPage = page;
    for (const file of files) {
      const card = node("details", "file-card"); card.open = files.length < 5;
      card.append(node("summary", "", `${file.filename}  +${file.additions} −${file.deletions} · ${file.status}`));
      const code = node("pre", "patch");
      if (!file.patch) code.textContent = "Binary file or patch unavailable. Open in GitHub to view this file.";
      else for (const line of file.patch.split("\n")) code.append(node("span", line.startsWith("+") ? "added" : line.startsWith("-") ? "removed" : line.startsWith("@@") ? "hunk" : "", line + "\n"));
      card.append(code); $("changed-files").append(card);
    }
    if (!files.length && page === 1) $("changed-files").append(node("p", "muted", "No changed files."));
    $("more-files").hidden = files.length !== 30;
  } catch (error) { if (selected === current) { showError(error); $("more-files").hidden = false; } }
  finally { status.remove(); if (selected === current) filesBusy = false; }
}
function showError(error) { $("detail-status").classList.add("error"); $("detail-status").textContent = error.message; }
async function refreshDetail() {
  if (!selected) return;
  const current = selected; cache.clear(); enhancedKey = null;
  await showDetail(current.item, current.kind, true);
}
function inputField(name, title, value = "", options = {}) {
  const label = node("label", "form-field", title);
  let input;
  if (options.choices) { input = node("select"); for (const [value,text] of options.choices) { const opt = node("option", "", text); opt.value = value; input.append(opt); } }
  else input = node(options.multiline ? "textarea" : "input");
  input.name = name; input.value = value; input.required = !!options.required;
  if (options.multiline) { input.rows = 7; input.maxLength = 65000; }
  else if (!options.choices) input.maxLength = name === "reviewers" ? 1000 : 256;
  label.append(input); $("compose-fields").append(label); return input;
}
function compose(action) {
  if (actionBusy) return;
  const current = selected;
  dialogAction = {action, current, kind: current?.kind || kind, params:current ? itemParams(current) : {}, sha:current?.item.sha};
  const create = action.startsWith("create_");
  const item = current?.item || {};
  const titles = {create_pr:"New pull request",create_issue:"New issue",edit:"Edit title and description",review:"Review pull request",merge:"Merge pull request",request_review:"Request review",close:"Close this item?",reopen:"Reopen this item?"};
  $("compose-title").textContent = titles[action];
  $("compose-fields").replaceChildren(); $("compose-error").textContent = "";
  $("compose-help").textContent = create ? (action === "create_pr" ? "Compare branches already pushed to GitHub." : "Create an issue in a repository you can access.") : `${item.repository.nameWithOwner} #${item.number} · ${item.title}`;
  if (create) {
    const repo = inputField("repo", "Repository", item.repository?.nameWithOwner || "", {required:true});
    repo.setAttribute("list", "repository-options");
    const options = node("datalist"); options.id = "repository-options"; $("compose-fields").append(options);
    resource("/repos?").then(data => { if (!options.isConnected) return; for (const name of data.repositories) { const option = node("option"); option.value = name; options.append(option); } }).catch(error => { if (options.isConnected) $("compose-error").textContent = "Repository suggestions unavailable. Enter owner/name manually. " + error.message; });
  }
  if (create || action === "edit") {
    inputField("title", "Title", create ? "" : item.title, {required:true});
    if (action === "create_pr") { inputField("base", "Base branch", "main", {required:true}); inputField("head", "Head branch (or owner:branch)", "", {required:true}); inputField("draft", "Create as", "false", {choices:[["false","Ready for review"],["true","Draft"]]}); }
    inputField("body", "Description · Markdown supported", create ? "" : item.body || "", {multiline:true});
  }
  if (action === "review") {
    inputField("event", "Review", "APPROVE", {choices:[["APPROVE","Approve"],["REQUEST_CHANGES","Request changes"],["COMMENT","Comment only"]]});
    inputField("body", "Review comment", "", {multiline:true});
  }
  if (action === "request_review") inputField("reviewers", "GitHub usernames, separated by commas", "", {required:true});
  if (action === "merge") {
    const repo = contextData.repository || {};
    const methods = [["squash","Squash and merge","allow_squash_merge"],["merge","Create a merge commit","allow_merge_commit"],["rebase","Rebase and merge","allow_rebase_merge"]].filter(m => repo[m[2]] !== false).map(m => m.slice(0,2));
    inputField("method", "Merge method", methods[0]?.[0] || "squash", {choices:methods});
    $("compose-help").textContent += "\nThis merges commit " + item.sha.slice(0,7) + " into " + item.base + ". GitHub’s checks and branch protections still apply.";
  }
  $("submit-compose").textContent = action === "merge" ? "Confirm merge" : action === "review" ? "Submit review" : action === "request_review" ? "Request review" : action === "edit" ? "Save changes" : action === "close" ? "Close item" : action === "reopen" ? "Reopen item" : "Create";
  $("compose-dialog").showModal();
}
async function postAction(payload) {
  const response = await fetch("/action", {method:"POST", headers:{"X-GX-Panel":"github","Content-Type":"application/json"}, body:JSON.stringify(payload)});
  const data = await response.json(); if (!response.ok) throw Error(data.error || "GitHub action failed.");
  cache.clear(); return data;
}
$("new-item").addEventListener("click", () => compose(kind === "prs" ? "create_pr" : "create_issue"));
$("summary-tab").addEventListener("click", () => setMode("summary"));
$("changes-tab").addEventListener("click", () => setMode("changes"));
$("more-files").addEventListener("click", loadFiles);
$("activity-filter").addEventListener("change", renderTimeline);
function cancelCompose() { if (!actionBusy) $("compose-dialog").close(); }
$("cancel-compose").addEventListener("click", cancelCompose); $("cancel-compose-footer").addEventListener("click", cancelCompose);
$("compose-dialog").addEventListener("cancel", event => { if (actionBusy) event.preventDefault(); });
$("compose-form").addEventListener("submit", async event => {
  event.preventDefault(); if (actionBusy) return;
  const operation = dialogAction;
  const values = Object.fromEntries(new FormData(event.currentTarget));
  const payload = {...operation.params, ...values, action:operation.action, draft:values.draft === "true", sha:operation.sha};
  actionBusy = true; $("submit-compose").disabled = true; $("compose-error").textContent = "";
  try {
    const result = await postAction(payload); $("compose-dialog").close();
    if (operation.action.startsWith("create_")) {
      kind = operation.kind; for (const tab of document.querySelectorAll("[data-kind]")) tab.setAttribute("aria-pressed", String(tab.dataset.kind === kind));
      enhancedKey = null;
      await showDetail({number:result.number, title:values.title, body:values.body, state:"open", repository:{nameWithOwner:values.repo}, updatedAt:new Date().toISOString()}, kind, true);
    } else if (selected === operation.current) await refreshDetail();
  } catch (error) { $("compose-error").textContent = error.message; }
  finally { actionBusy = false; $("submit-compose").disabled = false; }
});
$("comment-body").addEventListener("input", () => { if (selected) commentDrafts.set(detailKey(), $("comment-body").value); });
$("comment-form").addEventListener("submit", async event => {
  event.preventDefault(); if (!selected || actionBusy || !$("comment-body").value.trim()) return;
  const current = selected; const key = detailKey(); const body = $("comment-body").value;
  actionBusy = true; const button = event.currentTarget.querySelector("button"); button.disabled = true;
  try {
    await postAction({...itemParams(current), action:"comment", body});
    commentDrafts.delete(key);
    if (selected === current) { $("comment-body").value = ""; await refreshDetail(); $("comment-status").textContent = "Comment posted"; }
  } catch (error) { if (selected === current) $("comment-status").textContent = error.message; }
  finally { actionBusy = false; button.disabled = false; }
});
