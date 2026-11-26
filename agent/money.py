"""What the tool would have caught, in rupees, with the method (batch mode), and the annual pools for the CFO.

month_run: every claim logged in one month goes through the claims graph, exactly as a reviewer would see it, and the
results are added up by what the register shows happened. "Would have stopped" = credited claims the graph recommends
rejecting: money that was paid against a hard rule. Nothing here is money saved yet: a person decides each one.

pools: the annual size of each problem, from the network review and the claims runs. Pools overlap; never add them up.
"""
import threading
import time

import pandas as pd

import config as C
from agent import data as D
from agent import obs, saved
from agent import rules as R

L4_MONTHS = [str(p) for p in pd.period_range("2025-10", "2026-09", freq="M")]
_LOCK = threading.Lock()
_MONTHS: dict[str, dict] = {}


def months() -> list[str]:
    c = D.claims()
    return sorted(c.cd.dt.strftime("%Y-%m").dropna().unique())


def month_run(month: str) -> dict:
    """Every claim logged in `month` (YYYY-MM) through the claims graph, added up. Cached: the extract is static."""
    from agent.graph import check_claim
    from agent.queue import late_transit_only
    if month not in months():
        raise ValueError(f"No claims logged in {month}.")
    with _LOCK:
        if month not in _MONTHS and saved.get("months").get(month):
            _MONTHS[month] = saved.get("months")[month] | {"saved": True}
        if month in _MONTHS:
            return _MONTHS[month]
        t0 = time.perf_counter()
        c = D.claims()
        todo = c[c.cd.dt.strftime("%Y-%m") == month]
        lines = []
        with obs.quiet():
            for cn in todo.claim_no:
                r = check_claim(cn)
                cl, d = r["claim"], r["decision"]
                repeat = next((ch for ch in r["checks"] if ch["check"] == "repeat"), {})
                paid = float(cl["credit_value"] or 0) if cl["status"] == "Credited" else 0.0
                lines.append({"claim_no": cn, "claim_date": cl["claim_date"], "claim_type": cl["claim_type"],
                              "stockist_code": cl["stockist_code"], "status": cl["status"], "outcome": d["outcome"],
                              "claim_value": float(cl["claim_value"] or 0), "paid": paid,
                              "reason": (d.get("reasons") or [""])[0][:200], "late_transit_only": late_transit_only(r),
                              "double_credit": cl["status"] == "Credited" and any("Same quantity" in n for n in repeat.get("notes", [])),
                              "failed": [ch["check"] for ch in r["checks"] if ch["status"] == R.FAIL]})
        df = pd.DataFrame(lines)
        cred, pend = df[df.status == "Credited"], df[df.status == "Pending"]
        stop = cred[cred.outcome == "Recommend reject"]
        person = cred[cred.outcome == "Needs a person"]
        dbl = cred[cred.double_credit]

        def pool(x, col):
            return {"claims": int(len(x)), "value": float(x[col].sum())}
        out = {"month": month, "claims": int(len(df)), "seconds": round(time.perf_counter() - t0, 1),
               "by_outcome": {o: pool(g, "claim_value") for o, g in df.groupby("outcome")},
               "by_status": {s: pool(g, "claim_value") for s, g in df.groupby("status")},
               "credited": pool(cred, "paid"),
               "would_have_stopped": pool(stop, "paid"),
               "would_have_stopped_late_transit_only": pool(stop[stop.late_transit_only], "paid"),
               "would_have_sent_to_a_person": pool(person, "paid"),
               "double_credits": pool(dbl, "paid"),
               "pending_reject": pool(pend[pend.outcome == "Recommend reject"], "claim_value"),
               "pending_person": pool(pend[pend.outcome == "Needs a person"], "claim_value"),
               "lines": lines}
        obs.log("money_month_run", month=month, claims=out["claims"], ms=round(out["seconds"] * 1000))
        _MONTHS[month] = D.plain(out)
        return _MONTHS[month]


def credit_now() -> dict:
    """#28: pending claims that pass every check and are past the 30 days of §5.6. Each late one holds up the
    stockist's own payments (Matrix Medicos, 10 Sep): these can be credited today."""
    from agent import queue
    rows = D.list_claims(status="Pending", limit=1000)
    v = queue.claim_verdicts([r["claim_no"] for r in rows])
    late = [r for r in rows if (r["days_open"] or 0) > C.value("CN_DAYS_FROM_CLAIM")]
    ok = [r for r in late if v.get(r["claim_no"], {}).get("outcome") == "Approve"]
    return {"claims": len(ok), "value": sum(r["claim_value"] or 0 for r in ok), "late": len(late),
            "late_value": sum(r["claim_value"] or 0 for r in late), "oldest_days": max((r["days_open"] for r in ok), default=0),
            "stockists": len({r["stockist_code"] for r in ok}), "as_of": D.register_date().strftime("%d-%m-%Y")}


def provision() -> dict:
    """#32: the inputs for the year-end returns provision, from the extracts, next to the QBR's own figures. The tool
    doesn't set the provision (Ind AS 115 refund liability); Finance does."""
    from agent import queue
    from agent.network_graph import _fy_q
    c = D.claims()
    ne = c.claim_type.isin(["Near expiry", "Expired"])
    logged = c.groupby(_fy_q(c.cd)).claim_value.sum()
    logged_ne = c[ne].groupby(_fy_q(c[ne].cd)).claim_value.sum()
    cr = c[(c.status == "Credited") & c.cn_date.notna()]
    credited = cr.groupby(_fy_q(cr.cn_date)).credit_value.sum()
    quarters = [{"quarter": q, "logged": float(logged.get(q, 0)), "logged_ne": float(logged_ne.get(q, 0)),
                 "credited": float(credited.get(q, 0))} for q in ["FY26Q1", "FY26Q2", "FY26Q3", "FY26Q4", "FY27Q1", "FY27Q2"]]
    pend = c[c.status == "Pending"]
    v = queue.claim_verdicts(list(pend.claim_no))
    by = {}
    for r in pend.itertuples():
        o = v.get(r.claim_no, {}).get("outcome", "Not checked")
        by.setdefault(o, {"claims": 0, "value": 0.0})
        by[o]["claims"] += 1
        by[o]["value"] += float(r.claim_value)
    dbl = sum(month_run(m)["double_credits"]["value"] for m in L4_MONTHS)
    q = C.value("RETURNS_PROVISION_Q1")
    return {"qbr": q, "quarters": quarters, "pending": {"claims": int(len(pend)), "value": float(pend.claim_value.sum()),
                                                          "by_outcome": by, "as_of": D.register_date().strftime("%d-%m-%Y")},
            "double_credits_last_4q": dbl,
            "method": "Logged = claim value by claim date; credited = credit value by credit-note date (expiry_claims.csv), "
                      "by financial quarter. Pending = claims still pending on the register date, by the tool's verdict. "
                      "The QBR's figures are quoted as written; the extract's own Q1 FY27 NE/expiry total differs slightly.",
            "cite": [C.cite("RETURNS_PROVISION_Q1"), C.cite("PROVISION_INPUTS_ONLY"), C.cite("REVERSE_AGAINST_BALANCE")]}


def pools(network: dict) -> dict:
    """The annual pools (last 4 quarters unless stated), each with its method, owner and where to see it."""
    a, s, sm = network["allocation"], network["schemes"], network["summary"]
    l4q = {"FY26Q3", "FY26Q4", "FY27Q1", "FY27Q2"}
    exp = [e for e in s["expiry"] if e["quarter"] in l4q]
    logged, primary = sum(e["claims"] for e in exp), sum(e["primary"] for e in exp)
    target = C.value("EXPIRY_TARGET")
    e01 = next((r for r in network["reviews"] if r["cnf_code"] == "CF-E01"), None)
    fefo_ooo = sum(h["ooo"] for h in (e01 or {}).get("fefo", {}).get("history", []) if h["month"] >= "2026-02")
    now = credit_now()
    rows = [
        {"pool": "Clean claims past 30 days: credit now", "value": now["value"], "kind": "cash flow",
         "period": f"pending on {now['as_of']}", "owner": "Neha Bansal's claims team", "view": "#pending",
         "method": f"{now['claims']} pending claims that pass every check and are more than 30 days old (oldest "
                   f"{now['oldest_days']} days), {now['stockists']} stockists. A late credit note holds up their payments",
         "cite": [C.cite("CN_DAYS_FROM_CLAIM"), C.cite("CN_HOLDS_UP_PAYMENT")]},
        {"pool": "Orders that could not be filled (revenue at risk)", "value": a["unmet_last_4q"], "kind": "revenue",
         "period": "last 4 quarters", "owner": "Kavita Rao, Vaishali", "view": "#allocation",
         "method": "ordered - (invoiced + free) at PTS per order line; a re-order within 30 days of a cut line counted once",
         "cite": [C.cite("REORDER_COUNTED_ONCE")]},
        {"pool": "Stock sent to the wrong C&F by FY25 shares", "value": a["misplaced_per_month"] * 12, "kind": "stock",
         "period": "a year at the current rate", "owner": "Kavita Rao", "view": "#allocation",
         "method": "demand share (last 6 months of orders) minus FY25 share, x orders per month, positive gaps added",
         "cite": [C.cite("ALLOCATION_BASIS"), C.cite("CURRENT_SHARES_FY25")]},
        {"pool": "NE/expiry claims above the 1% target", "value": logged - target * primary, "kind": "cost",
         "period": "last 4 quarters", "owner": "Rohan Mehta (CFO); Arjun Sethi for the scheme part", "view": "#schemes",
         "method": f"claims logged {logged / primary:.2%} of primary at PTS, less 1%",
         "cite": [C.cite("EXPIRY_TARGET")]},
        {"pool": "Free goods above the 3% cap", "value": s["foc_excess_last_4q"], "kind": "cost",
         "period": "last 4 quarters", "owner": "Arjun Sethi, Rohan Mehta", "view": "#schemes",
         "method": "FOC at PTS minus 3% of the quarter's primary at PTS, quarters over the cap", "cite": [C.cite("FOC_CAP")]},
        {"pool": "C&F stock below 60% shelf life", "value": sm["totals"]["below_60"] + sm["totals"]["blocked"],
         "kind": "stock at risk", "period": f"on {sm['as_of']}", "owner": "Kavita Rao, the RDMs", "view": "#stock",
         "method": "batches with RSL below 60% (cannot be billed without the stockist agreeing), at PTS",
         "cite": [C.cite("MIN_RSL_AT_DISPATCH")]},
        {"pool": "Dispatched below 60% shelf life (exposure, not a loss)", "value": sm["totals"]["shipped_below_60"],
         "kind": "exposure", "period": "12 months to " + sm["as_of"], "owner": "Kavita Rao, the RDMs", "view": "#stock",
         "method": "invoice lines whose batch had under 60% of its shelf life left on the invoice date, (invoiced + free) "
                   "x PTS; flagged, not blocked",
         "cite": [C.cite("MIN_RSL_AT_DISPATCH"), C.cite("FLAG_SHORT_DISPATCH")]},
        {"pool": "Return-to-CDC candidates", "value": sm["return_value"], "kind": "stock to move",
         "period": f"on {sm['as_of']}", "owner": "Kavita Rao (approves), the RDM (asks)", "view": "#returns",
         "method": "above 2 months, keeps 60% RSL after 14 days in transit, unmet orders at another C&F, >= ₹5 lakh per SKU",
         "cite": [C.cite("RETURN_RULE")]},
        {"pool": "Kolkata dispatches shipped out of FEFO order", "value": fefo_ooo, "kind": "stock ageing",
         "period": "Apr-Sep 2026", "owner": "Subhajit Banerjee, Pradip (Hooghly)", "view": "#stock/CF-E01",
         "method": "newer batches shipped while packs of the oldest billable batch were left at month-end",
         "cite": [C.cite("FEFO_TEST")]},
    ]
    return {"rows": rows, "claims_months": L4_MONTHS,
            "note": "Pools overlap: a claim above the 1% target can also break a hard rule. Do not add them up. Nothing "
                    "here is money saved yet: the tool recommends and a named person decides."}
