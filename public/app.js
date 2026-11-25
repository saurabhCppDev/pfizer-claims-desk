const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const rs = (v) => (v == null ? "-" : "₹" + Number(v).toLocaleString("en-IN", { maximumFractionDigits: 2 }));
const num = (v) => (v == null ? "-" : Number(v).toLocaleString("en-IN"));

let lastPasted = null;
const OUTCOME_CLASS = {
  "Approve": "ok", "Recommend reject": "bad", "Needs a person": "warn",
  "Escalate: data predates the extract": "info", "Not found": "info",
};

// ---------- shared pieces
function citeHtml(cites) {
  return (cites || []).map((c) => `
    <div class="cite"><b>${esc(c.where)}</b> <span class="tag ${esc(c.status)}">${esc(c.status)}</span>
      <div class="muted">${esc(c.source)}</div>
      <div>${esc(c.text)}</div>
      ${c.open ? `<div class="open">Open: ${esc(c.open)}</div>` : ""}
    </div>`).join("");
}

function evidenceHtml(ev) {
  if (!ev || !ev.length) return "";
  return `<table class="ev"><thead><tr><th>File</th><th>Row</th><th>Values used</th></tr></thead><tbody>${
    ev.map((e) => `<tr><td>${esc(e.file)}</td><td>${e.row ?? esc(e.id ?? "-")}</td><td>${
      Object.entries(e.values || {}).map(([k, v]) => `<span class="kv">${esc(k)}: <b>${esc(v ?? "blank")}</b></span>`).join(" ")
    }</td></tr>`).join("")}</tbody></table>`;
}

function checksHtml(checks, skip = []) {
  return (checks || []).filter((ch) => !skip.includes(ch.check)).map((ch) => `
    <details class="check" ${ch.status !== "pass" ? "open" : ""}>
      <summary><span class="pill ${esc(ch.status)}">${esc(ch.status)}</span> <b>${esc(ch.check)}</b> ${esc(ch.detail)}</summary>
      ${(ch.notes || []).length ? `<ul class="notes">${ch.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>` : ""}
      <div class="cites">${citeHtml(ch.cite)}</div>
      ${evidenceHtml(ch.evidence)}
    </details>`).join("");
}

function decisionHtml(d, small = false) {
  const cls = OUTCOME_CLASS[d.outcome] || "info";
  return `<div class="decision ${cls} ${small ? "small" : ""}">
    <div class="outcome">${esc(d.outcome)}</div>
    <div class="by">${esc(d.decided_by)}</div>
    <ul>${(d.reasons || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
    ${d.money && d.money.note ? `<p class="money">${esc(d.money.note)}</p>` : ""}
  </div>`;
}

function claimFacts(c, money = {}) {
  return `<dl>
    <dt>Date</dt><dd>${esc(c.claim_date)}</dd>
    <dt>Type</dt><dd>${esc(c.claim_type)}</dd>
    <dt>Stockist</dt><dd>${esc(c.stockist_code)} (${esc(c.cnf_code)})</dd>
    <dt>SKU / batch</dt><dd>${esc(c.sku_code)} / ${esc(c.batch_no)}</dd>
    <dt>Quantity</dt><dd>${num(c.qty)} packs</dd>
    <dt>Claim value</dt><dd>${rs(c.claim_value)}${money.claim_value_filled ? ' <span class="tag assumed">filled as qty × PTS</span>' : ""}</dd>
    <dt>Invoice ref</dt><dd>${esc(c.original_invoice_ref) || '<span class="muted">none</span>'}</dd>
    <dt>Status</dt><dd>${esc(c.status)}${c.credit_note_no ? ` · ${esc(c.credit_note_no)} · ${rs(c.credit_value)}` : ""}</dd>
  </dl>`;
}

const busy = (text) => { $("#result").innerHTML = `<p class="placeholder">${esc(text)}</p>`; };
const fail = (msg, rid) => { $("#result").innerHTML = `<div class="decision bad"><div class="outcome">Error</div><p>${esc(msg)}</p>${rid ? `<p class="small">Error id: <code>${esc(rid)}</code> ${stepsLink(rid)}</p>` : ""}</div>`; };

async function getJSON(url, opts) {
  const r = await fetch(url, opts);
  const body = await r.json();
  return { ok: r.ok, status: r.status, body, rid: r.headers.get("X-Request-ID") };
}

const stepsLink = (rid) => rid ? `<button class="link show-steps" data-rid="${esc(rid)}">Show steps</button>` : "";

// Which code, model, prompt, rules and data produced this screen, and the request id to find its logs.
function footer(r) {
  const v = r.versions || {};
  return `<p class="muted foot">Request <code>${esc(r.request_id)}</code> · code ${esc(v.code)} · model ${esc(v.model)} · prompt ${esc(v.prompt)} · rules ${esc(v.rules)} · data ${esc(v.data)} ${stepsLink(r.request_id)}</p><div class="steps"></div>`;
}

// ---------- register claims
function renderClaim(r) {
  const c = r.claim;
  $("#result").innerHTML = decisionHtml(r.decision) + (c ? `
    <div class="claim"><h2>${esc(c.claim_no)} <span class="muted">expiry_claims.csv row ${c.row}</span></h2>${claimFacts(c, r.decision.money)}</div>`
      + reviewSlot({ claim_no: c.claim_no }, r.decision.outcome) : "")
    + checksHtml(r.checks) + `<p class="muted foot">Model calls: ${r.model_calls}. Every rule above is plain code with a test.</p>` + footer(r);
}

async function checkClaim(claimNo) {
  claimNo = claimNo.trim().toUpperCase();
  if (!claimNo) return;
  $("#claim").value = claimNo;
  busy(`Checking ${claimNo}…`);
  try {
    const { body, rid } = await getJSON(`/api/claims/${encodeURIComponent(claimNo)}`);
    if (!body.decision) { fail(body.error || body.detail || "No answer", body.error_id || rid); return; }
    renderClaim(body);
  } catch (e) { fail(e.message); }
}

async function loadQueue() {
  try {
    const { body: rows } = await getJSON("/api/claims?status=Pending&limit=400");
    $("#queue-count").textContent = `${rows.length} claims`;
    $("#queue").innerHTML = rows.map((c) => `
      <li><button data-claim="${esc(c.claim_no)}">
        <span class="cn">${esc(c.claim_no)}</span>
        <span class="muted">${esc(c.claim_date)} · ${esc(c.stockist_code)} · ${esc(c.sku_code)}</span>
        <span class="amt">${num(c.qty)} packs · ${rs(c.claim_value)}</span>
      </button></li>`).join("");
  } catch (e) { $("#queue").innerHTML = `<li class="muted">Could not load the queue: ${esc(e.message)}</li>`; }
}

// ---------- emails
function metaLine(m) {
  if (!m) return "";
  const t = m.tokens || {};
  return m.cached
    ? `Read by ${esc(m.model)} on ${esc(m.parsed_at)} (cached: 0 model calls now)`
    : `Read by ${esc(m.model)}: 1 model call, ${num(t.total_tokens)} tokens, ${m.seconds}s`;
}

function renderEmail(r) {
  const e = r.email, a = r.answer;
  const emailLevel = (r.email_checks || []).map((c) => c.check);
  let html = `<div class="email">
      <h2>${esc(e.subject) || "(no subject)"} <span class="muted">${esc(e.email_id)} · ${esc(e.received_date)}</span></h2>
      <div class="muted">From ${esc(e.from_name)} · read as <b>${esc((r.kind || "").replaceAll("_", " "))}</b></div>
      <pre class="body">${esc(e.body)}</pre>
      <div class="muted small">${metaLine(r.meta)}</div>
    </div>`;
  html += checksHtml(r.email_checks);
  if (a && a.type === "status") {
    html += `<h3>Claim status</h3><table class="ev"><thead><tr><th>Claim</th><th>Status</th><th>Credit note</th><th>Row</th></tr></thead><tbody>${
      a.claims.map((c) => `<tr><td>${esc(c.claim_no)}</td><td>${esc(c.status)}</td><td>${esc(c.credit_note_no || "-")} ${c.credit_value != null ? rs(c.credit_value) : ""}</td><td>${c.row ? `expiry_claims.csv ${c.row}` : "-"}</td></tr>`).join("")}</tbody></table>`;
  } else if (a && a.type === "route") {
    html += `<div class="decision info small"><div class="outcome">Not a claim</div><p>Topic: ${esc(a.topic)}. Route to ${esc(a.owner)}.</p></div>`;
  } else if (a && a.type === "needs_details") {
    html += `<div class="decision warn small"><div class="outcome">Needs details</div><p>${esc(a.text)}</p></div>`;
  }
  (r.lines || []).forEach((ln) => {
    const w = ln.as_written || {};
    html += `<div class="line"><h3>Line ${ln.line_no}: ${esc(w.product_as_written || "?")}, batch ${esc(w.batch_as_written || "not given")}, ${num(w.quantity)} ${esc(w.unit_as_written || "")}</h3>
      ${decisionHtml(ln.decision, true)}
      ${reviewSlot(e.email_id === "PASTED" ? { email: lastPasted, line_no: ln.line_no } : { email_id: e.email_id, line_no: ln.line_no }, ln.decision.outcome)}
      ${ln.claim ? `<div class="claim">${claimFacts(ln.claim)}</div>` : ""}
      ${checksHtml(ln.checks, emailLevel)}
    </div>`;
  });
  html += `<h3>Draft reply <span class="muted small">(Commercial Finance edits and sends it)</span></h3>
    <textarea class="reply" rows="10">${esc(r.reply)}</textarea>` + footer(r);
  $("#result").innerHTML = html;
}

async function checkEmail(url, opts, label) {
  busy(`${label}…`);
  try {
    const { ok, body, rid } = await getJSON(url, opts);
    if (!ok) { fail(body.error || "No answer", body.error_id || rid); return; }
    renderEmail(body);
  } catch (e) { fail(e.message); }
}

async function loadInbox() {
  try {
    const { body: rows } = await getJSON("/api/emails");
    $("#inbox").innerHTML = rows.map((m) => `
      <li><button data-email="${esc(m.email_id)}">
        <span class="cn">${esc(m.subject) || "(no subject)"}</span>
        <span class="muted">${esc(m.email_id)} · ${esc(m.received_date)} · ${esc(m.from_name)}</span>
      </button></li>`).join("");
  } catch (e) { $("#inbox").innerHTML = `<li class="muted">Could not load the inbox: ${esc(e.message)}</li>`; }
}

async function runInbox() {
  busy("Checking every email in the mailbox…");
  try {
    const { ok, body } = await getJSON("/api/inbox/run");
    if (!ok) throw new Error(body.error || "No answer");
    const t = body.totals;
    const rows = body.emails.map((r) => r.error
      ? `<tr><td>${esc(r.email.email_id)}</td><td colspan="2" class="bad-text">${esc(r.error)}</td></tr>`
      : `<tr><td><button class="link" data-email="${esc(r.email.email_id)}">${esc(r.email.email_id)}</button></td><td>${esc(r.kind.replaceAll("_", " "))}</td><td>${
          r.lines.length ? r.lines.map((l) => `<span class="pill ${OUTCOME_CLASS[l.decision.outcome] === "ok" ? "pass" : OUTCOME_CLASS[l.decision.outcome] === "bad" ? "fail" : "person"}">${esc(l.decision.outcome)}</span>`).join(" ") : esc(r.answer ? r.answer.type.replace("_", " ") : "")}</td></tr>`).join("");
    $("#result").innerHTML = `<h2>Mailbox: ${t.emails} emails</h2>
      <p class="muted">Model calls this run: ${t.model_calls} (${t.cached} read from cache). Errors: ${t.errors}.</p>
      <dl class="totals">${Object.entries(t.lines).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v} lines · ${rs(t.rupees[k])}</dd>`).join("")}</dl>
      <table class="ev"><thead><tr><th>Email</th><th>Read as</th><th>Result</th></tr></thead><tbody>${rows}</tbody></table>`;
  } catch (e) { fail(e.message); }
}

// ---------- wiring
$$(".tab").forEach((b) => b.addEventListener("click", () => {
  $$(".tab").forEach((x) => x.classList.toggle("active", x === b));
  $$("[data-panel]").forEach((p) => { p.hidden = p.dataset.panel !== b.dataset.tab; });
}));
$("#lookup").addEventListener("submit", (e) => { e.preventDefault(); checkClaim($("#claim").value); });
$("#queue").addEventListener("click", (e) => { const b = e.target.closest("button[data-claim]"); if (b) checkClaim(b.dataset.claim); });
document.addEventListener("click", (e) => {
  const b = e.target.closest("button[data-email]");
  if (b) checkEmail(`/api/emails/${encodeURIComponent(b.dataset.email)}`, undefined, `Reading ${b.dataset.email}`);
});
$("#run-inbox").addEventListener("click", runInbox);
$("#paste").addEventListener("submit", (e) => {
  e.preventDefault();
  const body = { from_name: $("#p-from").value, stockist_code: $("#p-code").value.trim().toUpperCase(),
                 subject: $("#p-subject").value, body: $("#p-body").value };
  if (!body.body.trim()) return;
  lastPasted = body;
  checkEmail("/api/emails/check", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }, "Reading the pasted email");
});
loadQueue();
loadInbox();

// ---------- human review
let reviewer = "";
try { reviewer = localStorage.getItem("reviewer") || ""; } catch (e) { /* storage blocked: ask each time */ }

function reviewSlot(target, outcome) { return `
  <div class="review" data-target='${esc(JSON.stringify(target))}'>
    <button class="primary open-review">${outcome === "Approve" ? "Record approval" : "Open review"}</button>
    <span class="muted small">${outcome === "Approve" ? "Straight through: recorded without waiting." : "Pauses until a named person decides; saved if the server restarts."}</span>
  </div>`; }

function recordHtml(r) {
  const money = r.to_reverse_inr ? `To reverse: ${rs(r.to_reverse_inr)}` : r.blocked_inr ? `Not paid: ${rs(r.blocked_inr)}` : r.approved_inr ? `To credit: ${rs(r.approved_inr)}` : "";
  return `<div class="decision ${r.decision === "Approve" ? "ok" : "bad"} small">
    <div class="outcome">Decided: ${esc(r.decision)} ${r.override ? '<span class="tag assumed">overrode the tool</span>' : ""}</div>
    <div class="by">${esc(r.reviewer)} · ${esc(r.decided_at)} · tool said ${esc(r.recommendation)}</div>
    ${r.reason ? `<p>Reason: ${esc(r.reason)}</p>` : ""}
    <p class="money">${esc(r.action)} ${esc(money)}</p>
    ${(r.history || []).length ? `<ul>${r.history.map((h) => `<li>${esc(h.at)} ${esc(h.decision)} by ${esc(h.reviewer)}: ${esc(h.reason)}</li>`).join("")}</ul>` : ""}
  </div>`;
}

function formHtml(s) {
  const p = s.prompt || {};
  const opts = Object.entries(p.allowed || {}).map(([k, v], i) =>
    `<label class="opt"><input type="radio" name="decision" value="${esc(k)}" ${i === 0 ? "" : ""}> ${esc(v)}</label>`).join("");
  return `<form class="decide-form" data-thread="${esc(s.thread_id)}">
    <h3>Your decision <span class="muted small">(tool recommends: ${esc(p.recommendation ? p.recommendation.outcome : "")})</span></h3>
    ${p.error ? `<p class="bad-text">${esc(p.error)}</p>` : ""}
    ${(p.history || []).length ? `<ul class="notes">${p.history.map((h) => `<li>${esc(h.at)} ${esc(h.decision)} by ${esc(h.reviewer)}: ${esc(h.reason)}</li>`).join("")}</ul>` : ""}
    <div class="opts">${opts}</div>
    <label>Your name</label><input name="reviewer" value="${esc(reviewer)}" autocomplete="name">
    <label>Reason <span class="muted small">(needed to go against the tool, to hold, or to ask the stockist)</span></label>
    <textarea name="reason" rows="2"></textarea>
    <button class="primary">Submit decision</button>
  </form>`;
}

function renderReviewInto(el, s) {
  if (s.error && s.state !== "awaiting_review") { el.innerHTML = `<p class="bad-text">${esc(s.error)}</p>`; return; }
  el.innerHTML = s.state === "decided" ? recordHtml(s.record) : s.state === "awaiting_review" ? formHtml(s) : `<p class="muted">Not opened.</p>`;
}

document.addEventListener("click", async (e) => {
  const b = e.target.closest(".open-review");
  if (!b) return;
  const slot = b.closest(".review");
  slot.innerHTML = `<p class="muted">Opening the review…</p>`;
  const { ok, body } = await getJSON("/api/reviews", { method: "POST", headers: { "Content-Type": "application/json" }, body: slot.dataset.target });
  if (!ok) { slot.innerHTML = `<p class="bad-text">${esc(body.error || "Could not open the review")}</p>`; return; }
  renderReviewInto(slot, body);
  loadReviews();
});

document.addEventListener("submit", async (e) => {
  const f = e.target.closest(".decide-form");
  if (!f) return;
  e.preventDefault();
  const fd = new FormData(f);
  reviewer = (fd.get("reviewer") || "").trim();
  try { localStorage.setItem("reviewer", reviewer); } catch (err) { /* fine */ }
  const payload = { thread_id: f.dataset.thread, decision: fd.get("decision") || "", reviewer, reason: fd.get("reason") || "" };
  const { body } = await getJSON("/api/reviews/decision", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
  renderReviewInto(f.parentElement, body);
  loadReviews();
});

async function loadReviews() {
  try {
    const { body: rows } = await getJSON("/api/reviews");
    $("#reviews").innerHTML = rows.length ? rows.map((r) => `
      <li><button data-thread="${esc(r.thread_id)}">
        <span class="cn">${esc(r.ref)}</span>
        <span class="muted">${esc(r.source)} · ${esc(r.stockist_code || "?")} · ${esc(r.sku_code || "?")} · ${esc(r.recommendation)}</span>
        <span class="amt">${num(r.qty)} packs · ${rs(r.claim_value)}</span>
      </button></li>`).join("") : `<li class="muted">Nothing waiting.</li>`;
  } catch (e) { $("#reviews").innerHTML = `<li class="muted">Could not load reviews: ${esc(e.message)}</li>`; }
}

$("#reviews").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-thread]");
  if (!b) return;
  busy("Loading the review…");
  const { body: s } = await getJSON(`/api/reviews/status?thread_id=${encodeURIComponent(b.dataset.thread)}`);
  const p = s.package || {};
  $("#result").innerHTML = decisionHtml(p.decision || { outcome: "?", reasons: [] })
    + (p.claim ? `<div class="claim"><h2>${esc(p.ref)} <span class="muted">${esc(p.source)}</span></h2>${claimFacts(p.claim)}</div>` : "")
    + `<div class="review"></div>` + checksHtml(p.checks);
  renderReviewInto($("#result .review"), s);
});

$("#show-audit").addEventListener("click", async () => {
  busy("Loading decisions…");
  const { body } = await getJSON("/api/audit");
  const t = body.totals;
  $("#result").innerHTML = `<h2>Decisions <a class="link small" href="/api/audit.csv">Download the audit log (CSV)</a></h2>
    <dl class="totals">
      <dt>Decisions</dt><dd>${t.decisions} (${t.agreed_with_tool} agreed with the tool, ${t.overrides} overrides)</dd>
      <dt>To credit</dt><dd>${rs(t.approved_inr)}</dd>
      <dt>Not paid</dt><dd>${rs(t.blocked_inr)}</dd>
      <dt>To reverse (§3.3)</dt><dd>${rs(t.to_reverse_inr)}</dd>
    </dl>
    <table class="ev"><thead><tr><th>When</th><th>Claim</th><th>Tool</th><th>Decision</th><th>By</th><th>Action</th></tr></thead><tbody>${
      body.records.map((r) => `<tr><td>${esc(r.decided_at)}</td><td>${esc(r.ref)}</td><td>${esc(r.recommendation)}</td><td>${esc(r.decision)}${r.override ? " (override)" : ""}</td><td>${esc(r.reviewer)}</td><td>${esc(r.action)}</td></tr>`).join("")
    }</tbody></table>`;
});

loadReviews();

// ---------- the steps behind one request (this server's recent log lines)
document.addEventListener("click", async (e) => {
  const b = e.target.closest(".show-steps");
  if (!b) return;
  const box = b.closest(".decision, #result").querySelector(".steps") || b.parentElement;
  const { body: lines } = await getJSON(`/api/logs/recent?request_id=${encodeURIComponent(b.dataset.rid)}`);
  if (!lines.length) { box.innerHTML = `<p class="muted small">No log lines for this request on this server instance (Vercel may have served it from another one).</p>`; return; }
  const t0 = Date.parse(lines[0].ts);
  box.innerHTML = `<table class="ev"><thead><tr><th>+ms</th><th>Event</th><th>Step</th><th>Status</th><th>ms</th><th>Detail</th></tr></thead><tbody>${
    lines.map((l) => `<tr><td>${Date.parse(l.ts) - t0}</td><td>${esc(l.event)}</td><td>${esc([l.graph, l.step].filter(Boolean).join(" / "))}</td>
      <td>${esc(l.status ?? "")}</td><td>${esc(l.ms ?? l.seconds ?? "")}</td>
      <td>${esc(l.outcome || l.decision || (l.checks ? Object.entries(l.checks).map(([k, v]) => k + ": " + v).join(", ") : "") || l.path || l.error_type || "")}</td></tr>`).join("")
  }</tbody></table>`;
});
