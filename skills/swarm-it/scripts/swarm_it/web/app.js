"use strict";

// All server strings are data. Never interpolate reports, evidence or paths into markup.
const byId = id => document.getElementById(id);
const list = value => Array.isArray(value) ? value : [];
const show = value => {
  if (value === null || value === undefined || value === "") return "—";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
};
function element(tag, className = "", text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = show(text);
  return node;
}
function put(node, text) {
  if (node.textContent !== text) node.textContent = text;
}
function clock(at, full = false) {
  const d = new Date(at);
  if (!at || Number.isNaN(d.valueOf())) return "—";
  const hhmmss = d.toLocaleTimeString("en-GB", {hour12: false});
  if (!full && d.toDateString() === new Date().toDateString()) return hhmmss;
  return d.toLocaleDateString("en-GB") + " " + hhmmss;
}
function timestamp(at) {
  const time = element("time", "mono", clock(at));
  if (at) {
    time.dateTime = at;
    time.title = clock(at, true);
  }
  return time;
}
const statuses = new Map([
  ["pending", ["Pending"]], ["reserved", ["Reserved", "blue"]],
  ["running", ["Running", "teal"]], ["blocked", ["Blocked", "red"]],
  ["correcting", ["Correcting", "amber"]], ["submitted", ["Awaiting review", "blue"]],
  ["passed", ["Passed", "teal"]], ["failed", ["Failed", "red"]],
  ["superseded", ["Reassigned"]], ["selected", ["Selected", "solid"]],
  ["rejected", ["Not selected"]], ["paused", ["Paused", "amber"]], ["stopped", ["Stopped"]]
]);
const phases = new Map([
  ["intake", ["Intake"]],
  ["draft", ["Planning"]], ["active", ["In progress", "teal"]], ["paused", ["Paused", "amber"]],
  ["integrating", ["Integrating", "blue"]], ["delivered", ["Delivered", "solid"]], ["cancelled", ["Cancelled"]]
]);
const persistence = new Map([
  ["host", ["Host confirmed", "good"]], ["user", ["User confirmed", "good"]],
  ["off", ["Off", "bad"]]
]);
const hooks = new Map([["verified", ["Verified", "good"]], ["blocked", ["Blocked", "bad"]]]);
const actions = new Map(Object.entries({
  intake: "Intake", plan: "Plan", confirm: "Confirmation", reserve: "Reservation", start: "Dispatch", report: "Report",
  pause: "Pause", resume: "Resume", correct: "Corrections", submit: "Submit", review: "Review",
  audit: "Audit", stop: "Stop", retry: "Reassign", merge: "Merge", select: "Select", reject: "Not selected",
  superseded: "Superseded", rework: "Rework", invalidate: "Invalidation", archive: "Archive",
  integration: "Integration", accept: "Acceptance", deliver: "Delivery", persistent: "Persistent mode",
  capacity: "Capacity", finding: "Finding", config: "Settings", cancel: "Cancellation",
  message: "Message", receipt: "Receipt", resolution: "Replacement review", void: "Voided handoff", disposition: "Impact review"
}));
const liveStatuses = new Set(["reserved", "running", "blocked", "correcting", "paused"]);
const needsAttention = r => !r.archived && (r.pendingAcks || r.stale || r.verifyStop || r.invalid_source || r.blocker ||
  ["blocked", "failed", "stopped", "paused"].includes(r.status));
const inProgress = r => !r.archived && !r.invalid_source && !r.host_stopped && !r.blocker &&
  ["running", "correcting"].includes(r.status);
const filters = [
  ["All variants", () => true],
  ["In progress", inProgress, "Running or correcting, excluding blocked work, invalid sources and stopped agents"],
  ["Needs attention", needsAttention, "Pending replies, blockers, failed reviews, stops, pauses, invalid sources or stale reports"],
  ["Awaiting review", r => !r.archived && !r.invalid_source && r.status === "submitted"],
  ["Selected", r => r.status === "selected"]
];
const status = code => statuses.get(code) || [code || "Unknown"];
const views = new Map();
let snapshot, selectedFilter = 0, nextId = 1;
const search = byId("search");
const goal = byId("goal"), goalToggle = byId("goal-toggle");

function openGoal(open) {
  goal.classList.toggle("open", open);
  goalToggle.setAttribute("aria-expanded", String(open));
  put(goalToggle, open ? "Collapse goal" : "Show full goal");
}
goalToggle.addEventListener("click", () => openGoal(!goal.classList.contains("open")));
function measureGoal() {
  goalToggle.hidden = !goal.classList.contains("open") && goal.scrollHeight <= goal.clientHeight + 1;
}
new ResizeObserver(measureGoal).observe(goal);

function gate(name, [description, tone = "unknown"] = ["Needs verification"]) {
  const group = element("div");
  group.append(element("dt", "", name), element("dd", tone, description));
  return group;
}
function renderSummary(state) {
  const plan = state.plan || {};
  const g = state.gates || {};
  const [label, color = ""] = phases.get(state.phase) || [state.phase || "Unknown"];
  put(byId("phase"), label);
  byId("phase").className = "tag " + color;
  put(byId("run-id"), state.id);
  put(byId("version"), plan.version ? "Plan " + plan.version : "");
  if (!snapshot || snapshot.plan?.goal !== plan.goal) {
    openGoal(false);
    put(goal, plan.goal || "No goal recorded yet");
    measureGoal();
  }
  put(byId("snapshot"), "Snapshot #" + state.seq + " · Updated " + clock(state.updated_at, true));
  const participation = byId("participation");
  const counts = state.participation;
  participation.hidden = !counts || ![counts.minimum, counts.distinct, counts.peak].every(Number.isSafeInteger);
  if (!participation.hidden) {
    // Historical runs may have finished under an earlier participation policy.
    const closed = state.phase === "delivered" || state.phase === "cancelled";
    const minimum = closed ? "" : " · Minimum " + counts.minimum;
    const wave = !closed && state.capacity > 0 && state.capacity < counts.minimum ?
      " · Multiple batches required" : "";
    const reviewed = Number.isSafeInteger(counts.reviewed) ? " · Submitted and reviewed " + counts.reviewed : "";
    const fresh = !closed && counts.fresh_needed > 0 ? " · New agents needed " + counts.fresh_needed : "";
    put(participation, "Agents registered " + counts.distinct + reviewed + minimum +
      " · Peak concurrency " + counts.peak + wave + fresh);
  }
  byId("gates").replaceChildren(
    gate("Plan", state.confirmed === true ? ["Confirmed", "good"] : ["Pending"]),
    gate("Persistent mode", persistence.get(g.persistent)),
    gate("Hooks", hooks.get(g.hooks)),
    gate("Concurrency limit", [Number.isInteger(state.capacity) && state.capacity > 0 ? String(state.capacity) : "Needs verification", "plain"])
  );
  const issues = [...list(g.issues)];
  if (state.phase === "cancelled") {
    issues.splice(0, issues.length, "Cancellation reason · " + show(state.cancel_reason));
  }
  if (state.phase === "paused" && state.pause_reason && state.pause_reason !== issues.join(" · ")) {
    issues.unshift("Pause reason · " + state.pause_reason);
  }
  const warnings = issues.map(issue => element("li", "", issue));
  byId("issues").replaceChildren(...warnings);
  byId("issues").hidden = warnings.length === 0;
  renderDelivery(state);
}

function renderDelivery(state) {
  const block = byId("delivery");
  const integration = state.integration;
  block.hidden = !integration || !["integrating", "delivered"].includes(state.phase);
  if (block.hidden) return;
  const criteria = list(state.plan?.requirements);
  const acceptance = state.acceptance || {};
  const verified = criteria.filter(item => Object.hasOwn(acceptance, item.id)).length;
  put(block.querySelector("summary"), "Integration and final acceptance · " + verified + " / " + criteria.length + " reviewed");
  const files = section("Deliverables");
  labeled(files, "Integration directory", integration.directory);
  for (const item of list(integration.artifacts)) labeled(files, "Integrated file", item.path);
  for (const item of list(integration.assembled)) labeled(files, "Custom deliverable", item.path);
  const checks = section("Requirement review");
  for (const item of criteria) {
    labeled(checks, item.id, item.text);
    labeled(checks, "Acceptance evidence", Object.hasOwn(acceptance, item.id) ? acceptance[item.id] : "Awaiting review");
  }
  block.querySelector(".delivery-grid").replaceChildren(files, checks);
  if (snapshot?.phase !== state.phase || snapshot?.id !== state.id) block.open = state.phase === "delivered";
}

// A selection or cancellation can close a row without changing its review history.
function displayRow(row, state, sameVersion) {
  const historical = !sameVersion || row.status === "superseded";
  const chosen = !historical && Object.hasOwn(state.selected ?? {}, row.task) && state.selected[row.task];
  const unused = Boolean(chosen && chosen !== row.key && row.status === "failed");
  const archived = historical || unused || ["cancelled", "delivered"].includes(state.phase);
  const live = !archived && liveStatuses.has(row.status);
  const paused = state.phase === "paused";
  const verifyStop = live && Boolean(row.host_stopped || (paused && row.status === "reserved"));
  let {current, next} = row;
  if (!row.reported_at && (archived || verifyStop || row.status === "stopped")) {
    if (current === "Dispatched, awaiting first report") current = "No initial report";
    if (current === "Waiting for native agent to start") current = "No agent registered";
  }
  if (state.phase === "cancelled" && !historical) {
    next = "Run cancelled. Record retained.";
    if (!row.agent && !row.reported_at && current === "Awaiting dispatch") current = "Never dispatched";
  } else if (row.invalid_source) {
    if (archived) next = "Invalid merge retained";
    else next = verifyStop ? "Verify and record the stop" : "Ask the agent to stop at a safe checkpoint";
  } else if (historical) {
    next = "History retained";
  } else if (verifyStop) {
    next = paused ? "Verify and record the stop" : "Check the evidence, then submit or record the stop";
  } else if (live && row.status === "reserved") {
    if (current === "Waiting for native agent to start") current = "No agent registered yet";
    next = "Check whether the agent started, then register it or record the stop";
  } else if (paused && !archived && row.status === "stopped") {
    next = "Verify the stop. Reassign after resuming if needed.";
  } else if (paused && !archived && ["failed", "submitted"].includes(row.status)) {
    next = "After resuming · " + next;
  } else if (unused && next === "Rework or reassign") {
    next = "Selected " + chosen + ". Retain evidence of this failure.";
  }
  return {
    ...row, current, next, unused, archived, verifyStop,
    stale: live && row.stale,
    host_stopped: live && row.host_stopped
  };
}

// Historical rows must never inherit requirements or checks from a newer plan.
function context(row, state) {
  const plan = state.plan || {};
  const sameVersion = !row.version || row.version === plan.version;
  const tasks = sameVersion ? list(plan.tasks) : [];
  const task = tasks.find(t => t.id === row.task) || {};
  const variant = list(task.variants).find(v => v.id === row.variant) || {};
  const requirements = list(row.requirements ?? task.requirements).map(req => {
    if (typeof req === "object" && req) return req;
    return sameVersion && list(plan.requirements).find(r => r.id === req) || {id: req};
  });
  const dependencies = list(row.depends ?? task.depends).map(id => {
    const found = tasks.find(t => t.id === id);
    const input = row.inputs && Object.hasOwn(row.inputs, id) ? row.inputs[id] : "";
    return [id, found?.title, input].filter(Boolean).join(" · ");
  });
  return {
    row: displayRow(row, state, sameVersion),
    title: row.title || task.title || row.task,
    tool: row.tool || variant.tool,
    reason: row.reason || variant.reason,
    acceptance: row.acceptance || task.acceptance,
    checks: list(row.checks ?? variant.checks),
    requirements,
    dependencies
  };
}
function labeled(section, label, content) {
  const group = element("div", "pair");
  group.append(element("strong", "", label), element("p", "", content));
  section.append(group);
}
function section(title) {
  const part = element("section");
  part.append(element("h3", "", title));
  return part;
}
// The exchange is a ledger view. Do not infer native delivery from a send or a progress report.
const channels = new Map([
  ["all", "All"], ["peer", "Peers"], ["up", "To lead"], ["down", "From lead"], ["correct", "Corrections"]
]);
const messageKinds = new Map([["handoff", "Handoff"], ["feedback", "Feedback"], ["note", "Note"]]);
const states = new Map([
  ["pending", ["Awaiting reply", "amber"]], ["accepted", ["Accepted", "teal"]],
  ["rejected", ["Rejected · Lead review needed", "red"]], ["closed", ["Resolved", "teal"]],
  ["linked", ["Correction linked", "amber"]],
  ["replaced", ["Replaced · Awaiting receipt", "blue"]], ["impact", ["Voided · Impact review needed", "red"]],
  ["void", ["Voided", ""]], ["editing", ["Acknowledged · Correcting", "blue"]],
  ["checking", ["Submitted · Awaiting review", "blue"]], ["failed", ["Review failed", "red"]],
  ["passed", ["Review passed", "teal"]], ["reviewed", ["Reviewed", ""]]
]);
const isOpen = item => ["pending", "rejected", "linked", "replaced", "impact", "editing", "checking"].includes(item.status);
const ledger = byId("exchange"), feed = byId("exchange-list");
const receiptFilter = byId("receipt-filter"), query = byId("exchange-query");
let channel = "all", records = [], lastFeed;

function correctionStatus(c, closed) {
  if (c.retest) return typeof c.passed === "boolean" ? (c.passed ? "passed" : "failed") : "reviewed";
  if (closed) return "void";
  return c.ack ? (c.submitted_at ? "checking" : "editing") : "pending";
}
function showFiles(parent, label, files) {
  for (const file of list(files)) {
    const size = Number.isInteger(file.size) ? " · " + file.size.toLocaleString("en-GB") + " B" : "";
    labeled(parent, label, show(file.path) + size);
    if (file.sha256) parent.append(element("code", "hash", "SHA-256 " + file.sha256));
  }
}
function showCorrection(parent, c, closed) {
  if (c.message) labeled(parent, "Linked message", c.message);
  showFiles(parent, "Before correction", c.before);
  labeled(parent, "Agent reply", c.ack || (closed ? "No reply" : "Awaiting reply"));
  if (c.ack_at) labeled(parent, "Replied at", clock(c.ack_at));
  if (JSON.stringify(c.before) !== JSON.stringify(c.ack_artifacts)) showFiles(parent, "Files at reply", c.ack_artifacts);
  if (c.submitted_at) labeled(parent, "Submitted at", clock(c.submitted_at));
  if (c.evidence) labeled(parent, "Correction evidence", c.evidence);
  showFiles(parent, "Revised file", c.artifacts);
  labeled(parent, "Review result", c.retest || (closed ? "Not reviewed" : "Awaiting review"));
  if (c.retested_at) labeled(parent, "Reviewed at", clock(c.retested_at));
}
function exchangeLine(item) {
  const {entry, direction, sender, recipient, status, version} = item;
  const node = element("li");
  node.dataset.direction = direction;
  const top = element("div", "exchange-head");
  const [state, tone] = states.get(status) || ["Needs verification", "amber"];
  const kind = direction === "correct" ? "Correction" : messageKinds.get(entry.kind) || entry.kind;
  top.append(element("span", "tag " + tone, state),
    element("b", "", sender + " → " + recipient),
    element("span", "meta", [version, entry.id, channels.get(direction), kind].filter(Boolean).join(" · ")),
    timestamp(entry.at));
  node.append(top);
  if (direction === "correct") {
    labeled(node, "Instruction", entry.instruction);
    showCorrection(node, entry, status === "void");
  } else {
    if (entry.reply_to) labeled(node, "In reply to", entry.reply_to);
    if (entry.source) labeled(node, "Forwarded from", entry.source);
    if (entry.correction) labeled(node, "Linked correction", entry.sender + " · " + entry.correction);
    if (entry.replaces) labeled(node, "Replaces", entry.replaces);
    if (entry.replacement) labeled(node, "Replaced by", entry.replacement);
    labeled(node, "Message", entry.text);
    if (entry.directory) labeled(node, "Source directory", entry.directory);
    showFiles(node, "Attached file", entry.files);
    if (entry.ack) labeled(node, "Reply", entry.ack);
    if (entry.ack_at) labeled(node, "Replied at", clock(entry.ack_at));
    if (entry.resolution) labeled(node, "Resolution", entry.resolution);
    if (entry.resolved_at) labeled(node, "Resolved at", clock(entry.resolved_at));
  }
  return node;
}
function filterExchange(reset = true) {
  for (const button of byId("channels").children) {
    button.setAttribute("aria-pressed", String(channel === button.dataset.channel));
  }
  if (!ledger.open) return;
  const select = receiptFilter.value;
  const term = query.value.trim().toLowerCase();
  const visible = records.filter(item => {
    if (channel !== "all" && item.direction !== channel) return false;
    if (select === "open" && !isOpen(item)) return false;
    if (select === "done" && (isOpen(item) || item.status === "void")) return false;
    if (!["all", "open", "done"].includes(select) && item.status !== select) return false;
    return !term || JSON.stringify(item).toLowerCase().includes(term);
  });
  const top = feed.scrollTop;
  const remaining = feed.scrollHeight - top;
  feed.replaceChildren(...visible.map(exchangeLine));
  feed.scrollTop = reset || !top ? 0 : Math.max(0, feed.scrollHeight - remaining);
  byId("exchange-empty").hidden = visible.length > 0;
}
for (const [id, label] of channels) {
  const button = element("button", "filter", label);
  button.dataset.channel = id;
  button.append(element("span", "", 0));
  button.addEventListener("click", () => {
    channel = id;
    filterExchange();
  });
  byId("channels").append(button);
}
ledger.addEventListener("toggle", () => filterExchange(false));
receiptFilter.addEventListener("change", () => filterExchange());
query.addEventListener("input", () => filterExchange());

function renderExchange(state) {
  const rows = new Map(state.rows.map(row => [row.key, row]));
  const alerts = new Map();
  const terminal = ["cancelled", "delivered"].includes(state.phase);
  const old = version => terminal || Boolean(version && version !== state.plan?.version);
  const actor = key => key === "main" ? "Lead agent" : [key, rows.get(key)?.agent].filter(Boolean).join(" · ");
  function messageStatus(entry) {
    if (old(entry.version)) return isOpen(entry) ? "void" : entry.status;
    if (entry.needs_check) return "impact";
    if (entry.status === "rejected" && entry.replacement) return "replaced";
    if (entry.status === "rejected" && entry.correction) return "linked";
    return entry.status;
  }
  const items = list(state.messages).map(entry => ({
    entry, direction: entry.sender === "main" ? "down" : entry.recipient === "main" ? "up" : "peer",
    sender: actor(entry.sender), recipient: actor(entry.recipient), version: entry.version,
    status: messageStatus(entry),
    updated: entry.resolved_at || entry.ack_at || entry.at
  }));
  for (const row of rows.values()) {
    const closed = old(row.version) || row.invalid_source || ["stopped", "superseded"].includes(row.status);
    for (const c of list(row.corrections)) {
      items.push({
        entry: c, direction: "correct", sender: actor("main"), recipient: actor(row.key), recipientKey: row.key,
        version: c.version || row.version, status: correctionStatus(c, closed),
        updated: c.retested_at || c.submitted_at || c.ack_at || c.at
      });
    }
  }
  const totals = {all: items.length, peer: 0, down: 0, up: 0, correct: 0};
  let pending = 0, unresolved = 0;
  for (const item of items) {
    totals[item.direction]++;
    if (!isOpen(item)) continue;
    unresolved++;
    if (item.status === "pending") {
      pending++;
      const key = item.recipientKey || item.entry.recipient;
      if (key !== "main") alerts.set(key, (alerts.get(key) || 0) + 1);
    }
  }
  ledger.hidden = !items.length;
  const signature = JSON.stringify(items);
  if (signature !== lastFeed) {
    records = items.reverse().sort((a, b) => Date.parse(b.updated) - Date.parse(a.updated));
    for (const button of byId("channels").children) {
      put(button.lastElementChild, String(totals[button.dataset.channel]));
    }
    put(byId("exchange-counts"), "Peers " + totals.peer + " · To lead " + totals.up + " · From lead " +
      totals.down + " · Corrections " + totals.correct);
    put(byId("exchange-alert"), unresolved ? "Open " + unresolved + " · Awaiting reply " + pending : "All resolved");
    byId("exchange-alert").className = unresolved ? "amber" : "teal";
    filterExchange(false);
    lastFeed = signature;
  }
  return alerts;
}

function timeline(events, recent = false) {
  return list(events).slice().reverse().map(event => {
    const line = element("li");
    const meta = element("div", "meta");
    const label = recent ? [actions.get(event.kind) || event.kind, event.key].filter(Boolean).join(" · ") :
      status(event.status)[0];
    meta.append(timestamp(event.at), element("b", "", label));
    line.append(meta, element("p", "", event.message));
    return line;
  });
}
function details(data) {
  const {row, title, tool, reason, requirements, dependencies, checks, acceptance} = data;
  const root = element("div", "detail-grid");
  const task = section("Task and requirements");
  labeled(task, "Task", title);
  labeled(task, "Assignment", [row.version, row.key, row.agent].filter(Boolean).join(" · "));
  if (row.replaces) labeled(task, "Replaces round", row.replaces);
  for (const req of requirements) {
    labeled(task, show(req.id), req.text || "No description recorded");
    if (req.acceptance) labeled(task, "Acceptance criteria", req.acceptance);
  }
  if (acceptance) labeled(task, "Task criteria", acceptance);
  labeled(task, "Dependencies", dependencies.join(", ") || "None listed");
  labeled(task, "Tool", [tool, reason].filter(Boolean).join(" · "));
  if (checks.length) labeled(task, "Checkpoints", checks.map(show).join(" → "));
  if (list(row.sources).length) labeled(task, "Merge sources", row.sources.join(", "));
  if (list(row.previous_sources).length) labeled(task, "Original sources", row.previous_sources.join(", "));

  const work = section("Work and corrections");
  if (row.invalid_source) labeled(work, "Invalid source", row.invalid_source);
  labeled(work, row.invalid_source ? "Last activity" : "Current work", row.current);
  labeled(work, "Next step", row.next);
  if (row.blocker) labeled(work, "Blocker", row.blocker);
  const closed = row.archived || row.invalid_source || row.status === "stopped";
  for (const correction of list(row.corrections)) {
    const item = element("div", "correction");
    const [state, tone] = states.get(correctionStatus(correction, closed));
    item.append(timestamp(correction.at), element("span", "tag " + tone, state));
    if (correction.version) labeled(item, "Confirmed version", correction.version);
    labeled(item, correction.id ? "Correction " + correction.id : "Correction", correction.instruction);
    showCorrection(item, correction, closed);
    work.append(item);
  }
  const review = section("Artifacts and review");
  labeled(review, "Working directory", row.directory);
  showFiles(review, "Artifact", row.artifacts);
  if (!list(row.artifacts).length) review.append(element("p", "muted", "No artifacts yet"));
  for (const proof of list(row.evidence)) labeled(review, "Evidence", proof);
  labeled(review, "Review decision", row.review || "No decision yet");
  if (row.selection_reason) labeled(review, "Selection rationale", row.selection_reason);

  const history = section("Status history");
  const items = element("ol", "timeline");
  items.append(...timeline(row.history));
  history.append(items.childElementCount ? items : element("p", "muted", "No status changes yet"));
  root.append(task, work, review, history);
  return root;
}
function line(value, className = "") {
  const text = element("span", "line " + className, value ?? "—");
  text.title = text.textContent;
  return text;
}
function renderDetails(view) {
  if (view.detail.hidden) return;
  const old = view.content.querySelector(".timeline");
  const top = old?.scrollTop || 0;
  const remaining = old ? old.scrollHeight - top : 0;
  const focused = old === document.activeElement;
  view.content.replaceChildren(details(view.data));
  const updated = view.content.querySelector(".timeline");
  if (updated && updated.scrollHeight > updated.clientHeight) {
    updated.tabIndex = 0;
    updated.setAttribute("aria-label", "Scroll through status history");
    if (top) updated.scrollTop = updated.scrollHeight - remaining;
    if (focused) updated.focus({preventScroll: true});
  }
}
function toggle(view) {
  view.detail.hidden = !view.detail.hidden;
  view.toggle.setAttribute("aria-expanded", String(!view.detail.hidden));
  view.group.classList.toggle("expanded", !view.detail.hidden);
  renderDetails(view);
}
function createView(key) {
  const group = element("tbody");
  group.dataset.key = key;
  const main = group.insertRow();
  main.className = "main";
  const fields = ["name", "agent", "state", "checks", "current", "next", "report"];
  const cells = fields.map(field => {
    const cell = main.insertCell();
    cell.className = field;
    return cell;
  });
  const button = element("button", "expand");
  const detail = group.insertRow();
  detail.hidden = true;
  detail.className = "detail";
  detail.id = "details-" + nextId++;
  const content = detail.insertCell();
  content.colSpan = fields.length;
  button.setAttribute("aria-expanded", "false");
  button.setAttribute("aria-controls", detail.id);
  cells[0].append(button);
  const view = {group, cells, toggle: button, detail, content};
  main.addEventListener("click", event => {
    if (!button.contains(event.target) && !window.getSelection().isCollapsed) return;
    toggle(view);
  });
  return view;
}
function displayStatus(row) {
  if (!row.archived && row.invalid_source) return ["Invalid source", "red"];
  return row.verifyStop ? ["Needs verification", "amber"] : status(row.status);
}
function renderRow(view, data) {
  view.data = data;
  const {row, tool, title} = data;
  const [, agent, state, checks, current, next, report] = view.cells;
  const stopping = !row.archived && row.invalid_source;
  const [label, tone = ""] = displayStatus(row);
  const code = [row.task, row.variant].filter(Boolean).join("-");
  const round = row.round == null ? "" : " · Round " + row.round;
  const titleGroup = element("span", "title-group");
  titleGroup.append(line(title, "title"), line(code + round, "meta"));
  view.toggle.replaceChildren(titleGroup);
  const unassigned = row.status === "reserved" ? "Unregistered" : "Unassigned";
  agent.replaceChildren(line(row.agent || unassigned, "mono"), line(tool, "meta"));
  state.replaceChildren(element("span", "tag " + tone, label));
  if (row.unused) state.append(line("Not selected", "muted"));
  if (row.stale && label !== "Needs verification") state.append(element("span", "stale", "Needs verification"));
  if (row.host_stopped) state.append(element("span", "blocker", "Agent stopped"));
  if (row.pendingAcks) state.append(element("span", "awaiting", "Awaiting reply " + row.pendingAcks));
  if (row.total > 0 && Number.isInteger(row.done) && row.done >= 0 && row.done <= row.total) {
    const bar = element("progress");
    bar.max = row.total;
    bar.value = row.done;
    bar.setAttribute("aria-label", "Completed checkpoints");
    checks.replaceChildren(element("span", "mono", row.done + " / " + row.total), bar);
  } else {
    checks.replaceChildren(element("span", "muted", row.total > 0 ? "Needs verification" : "By stage"));
  }
  const work = row.invalid_source ? (stopping ? "Verify stop" : "Invalid source") : row.current;
  current.replaceChildren(line(work));
  if (row.blocker) current.append(line(row.blocker, "blocker"));
  next.replaceChildren(line(row.next));
  report.replaceChildren(row.reported_at ? timestamp(row.reported_at) : element("span", "muted", "No report yet"));
  if (row.stale && !row.reported_at && (row.started_at || row.reserved_at)) {
    report.append(line(row.started_at ? "Started" : "Reserved", "muted"), timestamp(row.started_at || row.reserved_at));
  }
  const terms = Array.from(state.children, badge => badge.textContent);
  terms.push(work);
  JSON.stringify(data, (_, value) => {
    if (typeof value === "string") terms.push(value);
    return value;
  });
  view.query = terms.join(" ").toLowerCase();
  renderDetails(view);
}
function applyFilter() {
  const q = search.value.toLowerCase().trim();
  let displayed = 0;
  const counts = filters.map(() => 0);
  for (const view of views.values()) {
    const matches = view.query.includes(q);
    filters.forEach(([, accepts], i) => {
      if (matches && accepts(view.data.row)) counts[i]++;
    });
    const visible = matches && filters[selectedFilter][1](view.data.row);
    if (!visible && view.group.contains(document.activeElement)) {
      byId("filters").children[selectedFilter].focus({preventScroll: true});
    }
    view.group.hidden = !visible;
    if (!view.group.hidden) displayed++;
  }
  Array.from(byId("filters").children).forEach((button, i) => {
    button.setAttribute("aria-pressed", String(i === selectedFilter));
    put(button.lastElementChild, String(counts[i]));
  });
  byId("empty").hidden = displayed > 0;
  put(byId("empty"), views.size ? "No variants match your filters" : "Assignments will appear here as agents start work.");
  put(byId("count"), "Showing " + displayed + " / " + views.size + " records, including earlier rounds");
}
function render(state) {
  renderSummary(state);
  const alerts = renderExchange(state);
  renderTree(state, records);
  const table = byId("tasks");
  const keys = new Set(state.rows.map(row => row.key));
  for (const [key, view] of views) {
    if (keys.has(key)) continue;
    view.group.remove();
    views.delete(key);
  }
  state.rows.forEach((row, i) => {
    const data = context(row, state);
    data.row.pendingAcks = alerts.get(row.key) || 0;
    const view = views.get(row.key) || createView(row.key);
    const signature = JSON.stringify(data);
    if (view.signature !== signature) {
      renderRow(view, data);
      view.signature = signature;
    }
    views.set(row.key, view);
    // Keep the actual buttons, expanded rows, selection and keyboard focus across polls.
    const at = table.tBodies[i];
    if (view.group !== at) table.insertBefore(view.group, at || null);
  });
  applyFilter();
  const events = timeline(state.events, true);
  byId("event-list").replaceChildren(...(events.length ? events : [element("li", "muted", "No events yet")]));
  snapshot = state;
}
function valid(state) {
  const records = items => items == null || Array.isArray(items) &&
    items.every(item => item && typeof item === "object" && !Array.isArray(item));
  return state && typeof state.id === "string" && state.id.length && Number.isSafeInteger(state.seq) &&
    records(state.messages) && list(state.messages).every(m =>
      typeof m.sender === "string" && typeof m.recipient === "string" && records(m.files)) &&
    records(state.events) && records(state.plan?.requirements) && records(state.plan?.tasks) &&
    list(state.plan?.tasks).every(task => records(task.variants)) && records(state.integration?.artifacts) &&
    records(state.integration?.assembled) && Array.isArray(state.rows) && state.rows.every(row =>
      row && typeof row.key === "string" && row.key.length && records(row.artifacts) &&
      records(row.corrections) && list(row.corrections).every(c =>
        records(c.before) && records(c.ack_artifacts) && records(c.artifacts)) &&
      records(row.history)) &&
    new Set(state.rows.map(row => row.key)).size === state.rows.length;
}
let previous;
async function sync() {
  const start = performance.now();
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 5000);
  const connection = byId("connection");
  const warning = byId("offline");
  try {
    const response = await fetch("state", {
      signal: controller.signal, cache: "no-store", credentials: "omit", redirect: "error"
    });
    if (!response.ok) throw new Error("No current state");
    const raw = await response.text();
    if (raw !== previous) {
      const state = JSON.parse(raw);
      if (!valid(state) || (snapshot && (snapshot.id !== state.id || state.seq < snapshot.seq))) {
        throw new Error("Invalid or regressed snapshot");
      }
      render(state);
      previous = raw;
    }
    warning.hidden = true;
    connection.className = "live";
    put(connection, "Live");
    put(byId("sync-time"), clock(new Date()));
  } catch {
    connection.className = "lost";
    put(connection, "Disconnected");
    put(warning, snapshot ? "No valid update. Showing the last snapshot and retrying automatically." : "No valid data yet. Retrying automatically.");
    warning.hidden = false;
  } finally {
    clearTimeout(timeout);
    setTimeout(sync, Math.max(0, 1000 - (performance.now() - start)));
  }
}

filters.forEach(([label, , hint], i) => {
  const button = element("button", "filter", label);
  button.append(element("span", "", 0));
  if (hint) button.title = hint;
  button.addEventListener("click", () => {
    selectedFilter = i;
    applyFilter();
  });
  byId("filters").append(button);
});
search.addEventListener("input", applyFilter);
byId("open-events").addEventListener("click", () => byId("events").showModal());
byId("close-events").addEventListener("click", () => byId("events").close());
document.addEventListener("keydown", event => {
  if (byId("events").open || event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
  if (event.key === "/" && event.target !== search && event.target !== query) {
    event.preventDefault();
    search.focus();
  } else if (event.key === "Escape" && event.target === search) {
    search.value = "";
    applyFilter();
  }
});
sync();
