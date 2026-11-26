"""What the tool says back to each real message, by kind. Plain code: every number comes from the extracts through
the same functions the desks use, with the rows and clauses behind it. The model only sorted the message and copied
its identifiers (agent/email_reader.py, MessageReading); a person sends any reply.

Each answer is a dict:
    kind, desk, owner, title, summary   who acts on it and the answer in a few sentences
    facts: [{label, value, evidence}]   the numbers, each with the file and rows behind it
    links: [{label, href}]              the desk pages that show the detail
    next_step, cite                     what the owner does, and the rules it rests on
    draft: [sentences] | None           for an outside sender: what the reply can say
`ctx` comes from agent/message_graph.py (verify): the message, its reading, the date, the snapshot to use, the
sender, and the stockists, C&Fs, SKUs, claims, invoices and batches found in the text.
"""
import re

import pandas as pd

import config as C
from agent import data as D
from agent import network_graph as N
from agent import rules as R
from agent import stockist as K
from agent.graph import check_claim, inr

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]


def _d(ts):
    return None if ts is None or pd.isna(ts) else pd.Timestamp(ts).strftime("%d-%m-%Y")


def lakh(v) -> str:
    v = float(v or 0)
    return f"₹{v / 1e7:.2f} cr" if abs(v) >= 1e7 else f"₹{v / 1e5:,.1f} lakh"


def pct(v, d=1) -> str:
    return "–" if v is None else f"{v * 100:.{d}f}%"


def fact(label, value, evidence=None) -> dict:
    return {"label": label, "value": value, "evidence": evidence or []}


def answer(kind, desk, owner, title, summary, facts=(), links=(), next_step="", cite=(), draft=None) -> dict:
    return {"kind": kind, "desk": desk, "owner": owner, "title": title, "summary": summary, "facts": list(facts),
            "links": [{"label": a, "href": b} for a, b in dict.fromkeys(links)], "next_step": next_step,
            "cite": [C.cite(c) for c in dict.fromkeys(cite)], "draft": draft or None}


def sku_name(sku: str) -> str:
    s = D.skus()
    return f"{s.loc[sku, 'product_description']} ({sku})" if sku in s.index else sku


def rdm(cnf: str | None) -> str:
    region = C.REGIONS.get(cnf or "")
    return "Subhajit Banerjee, RDM East" if region == "East" else f"the RDM, {region}" if region else "the RDM"


def stockist_label(code: str) -> str:
    st = D.stockists()
    if code not in st.index:
        return code
    r = st.loc[code]
    city = r.city if isinstance(r.city, str) and r.city else r.state
    return f"{r.stockist_name}, {city} ({code})"


def _quarter_end_before(day: pd.Timestamp) -> pd.Timestamp:
    q = (day - pd.Timedelta(days=1)).to_period("Q")              # calendar quarters end in Mar/Jun/Sep/Dec, as FY ones do
    return (q - 1).end_time.normalize() if day <= q.end_time.normalize() else q.end_time.normalize()


def _fy_quarter(end: pd.Timestamp) -> str:
    fy = end.year + (end.month >= 4)
    return f"FY{fy % 100}Q{((end.month - 4) % 12) // 3 + 1}"


# ---------- Claims desk
def claim_query(ctx: dict) -> dict:
    """A claim chased, questioned or resent: the register, the four checks and the claim's age on the message date."""
    day, facts, links, cite, says, draft = ctx["day"], [], [], ["CN_DAYS_FROM_CLAIM"], [], []
    external = ctx["external"]
    for no in ctx["claims"]:
        c = D.get_claim(no)
        if c is None:
            facts.append(fact(no, "Not in the claims register."))
            says.append(f"{no} is not in the claims register.")
            draft.append(f"We can't find claim {no} in our register. Please send the claim form again with the invoice "
                         "number, and quote the C&F's acknowledgement if you have one.")
            continue
        r = check_claim(c["claim_no"])
        dec, reasons = r["decision"]["outcome"], r["decision"].get("reasons") or [""]
        age_then = (day - c["cd"]).days
        cn = c.get("cn_date")
        later = f"; credited on {_d(cn)}" if cn is not None and not pd.isna(cn) else f"; still {c['status'].lower()} on " \
                f"{_d(D.register_date())}" if c["status"] == "Pending" else f"; {c['status'].lower()} by {_d(D.register_date())}"
        facts.append(fact(c["claim_no"], f"Claimed {_d(c['cd'])} by {c['stockist_code']}, {inr(c['claim_value'])}; "
                          f"{age_then} days old on {_d(day)} (30 allowed){later}. Tool: {dec}"
                          + (f": {reasons[0]}" if dec != "Approve" else ", every check passes"),
                          [{"file": "expiry_claims.csv", "row": int(c["_row"])}]))
        links.append((c["claim_no"], f"#claim/{c['claim_no']}"))
        repeat_flag = any(ch["check"] == "repeat" and ch["status"] != R.PASS for ch in r["checks"])
        if c["status"] == "Pending" and dec == "Approve":
            says.append(f"{c['claim_no']} passes every check and was {age_then} days old on {_d(day)}, against 30 in "
                        "the policy. Raise the credit note now.")
            draft.append(f"Your claim {c['claim_no']} has passed our checks and is with Commercial Finance for the "
                         "credit note. We are sorry for the delay.")
        elif c["status"] == "Credited" and repeat_flag:
            says.append(f"{c['claim_no']} was credited although {c['stockist_code']} had already claimed batch "
                        f"{c['batch_no']}. Once a person confirms it's the same goods, the second credit is reversed "
                        "against the stockist's outstanding balance (§3.3).")
            cite += ["EARLIER_CLAIM_NEEDS_PERSON", "REVERSE_AGAINST_BALANCE"]
        else:
            says.append(f"{c['claim_no']}: {dec.lower()}" + (f" ({reasons[0]})" if dec != "Approve" else "") + ".")
            draft.append(f"We are checking your claim {c['claim_no']} and will write to you.")
    code = ctx["stockist"] or (ctx["stockists"][0] if len(ctx["stockists"]) == 1 else None)
    if not ctx["claims"] and code:
        for b in ctx["batches"]:
            prev = D.claims_on(code, b)
            if prev.empty:
                f, s, d = claim_preview(code, b, ctx["invoices"])
                facts += f
                says += s
                draft += d
                cite += ["NE_WINDOW_DAYS_BEFORE_EXPIRY", "QTY_LIMIT_INCLUDES_FREE", "SUB_STOCKIST_CLAIM_TO_FINANCE"]
                continue
            credited = prev[prev.status == "Credited"]
            facts.append(fact(f"{code} · batch {b}", f"{len(prev)} claims already, {len(credited)} credited: " + "; ".join(
                f"{x.claim_no} {x.status.lower()} {x.qty:g} packs" for x in prev.itertuples()),
                [{"file": "expiry_claims.csv", "rows": [int(x) for x in prev._row]}]))
            says.append(f"Batch {b} has already been credited to {code} {len(credited)} time{'s' * (len(credited) != 1)}. "
                        "Don't credit it again: ask which goods this is and check the C&F's log.")
            links.append((f"{code} claims", f"#stockist/{code}"))
            cite += ["QTY_IS_CUMULATIVE", "EARLIER_CLAIM_NEEDS_PERSON"]
            draft.append(f"Our register already holds {len(prev)} claims from you on batch {b}. Please tell us which "
                         "claim and credit note you mean, so we can check it against the original.")
        if not ctx["batches"]:
            rep = [g for _, g in D.claims()[D.claims().stockist_code == code].groupby("batch_no")
                   if (g.status == "Credited").sum() > 1]
            for g in rep:
                cr = g[g.status == "Credited"]
                facts.append(fact(f"{code} · batch {g.batch_no.iloc[0]}", f"credited {len(cr)} times: " + "; ".join(
                    f"{x.claim_no} {x.qty:g} packs {inr(x.claim_value)}" for x in cr.itertuples()),
                    [{"file": "expiry_claims.csv", "rows": [int(x) for x in cr._row]}]))
            if rep:
                says.append(f"{code} has {len(rep)} batch{'es' * (len(rep) != 1)} credited more than once. To recover: a "
                            "person confirms each is the same goods, then the later credit is reversed against the "
                            "stockist's balance in the month it is found (§3.3); the RSM tells the stockist.")
                cite += ["REVERSE_AGAINST_BALANCE", "EARLIER_CLAIM_NEEDS_PERSON"]
                links.append((f"{code} claims", f"#stockist/{code}"))
    if ctx["reading"].get("says_resend"):
        says.append("A resent claim is logged as a new claim with a new date and checked again; that is how STK0025 "
                    "was credited twice. The tool links it to the first claim and judges it on the original date.")
        draft.append("Please don't send the claim again: a second copy is registered as a new claim and slows "
                     "everything down. We are working from your original claim.")
        cite.append("QTY_IS_CUMULATIVE")
    if ctx["reading"].get("mentions_verbal_approval"):
        says.append("An approval given on the phone doesn't count: it must be written and name the claim number.")
        draft.append("For claims without an invoice copy we need the Area Manager's approval in writing, naming each "
                     "claim number.")
        cite.append("WRITTEN_APPROVAL_ONLY")
    if not says:
        says.append("No claim number or batch in the message that the register can be searched on.")
    return answer("claim_query", "Claims", "Neha Bansal's claims team", "What the register and the checks say",
                  " ".join(says), facts, links, "Commercial Finance acts on each claim from its review screen; "
                  "every decision is logged with the person's name.", cite, draft if external else None)


def claim_preview(code: str, batch: str, invoices: list[str]) -> tuple[list, list, list]:
    """No claim yet on this stockist + batch: when one can be made and how much it can be for (§5.2, §5.5)."""
    lines = D.supplied_lines(code, batch)
    b = D.get_batch(batch)
    if lines.empty or not b:
        return ([fact(f"{code} · batch {batch}", "Never invoiced to this stockist in the sales extract.")],
                [f"Batch {batch} was never invoiced to {code} in the sales extract, so no claim on it can pass."], [])
    ceiling = float(lines.supplied.sum())
    opens = b["exp"] - pd.Timedelta(days=C.value("NE_WINDOW_DAYS_BEFORE_EXPIRY"))
    recs = lines.to_dict("records")
    on = [r for r in recs if not invoices or r["invoice_no"] in invoices] or recs
    scheme = sorted({r["scheme"] for r in on if r["scheme"]})
    facts = [fact(f"{r['invoice_no']} · {batch}", f"{_d(r['date'])}: {r['invoiced_qty']:,.0f} packs of {r['sku_code']} plus "
                  f"{r['free_qty']:,.0f} free{' on ' + r['scheme'] if r['scheme'] else ''}",
                  [{"file": "primary_sales.csv", "row": int(r["_row"])}]) for r in on]
    facts.append(fact(f"{code} · batch {batch}", f"expiry {_d(b['exp'])}; the near-expiry window opens {_d(opens)}; claims "
                      f"on this batch can't exceed {ceiling:,.0f} packs, everything of it invoiced to {code} including "
                      "free (§5.5); no claim on it yet", [{"file": "batch_master.csv", "row": int(b["_row"])}]))
    says = [f"Batch {batch} came on {'scheme ' + ', '.join(scheme) if scheme else 'paid lines'}. A near-expiry claim on it "
            f"can be raised from {_d(opens)}, for no more than the {ceiling:,.0f} packs of it invoiced to {code} (including "
            f"free). Any credit note can go only to the stockist invoiced, {code} (§8.3); whether stock it sold on to a "
            "sub-stockist qualifies at all, the policy doesn't say, and Neha rules."]
    draft = [f"Batch {batch} was invoiced to you on {', '.join(r['invoice_no'] + ' of ' + _d(r['date']) for r in on)}. A "
             f"near-expiry claim on it can be raised from {_d(opens)}; claims on this batch cannot exceed the "
             f"{ceiling:,.0f} packs of it invoiced to you. Whether packs now with your sub-stockist can be included is "
             "being checked with Commercial Finance."]
    return facts, says, draft


def claims_approval(ctx: dict) -> dict:
    """An approval of claims: does it name them? If not, which claims it would have covered."""
    if ctx["claims"]:
        return claim_query(ctx) | {"kind": "claims_approval", "title": "An approval that names its claims"}
    c = D.claims()
    sel = c[c.inv == ""]
    where = []
    if ctx["cnfs"]:
        sel = sel[sel.cnf_code.isin(ctx["cnfs"])]
        where.append(", ".join(ctx["cnfs"]))
    if ctx["month"]:
        sel = sel[sel.cd.dt.strftime("%Y-%m") == ctx["month"]]
        where.append(pd.Timestamp(ctx["month"] + "-01").strftime("%B %Y"))
    by = sel.groupby("status").claim_value.agg(["size", "sum"])
    facts = [fact(f"Claims without an invoice reference{' · ' + ' · '.join(where) if where else ''}",
                  f"{len(sel)} claims, {inr(sel.claim_value.sum())}: " + "; ".join(f"{k.lower()} {int(v['size'])}"
                                                                                  for k, v in by.iterrows()),
                  [{"file": "expiry_claims.csv", "rows": [int(x) for x in sel._row]}])] if len(sel) else []
    summary = ("This approval names no claim and says nothing about what was checked, so no claim can pass on it. A "
               "claim without an invoice needs three things: the batch invoiced to that stockist, the quantity within "
               "it, and written approval naming the claim number (§5.4; Neha, 20 Nov).")
    if len(sel):
        summary += f" It would have covered {len(sel)} claims worth {inr(sel.claim_value.sum())}."
    return answer("claims_approval", "Claims", "Neha Bansal's claims team", "An approval that names no claim", summary,
                  facts, [("Pending claims", "#pending")], "Ask the Area Manager to approve in writing, claim by claim, "
                  "naming each claim number and what was checked. Until then the claims stay with a person.",
                  ["NO_INVOICE_CONDITIONS", "WRITTEN_APPROVAL_ONLY", "NO_INVOICE_TO_FINANCE"])


# ---------- Stock desk
def short_expiry(ctx: dict) -> dict:
    """'You sent me short-dated stock': each batch on the invoice with its shelf life on the invoice date (§7.1)."""
    facts, says, draft, cnf = [], [], [], None
    for inv in ctx["invoices"]:
        lines = N.invoice_shelf_life(inv)
        if not lines:
            facts.append(fact(inv, "Not in the sales extract."))
            continue
        low = [x for x in lines if x["status"] != "ok"]
        cnf = lines[0]["cnf_code"]
        for x in lines:
            facts.append(fact(f"{x['sku_code']} / {x['batch_no']}", f"{pct(x['rsl'])} of its shelf life left on "
                              f"{x['invoice_date']} (expiry {x['expiry']}), {x['packs']:g} packs, {inr(x['value'])}"
                              + (" · below 60%" if x["status"] == "below_60" else " · under 60 days" if x["status"] == "blocked" else ""),
                              x["evidence"]))
        says.append(f"{len(low)} of {len(lines)} batch lines on {lines[0]['invoice_no']} were below 60% shelf life on the "
                    "invoice date." + (" The stockist was entitled to refuse them (§7.1)." if low else ""))
        if low:
            draft.append(f"We have checked invoice {lines[0]['invoice_no']}: " + "; ".join(
                f"batch {x['batch_no']} had {pct(x['rsl'], 0)} of its shelf life left on {x['invoice_date']}" for x in low)
                + ", below the 60% in our policy. Our regional distribution manager will contact you about it.")
    if cnf:
        sh = N.shipped_short()
        sh = sh[(sh.cnf_code == cnf) & (sh.date > ctx["day"] - pd.DateOffset(months=12)) & (sh.date <= ctx["day"])]
        facts.append(fact(f"{cnf}, 12 months to {_d(ctx['day'])}", f"{len(sh)} invoice lines shipped below 60%, "
                          f"{lakh(sh.value.sum())}, to {sh.stockist_code.nunique()} stockists"))
        says.append(f"It isn't a one-off: {cnf} shipped {len(sh)} lines below 60% in the 12 months to {_d(ctx['day'])}.")
    if not says:
        says.append("The message names no invoice, so the shipment can't be checked; ask for the invoice number.")
    return answer("short_expiry_complaint", "Stock", f"{rdm(cnf)}; Kavita Rao", "Shelf life on the invoice date",
                  " ".join(says), facts, [(f"{cnf} shipments", f"#stock/{cnf}")] if cnf else [],
                  "The policy names no remedy once the stock is delivered: the RDM decides whether to replace it or take "
                  "it back. Every dispatch below 60% is flagged on the C&F page; none is blocked (Kavita, 20 Nov).",
                  ["MIN_RSL_AT_DISPATCH", "FLAG_SHORT_DISPATCH"], draft if ctx["external"] else None)


def stock_shortage(ctx: dict) -> dict:
    """Orders cut: what this stockist didn't get, and where that stock sat on the last snapshot before the message."""
    net, day = N.run(ctx["as_of"]), ctx["day"]
    code = ctx["stockist"] or (ctx["stockists"][0] if len(ctx["stockists"]) == 1 else None)
    facts, says, links, draft = [], [], [], []
    start = day - pd.DateOffset(months=3)
    unmet = K.unmet_orders(code, start, day) if code else []
    asked = ctx["skus"] or [u["sku_code"] for u in unmet]
    if code:
        links.append((f"{code} orders", f"#stockist/{code}"))
        says.append(f"{stockist_label(code)}: {len(unmet)} SKUs cut between {_d(start + pd.Timedelta(days=1))} and "
                    f"{_d(day)}, {lakh(sum(u['unmet_value'] for u in unmet))} of orders not filled (re-orders counted once).")
    nowhere, elsewhere, tight = [], [], []
    cover = {w["sku_code"]: w for w in net["schemes"]["cover_warnings"] if w["stockist_code"] == code} if code else {}
    if ctx["skus"]:                                    # what they asked about, less what they already hold too much of
        asked = [s for s in ctx["skus"] if s not in cover] or asked
    for sku in [s for s in ctx["skus"] if s in cover and not any(u["sku_code"] == s for u in unmet)]:
        w = cover[sku]
        facts.append(fact(f"{sku_name(sku)}, held by the stockist (estimate)", f"about {w['months']:.1f} months: bought "
                          f"{w['bought_3m']:,.0f} packs in 3 months against {w['normal_month']:,.0f} a normal month"))
        says.append(f"The stockist already holds an estimated {w['months']:.1f} months of {sku_name(sku)}: no scheme on it "
                    "for them until it sells through (§4.5).")
    for sku in asked[:8]:
        u = next((x for x in unmet if x["sku_code"] == sku), None)
        held = [n for n in K.where_it_sits(net, sku) if n["packs"] > 0]
        spots = ", ".join(f"{n['cnf_code']} {n['packs']:,.0f}" + (f" ({n['months']:.1f} m)" if n["months"] is not None else "")
                          for n in held) or "no C&F"
        facts.append(fact(sku_name(sku), (f"cut on {', '.join(dict.fromkeys(u['cut_on']))}, {u['unmet']:,.0f} packs unmet. "
                                          if u else "no cut line for this stockist in the window. ") + f"Held on "
                          f"{_d(pd.Timestamp(ctx['as_of']))}: {spots}.",
                          [{"file": "primary_sales.csv", "rows": u["rows"]}] if u else []))
        if not held:
            nowhere.append(sku)
        else:
            over = [n for n in held if (n["months"] or 0) > C.value("CNF_TARGET_MONTHS")]
            if over:
                elsewhere.append((sku, over))
            else:
                tight.append(sku)
    if nowhere:
        says.append(f"No C&F held any {', '.join(sku_name(s) for s in nowhere)} on {_d(pd.Timestamp(ctx['as_of']))}: "
                    "only the CDC can supply it, so moving allocation won't help.")
    if tight:
        says.append(f"{', '.join(sku_name(s) for s in tight)}: held on {_d(pd.Timestamp(ctx['as_of']))}, but nowhere above "
                    "2 months, so no C&F had any to spare.")
    for sku, over in elsewhere:
        says.append(f"{sku_name(sku)} sat above 2 months at " + ", ".join(
            f"{n['cnf_code']} ({n['months']:.1f} months{', qualifies for return to the CDC' if n['return'] == 'return' else ''})"
            for n in over) + ".")
    if code and unmet:
        draft.append("We have checked your orders: " + "; ".join(
            f"{sku_name(u['sku_code'])}, {u['unmet']:,.0f} packs" for u in unmet[:6]) + " could not be supplied since "
            f"{_d(start + pd.Timedelta(days=1))}. Our supply team is working on it and your regional manager will "
            "confirm what can be sent and when.")
    if not says:
        says.append("No stockist could be identified, so the orders can't be looked up.")
    links += [("Allocation shares", "#allocation"), ("Return to the CDC", "#returns")]
    return answer("stock_shortage", "Stock", "Kavita Rao, Vaishali Kapoor; the RSM tells the stockist",
                  "Orders not supplied, and where the stock was", " ".join(says), facts, links,
                  "Where no C&F holds it, the CDC must supply it. Where another C&F holds more than 2 months, return it "
                  "to the CDC (10 to 14 days) and move the allocation share to the proposed split.",
                  ["REORDER_COUNTED_ONCE", "CNF_TARGET_MONTHS", "RETURN_RULE", "ALLOCATION_BASIS"],
                  draft if ctx["external"] else None)


def _cnf_lines(net: dict, cnf: str) -> tuple[list[dict], list[str]]:
    rev = next((r for r in net["reviews"] if r["cnf_code"] == cnf), None)
    row = next((r for r in net["allocation"]["rows"] if r["cnf_code"] == cnf), None)
    if not rev:
        return [], []
    t, n_sku = rev["totals"], len(D.skus())
    held = {k["sku_code"] for k in rev["skus"] if k["qty"] > 0}
    top = sorted((k for k in rev["skus"] if k["excess_value"] > 0), key=lambda k: -k["excess_value"])
    facts = [fact(f"{cnf} stock on {rev['as_of']}", f"{lakh(t['stock'])}; {lakh(t['excess_value'])} above 2 months in "
                  f"{len(top)} SKUs; nothing held of {n_sku - len(held)} of {n_sku} SKUs")]
    if row:
        facts.append(fact(f"{cnf} allocation share", f"FY25 share {pct(row['current_share'])} still in use; "
                          f"{pct(row['demand_share'])} of orders now; {pct(row['stock_share'])} of C&F stock; "
                          f"{lakh(row['unmet_last_4q'])} of orders not filled in the last 4 quarters"))
    if top:
        facts.append(fact(f"{cnf} SKUs above 2 months (the SKU list)", "; ".join(
            f"{k['sku_code']} {k['months']:.1f} m, {lakh(k['excess_value'])} over" for k in top[:8])))
    rets = [r for r in net["summary"]["returns"] if r["cnf_code"] == cnf and r["status"] == "return"]
    says = []
    if top:
        says.append(f"{cnf} held {lakh(t['excess_value'])} above 2 months on {rev['as_of']}, in {len(top)} SKUs"
                    + (f"; {len(rets)} qualify for return to the CDC ({lakh(sum(r['value'] for r in rets))})" if rets else "")
                    + ".")
    if n_sku - len(held) > n_sku / 4:
        says.append(f"{cnf} held nothing of {n_sku - len(held)} of {n_sku} SKUs on {rev['as_of']}.")
    if row and abs(row["gap_pp"]) >= 1:
        says.append(f"Its FY25 share is {pct(row['current_share'])} against {pct(row['demand_share'])} of orders now: "
                    f"{'too much' if row['gap_pp'] < 0 else 'too little'} stock goes there every month.")
    return facts, says


def allocation(ctx: dict) -> dict:
    """A C&F full or empty, or a planner asked to hold or top up: the C&F's stock, cover, share and the SKU list."""
    net = N.run(ctx["as_of"])
    facts, says = [], []
    for cnf in ctx["cnfs"] or []:
        f, s = _cnf_lines(net, cnf)
        facts += f
        says += s
    if not ctx["cnfs"]:
        a = net["allocation"]
        says.append(f"No C&F named. Network-wide, {lakh(a['misplaced_per_month'])} of stock a month goes to the wrong C&F "
                    "on the FY25 shares.")
    return answer("allocation_or_capacity", "Stock", "Kavita Rao; Vaishali Kapoor", "Stock, cover and share at the C&F",
                  " ".join(says), facts, [(f"{c} stock", f"#stock/{c}") for c in ctx["cnfs"]]
                  + [("Allocation shares", "#allocation"), ("Return to the CDC", "#returns")],
                  "A one-month hold or top-up treats the symptom; the FY25 share is the cause. Kavita moves the share to "
                  "the proposed split (reviewed quarterly) and approves the returns the tool lists.",
                  ["ALLOCATION_BASIS", "CURRENT_SHARES_FY25", "CNF_TARGET_MONTHS", "RETURN_RULE"])


def picking(ctx: dict) -> dict:
    """Which lots to pick first: the oldest-batch pick list, FEFO by month, and what reaches the 60-day block soon."""
    net = N.run(ctx["as_of"])
    cnf = (ctx["cnfs"] or ["CF-E01"])[0]
    rev = next(r for r in net["reviews"] if r["cnf_code"] == cnf)
    sk = D.skus()
    picks = [k for k in rev["skus"] if k["pick_first"]]
    hist = rev["fefo"]["history"]
    last = hist[-1] if hist else None
    horizon = pd.Timestamp(ctx["as_of"]) + pd.DateOffset(months=5)
    soon = []
    for b in rev["warning"]:
        block = pd.to_datetime(b["expiry"], dayfirst=True) - pd.Timedelta(days=C.value("BLOCK_DAYS_TO_EXPIRY"))
        if block <= horizon:
            soon.append(b | {"block_on": _d(block), "area": sk.loc[b["sku_code"], "therapy_area"]})
    areas = pd.Series([b["area"] for b in soon]).value_counts()
    facts = [fact("Pick list", f"{len(picks)} SKUs with the batch to pick first named", []),
             fact(f"FEFO, {last['month']}" if last else "FEFO", f"{pct(last['pct'], 0)} of dispatch value shipped while an "
                  f"older billable batch sat ({lakh(last['ooo'])})" if last else "no month to test"),
             fact(f"Below 70% on {rev['as_of']}", f"{len(rev['warning'])} batches, {lakh(sum(b['value'] for b in rev['warning']))}"),
             fact(f"Reach the 60-day block by {_d(horizon)}", f"{len(soon)} batches, {lakh(sum(b['value'] for b in soon))}"
                  + (": " + ", ".join(f"{k} {v}" for k, v in areas.items()) if len(areas) else ""),
                  [e for b in soon[:10] for e in b["evidence"]])]
    summary = (f"Yes: pick the oldest lots by hand until the WMS can do it. The tool's pick list for {cnf} names the "
               f"batch to pick first for {len(picks)} SKUs; each pick is confirmed within 2 days. "
               f"{len(soon)} batch{'es' * (len(soon) != 1)} ({lakh(sum(b['value'] for b in soon))}) reach"
               f"{'es' * (len(soon) == 1)} the 60-day block by {_d(horizon)} and would then have to be destroyed.")
    return answer("picking_or_fefo", "Stock", "Pradip Ghosh (Hooghly); Subhajit Banerjee", "Pick the oldest lots first",
                  summary, facts, [(f"{cnf} pick list", f"#stock/{cnf}")],
                  "Pradip picks the flagged lots first and confirms each in the tool. Each batch below 70% gets a "
                  "decision within a week: sell first, return or reallocate.",
                  ["PICK_LIST_FOR_HOOGHLY", "FEFO_REQUIRED", "FEFO_TEST", "EARLY_WARNING_RSL", "BLOCK_DAYS_TO_EXPIRY"])


# ---------- Schemes desk
def scheme_approval(ctx: dict) -> dict:
    """A scheme or cap exception for approval: the cap history and the expiry the last quarter's schemes will cause."""
    net, day = N.run(ctx["as_of"]), ctx["day"]
    qs = net["schemes"]["quarters"]
    over = [q for q in qs if q["status"] == "over"]
    end = _quarter_end_before(day)
    qname = _fy_quarter(end)
    start = (end.to_period("Q") - 0).start_time
    s = D.sales()
    q_lines = s[(s.date >= start) & (s.date <= end) & (s.scheme != "")]
    sold = (q_lines.supplied * q_lines.pts_inr).groupby(q_lines.sku_code).sum()
    rates = {k["sku_code"]: k for k in net["schemes"]["skus"]}
    est, extra, rows = 0.0, 0.0, []
    for sku, v in sold.items():
        k = rates.get(sku, {})
        on, off = k.get("rate_on_scheme") or 0.0, k.get("rate_off_scheme") or 0.0
        est += v * on
        extra += v * max(0.0, on - off)
        rows.append((sku, v, v * on, k.get("shelf_life_months")))
    rows.sort(key=lambda r: -r[2])
    primary = next((q["primary"] for q in qs if q["quarter"] == qname), None)
    facts = [fact("Quarters above the 3% cap", f"{len(over)} of {len(qs)}: " + ", ".join(f"{q['quarter']} {pct(q['pct'], 2)}"
                                                                                       for q in over[-7:])),
             fact(f"{qname} scheme lines", f"{lakh(sold.sum())} sold on scheme (incl. free) in {len(sold)} SKUs",
                  [{"file": "primary_sales.csv", "rows": [int(x) for x in q_lines._row[:400]]}]),
             fact("Expiry to expect from that stock (estimate)", f"about {lakh(est)} back as NE/expiry claims; "
                  f"{lakh(extra)} more than if the same stock had been sold off scheme"),
             fact("Where most of it comes from", "; ".join(f"{sku} ({life} m) {lakh(e)}" for sku, _, e, life in rows[:5]))]
    for p in ctx["percents"]:
        if p > C.value("FOC_CAP") * 100 and primary:
            facts.append(fact(f"Free goods at {p:g}%", f"about {lakh((p / 100 - C.value('FOC_CAP')) * primary)} above the "
                              f"cap on a quarter like {qname} ({lakh(primary)} primary)"))
            break
    summary = (f"Free goods have been above the 3% cap in {len(over)} quarters. If this repeats {qname}'s schemes: "
               f"{qname}'s scheme lines sold {lakh(sold.sum())}; at the rate scheme stock of the same SKUs has come back, "
               f"about {lakh(est)} of it returns as NE/expiry claims, {lakh(extra)} more than the same stock sold off "
               "scheme. An estimate, and a low one: recent scheme stock hasn't reached expiry yet.")
    return answer("scheme_approval", "Schemes", "Rohan Mehta (approves the exception); Arjun Sethi",
                  "The expiry cost of the scheme, next to the cap", summary, facts,
                  [("Schemes and expiry", "#schemes"), ("Stockists above 2.5 months", "#cover")],
                  "Rohan sees the expiry cost before he approves, as he asked on 25 Aug. Arjun drops the SKUs whose "
                  "scheme stock comes back most, and the stockists already above 2.5 months.",
                  ["FOC_CAP", "SCHEME_IMPACT_ESTIMATE", "EXPIRY_TARGET", "SCHEME_STOCK_NORM"])


def scheme_question(ctx: dict) -> dict:
    """A stockist or field person on a scheme: cover (an estimate), the scheme stock behind a later claim, promises."""
    net, day = N.run(ctx["as_of"]), ctx["day"]
    facts, says, draft, links, cite = [], [], [], [], ["SCHEME_STOCK_NORM"]
    codes = list(dict.fromkeys(([ctx["stockist"]] if ctx["stockist"] else []) + ctx["stockists"]))
    warn = net["schemes"]["cover_warnings"]
    q_end = _quarter_end_before(day + pd.Timedelta(days=1))
    for code in codes:
        mine = [w for w in warn if w["stockist_code"] == code]
        asked = [w for w in mine if w["sku_code"] in ctx["skus"]] if ctx["skus"] else mine
        facts.append(fact(f"{code} cover, estimate on {net['schemes']['cover_as_of']}",
                          "; ".join(f"{w['sku_code']} {w['months']:.1f} months" for w in mine) or "no SKU above 2.5 months"))
        if asked or mine:
            says.append(f"{stockist_label(code)} already holds an estimated " + ", ".join(
                f"{w['months']:.1f} months of {w['sku_code']}" for w in (asked or mine)) + ": no scheme on these until it "
                "sells through (§4.5).")
        elif ctx["skus"]:
            says.append(f"On our estimate {code} itself holds under 2.5 months of {', '.join(ctx['skus'])}; stock sold on to "
                        "sub-stockists can't be seen without secondary data.")
        s = D.sales()
        late = s[(s.stockist_code == code) & (s.date > q_end - pd.Timedelta(days=10)) & (s.date <= q_end)]
        if len(late) and late.scheme.ne("").any():
            says.append(f"In the last 10 days of the quarter to {_d(q_end)} it was billed "
                        f"{lakh((late.invoiced_qty * late.pts_inr).sum())} on {', '.join(sorted(set(late.scheme) - {''}))}.")
            facts.append(fact(f"{code}, last 10 days of the quarter to {_d(q_end)}",
                              f"{lakh((late.invoiced_qty * late.pts_inr).sum())} billed and {lakh((late.free_qty * late.pts_inr).sum())} "
                              f"free, on {', '.join(sorted(set(late.scheme) - {''}))}",
                              [{"file": "primary_sales.csv", "rows": [int(x) for x in late._row]}]))
        links.append((f"{code}", f"#stockist/{code}"))
    if ctx["reading"].get("field_promised_returns"):
        says.append("The message says a company salesperson promised the stock would be taken back. That is not "
                    "policy (§5.1); it goes to Arjun Sethi, who wants to know who is doing it.")
        draft.append("Please note that we accept only near-expiry, expired and damaged stock as claims; unsold stock "
                     "is not taken back.")
        cite += ["NO_SALEABLE_RETURNS", "TAKE_BACK_TO_ARJUN"]
    if not says:
        says.append("Nothing in the message the scheme data can answer; the RSM replies.")
    return answer("scheme_question", "Schemes", "the RSM; Arjun Sethi",
                  "Cover before the next scheme" + (", and a take-back promise" if ctx["reading"].get("field_promised_returns") else ""),
                  " ".join(says), facts,
                  links + [("Stockists above 2.5 months", "#cover")], "The RSM keeps these SKUs off this stockist's next "
                  "scheme and replies; anything about a claim goes to Commercial Finance.", cite,
                  draft if ctx["external"] else None)


# ---------- the rest
def price_question(ctx: dict) -> dict:
    s = D.skus()
    facts = [fact(sku_name(k), f"MRP ₹{s.loc[k, 'mrp_inr']} and PTS ₹{s.loc[k, 'pts_inr']} in the SKU master; "
                  f"{'scheduled (NLEM)' if s.loc[k, 'nlem_scheduled'] == 'Y' else 'not scheduled'}") for k in ctx["skus"] if k in s.index]
    return answer("price_or_mrp_question", "Regulatory", "Regulatory Affairs (replies in writing)",
                  "Old packs keep the printed MRP",
                  "Packs already in the trade are sold at the MRP printed on them; the company doesn't take stock back "
                  "because of a price revision, and no relabelling is needed under current advice (Regulatory Affairs "
                  "reminder of 17 Aug, MSG-09).", facts, [("Regulatory reminder", "#message/MSG-09")],
                  "Regulatory Affairs confirms in writing, as the stockist asked.", ["MRP_RISE_PRINTED"],
                  ["Packs already in the market are sold at the MRP printed on the pack, not at the new MRP, and no "
                   "relabelling is needed under current advice. Regulatory Affairs will confirm this in writing."]
                  if ctx["external"] else None)


def transit(ctx: dict) -> dict:
    code = ctx["stockist"] or (ctx["stockists"][0] if len(ctx["stockists"]) == 1 else None)
    facts, says, cnf = [], [], (ctx["cnfs"] or [None])[0]
    if not code and ctx["reading"].get("sender_as_signed"):
        facts.append(fact("Sender", f"'{ctx['reading']['sender_as_signed']}' is not in the stockist master under that name; "
                          "a person finds the account before any claim is credited"))
    if code:
        st = D.stockists().loc[code]
        cnf = st.cnf_code
        c = D.claims()
        c = c[(c.stockist_code == code) & c.claim_type.isin(R.TRANSIT_TYPES) & (c.cd > ctx["day"] - pd.DateOffset(months=12))]
        late = 0
        for r in c.itertuples():
            inv = D.invoice_lines(r.inv) if r.inv else None
            if inv is not None and len(inv) and (r.cd - inv.date.min()).days > C.value("TRANSIT_CLAIM_WINDOW_DAYS"):
                late += 1
        facts.append(fact(f"{code} breakage and short-supply claims, 12 months", f"{len(c)} claims, {inr(c.claim_value.sum())}; "
                          f"{late} filed more than 7 days after the invoice", [{"file": "expiry_claims.csv", "rows": [int(x) for x in c._row]}]))
        if st.state in C.LONG_TRANSIT_STATES:
            says.append(f"Road transit from Kolkata to {st.state} takes about as long as the 7-day breakage window.")
    says.append("Breakage and short-supply claims must reach the C&F within 7 days of the invoice. Late ones are "
                "flagged but kept in proportion: the money is small (Neha, 25 Nov).")
    return answer("transit_or_damage_complaint", "Stock", rdm(cnf) + " (transport)", "Transport, and the breakage window",
                  " ".join(says), facts, [(code, f"#stockist/{code}")] if code else [],
                  "The RDM takes up the transporter; any breakage claim is checked like any other.",
                  ["TRANSIT_CLAIM_WINDOW_DAYS", "TRANSIT_FLAG_IN_PROPORTION"],
                  ["We have passed your message to our regional distribution manager, who handles transport. Please "
                   "send any breakage claim through the C&F within 7 days of the invoice, with the LR copy."]
                  if ctx["external"] else None)


def information(ctx: dict) -> dict:
    return answer("information", "None", "nobody", "Nothing to decide",
                  "A notice, reminder, announcement or pitch: nothing in it for the tool to check. Filed.")


def other(ctx: dict) -> dict:
    return answer("other", "Claims", "Commercial Finance to triage", "Not one the tool knows",
                  "The tool has no check for this kind of message; Commercial Finance reads it and routes it.")


ANSWERS = {"claim_query": claim_query, "claims_approval": claims_approval, "short_expiry_complaint": short_expiry,
           "stock_shortage": stock_shortage, "allocation_or_capacity": allocation, "picking_or_fefo": picking,
           "scheme_approval": scheme_approval, "scheme_question": scheme_question, "price_or_mrp_question": price_question,
           "transit_or_damage_complaint": transit, "information": information, "other": other}


def month_in(text: str, day: pd.Timestamp) -> str | None:
    """'Claims without invoice, August' in a 1 Sep email -> '2026-08' (a month after the message date is last year's)."""
    t = text.lower()
    m = next((i for i, name in enumerate(MONTHS, 1) if re.search(rf"\b{name}\b", t)), None)
    if not m:
        return None
    year = day.year - (m > day.month)
    return f"{year}-{m:02d}"
