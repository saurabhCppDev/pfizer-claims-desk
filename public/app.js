"use strict";
/* Channel desk page. Plain JavaScript, no framework. Four desks share one layout: Claims (this file), and Stock,
   Schemes and Money (desks.js, loaded first). Queue on the left, the item on the right, the decision bar at the bottom.
   Every view has its own address (#claim/…, #stock/…, #review/…), so Back works and links can be shared. */

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
// Money: exact paise in the detail (always two decimals when not whole), whole rupees in the queue lists.
const inr = (v) => (v == null || v === "" ? "–" : "₹" + Number(v).toLocaleString("en-IN", { minimumFractionDigits: Number(v) % 1 ? 2 : 0, maximumFractionDigits: 2 }));
const inr0 = (v) => (v == null || v === "" ? "–" : "₹" + Math.round(Number(v)).toLocaleString("en-IN"));
const num = (v) => (v == null || v === "" ? "–" : Number(v).toLocaleString("en-IN"));
const icon = (name, cls = "") => `<svg class="icon ${cls}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const store = {
  get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode: fine */ } },
};
const TITLE = "Channel desk · Project Sankalp";
const setTitle = (t) => { document.title = t ? `${t} · Channel desk` : TITLE; };

const OUTCOMES = {
  "Recommend reject": { c: "bad-c", i: "reject", short: "Reject", rank: 0 },
  "Needs a person": { c: "warn-c", i: "person", short: "Person", rank: 1 },
  "Escalate: data predates the extract": { c: "info-c", i: "escalate", short: "Escalate", rank: 2 },
  "Approve": { c: "ok-c", i: "approve", short: "Approve", rank: 3 },
  "Not found": { c: "neutral-c", i: "alert", short: "Not found", rank: 4 },
};
const STATUS = {
  pass: { c: "st-pass", i: "approve", label: "Pass" }, fail: { c: "st-fail", i: "reject", label: "Fail" },
  person: { c: "st-person", i: "person", label: "Person" }, escalate: { c: "st-escalate", i: "escalate", label: "Escalate" },
};
const DECISIONS = [["approve", "Approve", "a", "approve"], ["reject", "Reject", "r", "reject"],
                   ["hold", "Hold", "h", "escalate"], ["ask_stockist", "Ask stockist", "s", "mail"]];
const outcome = (o) => OUTCOMES[o] || { c: "neutral-c", i: "alert", short: o || "?", rank: 9 };
const badge = (o, short = true) => { const x = outcome(o); return `<span class="badge ${x.c}">${icon(x.i)}${esc(short ? x.short : o)}</span>`; };

const state = { desk: DESKS[store.get("desk")] ? store.get("desk") : "claims", view: "pending", filter: "all", region: "all", msgDesk: "all",
                sort: ["risk", "value", "newest", "oldest"].includes(store.get("sort")) ? store.get("sort") : "risk", data: {}, strips: {}, lastPasted: null,
                reviews: {}, page: null, health: null };
const isDeskView = (v) => VIEW_DESK[v] && VIEW_DESK[v] !== "claims";

/* ---------- talking to the API */
async function api(url, opts) {
  let r;
  try { r = await fetch(url, opts); } catch (e) { return { ok: false, status: 0, body: { error: "Can't reach the server. Check your connection." }, rid: null }; }
  let body;
  try { body = await r.json(); } catch (e) { body = { error: `The server answered ${r.status} without JSON.` }; }
  return { ok: r.ok, status: r.status, body, rid: r.headers.get("X-Request-ID") };
}
const post = (url, data) => api(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });

function toast(msg, kind = "") {
  const t = document.createElement("div");
  t.className = "t " + kind;
  t.innerHTML = msg;
  $("#toast").append(t);
  setTimeout(() => t.remove(), 3500);
}

/* ---------- top bar */
/* The system's state lives on the How it works page. The top bar shows a chip only when something needs attention:
   the server is down, reviews are not being saved, or the model is near its daily cap. */
function healthChips(h) {
  const db = h.reviews_store === "postgres" ? ["ok", "Reviews saved"] : h.reviews_store === "sqlite" ? ["ok", "Reviews local"]
    : String(h.reviews_store).startsWith("sqlite") ? ["warn", "Reviews temporary"] : ["bad", "Review store error"];
  const used = h.model_calls_today, cap = h.model_calls_cap;
  const m = used >= cap ? "bad" : used >= cap * 0.8 ? "warn" : "ok";
  return { db, model: [m, `Model ${used}/${cap} today`] };
}
const chip = (kind, text, title) => `<span class="chip ${kind}" title="${esc(title)}"><span class="dot"></span>${esc(text)}</span>`;
async function loadHealth() {
  const { ok, body: h } = await api("/api/health");
  state.health = ok ? h : null;
  if (!ok) { $("#health").innerHTML = chip("bad", "Server problem", "The health check failed"); return; }
  const { db, model } = healthChips(h);
  $("#health").innerHTML = (db[0] !== "ok" ? chip(db[0], db[1], `Review store: ${h.reviews_store}`) : "")
    + (model[0] !== "ok" ? chip(model[0], model[1], `Model ${h.versions.model}; cap per UTC day`) : "");
}

/* Find: a small box under the top bar, opened by the search button or "/". */
function openFind() {
  const f = $("#search");
  f.hidden = false;
  $("#find").setAttribute("aria-expanded", "true");
  $("#q").focus();
  $("#q").select();
}
function closeFind() {
  $("#search").hidden = true;
  $("#find").setAttribute("aria-expanded", "false");
}

/* Two themes, light and dark. The page starts in the saved choice (set before first paint by the script in
   index.html's head), or dark if none is saved. The button shows what a click switches to. */
function applyTheme(name, save = false) {
  const t = name === "light" ? "light" : "dark", next = t === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = t;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", t === "light" ? "#f6f8fb" : "#0b1120");
  $("#theme").innerHTML = icon(t === "dark" ? "sun" : "moon");
  $("#theme").setAttribute("aria-label", `Switch to ${next} mode`);
  $("#theme").title = `Switch to ${next} mode`;
  if (save) store.set("theme", t);
}

/* ---------- queues */
const viewsOf = (desk = state.desk) => DESKS[desk].views.map((v) => v[0]);
const LOADERS = {
  pending: () => api("/api/claims?status=Pending&limit=500&with_outcome=true"),
  inbox: () => api("/api/emails?with_results=true"),
  reviews: () => api("/api/reviews"),
  decisions: () => api("/api/audit"),
  ...DESK_LOADERS,
};

async function load(view, force = false) {
  const cached = state.data[view];
  if (cached && !cached.failed && !force) return cached;
  const { ok, body } = await LOADERS[view]();
  state.data[view] = ok ? body : { error: body.error || "Couldn't load this list.", failed: true };
  updateCounts();
  return state.data[view];
}

const COUNTS = {
  pending: (d) => d.length, inbox: (d) => d.length, reviews: (d) => d.length, warning: (d) => d.length,
  returns: (d) => d.filter((r) => r.status === "return").length, actions: (d) => d.filter((r) => r.open).length, messages: (d) => d.length,
};
function updateCounts() {
  viewsOf().forEach((v) => {
    const el = $(`#c-${v}`), d = state.data[v];
    if (el) el.textContent = COUNTS[v] && Array.isArray(d) ? COUNTS[v](d) : "";
  });
}

const onHow = () => location.hash.startsWith("#how");
function renderTabs() {
  $("#desks").innerHTML = Object.entries(DESKS).map(([k, d]) =>
    `<button class="desk" role="tab" data-desk="${k}" aria-controls="tabs" aria-selected="${k === state.desk && !onHow()}">${icon(d.icon)}${esc(d.label)}</button>`).join("")
    + `<a class="desk how" role="tab" href="#how" data-how aria-selected="${onHow()}">${icon("chip")}How it works</a>`;
  $("#tabs").innerHTML = DESKS[state.desk].views.map(([v, label]) =>
    `<button class="tab" role="tab" data-view="${v}" aria-controls="list" aria-selected="${v === state.view}">${esc(label)} <span class="count" id="c-${v}"></span></button>`).join("");
  $("#who").textContent = DESKS[state.desk].who + " · pilot on extract data";
  $("#howto").innerHTML = howtoHtml(state.desk);
  $("#howto").open = false;                                        // closed until opened, on every desk
  updateCounts();
}
function markDesks() {
  $$("#desks .desk").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.how != null ? onHow() : b.dataset.desk === state.desk && !onHow())));
}

function setDesk(desk, view) {
  if (!DESKS[desk]) return;
  state.desk = desk;
  store.set("desk", desk);
  state.view = view || viewsOf(desk)[0];
  renderTabs();
  renderToolbar();
  renderList();
}

function setView(view) {
  if (VIEW_DESK[view] && VIEW_DESK[view] !== state.desk) return setDesk(VIEW_DESK[view], view);
  state.view = view;
  $$(".tab").forEach((t) => t.setAttribute("aria-selected", String(t.dataset.view === view)));
  renderToolbar();
  renderList();
}

function renderToolbar() {
  const tb = $("#toolbar");
  if (isDeskView(state.view)) { tb.innerHTML = deskToolbar(state.view); return; }
  if (state.view === "pending") {
    const rows = Array.isArray(state.data.pending) ? state.data.pending : [];
    const n = (s) => rows.filter((r) => matches(r, s)).length;
    const f = (key, label, ic) => `<button class="filter" data-filter="${key}" aria-pressed="${state.filter === key}">${ic ? icon(ic) : ""}${label}${rows.length ? ` <span class="num">${key === "all" ? rows.length : n(key)}</span>` : ""}</button>`;
    tb.innerHTML = f("all", "All") + f("Reject", "Reject", "reject") + f("Person", "Person", "person") + f("Escalate", "Escalate", "escalate") + f("Approve", "Approve", "approve") + f("late", "Over 30 days", "escalate") + f("clean", "Clean, over 30 days", "approve")
      + `<label class="sr" for="sort">Sort</label><select id="sort"><option value="risk">Riskiest first</option><option value="value">Highest value</option><option value="newest">Newest</option><option value="oldest">Oldest first</option></select>`;
    $("#sort").value = state.sort;
  } else if (state.view === "inbox") {
    tb.innerHTML = `<a class="btn sm" href="#inbox-summary">${icon("list")}Check all</a><a class="btn sm" href="#paste">${icon("mail")}Paste an email</a>`
      + `<span class="muted small" style="margin-left:auto">claim_emails.csv</span>`;
  } else if (state.view === "reviews") {
    tb.innerHTML = `<span class="muted small">Claims waiting for a person, oldest first</span><button class="btn sm" data-refresh="reviews" style="margin-left:auto">Refresh</button>`;
  } else {
    tb.innerHTML = `<a class="btn sm" href="#decisions">${icon("list")}Summary</a><a class="btn sm" href="/api/audit.csv">${icon("download")}Audit log (CSV)</a>`;
  }
}

// "Over 30 days": past the 30 days of §5.6. "Clean, over 30 days": past 30 days and every check passes (problem #28);
// each still needs the C&F's verification before it is credited (Schedule 2 §2.6).
const matches = (r, f) => (f === "all" ? true : f === "late" ? r.days_open > 30
  : f === "clean" ? r.days_open > 30 && r.outcome === "Approve" : outcome(r.outcome).short === f);
const parseDate = (d) => { const m = /^(\d{2})-(\d{2})-(\d{4})$/.exec(d || ""); return m ? new Date(+m[3], +m[2] - 1, +m[1]).getTime() : 0; };

function rowsFor(view) {
  const data = state.data[view];
  if (isDeskView(view)) return deskRows(view, data);
  if (view === "decisions") return data && data.records ? data.records : data;
  if (view !== "pending" || !Array.isArray(data)) return data;
  let rows = data.filter((r) => matches(r, state.filter));
  // Riskiest first: expiry leakage and repeats before a breakage claim that is only late (Neha, 25 Nov).
  const risk = (r) => (r.late_transit_only ? 1.5 : outcome(r.outcome).rank);
  const by = {
    risk: (a, b) => risk(a) - risk(b) || (b.claim_value || 0) - (a.claim_value || 0),
    value: (a, b) => (b.claim_value || 0) - (a.claim_value || 0),
    newest: (a, b) => parseDate(b.claim_date) - parseDate(a.claim_date),
    oldest: (a, b) => parseDate(a.claim_date) - parseDate(b.claim_date),
  }[state.sort];
  return rows.sort(by);
}

function rowHtml(view, r) {
  if (isDeskView(view)) return deskRowHtml(view, r);
  if (view === "pending") {
    return `<button class="row" data-href="#claim/${esc(r.claim_no)}" title="${esc(r.reason || "")}">${badge(r.outcome)}<span class="id">${esc(r.claim_no)}</span>`
      + `<span class="amt">${inr0(r.claim_value)}</span><span class="sub">${esc(r.claim_date)} · ${esc(r.stockist_code)} · ${esc(r.sku_code)} · ${num(r.qty)} packs · ${esc(r.claim_type)}${r.late_transit_only ? " · late only" : ""}${r.days_open != null ? ` · <span class="${r.days_open > 30 ? "warn-t" : ""}">${num(r.days_open)} days</span>` : ""}</span></button>`;
  }
  if (view === "inbox") {
    const first = r.outcomes && r.outcomes.length ? badge(r.outcomes.slice().sort((a, b) => outcome(a).rank - outcome(b).rank)[0])
      : r.error ? `<span class="badge bad-c">${icon("alert")}Error</span>`
      : `<span class="badge neutral-c">${icon("mail")}${esc({ status: "Status", route: "Routed", needs_details: "Details" }[r.answer] || "Email")}</span>`;
    const more = r.outcomes && r.outcomes.length > 1 ? `<span class="muted small">${r.outcomes.length} lines</span>` : "";
    return `<button class="row" data-href="#email/${esc(r.email_id)}">${first}<span class="id">${esc(r.email_id)}</span><span class="amt muted small">${esc(r.received_date)}</span>`
      + `<span class="sub">${esc(r.subject || "(no subject)")} · ${esc(r.from_name)} ${more}</span></button>`;
  }
  if (view === "reviews") {
    return `<button class="row" data-href="#review/${esc(r.thread_id)}">${badge(r.recommendation)}<span class="id">${esc(r.ref)}</span>`
      + `<span class="amt">${inr0(r.claim_value)}</span><span class="sub">${esc(r.source)} · ${esc(r.stockist_code || "?")} · ${esc(r.sku_code || "?")} · opened ${esc(r.opened)}</span></button>`;
  }
  const ok = r.decision === "Approve";
  return `<button class="row" data-href="#review/${esc(r.thread_id)}"><span class="badge ${ok ? "ok-c" : "bad-c"}">${icon(ok ? "approve" : "reject")}${esc(r.decision)}</span>`
    + `<span class="id">${esc(r.ref)}</span><span class="amt">${inr0(r.to_reverse_inr || r.blocked_inr || r.approved_inr || r.claim_value)}</span>`
    + `<span class="sub">${esc(r.reviewer)} · ${esc(r.decided_at)}${r.override ? " · override" : ""}</span></button>`;
}

async function renderList() {
  const view = state.view, list = $("#list");
  if (!state.data[view] || state.data[view].failed) {
    list.innerHTML = Array.from({ length: 8 }, () => `<li class="row" aria-hidden="true"><span class="skel" style="width:64px;height:22px"></span><span class="skel" style="height:14px;width:70%"></span><span class="skel" style="height:14px;width:56px"></span></li>`).join("");
    list.setAttribute("aria-busy", "true");
    await load(view);
    list.removeAttribute("aria-busy");
    if (state.view !== view) return;
    if (view === "pending" || isDeskView(view)) renderToolbar();
  }
  const rows = rowsFor(view);
  if (!Array.isArray(rows)) { list.innerHTML = `<li class="empty"><h2>Couldn't load this list</h2><p>${esc((rows || {}).error)}</p></li>`; return; }
  if (!rows.length) {
    const msg = { pending: "No pending claims match this filter.", reviews: "Nothing is waiting for a person.", decisions: "No decisions yet. Open a review from any claim.", inbox: "The mailbox is empty.",
      warning: "No batch below 70% shelf life in this region.", actions: "No stock decisions yet.", returns: "No stock qualifies for return.", cover: "No stockist above 2.5 months.",
      cnfs: "No C&Fs in this snapshot.", skus: "No SKUs in the scheme file.", quarters: "No quarters to show yet.", pools: "No pools to show yet.", months: "No months to run.",
      messages: "No message for this desk." }[view] || "Nothing to show.";
    list.innerHTML = `<li class="empty">${icon("list")}<h2>All clear</h2><p>${msg}</p></li>`;
    return;
  }
  list.innerHTML = rows.map((r) => `<li>${rowHtml(view, r)}</li>`).join("");
  markCurrent();
}

function markCurrent() {
  $$("#list .row").forEach((b) => b.setAttribute("aria-current", String(b.dataset.href === location.hash)));
}

function move(delta) {
  const rows = $$("#list button.row");
  if (!rows.length) return;
  const i = rows.findIndex((r) => r.getAttribute("aria-current") === "true");
  const next = rows[Math.max(0, Math.min(rows.length - 1, i < 0 ? 0 : i + delta))];
  next.focus();
  next.scrollIntoView({ block: "nearest" });
  go(next.dataset.href);
}

/* ---------- shared detail pieces */
function go(href) { if (location.hash === href) route(); else location.hash = href; }
const back = () => `<button class="btn sm back" data-back>${icon("back")}Queue</button>`;
const skeleton = () => `<div class="pane">${back()}<span class="skel" style="width:220px;height:26px;margin-bottom:14px"></span>`
  + `<span class="skel" style="height:96px;margin-bottom:16px"></span><span class="skel" style="height:120px;margin-bottom:16px"></span><span class="skel" style="height:64px"></span></div>`;
const detail = (html) => { $("#detail").innerHTML = html; $("#detail").scrollTop = 0; };
const errorView = (msg, rid) => detail(`<div class="pane">${back()}<div class="banner bad-c">${icon("alert")}<div class="title">Something went wrong</div>`
  + `<div><p style="margin:4px 0 0">${esc(msg)}</p>${rid ? `<p class="small">Error id <code>${esc(rid)}</code> · <button class="link show-steps" data-rid="${esc(rid)}">Show steps</button></p><div class="steps"></div>` : ""}</div></div></div>`);

function banner(d) {
  const o = outcome(d.outcome);
  return `<div class="banner ${o.c}" role="status">${icon(o.i)}<div class="title">${esc(d.outcome)}</div><div class="by">${esc(d.decided_by || "")}</div>`
    + `<div><ul>${(d.reasons || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>${d.money && d.money.note ? `<p class="money">${esc(d.money.note)}</p>` : ""}</div></div>`;
}

function facts(items) {
  return `<dl class="card facts">${items.filter(Boolean).map(([k, v]) => `<div class="fact"><dt>${esc(k)}</dt><dd>${v}</dd></div>`).join("")}</dl>`;
}

function claimFacts(c, money = {}) {
  return facts([
    ["Claim date", esc(c.claim_date)], ["Type", esc(c.claim_type)], ["Stockist", `${c.row != null ? stk(c.stockist_code) : `<span class="mono">${esc(c.stockist_code)}</span>`} · ${esc(c.cnf_code)}`],
    ["SKU / batch", `<span class="mono">${esc(c.sku_code)} / ${esc(c.batch_no)}</span>`], ["Quantity", `<span class="num">${num(c.qty)}</span> packs`],
    ["Claim value", `<span class="num">${inr(c.claim_value)}</span>${money.claim_value_filled ? ' <span class="tag assumed">qty × PTS</span>' : ""}`],
    ["Invoice ref", c.original_invoice_ref ? `<span class="mono">${esc(c.original_invoice_ref)}</span>` : '<span class="muted">none</span>'],
    ["Register status", `${esc(c.status)}${c.credit_note_no ? `<div class="small mono">${esc(c.credit_note_no)} · ${inr(c.credit_value)}</div>` : ""}`],
    c.remark_kind ? ["C&F's verification note", `${c.remarks ? esc(c.remarks) : '<span class="muted">none</span>'} <span class="tag ${c.remark_kind.kind === "names_check" ? "" : "assumed"}">${esc(c.remark_kind.label)}</span>`] : null,
    c.age ? [c.age.pending ? "Open for" : "Claim to credit note", `<span class="num ${c.age.over ? "warn-t" : ""}">${num(c.age.days)} days</span>`
      + `<div class="small muted">to ${esc(c.age.until)} · policy ${c.age.limit} days (§5.6)${c.age.over ? ` · ${num(c.age.days - c.age.limit)} days late` : ""}</div>`] : null,
  ]);
}

function cites(list) {
  return `<div class="cites">${(list || []).map((c) => `<div class="cite"><b>${esc(c.where)}</b> <span class="tag ${esc(c.status)}">${esc(c.status)}</span>`
    + `<div class="muted">${esc(c.source)}</div><div>${esc(c.text)}</div>${c.open ? `<div class="open">Open: ${esc(c.open)}</div>` : ""}</div>`).join("")}</div>`;
}

function evidence(ev) {
  if (!ev || !ev.length) return `<p class="muted small">No data rows needed for this check.</p>`;
  return `<div class="table-wrap"><table class="grid"><thead><tr><th>File</th><th>Row</th><th>Values used</th></tr></thead><tbody>${ev.map((e) =>
    `<tr><td class="mono">${esc(e.file)}</td><td class="mono num">${e.row != null ? e.row : esc(e.id || "–")}</td><td>${Object.entries(e.values || {}).map(([k, v]) =>
      `<span class="kv"><span>${esc(k)}</span> <b>${esc(v == null ? "blank" : v)}</b></span>`).join("")}</td></tr>`).join("")}</tbody></table></div>`;
}

function checkBody(c) {
  return `<p class="detail-text">${esc(c.detail)}</p>${(c.notes || []).length ? `<ul class="notes">${c.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}`
    + cites(c.cite) + evidence(c.evidence);
}

let stripSeq = 0;
function strip(checks) {
  if (!checks || !checks.length) return "";
  const id = "s" + (++stripSeq);
  state.strips[id] = checks;
  const sel = Math.max(0, checks.findIndex((c) => c.status !== "pass"));
  return `<div class="strip" data-strip="${id}">${checks.map((c, i) => {
    const s = STATUS[c.status] || STATUS.person;
    return `<button class="check-tab ${s.c}" data-i="${i}" aria-expanded="${i === sel}" aria-controls="${id}-body">${icon(s.i)}<b>${esc(c.check)}</b><span>${s.label}</span></button>`;
  }).join("")}</div><div class="card check-body" id="${id}-body">${checkBody(checks[sel])}</div>`;
}

function footer(r) {
  const v = r.versions || {};
  return `<p class="foot"><span>Request <code>${esc(r.request_id)}</code></span><span>code ${esc(v.code)}</span><span>model ${esc(v.model)}</span>`
    + `<span>prompt ${esc(v.prompt)}</span><span>rules ${esc(v.rules)}</span><span>data ${esc(v.data)}</span>`
    + `<button class="link show-steps" data-rid="${esc(r.request_id)}">Show steps</button></p><div class="steps"></div>`;
}


/* ---------- the path: how an item got here, where it is now and what happens next. Built from the item's own
   result and its review's state, so it is always this item's real route through the graph. */
function pathHtml(steps) {
  return `<aside class="path card" id="path" aria-label="How it got here"><div class="path-title">${icon("steps")}How it got here</div>`
    + `<ol>${steps.map((x) => `<li class="p-${x.who}${x.now ? " now" : x.done === false ? " todo" : ""}"><span class="dot" aria-hidden="true"></span>`
      + `<div><b>${x.title}</b>${x.body ? `<div class="small">${x.body}</div>` : ""}</div></li>`).join("")}</ol>`
    + `<div class="path-key"><span class="p-model"><span class="dot"></span>Model</span><span class="p-code"><span class="dot"></span>Code</span>`
    + `<span class="p-person"><span class="dot"></span>Person</span></div></aside>`;
}
const pchecks = (checks) => checks.map((c, i) => { const x = STATUS[c.status] || STATUS.person;
  return `<button class="pchk ${x.c}" type="button" data-pchk="${i}" title="Open the ${esc(c.check)} check">${icon(x.i)}${esc(c.check)}</button>`; }).join("");

// A register claim the C&F hasn't verified (blank remark) is credited only once its result is recorded (§2.6 steps 4-5).
const unverified = (c) => !!c && c.row != null && c.status !== "Credited" && ((c.remark_kind || {}).kind || "none") === "none";

function personStep(s, outcome, waitsForCnf) {
  if (!s || s.state === "not_started") {
    if (outcome === "Approve" && waitsForCnf) return { who: "person", title: "A person records the C&F's verification",
      body: "Every check passed, but the C&amp;F hasn't recorded its verification. <b>Open review</b>: a person records the C&amp;F's result, then approves.", done: false };
    return outcome === "Approve"
      ? { who: "person", title: "Not recorded yet", body: "Every check passed: <b>Record approval</b> logs it straight through, under the rules.", done: false }
      : { who: "person", title: "A person decides", body: "<b>Open review</b>: it waits for a named person, for days if need be.", done: false };
  }
  if (s.state === "awaiting_review") {
    const h = (s.prompt || {}).history || [], last = h[h.length - 1];
    return { who: "person", title: "With a person now", now: true,
             body: last ? `${esc(last.decision)} by ${esc(last.reviewer)}, ${esc(last.at)}: ${esc(last.reason)}` : "Waiting for a named person's decision." };
  }
  const r = s.record || {}, rules = r.reviewer === "Rules (straight through)";
  return { who: rules ? "code" : "person", title: `${rules ? "Recorded straight through" : "Decided"}: ${esc(r.decision)}`,
           body: `${esc(r.reviewer)} · ${esc(r.decided_at)}${r.override ? " · override" : ""}${r.reason && !rules ? ` · ${esc(r.reason)}` : ""}` };
}
function nextStep(s) {
  if (s && s.state === "decided") return { who: "end", title: "Next, outside the tool", body: esc(s.record.action) };
  return { who: "end", title: "Next", body: "Nothing reaches SAP until a person decides. Commercial Finance then acts on the decision.", done: false };
}
function claimSteps(r, s) {
  const c = r.claim, d = r.decision;
  return [{ who: "code", title: "Found in the register", body: `expiry_claims.csv row ${c.row} · ${esc(c.claim_type)} · ${num(c.qty)} packs` },
    { who: "code", title: `Code ran ${r.checks.length} checks`, body: pchecks(r.checks) },
    { who: "code", title: `Code decided: ${esc(d.outcome)}`, body: `${esc((d.reasons || [])[0] || "")}${r.model_calls === 0 ? " · 0 model calls" : ""}` },
    personStep(s, d.outcome, unverified(c)), nextStep(s)];
}
function emailSteps(r, reviews) {
  const m = r.meta || {}, lines = r.lines || [], ec = r.email_checks || [];
  const steps = [{ who: "model", title: "The model read the email", body: m.cached ? `${esc(m.model)} · cached, 0 model calls now`
      : `${esc(m.model)} · 1 model call · ${num((m.tokens || {}).total_tokens)} tokens` },
    { who: "code", title: "Code checked the reading", body: ec.length ? pchecks(ec) : "Every value it copied was found in the email and in our data." }];
  if (lines.length) {
    steps.push({ who: "code", title: `${lines.length} line${lines.length > 1 ? "s" : ""} through the claims graph`,
                 body: lines.map((l) => `<button class="link" type="button" data-pline="${l.line_no}">Line ${l.line_no}</button> ${badge(l.decision.outcome)}`).join("<br>") });
    const st = lines.map((l) => reviews[`email:${r.email.email_id}/${l.line_no}`]);
    const decided = st.filter((x) => x && x.state === "decided").length, waiting = st.filter((x) => x && x.state === "awaiting_review").length;
    steps.push({ who: "person", title: decided === lines.length ? "Decided by a person" : waiting ? "With a person now" : "A person decides each line",
                 now: waiting > 0, done: decided === lines.length,
                 body: lines.map((l, i) => { const x = st[i];
                   return `Line ${l.line_no}: ${!x || x.state === "not_started" ? "not opened" : x.state === "awaiting_review" ? "waiting" : `${esc(x.record.decision)} by ${esc(x.record.reviewer)}`}`; }).join("<br>") });
  } else {
    const a = r.answer || {};
    steps.push({ who: "code", title: "Answered in code", body: a.type === "status" ? "Each claim's status from the register, with its row"
      : a.type === "route" ? `Not a claim: routed to ${esc(a.owner)}` : a.type === "needs_details" ? "Not logged yet: the reply asks for the missing details"
      : esc(String(r.kind || "").replaceAll("_", " ")) });
  }
  steps.push({ who: "end", title: "Reply drafted", body: "Commercial Finance edits and sends it. The tool sends nothing.", done: false });
  return steps;
}
function refreshPath() {
  const p = state.page, el = $("#path");
  if (!p || !el) return;
  const steps = p.kind === "claim" ? claimSteps(p.r, state.reviews[`register:${p.r.claim.claim_no}`])
    : p.kind === "email" ? emailSteps(p.r, state.reviews) : messageSteps(p.r);
  el.outerHTML = pathHtml(steps);
}

/* ---------- views */
async function openClaim(claimNo) {
  detail(skeleton());
  const { body: r, rid } = await api(`/api/claims/${encodeURIComponent(claimNo)}`);
  if (!r || !r.decision) return errorView((r && r.error) || "No answer from the server.", (r && r.error_id) || rid);
  if (!r.claim) return detail(`<div class="pane">${back()}${banner(r.decision)}${footer(r)}</div>`);
  const c = r.claim;
  setTitle(c.claim_no);
  state.page = { kind: "claim", r };
  detail(`<div class="pane has-path">${back()}<div class="head"><div><h1>${esc(c.claim_no)}</h1>`
    + `<div class="meta">Register claim · expiry_claims.csv row ${c.row} · ${esc(c.claim_type)} · ${num(c.qty)} packs of ${esc(c.sku_code)}</div></div></div>`
    + banner(r.decision) + pathHtml(claimSteps(r, null)) + claimFacts(c, r.decision.money)
    + `<div class="section-title">${icon("steps")}Checks · plain code, each with a test · ${r.model_calls} model calls</div>` + strip(r.checks)
    + footer(r) + `</div><div class="actionbar" id="actionbar"></div>`);
  $("#actionbar").dataset.unverified = unverified(c) ? "1" : "";
  mountReview($("#actionbar"), { claim_no: c.claim_no }, `register:${c.claim_no}`, r.decision.outcome);
}

async function openEmail(emailId, pasted) {
  detail(skeleton());
  const res = pasted ? await post("/api/emails/check", pasted) : await api(`/api/emails/${encodeURIComponent(emailId)}`);
  const r = res.body;
  if (!res.ok) return errorView(r.error || "No answer from the server.", r.error_id || res.rid);
  renderEmail(r, pasted);
}

function renderEmail(r, pasted) {
  const e = r.email, m = r.meta || {}, a = r.answer;
  setTitle((e.subject || "Email").slice(0, 60));
  const emailLevel = new Set((r.email_checks || []).map((c) => c.check));
  const meta = m.cached ? `Read by ${esc(m.model)} on ${esc(m.parsed_at)} · cached, 0 model calls now`
    : `Read by ${esc(m.model)} · 1 model call · ${num((m.tokens || {}).total_tokens)} tokens · ${esc(m.seconds)} s`;
  state.page = { kind: "email", r };
  let html = `<div class="pane has-path">${back()}<div class="head"><div><h1 class="text">${esc(e.subject || "(no subject)")}</h1>`
    + `<div class="meta"><span class="mono">${esc(e.email_id)}</span> · ${esc(e.received_date)} · from ${esc(e.from_name)}</div></div>`
    + `<div class="right"><span class="badge neutral-c">${icon("mail")}${esc(String(r.kind || "").replaceAll("_", " "))}</span></div></div>`
    + pathHtml(emailSteps(r, state.reviews))
    + `<pre class="quote">${esc(e.body)}</pre><p class="muted small" style="margin-top:-6px">${icon("chip")} ${meta}</p>`;
  if ((r.email_checks || []).length) html += `<div class="section-title">${icon("shield")}Reading the email</div>` + strip(r.email_checks);
  if (a && a.type === "status") {
    html += `<div class="section-title">${icon("list")}Claim status</div><div class="table-wrap"><table class="grid"><thead><tr><th>Claim</th><th>Status</th><th>Credit note</th><th>Row</th></tr></thead><tbody>`
      + a.claims.map((c) => `<tr><td class="mono">${esc(c.claim_no)}</td><td>${esc(c.status)}</td><td class="mono">${esc(c.credit_note_no || "–")} ${c.credit_value != null ? inr(c.credit_value) : ""}</td><td class="mono">${c.row ? "expiry_claims.csv " + c.row : "–"}</td></tr>`).join("")
      + `</tbody></table></div>`;
  } else if (a && a.type === "route") {
    html += `<div class="banner info-c">${icon("mail")}<div class="title">Not a claim</div><div class="by">Topic: ${esc(a.topic)}</div><div><p style="margin:4px 0 0">Route to ${esc(a.owner)}.</p></div></div>`;
  } else if (a && a.type === "needs_details") {
    html += `<div class="banner warn-c">${icon("person")}<div class="title">Needs details</div><div class="by">Not logged yet</div><div><p style="margin:4px 0 0">${esc(a.text)}</p></div></div>`;
  }
  (r.lines || []).forEach((ln) => {
    const w = ln.as_written || {};
    html += `<section class="card line-card"><h3>Line ${ln.line_no} · ${esc(w.product_as_written || "?")} · batch <span class="mono">${esc(w.batch_as_written || "not given")}</span> · ${num(w.quantity)} ${esc(w.unit_as_written || "")}</h3>`
      + banner(ln.decision) + (ln.claim ? claimFacts(ln.claim) : "")
      + strip((ln.checks || []).filter((c) => !emailLevel.has(c.check)))
      + `<div class="review" data-line="${ln.line_no}"></div></section>`;
  });
  html += `<div class="section-title">${icon("mail")}Draft reply · Commercial Finance edits and sends it</div>`
    + `<textarea class="reply" id="reply" aria-label="Draft reply">${esc(r.reply)}</textarea>`
    + `<p><button class="btn sm" data-copy="reply">${icon("copy")}Copy reply</button></p>` + footer(r) + `</div>`;
  detail(html);
  $$(".review[data-line]").forEach((slot) => {
    const n = +slot.dataset.line;
    const line = r.lines.find((l) => l.line_no === n);
    const target = pasted ? { email: pasted, line_no: n } : { email_id: e.email_id, line_no: n };
    mountReview(slot, target, `email:${e.email_id}/${n}`, line.decision.outcome);
  });
}

async function openInboxSummary() {
  detail(skeleton());
  const { ok, body, rid } = await api("/api/inbox/run");
  if (!ok) return errorView(body.error || "Couldn't check the mailbox.", body.error_id || rid);
  const t = body.totals;
  const tile = (o) => { const x = outcome(o); return `<div class="card kpi"><div class="label">${icon(x.i)}${esc(x.short)}</div><div class="value">${t.lines[o] || 0}</div><div class="hint">${inr(t.rupees[o] || 0)}</div></div>`; };
  detail(`<div class="pane">${back()}<div class="head"><div><h1 class="text">Claims mailbox</h1><div class="meta">${t.emails} emails · ${t.model_calls} model calls this run (${t.cached} from cache) · ${t.errors} errors</div></div></div>`
    + `<div class="kpis">${["Recommend reject", "Needs a person", "Approve"].map(tile).join("")}</div>`
    + `<div class="table-wrap"><table class="grid"><thead><tr><th>Email</th><th>Read as</th><th>Result</th></tr></thead><tbody>${body.emails.map((r) =>
      `<tr><td><a class="link mono" href="#email/${esc(r.email.email_id)}">${esc(r.email.email_id)}</a></td><td>${esc(r.error ? "error" : String(r.kind).replaceAll("_", " "))}</td><td>${
        r.error ? `<span class="badge bad-c">${icon("alert")}${esc(r.error)}</span>` : r.lines.length ? r.lines.map((l) => badge(l.decision.outcome)).join(" ") : esc(((r.answer || {}).type || "").replace("_", " "))}</td></tr>`).join("")}</tbody></table></div>`
    + footer(body) + `</div>`);
}

async function openDecisions() {
  detail(skeleton());
  const { ok, body, rid } = await api("/api/audit");
  if (!ok) return errorView(body.error || "Couldn't load decisions.", body.error_id || rid);
  const t = body.totals;
  const tile = (label, value, hint, ic) => `<div class="card kpi"><div class="label">${icon(ic)}${label}</div><div class="value">${value}</div><div class="hint">${hint}</div></div>`;
  detail(`<div class="pane">${back()}<div class="head"><div><h1 class="text">Decisions</h1><div class="meta">Every decision with its checks, clauses, evidence rows and versions</div></div>`
    + `<div class="right"><a class="btn sm" href="/api/audit.csv">${icon("download")}Audit log (CSV)</a></div></div>`
    + `<div class="kpis">${tile("Decisions", t.decisions, `${t.agreed_with_tool} agreed with the tool · ${t.overrides} overrides${t.reopened ? ` · ${t.reopened} reopened` : ""}`, "list")}`
    + tile("To credit", inr(t.approved_inr), "approved", "approve") + tile("Not paid", inr(t.blocked_inr), "new claims rejected", "reject")
    + tile("To reverse", inr(t.to_reverse_inr), "already credited, rejected (§3.3)", "escalate") + `</div>`
    + (body.records.length ? `<div class="table-wrap"><table class="grid"><thead><tr><th>When</th><th>Claim</th><th>Tool</th><th>Decision</th><th>By</th><th>Action</th></tr></thead><tbody>${body.records.map((r) =>
      `<tr><td class="num">${esc(r.decided_at)}</td><td><a class="link mono" href="#review/${esc(r.thread_id)}">${esc(r.ref)}</a></td><td>${badge(r.recommendation)}</td><td>${esc(r.decision)}${r.override ? ' <span class="tag assumed">override</span>' : ""}</td><td>${esc(r.reviewer)}</td><td>${esc(r.action)}${approvalNotes(r).map((n) => `<div class="small muted">${n}</div>`).join("")}</td></tr>`).join("")}</tbody></table></div>`
      : `<div class="empty">${icon("list")}<h2>No decisions yet</h2><p>Open a review from any claim to record one.</p></div>`)
    + ((body.reopened || []).length ? `<div class="section-title">${icon("back")}Reopened · no longer counted above, kept for the record</div>`
      + `<div class="table-wrap"><table class="grid"><thead><tr><th>Reopened</th><th>Claim</th><th>Was</th><th>Reopened by</th><th>Why</th><th>If it was acted on</th></tr></thead><tbody>${body.reopened.map((r) =>
        `<tr><td class="num">${esc(r.reopened_at)}</td><td><a class="link mono" href="#review/${esc(r.thread_id)}">${esc(r.ref)}</a></td><td>${esc(r.decision)} <span class="muted small">by ${esc(r.reviewer)}, ${esc(r.decided_at)}</span></td><td>${esc(r.reopened_by)}</td><td>${esc(r.reopen_reason)}</td><td class="small">${esc(r.undo)}</td></tr>`).join("")}</tbody></table></div>` : "")
    + footer(body) + `</div>`);
}

async function openReview(threadId) {
  detail(skeleton());
  const { ok, body: s, rid } = await api(`/api/reviews/status?thread_id=${encodeURIComponent(threadId)}`);
  if (!ok) return errorView(s.error || "Couldn't load this review.", s.error_id || rid);
  const p = s.package || (s.record ? null : null);
  if (!p && s.state !== "decided") return errorView("This review hasn't been opened yet.", rid);
  if (threadId.startsWith("stock:") && s.state !== "decided") {          // a stock action: show it with its facts
    const [kind, , cnf, sku, batch] = threadId.slice(6).split("/");
    return openAction(kind, cnf, sku, batch || "");
  }
  const c = (p && p.claim) || {};
  detail(`<div class="pane">${back()}<div class="head"><div><h1>${esc((p && p.ref) || (s.record && s.record.ref))}</h1><div class="meta">Review · ${esc(threadId)}</div></div></div>`
    + (p ? banner(p.decision) + (p.claim ? claimFacts(c) : "") + (p.checks && p.checks.length ? `<div class="section-title">${icon("steps")}Checks</div>` + strip(p.checks) : "") : "")
    + footer(s) + `</div><div class="actionbar" id="actionbar"></div>`);
  renderReview($("#actionbar"), s, p ? p.decision.outcome : "");
}

/* ---------- How it works: for the panel and technical reviewers */
async function openHow() {
  setTitle("How it works");
  detail(skeleton());
  const [h, sys] = await Promise.all([api("/api/health"), api("/api/system")]);
  if (!h.ok) return errorView(h.body.error || "Couldn't reach the server.", h.body.error_id || h.rid);
  const x = h.body, v = x.versions || {}, { db, model } = healthChips(x);
  const files = sys.ok ? sys.body.files : [], steps = sys.ok ? sys.body.cleaning_steps : null;
  const principle = (ic, title, text) => `<div class="card"><b>${icon(ic)}${title}</b><p>${text}</p></div>`;
  const vrow = (k, val, what) => `<tr><td>${k}</td><td class="mono">${esc(val)}</td><td class="small">${what}</td></tr>`;
  detail(`<div class="pane wide">${back()}<div class="head"><div><h1 class="text">How it works</h1>`
    + `<div class="meta">For the panel and technical reviewers · one LangGraph system, five graphs, one data layer</div></div></div>`
    + `<div class="principles">`
    + principle("shield", "Code decides every rule", "Windows, invoices, quantities, the free-goods cap and shelf life are plain Python, each tested at and either side of its limit.")
    + principle("chip", "The model only reads free text", "Emails and voice notes go into a fixed form. Code checks every value against the text and the data. A register claim never needs the model.")
    + principle("person", "A named person decides money and stock", "The graph pauses until someone decides, with a name, and a reason to go against the tool. A mistake is reopened, never erased. Nothing is written to SAP.")
    + `</div>`
    + `<div class="section-title">${icon("steps")}The five graphs</div>`
    + `<div class="graphs"><img src="/graphs.svg?v=${esc(v.code)}" alt="The five LangGraph graphs: the email and messages graphs (the model reads, code verifies, each claim line goes through the claims graph), the claims graph (four checks in parallel, then decide and explain), the review graph (triage, a named person through interrupt, validate, record), and the network review (one worker per C&F, allocation and schemes)."></div>`
    + `<p class="method">${icon("file")}<span>The same drawing as the architecture note. Purple: a model call. Grey: code. Green: a person decides. Every claim, email and message page shows that item's own route on the right.</span></p>`
    + `<div class="section-title">${icon("approve")}Check set · run it on the live tool</div>`
    + `<div class="card checkrun"><p>25 records: 20 chosen to cover every rule and the awkward cases, and 5 random pending claims. The right answer for each was worked out by hand from the raw rows (<code>checks/hand_check.py</code> imports nothing from the tool). The model is switched off while it runs, so it costs nothing.</p>`
    + `<button class="btn primary" type="button" data-runchecks>${icon("steps")}Run the check set</button></div><div id="checkrun"></div>`
    + `<div class="section-title">${icon("db")}The system now</div>`
    + `<div class="sysline">${chip(db[0], db[1], `Review store: ${x.reviews_store}`)}${chip(model[0], model[1], `Model ${v.model}; cap per UTC day`)}`
    + `${chip(x.tracing === "off" ? "" : "ok", x.tracing === "off" ? "Tracing off" : "Tracing: LangSmith", "Each graph run traced with its steps, tagged with the request id")}`
    + `${chip("", `Saved results: ${esc(String(x.saved_results && x.saved_results.state || x.saved_results || "–"))}`, "The slow, unchanging runs, worked out once and used while their fingerprint matches")}</div>`
    + `<div class="table-wrap"><table class="grid"><thead><tr><th>Version</th><th>Now</th><th>What it is</th></tr></thead><tbody>`
    + vrow("Code", v.code, "The git commit that is live") + vrow("Model", v.model, "The model that reads emails and voice notes (one setting to change)")
    + vrow("Prompt", v.prompt, "The prompt version; part of the reading cache's key") + vrow("Rules", v.rules, "A fingerprint of every policy number in config.py")
    + vrow("Data", v.data, "A fingerprint of the seven extracts") + `</tbody></table></div>`
    + `<div class="table-wrap" style="margin-top:12px"><table class="grid"><thead><tr><th>File (read only)</th><th class="num">Rows</th><th class="num">Size</th></tr></thead><tbody>`
    + files.map((f) => `<tr><td class="mono">${esc(f.file)}</td><td class="num">${num(f.rows)}</td><td class="num">${num(f.kb)} KB</td></tr>`).join("")
    + `<tr><td><b>Seven files</b></td><td class="num"><b>${num(files.reduce((a, f) => a + f.rows, 0))}</b></td><td></td></tr></tbody></table></div>`
    + `<p class="method">${icon("file")}<span>Loaded once into memory and cleaned in one logged layer${steps != null ? ` (${num(steps)} steps)` : ""}: duplicates dropped, invoice codes fixed, every row keeps its number. <a class="link" href="/api/cleaning-log" target="_blank" rel="noopener">The cleaning log</a></span></p>`
    + footer(x) + `</div>`);
}

async function runChecks(btn) {
  btn.disabled = true;
  btn.innerHTML = `${icon("steps")}Running…`;
  const box = $("#checkrun");
  box.innerHTML = `<span class="skel" style="height:96px;margin-top:12px"></span>`;
  const { ok, body, rid } = await post("/api/checks/run", {});
  btn.disabled = false;
  btn.innerHTML = `${icon("steps")}Run it again`;
  if (!ok) {
    box.innerHTML = `<div class="banner bad-c" style="margin-top:12px">${icon("alert")}<div class="title">Couldn't run the check set</div><div><p style="margin:4px 0 0">${esc(body.error || "")}${body.error_id || rid ? ` · error id <code>${esc(body.error_id || rid)}</code>` : ""}</p></div></div>`;
    return;
  }
  const t = body.totals, n = body.results.length;
  const V = { right: "right", "partly right": "partly", "safe miss": "safe", wrong: "wrong", "not run": "notrun" };
  const href = (r) => (r.kind === "claim" ? `#claim/${r.ref}` : `#email/${r.ref}`);
  box.innerHTML = `<div class="kpis" style="margin-top:12px">${kpi("Right", `${t.right || 0} / ${n}`, "same outcome, same checks, the expected facts", "approve")}`
    + kpi("Safe misses", t["safe miss"] || 0, "sent to a person when it was clear-cut: costs time, not money", "person")
    + kpi("Wrong", (t.wrong || 0) + (t["not run"] || 0), "would have paid or refused the wrong claim", "reject")
    + kpi("Model calls", body.model_calls, `${body.seconds} s on the live tool`, "chip") + `</div>`
    + `<div class="table-wrap"><table class="grid"><thead><tr><th>ID</th><th>Record</th><th>Expected (by hand)</th><th>The tool said</th><th>Result</th><th>Why</th></tr></thead><tbody>`
    + body.results.map((r) => `<tr><td class="mono">${esc(r.id)}</td><td><a class="link mono" href="${esc(href(r))}">${esc(r.ref)}${r.line_no ? "/" + esc(r.line_no) : ""}</a>`
      + `${r.group === "pending_sample" ? ' <span class="tag">pending sample</span>' : ""}</td><td>${esc(r.expected_outcome)}</td><td>${esc(r.got)}</td>`
      + `<td><span class="verdict ${V[r.verdict] || ""}">${esc(r.verdict)}</span></td><td class="small">${esc(r.note || r.why)}</td></tr>`).join("")
    + `</tbody></table></div>` + footer(body);
}

function openPaste() {
  const p = state.lastPasted || {};
  detail(`<div class="pane">${back()}<div class="head"><div><h1 class="text">Paste an email</h1><div class="meta">Checked in memory; nothing is saved to the data. One model call unless this exact email was read before.</div></div></div>`
    + `<form id="paste" class="card" style="padding:16px;display:grid;gap:12px;max-width:720px">`
    + `<div class="field"><label for="p-from">From</label><input id="p-from" value="${esc(p.from_name || "")}" placeholder="Stockist name"></div>`
    + `<div class="field"><label for="p-code">Stockist code (from the mailbox rule)</label><input id="p-code" class="mono" value="${esc(p.stockist_code || "")}" placeholder="STK0047, or leave blank"></div>`
    + `<div class="field"><label for="p-subject">Subject</label><input id="p-subject" value="${esc(p.subject || "")}"></div>`
    + `<div class="field"><label for="p-body">Email text</label><textarea id="p-body" style="height:180px" placeholder="Paste the stockist's email here">${esc(p.body || "")}</textarea></div>`
    + `<div><button class="btn primary">${icon("search")}Check email</button></div></form></div>`);
}

/* ---------- review bar: open, decide, see the decision */
async function mountReview(el, target, threadId, recommendation) {
  if (!el) return;
  el.innerHTML = `<div class="inner"><span class="skel" style="width:260px;height:34px"></span></div>`;
  el.dataset.target = JSON.stringify(target);
  el.dataset.thread = threadId;
  const { body: s } = await api(`/api/reviews/status?thread_id=${encodeURIComponent(threadId)}`);
  renderReview(el, s && s.state ? s : { state: "not_started" }, recommendation);
}

function renderReview(el, s, recommendation) {
  el.dataset.recommendation = recommendation || "";
  el._state = s;
  if (el.dataset.thread) { state.reviews[el.dataset.thread] = s; refreshPath(); }
  if (s.state === "decided") {
    const r = s.record, ok = r.source === "stock" ? !/Don't|Could not/.test(r.decision) : r.decision === "Approve";
    const money = r.to_reverse_inr ? `To reverse ${inr(r.to_reverse_inr)}` : r.blocked_inr ? `Not paid ${inr(r.blocked_inr)}` : r.approved_inr ? `To credit ${inr(r.approved_inr)}` : "";
    const before = (r.history || []).filter((h) => /^Reopened/.test(h.decision)).map((h) => `${esc(h.at)} · ${esc(h.decision)} by ${esc(h.reviewer)}: ${esc(h.reason)}`);
    el.innerHTML = `<div class="inner"><span class="badge ${ok ? "ok-c" : "bad-c"}">${icon(ok ? "approve" : "reject")}Decided: ${esc(r.decision)}</span>`
      + `<span>${esc(r.reviewer)} · ${esc(r.decided_at)} · tool said ${esc(r.recommendation)}${r.override ? " · <b>override</b>" : ""}</span>`
      + `<button class="btn sm" type="button" data-reopen="${esc(s.thread_id)}" style="margin-left:auto" title="Made by mistake? Reopen it with your name and a reason. This decision stays in the log.">${icon("back")}Reopen</button>`
      + `<span class="muted" style="flex-basis:100%">${esc(r.action)} ${esc(money)}${r.reason ? ` · Reason: ${esc(r.reason)}` : ""}${approvalNotes(r).map((n) => ` · ${n}`).join("")}</span>`
      + (before.length ? `<div class="history">${before.join("<br>")}</div>` : "") + `</div>`;
    return;
  }
  if (s.state !== "awaiting_review") {
    const approve = recommendation === "Approve" && el.dataset.unverified !== "1", stock = recommendation === "stock";
    el.innerHTML = `<div class="inner"><button class="btn primary" data-open-review>${icon(approve ? "approve" : "person")}${approve ? "Record approval" : stock ? "Open decision" : "Open review"}</button>`
      + `<span class="muted small" style="align-self:center">${approve ? "Every check passed: recorded straight through, no waiting." : "Pauses until a named person decides. Saved if the server restarts."}</span></div>`;
    return;
  }
  const p = s.prompt || {};
  const who = store.get("reviewer") || "";
  const stockKeys = p.allowed && !("ask_stockist" in p.allowed);
  const choices = stockKeys ? Object.entries(p.allowed).map(([k, label]) => [k, label, "", { hold: "escalate", cannot: "reject", reject: "reject" }[k] || "approve"]) : DECISIONS;
  el.innerHTML = `<form class="inner decide" data-thread="${esc(s.thread_id)}" data-suggested="${esc((p.recommendation || {}).suggested || "")}" data-labels="${esc(JSON.stringify(p.allowed || {}))}">`
    + (p.error ? `<div class="form-error" role="alert">${icon("alert")}${esc(p.error)}</div>` : "")
    + ((p.history || []).length ? `<div class="history">${p.history.map((h) => `${esc(h.at)} · ${esc(h.decision)} by ${esc(h.reviewer)}: ${esc(h.reason)}`).join("<br>")}</div>` : "")
    + `<div class="field"><label>Decision · tool recommends ${esc((p.recommendation || {}).outcome || recommendation)}</label><div class="seg" role="group" aria-label="Decision">${choices.map(([k, label, key, ic]) =>
      `<button type="button" class="d-${k}" data-d="${k}" aria-pressed="false">${icon(ic)}${esc(label)}${key ? ` <kbd>${key.toUpperCase()}</kbd>` : ""}</button>`).join("")}</div></div>`
    + `<div class="field"><label for="rv-name-${esc(s.thread_id)}">Your name</label><input id="rv-name-${esc(s.thread_id)}" name="reviewer" value="${esc(who)}" autocomplete="name"></div>`
    + `<div class="field grow"><label for="rv-reason-${esc(s.thread_id)}">Reason <span class="muted">· needed to go against the tool, to hold, or to ask</span></label><textarea id="rv-reason-${esc(s.thread_id)}" name="reason" rows="1"></textarea></div>`
    + (p.needs_written_approval ? writtenApprovalField(s.thread_id, p.needs_written_approval) : "")
    + (p.needs_verification ? verificationField(s.thread_id) : "")
    + (p.needs_confirmation ? confirmationField(s.thread_id, p.needs_confirmation) : "")
    + `<button class="btn primary" type="submit">Submit</button></form>`;
}

// What an approval needs before the server records it. The server checks each one; these fields are where the
// reviewer records them. A claim with no invoice reference: the Area Manager's written approval naming the claim
// (§5.4; Neha Bansal, 20 Nov). A return to the CDC: the Head of Supply Chain's (Schedule 2 §2.5).
function writtenApprovalField(threadId, need) {
  const id = `rv-am-${esc(threadId)}`, claimNo = need.claim_no;
  if (need.by === "Head of Supply Chain") {
    return `<div class="field grow" style="flex-basis:100%"><label for="${id}">Head of Supply Chain's written approval <span class="muted">· needed to approve a return (Schedule 2 §2.5), unless ${esc(need.unless)} decides it here</span></label>`
      + `<textarea id="${id}" name="written_approval" rows="1" placeholder="When ${esc(need.unless)} approved it, and where it is kept"></textarea></div>`;
  }
  return `<div class="field grow" style="flex-basis:100%"><label for="${id}">Area Manager's written approval <span class="muted">· needed to approve: this claim has no invoice reference (§5.4)${claimNo ? ` · must name ${esc(claimNo)}` : ""}</span></label>`
    + `<textarea id="${id}" name="written_approval" rows="1" placeholder="Who approved it, when, and where it is kept${claimNo ? `, naming ${esc(claimNo)}` : ""}"></textarea></div>`;
}
// A register claim with a blank remark hasn't been verified by the C&F; only a verified claim is credited (§2.6).
function verificationField(threadId) {
  const id = `rv-cnf-${esc(threadId)}`;
  return `<div class="field grow" style="flex-basis:100%"><label for="${id}">C&amp;F's verification <span class="muted">· needed to approve: the remark is blank, and only a verified claim is credited (Schedule 2 §2.6)</span></label>`
    + `<textarea id="${id}" name="cnf_verification" rows="1" placeholder="Who checked the goods at the C&amp;F, when, and the packs found"></textarea></div>`;
}
// Where the tool assumed something on an email line, the person confirms it, naming the value the checks used.
function confirmationField(threadId, items) {
  const id = `rv-conf-${esc(threadId)}`;
  return `<div class="field grow" style="flex-basis:100%"><label for="${id}">What you confirmed <span class="muted">· needed to approve: ${items.map((i) => `${esc(i.what)} (must name ${esc(i.name)})`).join("; ")}</span></label>`
    + `<textarea id="${id}" name="confirmed" rows="1" placeholder="How you confirmed it, naming ${items.map((i) => esc(i.name)).join(", ")}"></textarea></div>`;
}
function approvalNotes(r) {
  const by = r.source === "stock" ? "Head of Supply Chain's" : "Area Manager's";
  return [r.written_approval && `${by} written approval: ${esc(r.written_approval)}`,
    r.cnf_verification && `C&amp;F's verification: ${esc(r.cnf_verification)}`,
    r.confirmed && `Confirmed: ${esc(r.confirmed)}`].filter(Boolean);
}

function reopenForm(threadId) {
  const who = store.get("reviewer") || "";
  return `<form class="inner reopen" data-thread="${esc(threadId)}">`
    + `<div class="field"><label for="ro-name">Your name</label><input id="ro-name" name="reviewer" value="${esc(who)}" autocomplete="name"></div>`
    + `<div class="field grow"><label for="ro-reason">Why reopen it <span class="muted">· at least 10 characters · the first decision stays in the log</span></label><textarea id="ro-reason" name="reason" rows="1"></textarea></div>`
    + `<button class="btn primary" type="submit">${icon("back")}Reopen</button><button class="btn" type="button" data-reopen-cancel>Cancel</button></form>`;
}

function pick(form, d) {
  form.dataset.decision = d;
  $$(".seg button", form).forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.d === d)));
  const rec = form.closest("[data-recommendation]").dataset.recommendation;
  const labels = JSON.parse(form.dataset.labels || "{}"), sug = form.dataset.suggested;
  const needsReason = d === "hold" || d === "ask_stockist" || d === "cannot" || (sug ? labels[d] !== sug
    : (d === "approve" && rec === "Recommend reject") || (d === "reject" && rec === "Approve"));
  (needsReason ? $("textarea", form) : $('button[type="submit"]', form)).focus();
}

async function refreshAfterDecision() {
  state.data.reviews = null; state.data.decisions = null; state.data.actions = null; state.data.pending = null;
  await Promise.all([load("reviews", true), load("pending", true)]);
  if (["reviews", "decisions", "actions", "pending"].includes(state.view)) renderList();
  loadHealth();
}

/* ---------- the steps behind one request */
async function showSteps(btn) {
  const box = btn.closest(".pane, .banner").querySelector(".steps");
  box.innerHTML = `<span class="skel" style="height:60px"></span>`;
  const { body: lines } = await api(`/api/logs/recent?request_id=${encodeURIComponent(btn.dataset.rid)}`);
  if (!Array.isArray(lines) || !lines.length) {
    box.innerHTML = `<p class="muted small">No log lines for this request on this server instance. Vercel may have answered it from another one; its Logs tab has them all for an hour.</p>`;
    return;
  }
  const t0 = Date.parse(lines[0].ts);
  box.innerHTML = `<div class="table-wrap" style="margin-bottom:20px"><table class="grid"><thead><tr><th>+ms</th><th>Event</th><th>Step</th><th>Status</th><th>ms</th><th>Detail</th></tr></thead><tbody>${lines.map((l) =>
    `<tr><td class="num">${Date.parse(l.ts) - t0}</td><td>${esc(l.event)}</td><td>${esc([l.graph, l.step].filter(Boolean).join(" / "))}</td><td>${esc(l.status ?? "")}</td>`
    + `<td class="num">${esc(l.ms ?? l.seconds ?? "")}</td><td>${esc(l.outcome || l.decision || (l.checks ? Object.entries(l.checks).map(([k, v]) => k + ": " + v).join(", ") : "") || l.path || l.error_type || "")}</td></tr>`).join("")}</tbody></table></div>`;
}

/* ---------- routing */
const KIND_TITLES = { how: "How it works", returns: "Return to the CDC", allocation: "Allocation shares", "stock-decisions": "Stock decisions", schemes: "Schemes",
  cover: "Stockist cover", money: "Money", "inbox-summary": "Claims mailbox", decisions: "Decisions", paste: "Paste an email",
  "messages-summary": "The real messages" };

async function route() {
  const h = decodeURIComponent(location.hash.slice(1));
  const i = h.indexOf("/");
  const kind = i < 0 ? h : h.slice(0, i), id = i < 0 ? "" : h.slice(i + 1);
  document.body.classList.toggle("show-detail", Boolean(kind));
  setTitle(KIND_TITLES[kind] || (kind === "pasted" ? "Pasted email" : ""));
  markCurrent();
  state.page = null;
  if (["claim", "email", "review", "inbox-summary", "decisions", "paste", "pasted"].includes(kind) && state.desk !== "claims") setDesk("claims");
  markDesks();
  if (kind === "how") return openHow();
  if (ROUTE_DESK[kind]) {
    if (ROUTE_DESK[kind] !== state.desk) setDesk(ROUTE_DESK[kind]);
    return deskRoute(kind, id);
  }
  if (kind === "stockist") return openStockist(id);
  if (kind === "claim") return openClaim(id);
  if (kind === "email") return openEmail(id);
  if (kind === "review") return openReview(id);
  if (kind === "inbox-summary") return openInboxSummary();
  if (kind === "decisions") return openDecisions();
  if (kind === "paste") return openPaste();
  if (kind === "pasted" && state.lastPasted) return openEmail(null, state.lastPasted);
  if (state.desk !== "claims") return detail(deskEmpty(state.desk));
  detail(`<div class="empty">${icon("list")}<h1>Channel desk · Project Sankalp</h1><h2>Pick a claim to check</h2><p>The queue shows the tool's verdict for every pending claim, riskiest first. Press <kbd>J</kbd> / <kbd>K</kbd> to move through it, <kbd>?</kbd> for all shortcuts.</p></div>`);
}

function goBack() {
  history.replaceState(null, document.title, location.pathname + location.search);
  route();
  const cur = $('#list .row[aria-current="true"]') || $("#list .row");
  if (cur) cur.focus();
}

/* ---------- events */
document.addEventListener("click", async (e) => {
  const t = e.target;
  const tab = t.closest(".tab"); if (tab) return setView(tab.dataset.view);
  const desk = t.closest("[data-desk]"); if (desk) { setDesk(desk.dataset.desk); if (location.hash) goBack(); else route(); return; }
  const reg = t.closest("[data-region]"); if (reg) { state.region = reg.dataset.region; renderToolbar(); return renderList(); }
  const md = t.closest("[data-msgdesk]"); if (md) { state.msgDesk = md.dataset.msgdesk; renderToolbar(); return renderList(); }
  const row = t.closest("#list .row[data-href]"); if (row) return go(row.dataset.href);
  const f = t.closest(".filter"); if (f) { state.filter = f.dataset.filter; renderToolbar(); return renderList(); }
  if (t.closest("[data-back]")) return goBack();
  const ref = t.closest("[data-refresh]"); if (ref) { state.data[ref.dataset.refresh] = null; return renderList(); }
  const ct = t.closest(".check-tab");
  if (ct) {
    const wrap = ct.closest(".strip"), checks = state.strips[wrap.dataset.strip];
    $$(".check-tab", wrap).forEach((b) => b.setAttribute("aria-expanded", String(b === ct)));
    document.getElementById(wrap.dataset.strip + "-body").innerHTML = checkBody(checks[+ct.dataset.i]);
    return;
  }
  const seg = t.closest(".seg button"); if (seg) return pick(seg.closest("form"), seg.dataset.d);
  const rc = t.closest("[data-runchecks]"); if (rc) return runChecks(rc);
  const pc = t.closest("[data-pchk]");
  if (pc) { const tab = $(`.strip .check-tab[data-i="${pc.dataset.pchk}"]`); if (tab) { tab.click(); tab.scrollIntoView({ block: "center", behavior: "smooth" }); } return; }
  const pl = t.closest("[data-pline]");
  if (pl) { const card = $(`.review[data-line="${pl.dataset.pline}"]`); if (card) card.closest(".line-card").scrollIntoView({ block: "start", behavior: "smooth" }); return; }
  const ro = t.closest("[data-reopen]");
  if (ro) { const slot = ro.closest(".actionbar, .review"); slot.innerHTML = reopenForm(ro.dataset.reopen); $("textarea", slot).focus(); return; }
  const roc = t.closest("[data-reopen-cancel]");
  if (roc) { const slot = roc.closest(".actionbar, .review"); return renderReview(slot, slot._state, slot.dataset.recommendation); }
  const open = t.closest("[data-open-review]");
  if (open) {
    const slot = open.closest(".actionbar, .review");
    open.disabled = true;
    const { ok, body } = await post(slot.dataset.endpoint || "/api/reviews", JSON.parse(slot.dataset.target));
    if (!ok) { toast(esc(body.error || "Couldn't open the review.")); open.disabled = false; return; }
    renderReview(slot, body, slot.dataset.recommendation);
    if (body.state === "decided") toast(`${icon("approve")}Recorded: ${esc(body.record.decision)} (straight through)`);
    refreshAfterDecision();
    return;
  }
  const steps = t.closest(".show-steps"); if (steps) return showSteps(steps);
  const copy = t.closest("[data-copy]");
  if (copy) {
    try { await navigator.clipboard.writeText(document.getElementById(copy.dataset.copy).value); toast(`${icon("copy")}Reply copied`); }
    catch (err) { document.getElementById(copy.dataset.copy).select(); toast("Selected: press Ctrl+C to copy"); }
  }
});

document.addEventListener("change", (e) => {
  if (e.target.id === "sort") { state.sort = e.target.value; store.set("sort", state.sort); renderList(); }
});

document.addEventListener("submit", async (e) => {
  const form = e.target;
  if (form.id === "search") {
    e.preventDefault();
    const q = $("#q").value.trim().toUpperCase();
    if (!q) return;
    go(q.startsWith("EML") ? `#email/${q}` : /^STK\d{4}$/.test(q) ? `#stockist/${q}` : /^CF-?[A-Z]\d{2}$/.test(q) ? `#stock/${q.replace(/^CF-?/, "CF-")}`
      : /^PFL-?\d{4}$/.test(q) ? `#sku/${q.replace("-", "")}` : /^\d{4}-\d{2}$/.test(q) ? `#month/${q}` : `#claim/${q}`);
    $("#q").blur();
    closeFind();
    return;
  }
  if (form.id === "paste") {
    e.preventDefault();
    const body = { from_name: $("#p-from").value, stockist_code: $("#p-code").value.trim().toUpperCase(), subject: $("#p-subject").value, body: $("#p-body").value };
    if (!body.body.trim()) { $("#p-body").focus(); return toast("Paste the email text first."); }
    state.lastPasted = body;
    return go("#pasted");
  }
  if (form.classList.contains("reopen")) {
    e.preventDefault();
    const fd = new FormData(form);
    const reviewer = String(fd.get("reviewer") || "").trim();
    store.set("reviewer", reviewer);
    const slot = form.closest(".actionbar, .review"), btn = $('button[type="submit"]', form);
    btn.disabled = true;
    const { body } = await post("/api/reviews/reopen", { thread_id: form.dataset.thread, reviewer, reason: String(fd.get("reason") || "") });
    if (body.error || body.state !== "awaiting_review") { toast(esc(body.error || "Couldn't reopen it.")); btn.disabled = false; return; }
    renderReview(slot, body, slot.dataset.recommendation);
    toast(`${icon("back")}Reopened: back with a person. The first decision stays in the log.`);
    refreshAfterDecision();
    return;
  }
  if (form.classList.contains("decide")) {
    e.preventDefault();
    const fd = new FormData(form);
    const reviewer = String(fd.get("reviewer") || "").trim();
    store.set("reviewer", reviewer);
    if (!form.dataset.decision) return toast("Choose a decision first.");
    const slot = form.closest(".actionbar, .review");
    $('button[type="submit"]', form).disabled = true;
    const { body } = await post("/api/reviews/decision", { thread_id: form.dataset.thread, decision: form.dataset.decision, reviewer,
      reason: String(fd.get("reason") || ""), written_approval: String(fd.get("written_approval") || ""),
      cnf_verification: String(fd.get("cnf_verification") || ""), confirmed: String(fd.get("confirmed") || "") });
    renderReview(slot, body, slot.dataset.recommendation);
    if (body.state === "decided") { toast(`${icon("approve")}Saved: ${esc(body.record.decision)} · ${esc(body.record.ref)}`); refreshAfterDecision(); }
    else if (body.prompt && !body.prompt.error) toast("Noted. The claim stays open.");
  }
});

document.addEventListener("keydown", (e) => {
  const tag = (e.target.tagName || "").toLowerCase();
  const typing = tag === "input" || tag === "textarea" || tag === "select" || e.target.isContentEditable;
  if (e.key === "Escape") {
    if ($("#keys").open) return;
    if (!$("#search").hidden) { closeFind(); $("#find").focus(); return; }
    if (typing) e.target.blur();
    else if (document.body.classList.contains("show-detail")) goBack();
    return;
  }
  if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
  const tabEl = e.target.closest && e.target.closest("#desks .desk, #tabs .tab");
  if (tabEl && ["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) {
    const group = tabEl.parentElement, tabs = [...group.children].filter((b) => b.matches(".desk, .tab"));
    const i = tabs.indexOf(tabEl);
    const j = e.key === "Home" ? 0 : e.key === "End" ? tabs.length - 1 : (i + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
    e.preventDefault();
    const key = tabs[j].dataset.desk || tabs[j].dataset.view;
    tabs[j].click();
    requestAnimationFrame(() => { const el = group.querySelector(`[data-desk="${key}"], [data-view="${key}"]`); if (el) el.focus(); });
    return;
  }
  const k = e.key.toLowerCase();
  if (k === "/") { e.preventDefault(); openFind(); }
  else if (k === "j" || k === "k") { e.preventDefault(); move(k === "j" ? 1 : -1); }
  else if ("1234".includes(k) && k.length === 1 && viewsOf()[+k - 1]) setView(viewsOf()[+k - 1]);
  else if (e.key === "?") $("#keys").showModal();
  else {
    const d = { a: "approve", r: "reject", h: "hold", s: "ask_stockist" }[k];
    const form = d && $(".actionbar .decide, .review .decide");
    if (form && form.dataset.suggested) return;                     // stock decisions: no letter shortcuts
    if (form) { e.preventDefault(); pick(form, d); }
  }
});

$("#theme").addEventListener("click", () => {
  applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark", true);
});
$("#help").addEventListener("click", () => $("#keys").showModal());
if ($("#find")) $("#find").addEventListener("click", () => ($("#search").hidden ? openFind() : closeFind()));
document.addEventListener("pointerdown", (e) => {                  // a click outside closes the find box
  if (!$("#search").hidden && !e.target.closest("#search, #find")) closeFind();
});
$("#keys").addEventListener("click", (e) => { if (e.target === e.currentTarget) e.currentTarget.close(); });
window.addEventListener("hashchange", route);

/* ---------- the list pane can be widened: drag the line between the panes, or use the arrow keys on it.
   No narrower than 320px, no wider than half the window. Double-click resets; the width is remembered. */
const PANE = { min: 320, def: 400, step: 16, key: "queueWidth" };
let paneW = PANE.def, paneWanted = PANE.def;          // what is shown, and what the person chose
const paneMax = () => Math.max(PANE.min, Math.floor(window.innerWidth / 2));
function setQueueWidth(px, save = false) {
  paneW = Math.round(Math.min(paneMax(), Math.max(PANE.min, px)));
  $(".app").style.setProperty("--queue-w", paneW + "px");
  const sp = $("#splitter");
  sp.setAttribute("aria-valuemin", String(PANE.min));
  sp.setAttribute("aria-valuemax", String(paneMax()));
  sp.setAttribute("aria-valuenow", String(paneW));
  sp.setAttribute("aria-valuetext", `List ${paneW} pixels wide, ${Math.round(paneW / window.innerWidth * 100)}% of the window`);
  if (save) { paneWanted = paneW; store.set(PANE.key, String(paneW)); }
}
(() => {
  const sp = $("#splitter");
  sp.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    const left = $(".app").getBoundingClientRect().left;
    sp.setPointerCapture(e.pointerId);
    document.body.classList.add("resizing");
    const move = (ev) => setQueueWidth(ev.clientX - left);
    const stop = () => {
      sp.removeEventListener("pointermove", move); sp.removeEventListener("pointerup", stop); sp.removeEventListener("pointercancel", stop);
      document.body.classList.remove("resizing");
      setQueueWidth(paneW, true);
    };
    sp.addEventListener("pointermove", move); sp.addEventListener("pointerup", stop); sp.addEventListener("pointercancel", stop);
  });
  sp.addEventListener("dblclick", () => { setQueueWidth(PANE.def, true); });
  sp.addEventListener("keydown", (e) => {
    const step = e.shiftKey ? PANE.step * 4 : PANE.step;
    const to = { ArrowLeft: paneW - step, ArrowRight: paneW + step, Home: PANE.min, End: paneMax() }[e.key];
    if (to === undefined) return;
    e.preventDefault(); e.stopPropagation();
    setQueueWidth(to, true);
  });
  window.addEventListener("resize", () => setQueueWidth(paneWanted));  // never more than half the window; back again when it grows
  paneWanted = Number(store.get(PANE.key)) || PANE.def;
  setQueueWidth(paneWanted);
})();

/* ---------- start */
applyTheme(document.documentElement.dataset.theme);
loadHealth();
state.view = viewsOf()[0];
renderTabs();
setView(state.view);
route();
load("reviews");
load("inbox").then(() => { if (state.view === "inbox") renderList(); });
