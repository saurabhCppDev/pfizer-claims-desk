"use strict";
/* The three desks beside Claims: Stock (Kavita, the RDMs, Hooghly), Schemes (Arjun, the CFO) and Money (the CFO).
   Loaded before app.js; it uses app.js's helpers ($, esc, inr, api, detail, cites, ...) only when a view opens.
   Every number on screen shows the file and rows, or the rule, it came from. */

const DESKS = {
  claims: { label: "Claims", icon: "shield", who: "Commercial Finance", views: [["pending", "Pending"], ["inbox", "Inbox"], ["reviews", "Reviews"], ["decisions", "Decisions"]] },
  stock: { label: "Stock", icon: "db", who: "Supply Chain · RDMs · Hooghly", views: [["cnfs", "C&Fs"], ["warning", "Early warning"], ["returns", "Returns"], ["actions", "Decisions"]] },
  schemes: { label: "Schemes", icon: "file", who: "Sales · CFO", views: [["skus", "SKUs"], ["quarters", "Quarters"], ["cover", "Stockist cover"]] },
  money: { label: "Money", icon: "list", who: "CFO", views: [["pools", "Pools"], ["months", "Months"]] },
  messages: { label: "Messages", icon: "mail", who: "Commercial Operations mailbox · voice notes", views: [["messages", "All messages"]] },
};
const VIEW_DESK = Object.fromEntries(Object.entries(DESKS).flatMap(([d, x]) => x.views.map(([v]) => [v, d])));
const ROUTE_DESK = { stock: "stock", action: "stock", "stock-warning": "stock", returns: "stock", allocation: "stock", "stock-decisions": "stock",
  schemes: "schemes", sku: "schemes", cover: "schemes", money: "money", month: "money", message: "messages", "messages-summary": "messages" };

const BANDS = {
  // The percentage is shelf life LEFT: a lower number is closer to expiry, so under 60% is red and 60-70% is amber.
  blocked: { c: "bad-c", i: "reject", label: "Under 60 days to expiry", short: "<60 days" },
  below_60: { c: "bad-c", i: "alert", label: "Under 60% life left", short: "<60% left" },
  early_warning: { c: "warn-c", i: "escalate", label: "Under 70% life left", short: "<70% left" },
  ok: { c: "ok-c", i: "approve", label: "70%+ life left", short: "OK" },
};
const band = (b, short = false) => { const x = BANDS[b] || BANDS.ok; return `<span class="badge ${x.c}" title="${x.label}">${icon(x.i)}${short ? x.short : x.label}</span>`; };
const pct = (v, d = 1) => (v == null ? "–" : (v * 100).toFixed(d) + "%");
const cr = (v) => (v == null ? "–" : "₹" + (v / 1e7).toFixed(2) + " cr");
// Lakh below a crore, crore above it: ₹57.7 lakh, ₹1.20 cr.
const lakh = (v) => (v == null ? "–" : Math.abs(v) >= 1e7 ? cr(v) : "₹" + (v / 1e5).toLocaleString("en-IN", { maximumFractionDigits: 1 }) + " lakh");
const money = lakh;
const rowsOf = (ev) => (ev || []).map((e) => `${esc(e.file)} ${e.rows ? (e.rows.length > 6 ? e.rows.slice(0, 6).join(", ") + ` +${e.rows.length - 6}` : e.rows.join(", ")) : esc(e.row)}`).join(" · ");
const kpi = (label, value, hint, ic) => `<div class="card kpi"><div class="label">${icon(ic)}${esc(label)}</div><div class="value">${value}</div><div class="hint">${hint}</div></div>`;
const method = (text) => `<p class="method">${icon("file")}<span>${esc(text)}</span></p>`;

/* ---------- "How to use this desk": who it is for, how it works, what you do. Closed until opened. */
const HOWTO = {
  claims: {
    who: "For Neha Bansal's team in Commercial Finance. Each week they decide which stockist claims get a credit note.",
    how: ["Claims come from the register and the claims mailbox. The model only reads emails into a form; it decides nothing.",
      "Code checks every claim: the window from the claim date (§5.2), the invoice is ours (§5.3–5.4), the packs claimed so far against what we invoiced including free (§5.5), and earlier claims on the same batch.",
      "Code recommends approve, recommend reject, or a person, and shows the file, row and clause behind every fact."],
    do: ["Start with Pending, riskiest first, or Clean, over 30 days: claims past 30 days that pass every check. Each is credited once the C&F's verification is recorded.",
      "Open a claim. The panel on the right shows how it got there and what happens next.",
      "Open review and decide with your name (a reason to go against the tool). Approving asks for what the documents require: the C&F's verification, the Area Manager's written approval, or what you confirmed on an email line. Made a mistake? Reopen it. Nothing is written to SAP."],
  },
  stock: {
    who: "For Kavita Rao, each RDM and Pradip at Hooghly. Each week: which batches to sell first, return or reallocate.",
    how: ["Code reads the C&F snapshot of 30 Sep 2026 and every dispatch. The percentage on a batch is the shelf life it has left.",
      "Green: 70% or more left. Amber: under 70% left, decide within a week. Red: under 60% left, it can't be billed without the stockist agreeing (§7.1); or under 60 days to expiry.",
      "Code also tests FEFO month by month, finds return candidates by Kavita's rule and compares allocation shares with orders."],
    do: ["C&Fs: open a C&F for its batches, its FEFO test and the oldest-batch pick list.",
      "Early warning: pick your region and decide each batch: sell first, return or reallocate.",
      "Returns and Decisions: Kavita approves returns; Hooghly confirms each pick. Every decision carries a name."],
  },
  schemes: {
    who: "For Arjun Sethi and the CFO. Before each scheme: which SKUs and stockists, and what the cap exception costs.",
    how: ["Code sets free goods against the 3% cap for each quarter (§4.4).",
      "It splits each SKU's expiry claims into stock received on a scheme and stock received off one.",
      "It estimates each stockist's cover from purchases, because no sell-out data exists. An estimate, labelled as one."],
    do: ["SKUs: sorted by the expiry their scheme stock caused. Leave the worst off the next scheme.",
      "Quarters: free goods against the cap, with the expiry each quarter's scheme stock caused.",
      "Stockist cover: who already holds more than 2.5 months (§4.5) before the next scheme."],
  },
  money: {
    who: "For Rohan Mehta, the CFO: is the money moving? Every pool with its method and owner.",
    how: ["Every claim of the last 12 months goes through the same claims graph a reviewer uses, month by month.",
      "The other pools (expiry above 1%, free goods above the cap, orders not filled, stock below 60%) come from the same data.",
      "The pools overlap, so they are not added up. The deck's headline counts each rupee once."],
    do: ["Pools: open a pool for its method, rows and owner.",
      "Months: open a month to see every claim and what the tool would have stopped.",
      "The CFO summary puts it on one page."],
  },
  messages: {
    who: "For Commercial Operations: every email in the mailbox export and every voice note in the case pack.",
    how: ["The model reads each message once into a form (then it is cached). It decides nothing.",
      "Code checks every name, claim, batch and SKU it copied against the text and our data.",
      "The desk it belongs to answers in code, with the rows behind every number. A take-back promise always goes to Arjun."],
    do: ["Pick a message. The panel on the right shows how it was read and answered.",
      "Check what the model read and the desk's answer.",
      "Copy the draft reply or the note for the owner. The tool sends nothing."],
  },
};
function howtoHtml(desk) {
  const h = HOWTO[desk];
  if (!h) return "";
  const li = (x) => `<li>${esc(x)}</li>`;
  return `<summary>${icon("file")}How to use the ${esc(DESKS[desk].label)} desk</summary><div class="howto-body"><p>${esc(h.who)}</p>`
    + `<b>How it works</b><ol>${h.how.map(li).join("")}</ol><b>What you do here</b><ol>${h.do.map(li).join("")}</ol></div>`;
}

function messageSteps(r) {
  const meta = r.meta || {}, f = r.found || {}, lines = r.lines || [], voice = r.message.channel !== "email";
  const steps = [{ who: "model", title: voice ? "The model read the transcript" : "The model read the message",
      body: meta.cached ? `${esc(meta.model)} · cached, 0 model calls now` : `${esc(meta.model)} · 1 model call` },
    { who: "code", title: "Code checked the reading", body: (r.checks || []).length ? pchecks(r.checks) : "Every name, claim, batch and SKU it copied was found in the text and in our data." }];
  (r.answers || []).forEach((a) => steps.push({ who: "code", title: a.desk === "None" ? "Nothing to decide" : `${esc(a.desk)} desk answered in code`,
    body: `${esc(a.title)} · ${esc(a.owner)} acts on it` }));
  if (lines.length) steps.push({ who: "code", title: `${lines.length} claim line${lines.length > 1 ? "s" : ""} through the claims graph`,
    body: lines.map((l) => `Line ${l.line_no} ${badge(l.decision.outcome)}`).join("<br>") });
  steps.push({ who: "person", title: f.external ? "The owner sends the reply" : "The owner gets a note", done: false,
    body: f.external ? "The draft reply is below; the owner edits and sends it. The tool sends nothing." : "The note is below, for the colleague who acts on it." });
  return steps;
}

/* ---------- loaders for the desk lists */
const net = { data: null };
async function network() {
  if (net.data) return net.data;
  const { ok, body } = await api("/api/network");
  if (ok) net.data = body;
  return ok ? body : { error: body.error || "Couldn't load the network review." };
}
const DESK_LOADERS = {
  cnfs: async () => { const n = await network(); return n.error ? { ok: false, body: n } : { ok: true, body: n.summary.cnfs }; },
  warning: () => api("/api/stock/warning").then((r) => (r.ok ? { ok: true, body: r.body.lines } : r)),
  returns: async () => { const n = await network(); return n.error ? { ok: false, body: n } : { ok: true, body: n.summary.returns }; },
  actions: async () => {
    const [p, d] = await Promise.all([api("/api/stock/actions"), api("/api/stock/decisions")]);
    if (!p.ok || !d.ok) return { ok: false, body: { error: "Couldn't load stock decisions." } };
    return { ok: true, body: [...p.body.map((x) => ({ ...x, open: true })), ...d.body.records] };
  },
  skus: async () => { const n = await network(); return n.error ? { ok: false, body: n } : { ok: true, body: n.schemes.skus }; },
  quarters: async () => { const n = await network(); return n.error ? { ok: false, body: n } : { ok: true, body: n.schemes.quarters.slice().reverse() }; },
  cover: async () => { const n = await network(); return n.error ? { ok: false, body: n } : { ok: true, body: n.schemes.cover_warnings }; },
  pools: () => api("/api/money").then((r) => (r.ok ? { ok: true, body: r.body.rows } : r)),
  months: () => api("/api/money").then((r) => (r.ok ? { ok: true, body: r.body.claims_months.slice().reverse().map((m) => ({ month: m })) } : r)),
  messages: () => api("/api/messages"),
};
const MSG_DESKS = { Claims: "shield", Stock: "db", Schemes: "file", Regulatory: "list", None: "list" };

function deskToolbar(view) {
  const n = net.data;
  if (view === "cnfs") return `<a class="btn sm" href="#allocation">${icon("list")}Allocation shares</a><a class="btn sm" href="/api/stock.csv">${icon("download")}All batches (CSV)</a>`
    + `<span class="muted small" style="margin-left:auto">snapshot ${esc(n ? n.summary.as_of : "")}</span>`;
  if (view === "warning") {
    const f = (key, label) => `<button class="filter" data-region="${key}" aria-pressed="${(state.region || "all") === key}">${label}</button>`;
    return ["all", "North", "East", "South", "West"].map((r) => f(r, r === "all" ? "All regions" : r)).join("")
      + `<span class="muted small" style="margin-left:auto">weekly · each RDM their region</span>`;
  }
  if (view === "returns") return `<a class="btn sm" href="#returns">${icon("list")}Return rule</a><span class="muted small" style="margin-left:auto">Kavita approves</span>`;
  if (view === "actions") return `<a class="btn sm" href="#stock-decisions">${icon("list")}Summary</a><button class="btn sm" data-refresh="actions" style="margin-left:auto">Refresh</button>`;
  if (view === "skus") return `<a class="btn sm" href="#schemes">${icon("list")}Scheme summary</a><span class="muted small" style="margin-left:auto">sorted by expiry from scheme stock</span>`;
  if (view === "quarters") return `<a class="btn sm" href="#schemes">${icon("list")}Free goods and expiry</a>`;
  if (view === "cover") return `<a class="btn sm" href="#cover">${icon("list")}How it is estimated</a><span class="muted small" style="margin-left:auto">estimate · before the next scheme</span>`;
  if (view === "pools") return `<a class="btn sm" href="#money">${icon("list")}CFO summary</a>`;
  if (view === "messages") {
    const f = (key, label) => `<button class="filter" data-msgdesk="${key}" aria-pressed="${(state.msgDesk || "all") === key}">${label}</button>`;
    return ["all", "Claims", "Stock", "Schemes", "None"].map((d) => f(d, d === "all" ? "All" : d === "None" ? "Nothing to do" : d)).join("")
      + `<a class="btn sm" href="#messages-summary" style="margin-left:auto">${icon("list")}Summary</a>`;
  }
  return `<a class="btn sm" href="#money">${icon("list")}Run every month</a><span class="muted small" style="margin-left:auto">each month through the claims graph</span>`;
}

function deskRows(view, data) {
  if (!Array.isArray(data)) return data;
  if (view === "warning" && state.region && state.region !== "all") return data.filter((r) => r.region === state.region);
  if (view === "messages") {
    const rows = data.slice().sort((a, b) => parseDate(b.received_date) - parseDate(a.received_date) || (a.message_id < b.message_id ? 1 : -1));
    return state.msgDesk && state.msgDesk !== "all" ? rows.filter((r) => (r.desk || "None") === state.msgDesk) : rows;
  }
  return data;
}

function deskRowHtml(view, r) {
  if (view === "cnfs") {
    const worst = r.blocked > 0 ? "blocked" : r.below_60 > 0 ? "below_60" : r.early_warning > 0 ? "early_warning" : "ok";
    return `<button class="row" data-href="#stock/${esc(r.cnf_code)}">${band(worst, true)}<span class="id">${esc(r.cnf_code)} · ${esc(r.city)}</span><span class="amt">${cr(r.stock)}</span>`
      + `<span class="sub">${esc(r.region)} · below 60% ${lakh(r.below_60)} · above 2 months ${lakh(r.excess_value)} · shipped below 60% ${lakh(r.shipped_below_60)}${r.fefo_out_of_order ? ` · FEFO broken ${lakh(r.fefo_out_of_order)}` : ""}</span></button>`;
  }
  if (view === "warning") {
    return `<button class="row" data-href="#action/early_warning/${esc(r.cnf_code)}/${esc(r.sku_code)}/${esc(r.batch_no)}">${band(r.band, true)}<span class="id">${esc(r.sku_code)} / ${esc(r.batch_no)}</span>`
      + `<span class="amt">${inr0(r.value)}</span><span class="sub">${esc(r.cnf_code)} ${esc(r.city)} · RSL ${pct(r.rsl, 0)} · expires ${esc(r.expiry)} · ${num(r.qty)} packs</span></button>`;
  }
  if (view === "returns") {
    const ok = r.status === "return";
    return `<button class="row" data-href="${ok ? `#action/return/${esc(r.cnf_code)}/${esc(r.sku_code)}` : "#returns"}"><span class="badge ${ok ? "ok-c" : "neutral-c"}">${icon(ok ? "approve" : "alert")}${ok ? "Return" : "No"}</span>`
      + `<span class="id">${esc(r.cnf_code)} · ${esc(r.sku_code)}</span><span class="amt">${inr0(r.value)}</span><span class="sub">${esc(r.product)} · ${esc(r.why)}${r.short_at.length ? ` · short at ${esc(r.short_at.join(", "))}` : ""}</span></button>`;
  }
  if (view === "actions") {
    const open = r.open, bad = /Don't|Could not/.test(r.decision || "");
    return `<button class="row" data-href="#review/${esc(r.thread_id)}"><span class="badge ${open ? "warn-c" : bad ? "bad-c" : "ok-c"}">${icon(open ? "person" : bad ? "reject" : "approve")}${esc(open ? "Open" : r.decision)}</span>`
      + `<span class="id">${esc(r.cnf_code)} · ${esc(r.sku_code)}${r.batch_no ? " / " + esc(r.batch_no) : ""}</span><span class="amt">${inr0(r.value)}</span>`
      + `<span class="sub">${esc(String(r.kind).replace("_", " "))} · ${esc(open ? "opened " + r.opened : r.reviewer + " · " + r.decided_at)}</span></button>`;
  }
  if (view === "skus") {
    const hi = r.rate_on_scheme != null && r.rate_off_scheme != null && r.rate_on_scheme > r.rate_off_scheme;
    return `<button class="row" data-href="#sku/${esc(r.sku_code)}"><span class="badge ${r.shelf_life_months <= 18 ? "bad-c" : r.shelf_life_months <= 24 ? "warn-c" : "ok-c"}">${icon("escalate")}${r.shelf_life_months} m</span>`
      + `<span class="id">${esc(r.sku_code)}</span><span class="amt">${lakh(r.scheme_claims)}</span><span class="sub">${esc(r.product)} · on scheme ${pct(r.rate_on_scheme, 2)} vs off ${pct(r.rate_off_scheme, 2)}${hi ? " · higher on scheme" : ""}</span></button>`;
  }
  if (view === "quarters") {
    return `<button class="row" data-href="#schemes"><span class="badge ${r.status === "over" ? "bad-c" : "ok-c"}">${icon(r.status === "over" ? "alert" : "approve")}${pct(r.pct, 2)}</span>`
      + `<span class="id">${esc(r.quarter)}</span><span class="amt">${r.excess ? lakh(r.excess) : "–"}</span><span class="sub">free goods ${cr(r.foc)} on primary ${cr(r.primary)}${r.status === "over" ? " · above the 3% cap" : ""}</span></button>`;
  }
  if (view === "cover") {
    return `<button class="row" data-href="#stockist/${esc(r.stockist_code)}"><span class="badge warn-c">${icon("alert")}${Number(r.months).toFixed(1)} m</span><span class="id">${esc(r.stockist_code)} · ${esc(r.sku_code)}</span>`
      + `<span class="amt muted small">estimate</span><span class="sub">${esc(r.stockist_name)} · ${esc(r.cnf_code)} · bought ${num(r.bought_3m)} in 3 months vs ${num(Math.round(r.normal_month))} a normal month</span></button>`;
  }
  if (view === "messages") {
    const d = r.desk || (r.error ? "Error" : "None");
    return `<button class="row" data-href="#message/${esc(r.message_id)}"><span class="badge ${r.error ? "bad-c" : "neutral-c"}">${icon(r.error ? "alert" : MSG_DESKS[d] || "list")}${esc(d === "None" ? "Filed" : d)}</span>`
      + `<span class="id">${r.channel === "email" ? "" : icon("mic")} ${esc(r.message_id)}</span><span class="amt muted small">${esc(r.received_date)}</span>`
      + `<span class="sub">${esc(r.sender || "unknown sender")} · ${esc(r.subject || r.opening + "…")}${r.take_back ? ' <span class="tag assumed">take-back promise</span>' : ""}${r.title ? ` · <span class="muted">${esc(r.title)}</span>` : ""}</span></button>`;
  }
  if (view === "pools") {
    return `<button class="row" data-href="${esc(r.view)}"><span class="badge neutral-c">${icon("list")}${esc(r.kind)}</span><span class="id text">${esc(r.pool)}</span>`
      + `<span class="amt">${money(r.value)}</span><span class="sub">${esc(r.period)} · ${esc(r.owner)}</span></button>`;
  }
  return `<button class="row" data-href="#month/${esc(r.month)}"><span class="badge neutral-c">${icon("list")}Month</span><span class="id">${esc(r.month)}</span>`
    + `<span class="amt muted small">run</span><span class="sub">every claim logged that month, through the claims graph</span></button>`;
}

/* ---------- Stock desk */
async function openCnf(cnf) {
  detail(skeleton());
  const { ok, body: r, rid } = await api(`/api/stock/${encodeURIComponent(cnf)}`);
  if (!ok) return errorView(r.error || "Couldn't load this C&F.", r.error_id || rid);
  const t = r.totals, hist = r.fefo.history || [];
  setTitle(`${r.cnf_code} · ${r.city}`);
  const e01 = r.cnf_code === "CF-E01";
  let html = `<div class="pane">${back()}<div class="head"><div><h1>${esc(r.cnf_code)} · ${esc(r.city)}</h1>`
    + `<div class="meta">${esc(r.region)} region · stock on ${esc(r.as_of)} · ${t.batches} batches of ${t.skus} SKUs · cnf_stock_snapshot.csv</div></div>`
    + `<div class="right"><a class="btn sm" href="/api/stock.csv">${icon("download")}Batches (CSV)</a></div></div>`
    + `<div class="kpis">${kpi("Stock", cr(t.stock), "at PTS", "db")}${kpi("Under 60% shelf life left", lakh(t.below_60 + t.blocked), "can't be billed without the stockist agreeing (§7.1)", "alert")}`
    + kpi("Under 70% shelf life left", lakh(t.early_warning), "weekly early warning: decide within a week", "escalate")
    + kpi("Above 2 months", lakh(t.excess_value), "against normal dispatch (Sch 2 §2.2)", "list")
    + kpi("Shipped below 60%", lakh(t.shipped_below_60), `${num(r.short_dispatch.lines)} invoice lines in 12 months`, "reject") + `</div>`;
  html += `<div class="section-title">${icon("steps")}FEFO · was the oldest billable batch shipped first?</div>`
    + `<div class="table-wrap"><table class="grid"><thead><tr><th>Month</th>${hist.map((h) => `<th class="num">${esc(h.month)}</th>`).join("")}</tr></thead><tbody>`
    + `<tr><td>Shipped out of order</td>${hist.map((h) => `<td class="num ${h.pct > 0 ? "bad-t" : ""}">${pct(h.pct, 0)}</td>`).join("")}</tr>`
    + `<tr><td class="muted">Value out of order</td>${hist.map((h) => `<td class="num muted">${h.ooo ? lakh(h.ooo) : "–"}</td>`).join("")}</tr></tbody></table></div>`
    + method("Each month's dispatches (primary_sales.csv) against the oldest batch with ≥60% shelf life this C&F held at the previous month-end (cnf_stock_snapshot.csv). Out of order = newer packs shipped while packs of that batch were left. Snapshots are quarterly before April 2026, so only those months can be tested.")
    + cites(r.fefo.cite);
  if (r.fefo.breaches.length) {
    html += `<div class="section-title">${icon("alert")}${esc(r.fefo.month)}: newer stock shipped while older stock sat</div><div class="table-wrap"><table class="grid"><thead><tr><th>SKU</th><th>Oldest batch left</th><th>Expiry</th><th>Newer shipped</th><th class="num">Packs out of order</th><th class="num">Value</th><th>Rows</th></tr></thead><tbody>`
      + r.fefo.breaches.map((b) => `<tr><td class="mono">${esc(b.sku_code)}</td><td class="mono">${esc(b.oldest_batch)}</td><td>${esc(b.oldest_expiry)}</td><td class="mono">${esc(b.newer_batches.join(", "))}</td><td class="num">${num(Math.round(b.out_of_order_packs))}</td><td class="num">${inr0(b.out_of_order_value)}</td><td class="small mono">${rowsOf(b.evidence)}</td></tr>`).join("")
      + `</tbody></table></div>`;
  }
  const sd = r.short_dispatch;
  html += `<div class="section-title">${icon("reject")}Shipped below 60% shelf life · ${esc(sd.from)} to ${esc(sd.to)} · flag every one, don't block</div>`
    + (sd.rows.length ? `<div class="table-wrap"><table class="grid"><thead><tr><th>Invoice date</th><th>Invoice</th><th>Stockist</th><th>SKU / batch</th><th class="num">Packs</th><th class="num">Value</th><th class="num">RSL then</th><th>Row</th></tr></thead><tbody>`
      + sd.rows.map((x) => `<tr><td>${esc(x.date)}</td><td class="mono">${esc(x.invoice_no)}</td><td>${stk(x.stockist_code)}</td><td class="mono">${esc(x.sku_code)} / ${esc(x.batch_no)}</td>`
        + `<td class="num">${num(x.packs)}</td><td class="num">${inr0(x.value)}</td><td class="num ${x.status === "blocked" ? "bad-t" : "warn-t"}">${pct(x.rsl, 0)}${x.status === "blocked" ? ` · ${x.days_to_expiry} days` : ""}</td><td class="small mono">primary_sales.csv ${x.row}</td></tr>`).join("")
      + `</tbody></table></div>` : `<p class="muted small">None in these 12 months.</p>`)
    + method(`${sd.lines} invoice lines to ${sd.stockists} stockists, ${lakh(sd.value)} at PTS. Shelf life on the invoice date = (expiry − invoice date) ÷ (expiry − manufacture), from batch_master.csv. The stockist may refuse stock below 60%; under 60 days to expiry may never be dispatched (§7.1).`)
    + cites(sd.cite);
  const du = r.claims_duties;
  if (du) {
    const v = du.verification, x = du.destruction;
    html += `<div class="section-title">${icon("shield")}Claims this C&F verified · ${esc(v.from)} to ${esc(v.to)} · what its remark says (Sch 2 §2.6 step 4)</div>`
      + `<div class="table-wrap"><table class="grid"><thead><tr><th>The remark</th><th class="num">Claims</th><th class="num">Share</th><th class="num">Value</th></tr></thead><tbody>`
      + v.rows.map((k) => `<tr><td class="${k.kind === "names_check" ? "" : k.kind === "none" || k.kind === "generic" ? "warn-t" : ""}">${esc(k.label)}</td><td class="num">${num(k.claims)}</td><td class="num">${pct(k.share, 0)}</td><td class="num">${lakh(k.value)}</td></tr>`).join("")
      + `</tbody></table></div>` + method(`${pct(v.named_share, 0)} of the ${num(v.claims)} claims name what was checked. The phrases: ${v.phrases.map((p) => `${p.remark} ${p.claims}`).join(" · ")}. A lookup table maps each phrase; nothing here is read by the model.`)
      + `<div class="section-title">${icon("file")}Destruction certificates due · one a month (Sch 2 §2.7) · none is in the pack</div>`
      + `<div class="table-wrap"><table class="grid"><thead><tr><th>Credit-note month</th><th class="num">Claims</th><th class="num">Batches</th><th class="num">Packs</th><th class="num">Value</th></tr></thead><tbody>`
      + x.months.map((m) => `<tr><td class="mono">${esc(m.month)}</td><td class="num">${num(m.claims)}</td><td class="num">${num(m.batches)}</td><td class="num">${num(m.packs)}</td><td class="num">${lakh(m.value)}</td></tr>`).join("")
      + `</tbody></table></div><p><a class="btn sm" href="/api/destruction.csv?cnf=${esc(r.cnf_code)}">${icon("download")}What each certificate must list (CSV)</a></p>`
      + method(`Every claim credited ${x.from} to ${x.to}: ${num(x.claims)} claims, ${num(x.batches)} batches, ${num(x.packs)} packs. Its goods should be in quarantine, then destroyed and listed on that month's certificate. Without the certificates a credit can't be matched to stock destroyed; QA asked for 12 months of them for November.`)
      + cites([...v.cite, ...x.cite]);
  }
  html += `<div class="section-title">${icon("list")}${e01 ? "Oldest-batch pick list for Hooghly · FEFO can't be set in the WMS before January" : "Pick list · oldest billable batch first"}</div>`
    + `<div class="table-wrap"><table class="grid"><thead><tr><th>SKU</th><th>Pick first</th><th class="num">Packs held</th><th class="num">Months of cover</th><th></th></tr></thead><tbody>`
    + r.skus.filter((k) => k.pick_first).map((k) => `<tr><td><span class="mono">${esc(k.sku_code)}</span> <span class="muted small">${esc(k.product)}</span></td><td class="mono">${esc(k.pick_first)}</td><td class="num">${num(k.qty)}</td>`
      + `<td class="num">${k.months == null ? "no demand" : k.months.toFixed(1)}</td><td><a class="link small" href="#action/pick/${esc(r.cnf_code)}/${esc(k.sku_code)}/${esc(k.pick_first)}">Confirm pick</a></td></tr>`).join("")
    + `</tbody></table></div>`;
  html += `<div class="section-title">${icon("db")}Every batch held</div><div class="table-wrap"><table class="grid"><thead><tr><th>Shelf life</th><th>SKU / batch</th><th class="num">Packs</th><th class="num">Value</th><th>Expiry</th><th class="num">RSL</th><th>Rows</th><th></th></tr></thead><tbody>`
    + r.skus.flatMap((k) => k.batches).map((b) => `<tr><td>${band(b.band)}</td><td class="mono">${esc(b.sku_code)} / ${esc(b.batch_no)}</td><td class="num">${num(b.qty)}</td><td class="num">${inr0(b.value)}</td><td>${esc(b.expiry)}</td>`
      + `<td class="num">${pct(b.rsl, 0)}</td><td class="small mono">${rowsOf(b.evidence)}</td><td>${b.band !== "ok" ? `<a class="link small" href="#action/early_warning/${esc(r.cnf_code)}/${esc(b.sku_code)}/${esc(b.batch_no)}">Decide</a>` : ""}</td></tr>`).join("")
    + `</tbody></table></div>` + cites(r.cite) + footer(r) + `</div>`;
  detail(html);
}

async function openAction(kind, cnf, sku, batch) {
  detail(skeleton());
  const n = await network();
  if (n.error) return errorView(n.error);
  const ref = `${kind}/${n.as_of}/${cnf}/${sku}` + (batch ? `/${batch}` : "");
  const tid = `stock:${ref}`;
  const { body: s } = await api(`/api/reviews/status?thread_id=${encodeURIComponent(tid)}`);
  const pkgRes = s && s.package ? null : await api(`/api/stock/${encodeURIComponent(cnf)}`);
  const rev = pkgRes && pkgRes.ok ? pkgRes.body : null;
  const k = rev ? rev.skus.find((x) => x.sku_code === sku) : null;
  const b = k && batch ? k.batches.find((x) => x.batch_no === batch) : null;
  const ret = n.summary.returns.find((x) => x.cnf_code === cnf && x.sku_code === sku);
  const title = { early_warning: "Early-warning batch", return: "Return to the CDC", pick: "Oldest-batch pick" }[kind] || kind;
  const item = (s && s.package && s.package.item) || b || {};
  let html = `<div class="pane">${back()}<div class="head"><div><h1>${esc(cnf)} · ${esc(sku)}${batch ? " / " + esc(batch) : ""}</h1><div class="meta">${esc(title)} · stock on ${esc(n.summary.as_of)}</div></div></div>`;
  if (s && s.package) html += `<div class="banner warn-c">${icon("person")}<div class="title">${esc(s.package.decision.outcome)}</div><div class="by">A named person decides</div><div></div></div>`;
  html += facts([
    batch ? ["Shelf life", item.band ? band(item.band) + ` <span class="num">${pct(item.rsl, 0)}</span>` : "–"] : null,
    ["Packs", `<span class="num">${num(item.qty != null ? item.qty : ret && ret.packs)}</span>`],
    ["Value", `<span class="num">${inr(item.value != null ? item.value : ret && ret.value)}</span>`],
    batch ? ["Expiry", esc(item.expiry)] : null, batch ? ["RSL after 14 days in transit", pct(item.rsl_after_transit, 0)] : null,
    k ? ["Months of cover at the C&F", k.months == null ? "no normal demand" : `<span class="num">${k.months.toFixed(2)}</span> (normal month ${num(k.normal_month)} packs)`] : null,
    ret ? [batch ? "Return rule, for the SKU at this C&F" : "Return rule", `${esc(ret.status === "return" ? "The SKU qualifies" : "Does not qualify")}: ${esc(ret.why)}`
      + (batch && item.rsl_after_transit != null && item.rsl_after_transit < 0.6 ? `<div class="small warn-t">This batch would arrive below 60%, so it can't be one of them.</div>` : "")] : null,
  ]);
  if (item.evidence) html += `<p class="small mono muted">${rowsOf(item.evidence)}</p>`;
  if (s && s.package) html += cites(s.package.decision.cite);
  html += `</div><div class="actionbar" id="actionbar"></div>`;
  detail(html);
  const slot = $("#actionbar");
  slot.dataset.endpoint = "/api/stock/actions";
  slot.dataset.target = JSON.stringify({ kind, cnf_code: cnf, sku_code: sku, batch_no: batch || "" });
  renderReview(slot, s && s.state ? s : { state: "not_started" }, "stock");
}

async function openReturns() {
  detail(skeleton());
  const n = await network();
  if (n.error) return errorView(n.error);
  const s = n.summary;
  detail(`<div class="pane">${back()}<div class="head"><div><h1 class="text">Return to the CDC</h1><div class="meta">Stock on ${esc(s.as_of)} · Kavita approves the same day · 10 to 14 days in transit</div></div></div>`
    + `<div class="kpis">${kpi("Qualifies for return", lakh(s.return_value), `${s.returns.filter((r) => r.status === "return").length} SKUs`, "approve")}${kpi("Above 2 months, network", lakh(s.totals.excess_value), "all C&Fs", "list")}</div>`
    + `<div class="table-wrap"><table class="grid"><thead><tr><th>C&F · SKU</th><th class="num">Above 2 months</th><th class="num">Keeps 60% after transit</th><th class="num">Unmet orders elsewhere</th><th class="num">To return</th><th>Result</th></tr></thead><tbody>`
    + s.returns.map((r) => `<tr><td class="mono">${esc(r.cnf_code)} · ${esc(r.sku_code)} <span class="muted small">${esc(r.product)}</span></td><td class="num">${num(Math.round(r.excess_packs))}</td><td class="num">${num(r.eligible_packs)}</td><td class="num">${num(Math.round(r.unmet_elsewhere))}${r.short_at.length ? ` <span class="muted small">${esc(r.short_at.join(", "))}</span>` : ""}</td>`
      + `<td class="num">${inr0(r.value)}</td><td>${r.status === "return" ? `<a class="link" href="#action/return/${esc(r.cnf_code)}/${esc(r.sku_code)}">Decide</a>` : esc(r.why)}</td></tr>`).join("")
    + `</tbody></table></div>` + method("Packs to return = the smallest of: packs above 2 months of normal dispatch; packs of batches that keep 60% shelf life after 14 days in transit; unmet orders for the SKU at other C&Fs in the last 3 months (re-orders counted once). Only if that comes to ₹5 lakh or more.")
    + cites(s.return_cite) + footer(n) + `</div>`);
}

async function openAllocation() {
  detail(skeleton());
  const n = await network();
  if (n.error) return errorView(n.error);
  const a = n.allocation;
  detail(`<div class="pane">${back()}<div class="head"><div><h1 class="text">Allocation shares</h1><div class="meta">Demand ${esc(a.window)} against the FY25 split still in use</div></div>`
    + `<div class="right"><a class="btn sm" href="/api/allocation.csv">${icon("download")}Shares per SKU (CSV)</a></div></div>`
    + `<div class="kpis">${kpi("Orders a month", cr(a.orders_per_month), "national, smoothed", "list")}${kpi("In the wrong C&F", cr(a.misplaced_per_month) + "/month", "positive gaps added up", "alert")}${kpi("Orders not filled", cr(a.unmet_last_4q), "last 4 quarters, counted once", "reject")}</div>`
    + `<div class="table-wrap"><table class="grid"><thead><tr><th>C&F</th><th class="num">Current share (FY25)</th><th class="num">Demand share now</th><th class="num">Gap</th><th class="num">Per month</th><th class="num">Share of C&F stock</th><th class="num">Not filled, last 4Q</th><th class="num">Order lines used</th></tr></thead><tbody>`
    + a.rows.map((r) => `<tr><td class="mono">${esc(r.cnf_code)} <span class="muted small">${esc(r.region)}</span></td><td class="num">${pct(r.current_share)}</td><td class="num">${pct(r.demand_share)}</td>`
      + `<td class="num ${Math.abs(r.gap_pp) >= 1 ? (r.gap_pp > 0 ? "bad-t" : "warn-t") : ""}">${r.gap_pp > 0 ? "+" : ""}${r.gap_pp.toFixed(1)} pp</td><td class="num">${r.gap_value_per_month > 0 ? "+" : ""}${lakh(r.gap_value_per_month)}</td>`
      + `<td class="num">${pct(r.stock_share)}</td><td class="num">${cr(r.unmet_last_4q)}</td><td class="num">${num(r.order_lines_used)}</td></tr>`).join("")
    + `</tbody></table></div>` + method(a.method)
    + `<div class="section-title">${icon("list")}Proposed share per SKU · Kavita reviews quarterly</div><div class="table-wrap"><table class="grid"><thead><tr><th>SKU</th>${a.rows.map((r) => `<th class="num">${esc(r.cnf_code.replace("CF-", ""))}</th>`).join("")}</tr></thead><tbody>`
    + a.per_sku.map((p) => `<tr><td class="mono">${esc(p.sku_code)}</td>${a.rows.map((r) => { const cu = p.current[r.cnf_code], pr = p.proposed[r.cnf_code];
      const d = (pr || 0) - (cu || 0); return `<td class="num ${Math.abs(d) >= 0.03 ? (d > 0 ? "bad-t" : "warn-t") : ""}">${pct(pr, 0)} <span class="muted small">${pct(cu, 0)}</span></td>`; }).join("")}</tr>`).join("")
    + `</tbody></table></div><p class="muted small">Proposed (last 6 months of orders) · <span class="muted">current FY25 in grey</span>. Shares in packs.</p>`
    + `<div class="section-title">${icon("escalate")}Scheme overlay from history · per SKU and C&F · for Vaishali, instead of one national number</div>`
    + `<div class="table-wrap"><table class="grid"><thead><tr><th>SKU</th><th class="num">Normal month</th><th class="num">Quarter-end month</th><th class="num">× normal</th><th class="num">Spike</th>${a.rows.map((r) => `<th class="num">${esc(r.cnf_code.replace("CF-", ""))}</th>`).join("")}</tr></thead><tbody>`
    + (a.overlay || []).map((o) => `<tr><td><span class="mono">${esc(o.sku_code)}</span> <span class="muted small">${esc(o.product)}</span></td><td class="num">${num(o.normal_month)}</td><td class="num">${num(o.quarter_end_month)}</td><td class="num">${o.times == null ? "–" : o.times.toFixed(2)}</td><td class="num">${num(o.uplift)}</td>${a.rows.map((r) => `<td class="num">${o.by_cnf[r.cnf_code] ? pct(o.by_cnf[r.cnf_code], 0) : "–"}</td>`).join("")}</tr>`).join("")
    + `</tbody></table></div>` + method(`Quarter-end months ${(a.overlay_months || []).join(", ")}: packs dispatched above each C&F's normal (non-scheme) month, averaged, and each C&F's share of that spike. History, not a forecast: it tells planning where the scheme volume lands, which one national number can't. Kavita doesn't want S&OP to chase the spike; this sizes it.`)
    + cites(a.cite) + footer(n) + `</div>`);
}

async function openStockDecisions() {
  detail(skeleton());
  const { ok, body, rid } = await api("/api/stock/decisions");
  if (!ok) return errorView(body.error || "Couldn't load stock decisions.", body.error_id || rid);
  const recs = body.records;
  detail(`<div class="pane">${back()}<div class="head"><div><h1 class="text">Stock decisions</h1><div class="meta">Every early-warning, return and pick decision, with who made it and why</div></div></div>`
    + (recs.length ? `<div class="table-wrap"><table class="grid"><thead><tr><th>When</th><th>Item</th><th>Tool</th><th>Decision</th><th>By</th><th>Next step</th></tr></thead><tbody>${recs.map((r) =>
      `<tr><td class="num">${esc(r.decided_at)}</td><td><a class="link mono" href="#review/${esc(r.thread_id)}">${esc(r.ref)}</a></td><td>${esc(r.recommendation)}</td><td>${esc(r.decision)}${r.override ? ' <span class="tag assumed">override</span>' : ""}${r.reopened_by ? ' <span class="tag assumed">reopened</span>' : ""}</td>`
      + `<td>${esc(r.reviewer)}${r.reopened_by ? `<div class="muted small">reopened by ${esc(r.reopened_by)}, ${esc(r.reopened_at)}: ${esc(r.reopen_reason)}</div>` : ""}</td><td>${esc(r.reopened_by ? r.undo : r.action)}</td></tr>`).join("")}</tbody></table></div>`
      : `<div class="empty">${icon("list")}<h2>No stock decisions yet</h2><p>Open any early-warning batch, return or pick and decide it.</p></div>`)
    + footer(body) + `</div>`);
}

/* ---------- Schemes desk */
async function openSchemes() {
  detail(skeleton());
  const n = await network();
  if (n.error) return errorView(n.error);
  const s = n.schemes, q1 = s.expiry.find((e) => e.quarter === "FY27Q1");
  const q1pct = q1 && q1.pct != null ? (q1.pct * 100).toFixed(2) + "%" : "";
  detail(`<div class="pane">${back()}<div class="head"><div><h1 class="text">Schemes: free goods and the expiry they cause</h1><div class="meta">For Arjun Sethi and the CFO, before each scheme is approved</div></div></div>`
    + `<div class="kpis">${kpi("Expiry claims, Q1 FY27", pct(q1 && q1.pct, 2), "of primary · target 1%", "alert")}${kpi("From scheme stock", (q1 ? q1.scheme_pp.toFixed(2) : "–") + " pp", q1pct ? `of that ${q1pct}` : "of the quarter's expiry claims", "list")}${kpi("Free goods above cap", lakh(s.foc_excess_last_4q), "last 4 quarters (§4.4)", "reject")}</div>`
    + `<div class="section-title">${icon("list")}By quarter</div><div class="table-wrap"><table class="grid"><thead><tr><th>Quarter</th><th class="num">Free goods % of primary</th><th class="num">Above 3% cap</th><th class="num">Expiry claims % of primary</th><th class="num">from scheme stock</th><th class="num">off scheme</th></tr></thead><tbody>`
    + s.quarters.map((q) => { const e = s.expiry.find((x) => x.quarter === q.quarter) || {};
      return `<tr><td class="mono">${esc(q.quarter)}</td><td class="num ${q.status === "over" ? "bad-t" : ""}">${pct(q.pct, 2)}</td><td class="num">${q.excess ? lakh(q.excess) : "–"}</td><td class="num">${pct(e.pct, 2)}</td><td class="num">${e.scheme_pp != null ? e.scheme_pp.toFixed(2) + " pp" : "–"}</td><td class="num">${e.off_scheme_pp != null ? e.off_scheme_pp.toFixed(2) + " pp" : "–"}</td></tr>`; }).join("")
    + `</tbody></table></div>` + method(s.method.foc + " " + s.method.expiry)
    + `<div class="section-title">${icon("escalate")}By shelf life · last 4 quarters</div><div class="table-wrap"><table class="grid"><thead><tr><th>Shelf life</th><th class="num">SKUs</th><th class="num">Share of primary</th><th class="num">Claim rate in the group</th><th class="num">from scheme stock</th><th class="num">off scheme</th></tr></thead><tbody>`
    + s.shelf_life.map((l) => `<tr><td>${l.shelf_life_months} months</td><td class="num">${l.skus}</td><td class="num">${pct(l.share_of_primary, 0)}</td><td class="num">${pct(l.rate_in_group, 2)}</td><td class="num">${l.scheme_pp.toFixed(2)} pp</td><td class="num">${l.off_scheme_pp.toFixed(2)} pp</td></tr>`).join("")
    + `</tbody></table></div>`
    + `<div class="section-title">${icon("file")}Per SKU · 30 months</div><div class="table-wrap"><table class="grid"><thead><tr><th>SKU</th><th class="num">Shelf life</th><th class="num">Sold on scheme</th><th class="num">Expiry from scheme stock</th><th class="num">Rate on scheme</th><th class="num">Rate off scheme</th></tr></thead><tbody>`
    + s.skus.map((k) => `<tr><td><a class="link mono" href="#sku/${esc(k.sku_code)}">${esc(k.sku_code)}</a> <span class="muted small">${esc(k.product)}</span></td><td class="num">${k.shelf_life_months} m</td><td class="num">${lakh(k.scheme_sales)}</td><td class="num">${lakh(k.scheme_claims)}</td><td class="num">${pct(k.rate_on_scheme, 2)}</td><td class="num">${pct(k.rate_off_scheme, 2)}</td></tr>`).join("")
    + `</tbody></table></div>` + cites(s.cite) + footer(n) + `</div>`);
}

async function openSku(sku) {
  detail(skeleton());
  const n = await network();
  if (n.error) return errorView(n.error);
  const k = n.schemes.skus.find((x) => x.sku_code === sku);
  if (!k) return errorView(`No SKU ${sku} in sku_master.csv.`);
  setTitle(sku);
  const warn = n.schemes.cover_warnings.filter((w) => w.sku_code === sku);
  const higher = k.rate_on_scheme != null && k.rate_off_scheme != null && k.rate_on_scheme > k.rate_off_scheme;
  detail(`<div class="pane">${back()}<div class="head"><div><h1>${esc(sku)}</h1><div class="meta">${esc(k.product)} · ${k.shelf_life_months}-month shelf life · sku_master.csv</div></div></div>`
    + `<div class="banner ${higher ? "warn-c" : "neutral-c"}">${icon(higher ? "alert" : "list")}<div class="title">${higher ? "Scheme stock of this SKU comes back as expiry more often" : "No higher expiry on scheme stock"}</div><div class="by">Arjun decides the scheme list</div><div></div></div>`
    + facts([["Sold on scheme lines (30 months)", lakh(k.scheme_sales)], ["Expiry claims from scheme stock", lakh(k.scheme_claims)], ["Expiry claims off scheme", lakh(k.off_scheme_claims)],
      ["Claim rate on scheme stock", pct(k.rate_on_scheme, 2)], ["Claim rate off scheme", pct(k.rate_off_scheme, 2)], ["Stockists above 2.5 months now (estimate)", num(warn.length)]])
    + method(n.schemes.method.expiry)
    + (warn.length ? `<div class="section-title">${icon("alert")}No scheme on ${esc(sku)} for these stockists · estimate, the RSM decides</div><div class="table-wrap"><table class="grid"><thead><tr><th>Stockist</th><th>C&F</th><th class="num">Bought, last 3 months</th><th class="num">Normal month</th><th class="num">Estimated months</th></tr></thead><tbody>`
      + warn.map((w) => `<tr><td>${stk(w.stockist_code)} ${esc(w.stockist_name)}</td><td class="mono">${esc(w.cnf_code)}</td><td class="num">${num(w.bought_3m)}</td><td class="num">${num(Math.round(w.normal_month))}</td><td class="num">${Number(w.months).toFixed(1)}</td></tr>`).join("") + `</tbody></table></div>` : "")
    + cites(n.schemes.cite) + footer(n) + `</div>`);
}

async function openCover() {
  detail(skeleton());
  const n = await network();
  if (n.error) return errorView(n.error);
  const s = n.schemes;
  detail(`<div class="pane">${back()}<div class="head"><div><h1 class="text">Stockist cover before the next scheme</h1><div class="meta">${num(s.cover_warnings_total)} stockist + SKU pairs above 2.5 months on ${esc(s.cover_as_of)} · an estimate · the RSM decides, Arjun sees the list</div></div></div>`
    + `<div class="banner warn-c">${icon("alert")}<div class="title">Estimate, not a stock count</div><div class="by">Secondary sales are not available (§4.5 note)</div><div><p style="margin:4px 0 0">${esc(s.method.cover)}</p></div></div>`
    + `<div class="table-wrap"><table class="grid"><thead><tr><th>Stockist</th><th>C&F</th><th>SKU</th><th class="num">Bought, last 3 months</th><th class="num">Normal month</th><th class="num">Estimated months</th></tr></thead><tbody>`
    + s.cover_warnings.map((w) => `<tr><td>${stk(w.stockist_code)} ${esc(w.stockist_name)}</td><td class="mono">${esc(w.cnf_code)}</td><td><a class="link mono" href="#sku/${esc(w.sku_code)}">${esc(w.sku_code)}</a></td><td class="num">${num(w.bought_3m)}</td><td class="num">${num(Math.round(w.normal_month))}</td><td class="num">${Number(w.months).toFixed(1)}</td></tr>`).join("")
    + `</tbody></table></div>${s.cover_warnings_total > s.cover_warnings.length ? `<p class="muted small">Showing the ${s.cover_warnings.length} highest of ${num(s.cover_warnings_total)}.</p>` : ""}`
    + cites(s.cite) + footer(n) + `</div>`);
}

/* ---------- one stockist: orders cut and where the stock sits, cover, claims, short-dated dispatches */
const stk = (code) => `<a class="link mono" href="#stockist/${esc(code)}">${esc(code)}</a>`;

async function openStockist(code) {
  detail(skeleton());
  const { ok, body: p, rid } = await api(`/api/stockists/${encodeURIComponent(code)}`);
  if (!ok) return errorView(p.error || "Couldn't load this stockist.", p.error_id || rid);
  setTitle(`${p.stockist_code} · ${p.name}`);
  const o = p.orders, cl = p.claims, cnfs = (o.cut_skus[0] || { network: [] }).network.map((n) => n.cnf_code);
  const where = (u) => u.network.map((n) => { const cls = !n.packs ? "muted" : n.return === "return" ? "ok-t" : n.months > 2 ? "warn-t" : "";
    return `<td class="num ${cls}">${n.packs ? num(Math.round(n.packs)) + (n.months != null ? ` <span class="small">${n.months.toFixed(1)} m</span>` : "") : "0"}</td>`; }).join("");
  let html = `<div class="pane">${back()}<div class="head"><div><h1>${esc(p.stockist_code)} · ${esc(p.name)}</h1>`
    + `<div class="meta">${esc([p.city, p.state].filter(Boolean).join(", "))} · served by ${esc(p.cnf_code)} · orders ${esc(p.window)} · stock on ${esc(p.as_of)}</div></div></div>`
    + `<div class="kpis">${kpi("Orders filled", pct(o.fill_by_value, 1), `by value · ${num(o.lines)} order lines`, "list")}${kpi("Not filled", lakh(o.unmet_value), "re-orders counted once", "reject")}`
    + kpi("Pending claims", num(cl.pending.length), `${cl.pending.filter((c) => c.days_open > 30).length} over 30 days`, "escalate")
    + kpi("Shipped below 60%", lakh(p.short_dispatch.value), `${p.short_dispatch.lines} lines in 12 months`, "alert") + `</div>`;
  html += `<div class="section-title">${icon("reject")}Ordered but not supplied · and where that stock is now</div>`
    + (o.cut_skus.length ? `<div class="table-wrap"><table class="grid"><thead><tr><th>SKU</th><th>Cut on</th><th class="num">Unmet packs</th><th class="num">Unmet value</th>${cnfs.map((c) => `<th class="num">${esc(c.replace("CF-", ""))}</th>`).join("")}<th>What to tell them</th></tr></thead><tbody>`
      + o.cut_skus.map((u) => `<tr><td><span class="mono">${esc(u.sku_code)}</span> <span class="muted small">${esc(u.product)}</span></td><td class="small">${esc([...new Set(u.cut_on)].join(", "))}</td><td class="num">${num(u.unmet)}</td><td class="num">${inr0(u.unmet_value)}</td>${where(u)}<td class="small ${u.answer.status === "now" ? "ok-t" : u.answer.status === "cdc" ? "bad-t" : ""}">${esc(u.answer.text)}</td></tr>`).join("")
      + `</tbody></table></div><p class="muted small">Packs held at each C&F on ${esc(p.as_of)}, with months of cover. <span class="warn-t">Amber</span>: above 2 months. <span class="ok-t">Green</span>: qualifies for return to the CDC. Zero everywhere: only the CDC can supply it.</p>`
      : `<p class="muted small">Every order line in this window was filled.</p>`)
    + method(p.method.orders + " " + p.method.network)
    + (p.draft ? `<div class="section-title">${icon("mail")}What the stockist can be told · the RSM edits and sends it</div><textarea class="reply" id="reply" aria-label="Draft to the stockist">${esc(p.draft)}</textarea><p><button class="btn sm" data-copy="reply">${icon("copy")}Copy</button></p>` : "");
  html += `<div class="section-title">${icon("alert")}Already holds too much · estimate, no scheme on these (§4.5)</div>`
    + (p.cover.length ? `<div class="table-wrap"><table class="grid"><thead><tr><th>SKU</th><th class="num">Bought, last 3 months</th><th class="num">Normal month</th><th class="num">Estimated months</th></tr></thead><tbody>`
      + p.cover.map((w) => `<tr><td><a class="link mono" href="#sku/${esc(w.sku_code)}">${esc(w.sku_code)}</a></td><td class="num">${num(w.bought_3m)}</td><td class="num">${num(Math.round(w.normal_month))}</td><td class="num">${Number(w.months).toFixed(2)}</td></tr>`).join("")
      + `</tbody></table></div>` : `<p class="muted small">No SKU above 2.5 months on the estimate.</p>`) + method(p.method.cover);
  html += `<div class="section-title">${icon("shield")}Claims</div>`
    + facts(Object.entries(cl.last_12_months).map(([k, v]) => [`${k}, last 12 months`, `${num(v.claims)} · <span class="num">${inr0(v.value)}</span>`]))
    + (cl.pending.length ? `<div class="table-wrap"><table class="grid"><thead><tr><th>Pending claim</th><th>Date</th><th>SKU / batch</th><th class="num">Value</th><th class="num">Open</th><th>Tool</th></tr></thead><tbody>`
      + cl.pending.map((c) => `<tr><td><a class="link mono" href="#claim/${esc(c.claim_no)}">${esc(c.claim_no)}</a></td><td>${esc(c.claim_date)}</td><td class="mono">${esc(c.sku_code)} / ${esc(c.batch_no)}</td><td class="num">${inr0(c.value)}</td><td class="num ${c.days_open > 30 ? "warn-t" : ""}">${c.days_open} days</td><td>${c.outcome ? badge(c.outcome) : ""}</td></tr>`).join("")
      + `</tbody></table></div>` : "")
    + (cl.repeat_batches.length ? `<div class="section-title">${icon("person")}Batches claimed more than once · all time</div><div class="table-wrap"><table class="grid"><thead><tr><th>Batch</th><th class="num">Claims</th><th class="num">Credited</th><th class="num">Value</th><th>Claims</th></tr></thead><tbody>`
      + cl.repeat_batches.map((b) => `<tr><td class="mono">${esc(b.batch_no)}</td><td class="num">${b.claims}</td><td class="num">${b.credited}</td><td class="num">${inr0(b.value)}</td><td class="small">${b.claim_nos.map((n) => `<a class="link mono" href="#claim/${esc(n)}">${esc(n)}</a>`).join(", ")}</td></tr>`).join("")
      + `</tbody></table></div>` : "");
  if (p.short_dispatch.rows.length) {
    html += `<div class="section-title">${icon("alert")}Shipped below 60% shelf life · 12 months · the stockist may refuse it (§7.1)</div><div class="table-wrap"><table class="grid"><thead><tr><th>Date</th><th>Invoice</th><th>SKU / batch</th><th class="num">Packs</th><th class="num">Value</th><th class="num">RSL then</th></tr></thead><tbody>`
      + p.short_dispatch.rows.map((x) => `<tr><td>${esc(x.date)}</td><td class="mono">${esc(x.invoice_no)}</td><td class="mono">${esc(x.sku_code)} / ${esc(x.batch_no)}</td><td class="num">${num(x.packs)}</td><td class="num">${inr0(x.value)}</td><td class="num warn-t">${pct(x.rsl, 0)}</td></tr>`).join("") + `</tbody></table></div>`;
  }
  detail(html + `<p class="small mono muted">${rowsOf(p.evidence)}</p>` + cites(p.cite) + footer(p) + `</div>`);
}

/* ---------- Messages: the real situations in the case pack, each answered by the desk it belongs to */
function answerCard(a) {
  const facts = a.facts || [];
  return `<section class="card line-card"><h3>${icon(MSG_DESKS[a.desk] || "list")}${esc(a.desk === "None" ? "Nothing to decide" : a.desk + " desk")} · ${esc(a.title)}</h3>`
    + `<div class="banner neutral-c">${icon("person")}<div class="title">${esc(a.owner)}</div><div class="by">acts on it</div><div><p style="margin:4px 0 0">${esc(a.summary)}</p></div></div>`
    + (facts.length ? `<div class="table-wrap"><table class="grid"><thead><tr><th>What</th><th>The data says</th><th>Rows</th></tr></thead><tbody>`
      + facts.map((f) => `<tr><td>${esc(f.label)}</td><td>${esc(f.value)}</td><td class="small mono">${rowsOf(f.evidence)}</td></tr>`).join("") + `</tbody></table></div>` : "")
    + (a.next_step ? `<p class="detail-text"><b>Next:</b> ${esc(a.next_step)}</p>` : "")
    + ((a.links || []).length ? `<p>${a.links.map((l) => `<a class="btn sm" href="${esc(l.href)}">${icon("list")}${esc(l.label)}</a>`).join(" ")}</p>` : "")
    + cites(a.cite) + `</section>`;
}

async function openMessage(id) {
  detail(skeleton());
  const { ok, body: r, rid } = await api(`/api/messages/${encodeURIComponent(id)}`);
  if (!ok) return errorView(r.error || "Couldn't load this message.", r.error_id || rid);
  const m = r.message, rd = r.reading || {}, meta = r.meta || {}, f = r.found || {};
  const voice = m.channel !== "email";
  setTitle(m.message_id);
  state.page = { kind: "message", r };
  const read = meta.cached ? `Read by ${esc(meta.model)} on ${esc(meta.parsed_at)} · cached, 0 model calls now · prompt ${esc(meta.prompt)}`
    : `Read by ${esc(meta.model)} · 1 model call · ${num((meta.tokens || {}).total_tokens)} tokens · ${esc(meta.seconds)} s`;
  const chip = (label, items, href) => (items && items.length ? `<span class="kv"><span>${esc(label)}</span> <b>${items.map((x) => href ? `<a class="link mono" href="${href(x)}">${esc(x)}</a>` : esc(x)).join(", ")}</b></span>` : "");
  let html = `<div class="pane has-path">${back()}<div class="head"><div><h1 class="text">${esc(m.subject || (voice ? `${m.channel[0].toUpperCase() + m.channel.slice(1)} from ${rd.sender_as_signed || "an unknown sender"}` : "(no subject)"))}</h1>`
    + `<div class="meta"><span class="mono">${esc(m.message_id)}</span> · ${esc(m.received_date)}${m.received_time ? " " + esc(m.received_time) : ""} · ${esc(m.channel)}${voice ? ` · spoken in ${esc(m.language)}, translated in the pack` : ""}`
    + `${m.from_name ? ` · from ${esc(m.from_name)}` : ""}${m.to ? ` · to ${esc(m.to)}` : ""}</div><div class="meta small">${esc(m.source)}</div></div>`
    + `<div class="right"><span class="badge neutral-c">${icon(voice ? "mic" : "mail")}${esc(String(r.kind || "").replaceAll("_", " "))}</span></div></div>`
    + pathHtml(messageSteps(r)) + `<pre class="quote">${esc(m.body)}</pre><p class="muted small" style="margin-top:-6px">${icon("chip")} ${read}</p>`;
  html += `<div class="section-title">${icon("search")}What the model read · code checked each value against the text and the data</div>`
    + `<div class="card" style="padding:12px 14px">${[chip("Sender", [rd.sender_as_signed || m.from_name].filter(Boolean)), chip("Role", [String(rd.sender_role || "").replace("_", " ")]),
      chip("Stockist", f.stockist ? [f.stockist] : [], (x) => `#stockist/${x}`), chip("Also about", f.stockists, (x) => `#stockist/${x}`),
      chip("C&F", f.cnfs, (x) => `#stock/${x}`), chip("SKUs", f.skus, (x) => `#sku/${x}`), chip("Claims", f.claims, (x) => `#claim/${x}`),
      chip("Invoices", f.invoices), chip("Batches", f.batches), chip("Earlier in the thread", f.thread, (x) => `#message/${x}`),
      chip("Stock snapshot used", [f.as_of])].join(" ")}`
    + ((rd.asks || []).length ? `<ul class="notes" style="margin:8px 0 0">${rd.asks.map((x) => `<li>${esc(x)}</li>`).join("")}</ul><p class="muted small" style="margin:4px 0 0">The questions, as the model summarised them. Nothing below comes from the model.</p>` : "")
    + `</div>`;
  if ((r.checks || []).length) html += `<div class="section-title">${icon("shield")}Checks on the message</div>` + strip(r.checks);
  (r.answers || []).forEach((a) => { html += answerCard(a); });
  (r.lines || []).forEach((ln) => {
    const w = ln.as_written || {};
    html += `<section class="card line-card"><h3>Claim line ${ln.line_no} · ${esc(w.product_as_written || "?")} · batch <span class="mono">${esc(w.batch_as_written || "not given")}</span> · ${num(w.quantity)} ${esc(w.unit_as_written || "")}</h3>`
      + banner(ln.decision) + (ln.claim ? claimFacts(ln.claim) : "") + strip(ln.checks || []) + `</section>`;
  });
  const external = f.external;
  html += `<div class="section-title">${icon("mail")}${external ? "Draft reply · the owner edits and sends it" : "Note for the owner"}</div>`
    + `<textarea class="reply" id="reply" aria-label="${external ? "Draft reply" : "Note"}">${esc(r.reply)}</textarea>`
    + `<p><button class="btn sm" data-copy="reply">${icon("copy")}Copy</button></p>` + footer(r) + `</div>`;
  detail(html);
}

async function openMessagesSummary() {
  detail(skeleton());
  const { ok, body: rows, rid } = await api("/api/messages");
  if (!ok) return errorView(rows.error || "Couldn't load the messages.", rows.error_id || rid);
  const by = (k) => rows.reduce((o, r) => ((o[r[k] || "–"] = (o[r[k] || "–"] || 0) + 1), o), {});
  const desks = by("desk"), kinds = by("kind");
  detail(`<div class="pane">${back()}<div class="head"><div><h1 class="text">The real messages</h1><div class="meta">${rows.length} messages from the case pack: the Commercial Operations mailbox export (05_inbox_export.pdf) and ${rows.filter((r) => r.channel !== "email").length} voice notes and calls · one model call each, once, then cached</div></div></div>`
    + `<div class="kpis">${["Claims", "Stock", "Schemes", "None"].map((d) => kpi(d === "None" ? "Nothing to decide" : d + " desk", num(desks[d] || 0), "messages it answers", MSG_DESKS[d])).join("")}</div>`
    + `<div class="table-wrap"><table class="grid"><thead><tr><th>Message</th><th>Date</th><th>From</th><th>Read as</th><th>Desk</th><th>Answer</th></tr></thead><tbody>`
    + rows.map((r) => `<tr><td><a class="link mono" href="#message/${esc(r.message_id)}">${esc(r.message_id)}</a></td><td>${esc(r.received_date)}</td><td>${esc(r.sender || "–")}</td><td>${esc(String(r.kind || r.error || "").replaceAll("_", " "))}</td><td>${esc(r.desk || "–")}</td><td>${esc(r.title || "")}${r.take_back ? ' <span class="tag assumed">take-back promise</span>' : ""}</td></tr>`).join("")
    + `</tbody></table></div><p class="muted small">By kind: ${Object.entries(kinds).map(([k, v]) => `${esc(k.replaceAll("_", " "))} ${v}`).join(" · ")}</p></div>`);
}

/* ---------- Money desk */
const monthCache = {};
async function monthRun(m) {
  if (monthCache[m]) return monthCache[m];
  const r = await api(`/api/money/month/${encodeURIComponent(m)}`);
  if (r.ok) monthCache[m] = r.body;
  return r.ok ? r.body : { error: r.body.error || "Couldn't run this month." };
}

async function openMoney() {
  detail(skeleton());
  const { ok, body: p, rid } = await api("/api/money");
  if (!ok) return errorView(p.error || "Couldn't load the money summary.", p.error_id || rid);
  const months = p.claims_months;
  detail(`<div class="pane">${back()}<div class="head"><div><h1 class="text">What the tool finds, in rupees</h1><div class="meta">For the CFO · every pool with its method and owner · nothing here is saved until a person acts</div></div></div>`
    + `<div class="section-title">${icon("shield")}Claims desk · every claim of the last 12 months through the claims graph</div>`
    + `<div class="kpis" id="claims-kpis">${kpi("Would have stopped", "…", "credited claims that break a hard rule", "reject")}${kpi("Would have sent to a person", "…", "credited: no invoice ref, repeat", "person")}${kpi("Double credits", "…", "recoverable now (§3.3)", "escalate")}${kpi("Months run", `0/${months.length}`, "", "list")}</div>`
    + `<div class="table-wrap"><table class="grid"><thead><tr><th>Month</th><th class="num">Claims</th><th class="num">Credited</th><th class="num">Would have stopped</th><th class="num" title="Part of Would have stopped: breakage or short-supply claims whose only problem is coming after the 7-day window (§5.2). Kept in proportion, as the client asked (25 Nov).">Late transit only</th><th class="num">To a person</th><th class="num">Double credits</th><th class="num">Seconds</th></tr></thead><tbody id="month-rows">`
    + months.map((m) => `<tr data-m="${esc(m)}"><td><a class="link mono" href="#month/${esc(m)}">${esc(m)}</a></td><td colspan="7" class="muted small">queued</td></tr>`).join("") + `</tbody></table></div>`
    + method("Each month: every claim logged in expiry_claims.csv goes through the same claims graph a reviewer uses. Would have stopped = credited claims it recommends rejecting (window §5.2 or cumulative quantity §5.5); money paid = credit_value_inr. Late transit only = the part of those that are breakage or short-supply claims whose only problem is coming after the 7-day window (§5.2); they are already inside Would have stopped, so don't add them again. Kept in proportion, as the client asked (25 Nov).")
    + `<div class="section-title">${icon("list")}Other pools · annual · they overlap, do not add them up</div><div class="table-wrap"><table class="grid"><thead><tr><th>Pool</th><th class="num">Size</th><th>Period</th><th>Method</th><th>Owner</th></tr></thead><tbody>`
    + p.rows.map((r) => `<tr><td><a class="link" href="${esc(r.view)}">${esc(r.pool)}</a></td><td class="num">${money(r.value)}</td><td>${esc(r.period)}</td><td class="small">${esc(r.method)}</td><td>${esc(r.owner)}</td></tr>`).join("")
    + `</tbody></table></div><p class="muted small">${esc(p.note)}</p>`
    + provisionHtml(p.provision)
    + cites(p.rows.flatMap((r) => r.cite)) + footer(p) + `</div>`);
  const tot = { stop: [0, 0], person: [0, 0], dbl: [0, 0] };
  let done = 0;
  for (const m of months) {                                   // one month at a time: each is a few seconds
    if (!location.hash.startsWith("#money")) return;
    const r = await monthRun(m);
    const tr = $(`#month-rows tr[data-m="${m}"]`);
    if (!tr) return;
    if (r.error) { tr.innerHTML = `<td class="mono">${esc(m)}</td><td colspan="7" class="bad-t">${esc(r.error)}</td>`; continue; }
    tr.innerHTML = `<td><a class="link mono" href="#month/${esc(m)}">${esc(m)}</a></td><td class="num">${r.claims}</td><td class="num">${lakh(r.credited.value)}</td><td class="num">${r.would_have_stopped.claims} · ${lakh(r.would_have_stopped.value)}</td>`
      + `<td class="num muted">${r.would_have_stopped_late_transit_only.claims} · ${lakh(r.would_have_stopped_late_transit_only.value)}</td><td class="num">${r.would_have_sent_to_a_person.claims} · ${lakh(r.would_have_sent_to_a_person.value)}</td><td class="num">${r.double_credits.claims} · ${lakh(r.double_credits.value)}</td><td class="num muted">${r.seconds}</td>`;
    [["stop", "would_have_stopped"], ["person", "would_have_sent_to_a_person"], ["dbl", "double_credits"]].forEach(([k, f]) => { tot[k][0] += r[f].claims; tot[k][1] += r[f].value; });
    done += 1;
    $("#claims-kpis").innerHTML = kpi("Would have stopped", lakh(tot.stop[1]), `${tot.stop[0]} credited claims broke a hard rule`, "reject")
      + kpi("Would have sent to a person", lakh(tot.person[1]), `${tot.person[0]} credited claims`, "person")
      + kpi("Double credits", lakh(tot.dbl[1]), `${tot.dbl[0]} claims · reverse against the balance (§3.3)`, "escalate") + kpi("Months run", `${done}/${months.length}`, "", "list");
  }
}

function provisionHtml(v) {
  if (!v) return "";
  const q = v.qbr, by = v.pending.by_outcome, o = (k) => by[k] || { claims: 0, value: 0 };
  return `<div class="section-title">${icon("db")}Returns provision · the inputs for the year-end figure · Finance sets it</div>`
    + `<div class="kpis">${kpi("Closing provision, 30 Jun", cr(q.closing), `opening ${cr(q.opening)} + charged ${cr(q.charged)} − used ${cr(q.utilised)} (QBR §3.2)`, "db")}`
    + kpi(`Pending on ${v.pending.as_of}`, lakh(v.pending.value), `${v.pending.claims} claims · the tool: ${lakh(o("Approve").value)} pass, ${lakh(o("Needs a person").value)} to a person, ${lakh(o("Recommend reject").value)} to reject`, "list")
    + kpi("Double credits to reverse", lakh(v.double_credits_last_4q), "last 4 quarters, against the balance (§3.3)", "escalate") + `</div>`
    + `<div class="table-wrap"><table class="grid"><thead><tr><th>Quarter</th><th class="num">Claims logged</th><th class="num">of which NE/expiry</th><th class="num">Credited (by credit-note date)</th></tr></thead><tbody>`
    + v.quarters.map((r) => `<tr><td class="mono">${esc(r.quarter)}</td><td class="num">${lakh(r.logged)}</td><td class="num">${lakh(r.logged_ne)}</td><td class="num">${lakh(r.credited)}</td></tr>`).join("")
    + `</tbody></table></div>` + method(v.method + ` The QBR: raised by ${cr(q.raised)} at the half-year on the auditors' advice; NE/expiry logged ${cr(q.logged_q1)} in Q1 FY27.`) + cites(v.cite);
}

async function openMonth(m) {
  detail(skeleton());
  const r = await monthRun(m);
  if (r.error) return errorView(r.error);
  setTitle(m);
  const o = (name) => r.by_outcome[name] || { claims: 0, value: 0 };
  detail(`<div class="pane">${back()}<div class="head"><div><h1>${esc(m)}</h1><div class="meta">${r.claims} claims logged · checked by the claims graph${r.saved ? " (saved run, rebuilt with every change)" : ` in ${r.seconds} s`} · 0 model calls</div></div></div>`
    + `<div class="kpis">${kpi("Would have stopped", lakh(r.would_have_stopped.value), `${r.would_have_stopped.claims} credited claims`, "reject")}${kpi("To a person", lakh(r.would_have_sent_to_a_person.value), `${r.would_have_sent_to_a_person.claims} credited claims`, "person")}`
    + kpi("Double credits", lakh(r.double_credits.value), `${r.double_credits.claims} claims`, "escalate") + kpi("Still pending", lakh(r.pending_reject.value + r.pending_person.value), `${r.pending_reject.claims} to reject · ${r.pending_person.claims} for a person`, "list") + `</div>`
    + `<div class="table-wrap"><table class="grid"><thead><tr><th>Claim</th><th>Date</th><th>Register</th><th>Tool</th><th class="num">Paid</th><th>First reason</th></tr></thead><tbody>`
    + r.lines.map((l) => `<tr><td><a class="link mono" href="#claim/${esc(l.claim_no)}">${esc(l.claim_no)}</a></td><td>${esc(l.claim_date)}</td><td>${esc(l.status)}</td><td>${badge(l.outcome)}${l.double_credit ? ' <span class="tag assumed">double credit</span>' : ""}${l.late_transit_only ? ' <span class="tag">late only</span>' : ""}</td>`
      + `<td class="num">${l.paid ? inr0(l.paid) : "–"}</td><td class="small">${esc(l.reason)}</td></tr>`).join("") + `</tbody></table></div>`
    + footer(r) + `</div>`);
}

function deskEmpty(desk) {
  const t = {
    stock: ["Pick a C&F", "Each C&F's stock by shelf life, the FEFO test by month, and the oldest-batch pick list. Early warning has every batch below 70% for the weekly decision."],
    schemes: ["Pick an SKU", "How much of each SKU's expiry comes from scheme stock, free goods against the 3% cap, and which stockists already hold too much (an estimate)."],
    money: ["What the tool finds", "Open the CFO summary: every claim of the last 12 months through the claims graph, and the other pools with their method."],
    messages: ["The real messages", "Every email in the Commercial Operations mailbox export and every voice note in the case pack, each answered by the desk it belongs to, with the rows behind every number."],
  }[desk];
  const go = { money: ["#money", "CFO summary"], schemes: ["#schemes", "Scheme summary"], messages: ["#messages-summary", "Summary"] }[desk] || ["#allocation", "Allocation shares"];
  return `<div class="empty">${icon("list")}<h2>${t[0]}</h2><p>${t[1]}</p><p><a class="btn sm" href="${go[0]}">${go[1]}</a></p></div>`;
}

function openCnfs() {
  setView("cnfs");
  document.body.classList.remove("show-detail");
  detail(deskEmpty("stock"));
}

function deskRoute(kind, id) {
  const p = id.split("/");
  if (kind === "stock") return id ? openCnf(id) : openCnfs();
  if (kind === "action") return openAction(p[0], p[1], p[2], p[3] || "");
  if (kind === "returns") return openReturns();
  if (kind === "allocation") return openAllocation();
  if (kind === "stock-decisions") return openStockDecisions();
  if (kind === "schemes") return openSchemes();
  if (kind === "sku") return openSku(id);
  if (kind === "cover") return openCover();
  if (kind === "money") return openMoney();
  if (kind === "month") return openMonth(id);
  if (kind === "message") return openMessage(id);
  if (kind === "messages-summary") return openMessagesSummary();
  return null;
}
