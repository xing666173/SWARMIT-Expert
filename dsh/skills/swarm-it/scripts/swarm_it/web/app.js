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
  const hhmmss = d.toLocaleTimeString("zh-CN", {hour12: false});
  if (!full && d.toDateString() === new Date().toDateString()) return hhmmss;
  return d.toLocaleDateString("zh-CN") + " " + hhmmss;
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
  ["pending", ["待派工"]], ["reserved", ["待登记", "blue"]],
  ["running", ["执行中", "teal"]], ["blocked", ["受阻", "red"]],
  ["correcting", ["修正中", "amber"]], ["submitted", ["待复验", "blue"]],
  ["passed", ["已通过", "teal"]], ["failed", ["未通过", "red"]],
  ["superseded", ["已改派"]], ["selected", ["已采用", "solid"]],
  ["rejected", ["未采用"]], ["paused", ["已暂停", "amber"]], ["stopped", ["已停止"]]
]);
const phases = new Map([
  ["intake", ["需求分析"]],
  ["draft", ["规划中"]], ["active", ["协作中", "teal"]], ["paused", ["已暂停", "amber"]],
  ["integrating", ["集成中", "blue"]], ["delivered", ["已交付", "solid"]], ["cancelled", ["已取消"]]
]);
const persistence = new Map([
  ["host", ["宿主确认", "good"]], ["user", ["用户确认", "good"]],
  ["off", ["未开启", "bad"]]
]);
const hooks = new Map([["verified", ["已核验", "good"]], ["blocked", ["异常", "bad"]]]);
const actions = new Map(Object.entries({
  intake: "接收需求", plan: "规划", confirm: "确认", reserve: "预留名额", start: "派工", report: "回报",
  pause: "暂停", resume: "恢复", correct: "纠偏", submit: "提交", review: "复验",
  audit: "核查", stop: "停止", retry: "改派", merge: "合并", select: "采用", reject: "未采用",
  superseded: "已替代", rework: "返工", invalidate: "失效", archive: "归档",
  integration: "集成", accept: "验收", deliver: "交付", persistent: "持久模式",
  capacity: "容量", finding: "发现", config: "配置", cancel: "取消", read: "本人阅读",
  usage: "宿主用量", detail: "工作说明", trial: "评估扣账", settle: "评估结算",
  message: "协作消息", receipt: "签收反馈", resolution: "换版核实", void: "交接失效", disposition: "核实影响"
}));
const liveStatuses = new Set(["reserved", "running", "blocked", "correcting", "paused"]);
const needsAttention = r => !r.archived && (r.pendingAcks || r.stale || r.readAlert || r.verifyStop ||
  r.invalid_source || r.blocker || r.help ||
  ["blocked", "failed", "stopped", "paused"].includes(r.status));
const inProgress = r => !r.archived && !r.invalid_source && !r.host_stopped && !r.blocker &&
  ["running", "correcting"].includes(r.status);
const filters = [
  ["全部方案", () => true],
  ["进行中", inProgress, "执行中或修正中，受阻、来源失效或代理已停止的除外"],
  ["需关注", needsAttention, "待回执、受阻、求助、复验失败、停止、暂停、来源失效、阅读缺漏或回报待核实"],
  ["待复验", r => !r.archived && !r.invalid_source && r.status === "submitted"],
  ["已采用", r => r.status === "selected"]
];
const status = code => statuses.get(code) || [code || "未知"];
const views = new Map();
let snapshot, selectedFilter = 0, nextId = 1;
const search = byId("search");
const goal = byId("goal"), goalToggle = byId("goal-toggle");

function openGoal(open) {
  goal.classList.toggle("open", open);
  goalToggle.setAttribute("aria-expanded", String(open));
  put(goalToggle, open ? "收起目标" : "展开完整目标");
}
goalToggle.addEventListener("click", () => openGoal(!goal.classList.contains("open")));
function measureGoal() {
  goalToggle.hidden = !goal.classList.contains("open") && goal.scrollHeight <= goal.clientHeight + 1;
}
new ResizeObserver(measureGoal).observe(goal);

function gate(name, [description, tone = "unknown"] = ["待核实"]) {
  const group = element("div");
  group.append(element("dt", "", name), element("dd", tone, description));
  return group;
}
function usage(label, counts, native = false) {
  const box = element("div", "usage");
  box.append(element("strong", "", native ? label : label + "线程累计用量 · Token"));
  const fields = [["cached", "缓存输入"], ["input", "未缓存输入"], ["output", "输出"], ["total", "合计"]];
  const measured = n => Number.isSafeInteger(n) && n >= 0;
  if (!fields.some(([key]) => measured(counts?.[key]))) {
    box.append(element("span", "muted", "宿主数据不可用"));
    return box;
  }
  const values = element("dl");
  for (const [key, title] of fields) {
    const value = counts[key];
    values.append(gate(title, measured(value) ? [value.toLocaleString("zh-CN"), "mono"] : ["不可用", "muted"]));
  }
  box.append(values);
  if (counts.at) box.append(element("span", "muted", "采集于 " + clock(counts.at)));
  return box;
}
function renderBudget(budget) {
  const box = byId("budget");
  box.hidden = !budget;
  if (!budget) return;
  const values = [];
  for (const [title, quota] of [["总计", budget], ["探索", budget.explore], ["终评预留", budget.final]]) {
    if (quota) values.push(gate(title, [`已用 ${quota.used} / ${quota.limit} · 剩余 ${quota.left}`, "plain"]));
  }
  if (budget.pending) values.push(gate("未结编号", [budget.pending, "unknown"]));
  box.querySelector("dl").replaceChildren(...values);
}
const nativeKinds = new Map(Object.entries({
  start: "启动", stop: "停止", tool_start: "调用", tool_end: "返回", compact_start: "开始压缩",
  compact_end: "结束压缩", restore: "恢复", message: "消息", usage: "用量", interrupt: "中断"
}));
const nativeStatus = new Map(Object.entries({
  ok: "成功", error: "失败", denied: "已拒绝", sent: "已发送", received: "已入箱",
  completed: "完成", interrupted: "已中断", cancelled: "已取消", aborted: "已终止"
}));
const nativeDirections = new Map([["peer", "横向"], ["up", "上行"], ["down", "下行"]]);
const nativeFilter = byId("native-filter");
function renderNativeEvents(events) {
  const mode = nativeFilter.value;
  const visible = events.filter(({kind}) => {
    if (mode === "session") return ["start", "stop", "compact_start", "compact_end", "restore", "interrupt"].includes(kind);
    if (mode === "tool") return kind === "tool_start" || kind === "tool_end";
    return mode === "all" || mode === kind;
  });
  const items = visible.reverse().map(event => {
    const item = element("li");
    const route = event.kind === "message" && event.target ? show(event.agent) + " → " + event.target : event.agent;
    const detail = [route, event.tool].filter(Boolean).join(" · ");
    const direction = nativeDirections.get(event.direction);
    const tag = direction ? (event.direction === "peer" ? "tag teal" : "tag blue") : "tag";
    const outcome = ["error", "denied"].includes(event.status) ? "native-error" : "muted";
    item.append(element("time", "mono", clock(event.at)),
      element("span", tag, direction || nativeKinds.get(event.kind) || event.kind),
      element("span", "", detail), element("span", outcome, nativeStatus.get(event.status) || event.status || ""));
    return item;
  });
  byId("native-events").replaceChildren(...(items.length ? items : [element("li", "muted", "暂无匹配的事件")]));
}
nativeFilter.addEventListener("change", () => renderNativeEvents(list(snapshot?.dsh?.events)));

function renderNative(state) {
  const panel = byId("native");
  panel.hidden = byId("host-name").hidden = state.host !== "dsh";
  put(byId("net-label"), panel.hidden ? "协作关系" : "账本协作关系");
  put(byId("exchange-label"), panel.hidden ? "协作记录" : "账本协作记录");
  if (panel.hidden) return;
  const native = state.dsh;
  const events = list(native?.events);
  const counts = list(native?.usage);
  const messages = events.filter(event => event.kind === "message").length;
  const totals = native?.message_counts;
  const traffic = totals ? `累计发送 ${totals.sent} 条、入箱 ${totals.received} 条 · ` : "";
  put(byId("native-counts"), native
    ? `快照 #${native.seq} · ${traffic}最近 ${events.length} 条动态中含消息事件 ${messages} 条`
    : "暂未取得宿主快照");
  byId("native-body").hidden = !native;
  put(byId("native-tokens"), "宿主用量 · Token" + (counts.length ? `（${counts.length} 名）` : ""));
  renderNativeEvents(events);
  const agents = counts.map(entry => usage(entry.agent, entry, true));
  const labels = element("div", "native-columns muted");
  labels.setAttribute("aria-hidden", "true");
  for (const label of ["代理", "缓存输入", "未缓存输入", "输出", "合计", "最近更新"]) {
    labels.append(element("span", "", label));
  }
  byId("native-usage").replaceChildren(...(agents.length ? [labels, ...agents] : [element("p", "muted", "宿主用量不可用")]));
}

function renderSummary(state) {
  const plan = state.plan || {};
  const g = state.gates || {};
  const [label, color = ""] = phases.get(state.phase) || [state.phase || "未知"];
  put(byId("phase"), label);
  byId("phase").className = "tag " + color;
  put(byId("run-id"), state.id);
  put(byId("version"), plan.version ? "计划 " + plan.version : "");
  if (!snapshot || snapshot.plan?.goal !== plan.goal) {
    openGoal(false);
    put(goal, plan.goal || "尚未记录任务目标");
    measureGoal();
  }
  put(byId("snapshot"), "快照 #" + state.seq + "　更新于 " + clock(state.updated_at, true));
  byId("main-usage").replaceChildren(usage("主代理", state.usage));
  byId("main-usage").hidden = state.host === "dsh" && !state.usage;
  renderBudget(state.budget);
  const participation = byId("participation");
  const counts = state.participation;
  participation.hidden = !counts || ![counts.minimum, counts.distinct, counts.peak].every(Number.isSafeInteger);
  if (!participation.hidden) {
    // Historical runs may have finished under an earlier participation policy.
    const closed = state.phase === "delivered" || state.phase === "cancelled";
    const minimum = closed ? "" : " · 最低要求 " + counts.minimum + " 名";
    const wave = !closed && state.capacity > 0 && state.capacity < counts.minimum ?
      " · 单批名额不足，分批累计" : "";
    const reviewed = Number.isSafeInteger(counts.reviewed) ? " · 已提交并复验 " + counts.reviewed + " 名" : "";
    const fresh = !closed && counts.fresh_needed > 0 ? " · 至少还需新增 " + counts.fresh_needed + " 名" : "";
    put(participation, "本版已登记 " + counts.distinct + " 名子代理" + reviewed + minimum +
      " · 登记在途峰值 " + counts.peak + wave + fresh);
  }
  byId("gates").replaceChildren(
    gate("计划", state.confirmed === true ? ["已确认", "good"] : ["待确认"]),
    gate(state.host === "dsh" ? "持续执行" : "持久模式", persistence.get(g.persistent)),
    gate(state.host === "dsh" ? "事件插件" : "Hooks", hooks.get(g.hooks)),
    gate("并发上限", [Number.isInteger(state.capacity) && state.capacity > 0 ? String(state.capacity) : "待核实", "plain"])
  );
  const issues = [...list(g.issues)];
  if (state.phase === "cancelled") {
    issues.splice(0, issues.length, "取消依据 · " + show(state.cancel_reason));
  }
  if (state.phase === "paused" && state.pause_reason && state.pause_reason !== issues.join(" · ")) {
    issues.unshift("暂停原因 · " + state.pause_reason);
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
  put(block.querySelector("summary"), "集成与最终验收　" + verified + " / " + criteria.length + " 项已复验");
  const files = section("交付物");
  labeled(files, "集成目录", integration.directory);
  for (const item of list(integration.artifacts)) labeled(files, "整合产物", item.path);
  for (const item of list(integration.assembled)) labeled(files, "定制交付", item.path);
  const checks = section("按需求复验");
  for (const item of criteria) {
    labeled(checks, item.id, item.text);
    labeled(checks, "验收证据", Object.hasOwn(acceptance, item.id) ? acceptance[item.id] : "待复验");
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
    if (current === "已派工，等待首报") current = "未收到首报";
    if (current === "等待原生代理启动") current = "未登记代理";
  }
  if (state.phase === "cancelled" && !historical) {
    next = "任务已取消，保留记录";
    if (!row.agent && !row.reported_at && current === "等待分派") current = "未派工";
  } else if (row.invalid_source) {
    if (archived) next = "保留已失效合并稿";
    else next = verifyStop ? "核实停工依据并记录停止" : "通知代理在安全点停止";
  } else if (historical) {
    next = "保留历史记录";
  } else if (verifyStop) {
    next = paused ? "核实停工依据并记录停止" : "核对证据后提交或记录停止";
  } else if (live && row.status === "reserved") {
    if (current === "等待原生代理启动") current = "尚未登记代理";
    next = "核实启动情况后登记或记录停止";
  } else if (paused && !archived && row.status === "stopped") {
    next = "核实停工依据，恢复后按需改派";
  } else if (paused && !archived && ["failed", "submitted"].includes(row.status)) {
    next = "恢复后" + next;
  } else if (unused && next === "返工或改派") {
    next = "已采用 " + chosen + "，保留本稿失败证据";
  }
  return {
    ...row, current, next, unused, archived, verifyStop,
    stale: live && row.stale,
    host_stopped: live && row.host_stopped
  };
}

const sharedFiles = ["task_plan.md", "findings.md", "progress.md", "subExcel.md"];
function readStatus(row) {
  const record = row.readback;
  if (!record || (!record.at && !list(record.files).length)) {
    return row.readRequired ? ["待阅读 0 / 4", "unknown", true] : ["无阅读记录", "muted", false];
  }
  const files = list(record.files);
  const count = sharedFiles.filter(name => files.includes(name)).length;
  const scope = count + " / " + sharedFiles.length;
  if (record.stale || (row.version && record.version !== row.version) ||
      (record.actor && record.actor !== row.agent) || (record.key && record.key !== row.key)) {
    return ["阅读过期 " + scope, "unknown", true];
  }
  if (count < sharedFiles.length) return ["待补读 " + scope, "unknown", true];
  if (!record.at || Number.isNaN(Date.parse(record.at)) || !Number.isSafeInteger(record.seq) ||
      !record.version || record.stale !== false) return ["阅读待核对", "unknown", true];
  return ["已读 " + scope, "good", false];
}

// Only display live routes supplied by the ledger, never derive them from a shared dependency.
function contactDirectory(state) {
  const directory = new Map();
  if (state.phase !== "active" || !state.confirmed) return directory;
  const version = state.plan?.version;
  const active = state.rows.filter(row => (!row.version || row.version === version) &&
    ["running", "blocked", "correcting"].includes(row.status) && !row.host_stopped && !row.invalid_source);
  const byKey = new Map(active.map(row => [row.key, row]));
  const projection = state.coordination;
  const peers = projection?.version === version && projection?.seq === state.seq ? projection.peers : null;
  const add = (key, other) => {
    const row = byKey.get(key), contact = byKey.get(other);
    if (!row || !contact || row.task === contact.task) return;
    directory.get(key).add(other);
  };
  for (const row of active) {
    if (Array.isArray(row.contacts) || Array.isArray(peers)) directory.set(row.key, new Set());
    for (const contact of list(row.contacts)) add(row.key, contact.key);
  }
  for (const link of list(peers)) {
    if (!link?.active) continue;
    if (!byKey.get(link.left)?.contacts) add(link.left, link.right);
    if (!byKey.get(link.right)?.contacts) add(link.right, link.left);
  }
  return directory;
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
    native: state.host === "dsh",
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
  ["all", "全部"], ["peer", "横向"], ["up", "上行"], ["down", "下行"], ["correct", "纠偏"]
]);
const messageKinds = new Map([["handoff", "交接"], ["feedback", "反馈"], ["note", "消息"]]);
const states = new Map([
  ["pending", ["待回执", "amber"]], ["accepted", ["已签收", "teal"]],
  ["rejected", ["拒收待主代理核查", "red"]], ["closed", ["已处理", "teal"]],
  ["linked", ["已关联纠偏", "amber"]],
  ["replaced", ["已换版 · 待签收", "blue"]], ["impact", ["已失效 · 待核查影响", "red"]],
  ["void", ["已失效", ""]], ["editing", ["已回执 · 修正中", "blue"]],
  ["checking", ["已提交 · 待复验", "blue"]], ["failed", ["复验未通过", "red"]],
  ["passed", ["复验通过", "teal"]], ["reviewed", ["已复验", ""]]
]);
const isOpen = item => ["pending", "rejected", "linked", "replaced", "impact", "editing", "checking"].includes(item.status);
const signedHandoff = item => item.entry.kind === "handoff" && item.status === "accepted";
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
    const size = Number.isInteger(file.size) ? " · " + file.size.toLocaleString("zh-CN") + " B" : "";
    labeled(parent, label, show(file.path) + size);
    if (file.sha256) parent.append(element("code", "hash", "SHA-256 " + file.sha256));
  }
}
function showCorrection(parent, c, closed) {
  if (c.message) labeled(parent, "关联消息", c.message);
  showFiles(parent, "指令前", c.before);
  labeled(parent, "代理回执", c.ack || (closed ? "无回执" : "待回执"));
  if (c.ack_at) labeled(parent, "回执时间", clock(c.ack_at));
  if (JSON.stringify(c.before) !== JSON.stringify(c.ack_artifacts)) showFiles(parent, "回执稿", c.ack_artifacts);
  if (c.submitted_at) labeled(parent, "提交时间", clock(c.submitted_at));
  if (c.evidence) labeled(parent, "修正证据", c.evidence);
  showFiles(parent, "修正稿", c.artifacts);
  labeled(parent, "复验结果", c.retest || (closed ? "未复验" : "待复验"));
  if (c.retested_at) labeled(parent, "复验时间", clock(c.retested_at));
}
function exchangeLine(item) {
  const {entry, direction, sender, recipient, status, version} = item;
  const node = element("li");
  node.dataset.direction = direction;
  const top = element("div", "exchange-head");
  const [state, tone] = states.get(status) || ["待核实", "amber"];
  const kind = direction === "correct" ? "修正指令" : messageKinds.get(entry.kind) || entry.kind;
  top.append(element("span", "tag " + tone, state),
    element("b", "", sender + " → " + recipient),
    element("span", "meta", [version, entry.id, channels.get(direction), kind].filter(Boolean).join(" · ")),
    timestamp(entry.at));
  node.append(top);
  if (direction === "correct") {
    labeled(node, "指令", entry.instruction);
    showCorrection(node, entry, status === "void");
  } else {
    if (entry.reply_to) labeled(node, "回复", entry.reply_to);
    if (entry.source) labeled(node, "代交来源", entry.source);
    if (entry.correction) labeled(node, "关联纠偏", entry.sender + " · " + entry.correction);
    if (entry.replaces) labeled(node, "替换原件", entry.replaces);
    if (entry.replacement) labeled(node, "换版消息", entry.replacement);
    labeled(node, "正文", entry.text);
    if (entry.directory) labeled(node, "来源目录", entry.directory);
    showFiles(node, "随附文件", entry.files);
    if (entry.ack) labeled(node, "回执", entry.ack);
    if (entry.ack_at) labeled(node, "回执时间", clock(entry.ack_at));
    if (entry.resolution) labeled(node, "处理结果", entry.resolution);
    if (entry.resolved_at) labeled(node, "处理时间", clock(entry.resolved_at));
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
    if (select === "handoff" && !signedHandoff(item)) return false;
    if (!["all", "open", "done", "handoff"].includes(select) && item.status !== select) return false;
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
  const actor = key => key === "main" ? "主代理" : [key, rows.get(key)?.agent].filter(Boolean).join(" · ");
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
    put(byId("exchange-counts"), "横向 " + totals.peer + "　上行 " + totals.up + "　下行 " +
      totals.down + "　纠偏 " + totals.correct);
    put(byId("exchange-alert"), unresolved ? "未解决 " + unresolved + " · 待回执 " + pending : "无待处理");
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
function readingDetails(row) {
  const record = row.readback;
  const box = element("div", "reading");
  const [label, tone] = readStatus(row);
  const heading = element("h3", "", "本人阅读");
  heading.append(element("span", tone, label));
  box.append(heading);
  if (!record || (!record.at && !list(record.files).length)) return box;
  if (record.actor || record.key) labeled(box, "阅读人", [record.actor, record.key].filter(Boolean).join(" · "));
  labeled(box, "读取版本", show(record.version) + " · 快照 #" + show(record.seq));
  const when = element("div", "pair");
  when.append(element("strong", "", "读取时间"), timestamp(record.at));
  box.append(when);
  const ranges = list(record.files).map(name => {
    const lines = list(record.ranges?.[name]);
    return lines.length ? name + " · 第 " + lines.join("、") + " 行" : name;
  });
  labeled(box, "读取范围", ranges.join("\n") || "未记录");
  const missing = sharedFiles.filter(file => !list(record.files).includes(file));
  if (missing.length) labeled(box, "缺少记录", missing.join("、"));
  return box;
}
function details(data) {
  const {row, title, tool, reason, requirements, dependencies, checks, acceptance} = data;
  const root = element("div", "detail-grid");
  const task = section("任务与依据");
  labeled(task, "任务", title);
  labeled(task, "分工", [row.version, row.key, row.agent].filter(Boolean).join(" · "));
  if (row.replaces) labeled(task, "接替轮次", row.replaces);
  for (const req of requirements) {
    labeled(task, show(req.id), req.text || "未记录说明");
    if (req.acceptance) labeled(task, "验收标准", req.acceptance);
  }
  if (acceptance) labeled(task, "任务验收", acceptance);
  labeled(task, "上游依赖", dependencies.join("、") || "未列出");
  labeled(task, "执行工具", tool);
  if (reason) labeled(task, "分工说明", reason);
  if (checks.length) labeled(task, "检查点", checks.map(show).join(" → "));
  if (data.contacts) labeled(task, "可联系", data.contacts.join("、") || "暂无在途同伴");
  if (list(row.sources).length) labeled(task, "合并来源", row.sources.join("、"));
  if (list(row.previous_sources).length) labeled(task, "原稿来源", row.previous_sources.join("、"));

  const work = section("执行与纠偏");
  const authors = new Map([["worker", "子代理本人"], ["main", "主代理"]]);
  if (row.reported_by) labeled(work, "回报人", authors.get(row.reported_by) || "未知");
  if (row.invalid_source) labeled(work, "失效来源", row.invalid_source);
  labeled(work, row.invalid_source ? "上次工作" : "当前工作", row.current);
  if (row.completed) labeled(work, "完成说明", row.completed);
  labeled(work, "下一步", row.next);
  if (row.blocker) labeled(work, "阻塞原因", row.blocker);
  if (row.help) labeled(work, "请求协助", row.help);
  if (row.agent || row.readback) work.append(readingDetails(row));
  const closed = row.archived || row.invalid_source || row.status === "stopped";
  for (const correction of list(row.corrections)) {
    const item = element("div", "correction");
    const [state, tone] = states.get(correctionStatus(correction, closed));
    item.append(timestamp(correction.at), element("span", "tag " + tone, state));
    if (correction.version) labeled(item, "确认版", correction.version);
    labeled(item, correction.id ? "修正指令 " + correction.id : "修正指令", correction.instruction);
    showCorrection(item, correction, closed);
    work.append(item);
  }
  const review = section("产物与验收");
  if (row.submitted_by) labeled(review, "提交人", authors.get(row.submitted_by) || "未知");
  labeled(review, "工作目录", row.directory);
  showFiles(review, "产物", row.artifacts);
  if (!list(row.artifacts).length) review.append(element("p", "muted", "暂无产物"));
  for (const proof of list(row.evidence)) labeled(review, "证据", proof);
  labeled(review, "评审结论", row.review || "尚无结论");
  if (row.selection_reason) labeled(review, "采用理由", row.selection_reason);
  if (row.usage || (row.agent && !data.native)) review.append(usage("子代理", row.usage));

  const history = section("状态历史");
  const items = element("ol", "timeline");
  items.append(...timeline(row.history));
  history.append(items.childElementCount ? items : element("p", "muted", "暂无状态记录"));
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
    updated.setAttribute("aria-label", "滚动查看状态历史");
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
  if (!row.archived && row.invalid_source) return ["来源失效", "red"];
  return row.verifyStop ? ["待核实", "amber"] : status(row.status);
}
function renderRow(view, data) {
  view.data = data;
  const {row, tool, title} = data;
  const [, agent, state, checks, current, next, report] = view.cells;
  const stopping = !row.archived && row.invalid_source;
  const [label, tone = ""] = displayStatus(row);
  const code = [row.task, row.variant].filter(Boolean).join("-");
  const round = row.round == null ? "" : " · 第 " + row.round + " 轮";
  const titleGroup = element("span", "title-group");
  titleGroup.append(line(title, "title"), line(code + round, "meta"));
  view.toggle.replaceChildren(titleGroup);
  const unassigned = row.status === "reserved" ? "未登记" : "未分配";
  agent.replaceChildren(line(row.agent || unassigned, "mono"), line(tool, "meta"));
  state.replaceChildren(element("span", "tag " + tone, label));
  if (row.unused) state.append(line("未采用", "muted"));
  if (row.stale && label !== "待核实") state.append(element("span", "stale", "待核实"));
  if (row.host_stopped) state.append(element("span", "blocker", "代理已停止"));
  if (row.pendingAcks) state.append(element("span", "awaiting", "待回执 " + row.pendingAcks));
  if (row.total > 0 && Number.isInteger(row.done) && row.done >= 0 && row.done <= row.total) {
    const bar = element("progress");
    bar.max = row.total;
    bar.value = row.done;
    bar.setAttribute("aria-label", "已完成检查点");
    checks.replaceChildren(element("span", "mono", row.done + " / " + row.total), bar);
  } else {
    checks.replaceChildren(element("span", "muted", row.total > 0 ? "待核实" : "按阶段"));
  }
  const work = row.invalid_source ? (stopping ? "待核实停工" : "来源失效") : row.current;
  current.replaceChildren(line(work));
  if (row.blocker) current.append(line(row.blocker, "blocker"));
  if (row.help) current.append(line("求助 · " + row.help, "blocker"));
  next.replaceChildren(line(row.next));
  report.replaceChildren(row.reported_at ? timestamp(row.reported_at) : element("span", "muted", "暂无回报"));
  if (row.stale && !row.reported_at && (row.started_at || row.reserved_at)) {
    report.append(line(row.started_at ? "启动于" : "预留于", "muted"), timestamp(row.started_at || row.reserved_at));
  }
  if (row.agent || row.readback) {
    const [text, color] = readStatus(row);
    const read = element("span", "read-state " + color, text);
    if (row.readback?.at) read.title = [row.readback.version, clock(row.readback.at, true)].join(" · ");
    report.append(read);
  }
  const terms = Array.from(state.children, badge => badge.textContent);
  terms.push(work, report.textContent);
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
  put(byId("empty"), views.size ? "没有符合筛选条件的方案" : "尚无方案，派工记录将自动显示在这里");
  put(byId("count"), "显示 " + displayed + " / " + views.size + " 条记录，含历史轮次");
}
function render(state) {
  renderSummary(state);
  renderNative(state);
  const alerts = renderExchange(state);
  const contacts = contactDirectory(state);
  renderTree(state, records, contacts);
  const table = byId("tasks");
  const keys = new Set(state.rows.map(row => row.key));
  for (const [key, view] of views) {
    if (keys.has(key)) continue;
    view.group.remove();
    views.delete(key);
  }
  state.rows.forEach((row, i) => {
    const data = context(row, state);
    if (contacts.has(row.key)) data.contacts = Array.from(contacts.get(row.key));
    data.row.readRequired = state.workflow === 2 && !row.local && !data.row.archived && !data.row.verifyStop &&
      ["running", "blocked", "correcting"].includes(row.status);
    data.row.readAlert = Boolean(row.agent && liveStatuses.has(row.status) && readStatus(row)[2]);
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
  byId("event-list").replaceChildren(...(events.length ? events : [element("li", "muted", "暂无动态")]));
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
      records(row.contacts) && (row.readback == null || (Array.isArray(row.readback.files) &&
        row.readback.files.every(name => typeof name === "string"))) &&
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
    put(connection, "自动同步");
    put(byId("sync-time"), clock(new Date()));
  } catch {
    connection.className = "lost";
    put(connection, "同步中断");
    put(warning, snapshot ? "未收到有效更新，保留上次快照。正在自动重试。" : "暂未获取有效数据，正在自动重试。");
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
