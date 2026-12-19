"use strict";

// A task tree and its cross-links have different semantics. Only recorded messages
// can draw a green link. Approvals, dependency edges and receipts do not add traffic.
const renderTree = (() => {
  const id = key => document.getElementById("net-" + key);
  const panel = document.getElementById("network");
  const plot = id("plot"), root = id("root"), nodes = id("nodes"), svg = id("links");
  const tabs = {all: "全部", peer: "横向", down: "下行", up: "上行", correct: "纠偏"};
  const symbols = {peer: "⇄", down: "↓", up: "↑", correct: "↺"};
  let selected = "", kind = "all", version, frame, entries, actions, links = [], traffic;
  let cache = "", contacts, contactPairs;
  const buttons = new Map();
  const actor = key => key === "main" ? "主代理" : key;
  const bounds = node => node.getBoundingClientRect();
  function draw(name, attrs) {
    const el = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, String(value));
    svg.append(el);
    return el;
  }
  function paint() {
    if (!buttons.size || !plot.offsetWidth) return;
    const box = bounds(plot);
    const boxOf = el => {
      const r = bounds(el);
      return {
        x: Math.round(r.left - box.left + r.width / 2),
        y: Math.round(r.top - box.top + r.height / 2),
        t: r.top - box.top, l: r.left - box.left, b: r.bottom - box.top, r: r.right - box.left
      };
    };
    const first = boxOf(root);
    const coords = new Map(Array.from(buttons, ([k, btn]) => [k, boxOf(btn)]));
    const vertical = getComputedStyle(nodes).flexDirection === "column";
    svg.replaceChildren();
    svg.setAttribute("viewBox", "0 0 " + box.width + " " + box.height);
    const line = (d, cls) => draw("path", {d, class: cls});
    // Coordinate pairs come from layout only. No task data is inserted into an SVG attribute.
    const branch = (box, on) => {
      const mid = Math.round((first.b + box.t) / 2);
      const x = first.l + 9;
      const path = vertical ? "M" + x + " " + first.b + " V" + box.y + " H" + box.l :
        "M" + first.x + " " + first.b + " V" + mid + " H" + box.x + " V" + box.t;
      line(path, on ? "net-active" : "net-branch");
    };
    for (const box of coords.values()) branch(box, false);
    if (selected && coords.has(selected)) branch(coords.get(selected), true);
    // Arrowheads encode recorded traffic only, never the reporting relationship alone.
    for (const [key, cell] of coords) {
      const counts = traffic.get(key);
      const pt = (offset, distance) => vertical ? (cell.l - distance) + " " + (cell.y + offset) :
        (cell.x + offset) + " " + (cell.t - distance);
      if (counts.down || counts.correct) {
        line("M" + pt(-4, 7) + " L" + pt(0, 2) + " L" + pt(4, 7),
          counts.correct ? "net-correct" : "net-active");
      }
      if (counts.up) line("M" + pt(-4, 11) + " L" + pt(0, 16) + " L" + pt(4, 11), "net-active");
    }
    const visible = selected ? links.filter(l => l.a === selected || l.b === selected) : links;
    for (const [i, link] of visible.entries()) {
      const a = coords.get(link.a), b = coords.get(link.b);
      if (!a || !b) continue;
      const lane = 15 + 6 * (i % 4);
      const pt = (u, v) => vertical ? v + " " + u : u + " " + v;
      const from = vertical ? a.y : a.x, to = vertical ? b.y : b.x;
      const side = vertical ? a.r : a.b, end = vertical ? b.r : b.b;
      const track = Math.max(side, end) + lane;
      const start = "M" + pt(from, side) + " L" + pt(from, track - 7);
      const sign = Math.sign(to - from);
      const route = start + " Q" + pt(from, track) + " " + pt(from + sign * 7, track) +
        " L" + pt(to - sign * 7, track) + " Q" + pt(to, track) + " " + pt(to, track - 7) +
        " L" + pt(to, end + 2);
      line(route, "net-peer");
      const head = (u, v) => line("M" + pt(u - 4, v + 7) + " L" + pt(u, v + 2) +
        " L" + pt(u + 4, v + 7), "net-peer");
      head(to, end);
      if (link.back) head(from, side);
      if (visible.length === 1 && !vertical) {
        const x = (from + to) / 2;
        const label = String(link.count);
        const size = 20 + label.length * 7;
        draw("rect", {x: x - size / 2, y: track - 9, width: size, height: 18, rx: 9});
        draw("text", {x, y: track + 4, "text-anchor": "middle"}).textContent = label;
      }
    }
  }
  function schedule() {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(paint);
  }
  const resize = new ResizeObserver(schedule);
  resize.observe(plot);
  resize.observe(nodes);
  function select(key) {
    selected = key && key === selected ? "" : key;
    for (const [k, el] of buttons) el.setAttribute("aria-pressed", String(k === selected));
    root.setAttribute("aria-pressed", String(!selected));
    const peers = links.filter(l => selected === l.a || selected === l.b).flatMap(l => [l.a, l.b]);
    for (const [k, el] of buttons) el.classList.toggle("net-related", k !== selected && peers.includes(k));
    schedule();
    updateLog();
  }
  root.addEventListener("click", () => { kind = "all"; select(""); });
  nodes.addEventListener("focusin", event => {
    if (event.target.matches(".net-node:focus-visible")) {
      event.target.scrollIntoView({block: "nearest", inline: "nearest"});
    }
  });
  id("fold").addEventListener("click", () => {
    const body = id("body");
    body.hidden = !body.hidden;
    id("fold").textContent = body.hidden ? "展开关系图" : "收起关系图";
    id("fold").setAttribute("aria-expanded", String(!body.hidden));
    if (!body.hidden) schedule();
  });
  for (const [key, name] of Object.entries(tabs)) {
    const el = document.createElement("button");
    el.dataset.kind = key;
    el.type = "button";
    el.textContent = (symbols[key] ? symbols[key] + " " : "") + name;
    el.append(document.createElement("b"));
    el.addEventListener("click", () => { kind = key; updateLog(); });
    id("switch").append(el);
  }
  function metrics(items) {
    const peers = contacts.get(selected);
    const count = direction => items.filter(e => e.item.direction === direction).length;
    const available = selected ? peers?.size : contactPairs;
    id("metrics").replaceChildren(
      gate(selected ? "可联系同伴" : "可联系分工对", [available ?? "—", "plain"]),
      gate("横向消息", [count("peer"), "good"]),
      gate("纵向消息", [count("up") + count("down"), "vertical"]),
      gate("已签收交接", [items.filter(e => signedHandoff(e.item)).length, "good"])
    );
    const names = id("contacts");
    names.hidden = !selected;
    if (selected) {
      const heading = element("strong", "", selected + " 可联系");
      const targets = peers?.size ? Array.from(peers, key => element("span", "mono", key)) :
        [element("span", "muted", peers ? "暂无在途同伴" : "当前无可用目录")];
      names.replaceChildren(heading, ...targets);
    }
  }
  function updateLog() {
    const items = entries.filter(e => !selected || e.from === selected || e.to === selected);
    metrics(items);
    for (const button of id("switch").children) {
      const key = button.dataset.kind;
      const n = key === "all" ? items.length : items.filter(e => e.item.direction === key).length;
      put(button.lastElementChild, String(n));
      button.setAttribute("aria-pressed", String(key === kind));
    }
    put(id("picked"), selected ? "聚焦 " + selected + " · 再选取消" : "全部分工");
    const messageIds = new Set(items.filter(e => e.item.direction !== "correct").map(e => e.item.entry.id));
    const tasks = actions.filter(a => !selected || selected === a.actor || selected === a.key ||
      (typeof a.id === "string" && /^M[0-9]+$/.test(a.id) && messageIds.has(a.id)));
    const log = id("log");
    const subset = items.filter(e => kind === "all" || e.item.direction === kind);
    const signature = JSON.stringify([version, selected, kind, tasks, subset]);
    if (signature === cache) return;
    cache = signature;
    id("actions").replaceChildren(...tasks.map(a => {
      const todo = element("p", a.priority === "urgent" ? "net-urgent" : "");
      todo.append(element("b", "", ["待 " + actor(a.actor),
        [a.key !== a.actor ? a.key : "", a.id !== a.key ? a.id : ""].filter(Boolean).join(" / ")].filter(Boolean).join(" · ")),
        document.createTextNode(" " + show(a.action)));
      return todo;
    }));
    const open = new Set([...log.querySelectorAll("details[open]")].map(d => d.dataset.key));
    const oldScroll = log.scrollTop;
    const focus = log.contains(document.activeElement) && document.activeElement.closest("details")?.dataset.key;
    let next;
    const lines = subset.map(({item, from, to}) => {
      const {entry, direction} = item;
      const key = JSON.stringify([version, from, to, entry.id]);
      const detail = element("details", "net-line");
      detail.dataset.key = key;
      detail.dataset.direction = direction;
      const head = element("summary");
      const [label, tone] = states.get(item.status) || ["待核实", "amber"];
      const route = actor(from) + " → " + actor(to);
      const text = entry.instruction || entry.text;
      const content = element("span", "net-preview", text);
      content.title = show(text);
      head.append(element("span", "net-dir", symbols[direction] + " " + tabs[direction]),
        element("b", "net-route", route), element("span", "mono", entry.id), content,
        element("span", "tag " + (tone || ""), label), timestamp(item.updated));
      if (key === focus) next = head;
      detail.append(head);
      const fill = () => {
        if (detail.open && !detail.querySelector("ol")) {
          const more = element("ol", "net-more");
          more.append(exchangeLine(item));
          detail.append(more);
        }
      };
      detail.open = open.has(key);
      detail.addEventListener("toggle", fill);
      fill();
      return detail;
    });
    log.replaceChildren(...(lines.length ? lines : [element("p", "net-none", "当前范围暂无协作记录")]));
    log.scrollTop = focus || open.size ? oldScroll : 0;
    if (focus) (next || root).focus({preventScroll: true});
  }
  function populate(btn, row, title, count, competitive) {
    const [label, tone] = displayStatus(row);
    const top = element("span", "net-id");
    top.append(element("b", "mono", row.key),
      element("span", "tag " + (tone || ""), label));
    if (row.stale && label !== "待核实") top.append(element("span", "tag amber", "待核实"));
    const line = element("strong", "net-task", title);
    const person = row.agent || (row.local ? "本地执行" : "尚未登记");
    const who = element("span", "net-person", (competitive ? "同题 · " : "") + person);
    who.title = show(person);
    const totals = element("span", "net-stats");
    for (const key of ["down", "up", "peer", "correct"]) {
      const stat = element("span", "", symbols[key] + " " + count[key]);
      stat.dataset.kind = key;
      stat.title = tabs[key] + " " + count[key];
      stat.setAttribute("aria-label", stat.title);
      totals.append(stat);
    }
    btn.title = [row.key, title, person, row.current].filter(Boolean).join(" · ");
    btn.replaceChildren(top, line, who, totals);
  }
  return function render(state, records, directory) {
    const v = state.plan?.version;
    const rows = state.rows.filter(r => (!r.version || r.version === v) && r.status !== "superseded");
    panel.hidden = rows.length === 0;
    const keys = new Set(rows.map(r => r.key));
    if (version !== v || !keys.has(selected)) {
      selected = "";
      if (version !== v) kind = "all";
      version = v;
    }
    for (const [key, btn] of buttons) {
      if (keys.has(key)) continue;
      if (btn === document.activeElement) root.focus({preventScroll: true});
      btn.remove();
      buttons.delete(key);
    }
    if (!rows.length) return;
    contacts = directory;
    const routes = new Set();
    for (const [key, peers] of contacts) {
      for (const other of peers) routes.add(JSON.stringify([key, other].sort()));
    }
    contactPairs = contacts.size || state.phase !== "active" ? routes.size : null;
    const analysis = state.coordination;
    const fit = analysis && analysis.seq === state.seq && analysis.version === v;
    actions = fit ? list(analysis.actions).filter(a => a && a.actor && a.action) : [];
    entries = records.filter(item => !item.version || item.version === v).map(item => ({
      item, from: item.entry.sender || "main", to: item.recipientKey || item.entry.recipient
    }));
    const pairs = new Map();
    const byNode = new Map(rows.map(r => [r.key, {up: 0, down: 0, peer: 0, correct: 0}]));
    for (const {item, from, to} of entries) {
      for (const key of [from, to]) if (keys.has(key)) byNode.get(key)[item.direction]++;
      if (item.direction !== "peer" || !keys.has(from) || !keys.has(to) || from === to) continue;
      const index = JSON.stringify([from, to].sort());
      if (!pairs.has(index)) pairs.set(index, {a: from, b: to, count: 0, back: false});
      const pair = pairs.get(index);
      pair.count++;
      if (pair.a !== from) pair.back = true;
    }
    traffic = byNode;
    links = Array.from(pairs.values());
    const taskMap = new Map(list(state.plan?.tasks).map(task => [task.id, task]));
    rows.forEach((row, i) => {
      const key = row.key;
      if (!buttons.has(key)) {
        const btn = element("button", "net-node");
        btn.type = "button";
        btn.dataset.key = key;
        btn.addEventListener("click", () => select(key));
        buttons.set(key, btn);
      }
      const button = buttons.get(key);
      const task = taskMap.get(row.task);
      populate(button, displayRow(row, state, true), row.title || task?.title || row.task || key,
        byNode.get(key), list(task?.variants).length > 1);
      const before = nodes.children[i];
      if (before !== button) nodes.insertBefore(button, before || null);
    });
    put(id("scope"), [v, "本版账本", entries.length + " 条", actions.length + " 项待办"].filter(Boolean).join(" · "));
    put(id("size"), rows.length + " 个分工");
    nodes.classList.toggle("net-dense", rows.length >= 7);
    plot.classList.toggle("net-traffic", links.length > 0);
    const choice = selected;
    selected = "";
    select(choice);
  };
})();

