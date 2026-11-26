"""One stockist on one page: what they ordered and didn't get, where that stock sits in the network, what they
already hold (an estimate), what they claimed, and what was shipped to them short-dated.

It answers the questions stockists actually ask: "Amox-Clav orders cancelled twice, send what you have" (Ganesh
Pharma Traders, voice note 1 Oct), "six items short, should we take the hospital order?" (Royal Pharma Traders,
16 Oct), "we already hold 2 to 3 months of Monte-LC, another scheme is coming". Plain code: lookups and sums.
"""
import pandas as pd

import config as C
from agent import data as D
from agent import network_graph as N
from agent import queue


def _d(ts):
    return None if ts is None or pd.isna(ts) else pd.Timestamp(ts).strftime("%d-%m-%Y")


def snapshot_on_or_before(day: pd.Timestamp) -> str:
    """The latest stock snapshot on or before a date (the earliest one if the date comes first)."""
    dates = N.snapshot_dates()
    before = [d for d in dates if pd.Timestamp(d) <= day]
    return before[-1] if before else dates[0]


def where_it_sits(net: dict, sku: str) -> list[dict]:
    """Every C&F's stock of one SKU on the snapshot date, with months of cover and whether it can be returned."""
    rets = {(r["cnf_code"], r["sku_code"]): r for r in net["summary"]["returns"]}
    out = []
    for rev in net["reviews"]:
        k = next((x for x in rev["skus"] if x["sku_code"] == sku), None)
        ret = rets.get((rev["cnf_code"], sku))
        out.append({"cnf_code": rev["cnf_code"], "city": rev["city"], "packs": k["qty"] if k else 0.0,
                    "months": k["months"] if k else None, "excess_packs": k["excess_packs"] if k else 0.0,
                    "return": ret["status"] if ret else None})
    return out


def supply_answer(network: list[dict], own_cnf: str, as_of: str) -> dict:
    """#33: what a stockist can be told about one SKU it couldn't get, from where that SKU sits now."""
    held = [n for n in network if n["packs"] > 0]
    own = next((n for n in held if n["cnf_code"] == own_cnf), None)
    spare = [n for n in held if n["cnf_code"] != own_cnf and (n["months"] or 0) > C.value("CNF_TARGET_MONTHS")]
    if own:
        return {"status": "now", "text": f"{own_cnf} holds {own['packs']:,.0f} packs on {as_of}: it can be supplied now"}
    if spare:
        where = ", ".join(f"{n['cnf_code']} ({n['months']:.1f} months)" for n in spare)
        ready = any(n["return"] == "return" for n in spare)
        return {"status": "move", "text": f"none at {own_cnf}; {where} hold{'s' * (len(spare) == 1)} more than 2 months. "
                f"{'It qualifies for return to the CDC now' if ready else 'A return to the CDC needs Kavita'} "
                f"(10 to 14 days), then dispatch to {own_cnf}"}
    if held:
        return {"status": "wait", "text": "held elsewhere, but no C&F has any to spare: it waits for the next CDC dispatch"}
    return {"status": "cdc", "text": f"in no C&F on {as_of}: only the CDC can supply it"}


def unmet_orders(code: str, start: pd.Timestamp, end: pd.Timestamp) -> list[dict]:
    """Order lines cut between two dates, per SKU; re-orders within 30 days counted once (Kavita, 21 Nov)."""
    o = D.order_lines()
    o = o[(o.stockist_code == code) & (o.date > start) & (o.date <= end)]
    sk = D.skus()
    rows = []
    for sku, g in o.groupby("sku_code"):
        cut = g[g.short > 0]
        if cut.empty:
            continue
        rows.append({"sku_code": sku, "product": sk.loc[sku, "product_description"] if sku in sk.index else None,
                     "ordered": float(g.ordered.sum()), "supplied": float((g.invoiced + g.free).sum()),
                     "short": float(g.short.sum()), "unmet": float(g.unmet.sum()), "unmet_value": float((g.unmet * g.pts).sum()),
                     "cut_on": [_d(x) for x in cut.date], "rows": sorted(int(r) for rs in cut._rows for r in rs)})
    return sorted(rows, key=lambda r: -r["unmet_value"])


def profile(code: str, as_of: str | None = None, months: int = 3) -> dict | None:
    code = str(code).strip().upper()
    st = D.stockists()
    if code not in st.index:
        return None
    s = st.loc[code]
    key = as_of or N.snapshot_dates()[-1]
    net = N.run(key)
    day = pd.Timestamp(key)
    start = day - pd.DateOffset(months=months)

    unmet = unmet_orders(code, start, day)
    for u in unmet:
        u["network"] = where_it_sits(net, u["sku_code"])
        u["answer"] = supply_answer(u["network"], s.cnf_code, _d(day))
    draft = ([f"Dear {s.stockist_name}, here is where the orders we could not supply stand on {_d(day)}:"]
             + [f"- {u['product']}: " + {"now": "in stock at your C&F now; please place the order again",
                                         "move": "held at another C&F; it has to go back through our central warehouse "
                                                 "first (10 to 14 days) before it can be sent to yours",
                                         "wait": "short across our network; it will come with the next central dispatch",
                                         "cdc": "short across our network; it depends on supply from our central warehouse"}[u["answer"]["status"]]
                for u in unmet]
             + ["Your regional manager will confirm dates. Regards, Pfizer Commercial Operations"]) if unmet else []

    o = D.order_lines()
    mine = o[(o.stockist_code == code) & (o.date > start) & (o.date <= day)]
    ordered_v, supplied_v = float((mine.ordered * mine.pts).sum()), float(((mine.invoiced + mine.free) * mine.pts).sum())

    cover = [w for w in net["schemes"]["cover_warnings"] if w["stockist_code"] == code]

    c = D.claims()
    c = c[(c.stockist_code == code) & (c.cd > day - pd.DateOffset(months=12)) & (c.cd <= day)]
    by_status = {k: {"claims": int(len(g)), "value": float(g.claim_value.sum())} for k, g in c.groupby("status")}
    pending = c[c.status == "Pending"]
    verdicts = queue.claim_verdicts(list(pending.claim_no))
    pend_rows = [{"claim_no": r.claim_no, "claim_date": _d(r.cd), "sku_code": r.sku_code, "batch_no": r.batch_no,
                  "value": float(r.claim_value), "days_open": int((D.register_date() - r.cd).days),
                  **verdicts.get(r.claim_no, {})} for r in pending.itertuples()]
    allc = D.claims()
    allc = allc[allc.stockist_code == code]
    rep = allc.groupby("batch_no").filter(lambda g: len(g) > 1)
    repeats = [{"batch_no": b, "claims": int(len(g)), "credited": int((g.status == "Credited").sum()),
                "value": float(g.claim_value.sum()), "claim_nos": list(g.claim_no)}
               for b, g in rep.groupby("batch_no")]

    sh = N.shipped_short()
    sh = sh[(sh.stockist_code == code) & (sh.date > day - pd.DateOffset(months=12)) & (sh.date <= day)]

    return {
        "stockist_code": code, "name": s.stockist_name, "city": s.city, "state": s.state, "cnf_code": s.cnf_code,
        "as_of": _d(day), "window": f"{_d(start + pd.Timedelta(days=1))} to {_d(day)}",
        "orders": {"lines": int(len(mine)), "ordered_value": ordered_v, "supplied_value": supplied_v,
                   "fill_by_value": supplied_v / ordered_v if ordered_v else None,
                   "unmet_value": sum(u["unmet_value"] for u in unmet), "cut_skus": unmet},
        "cover": cover, "draft": "\n".join(draft),
        "claims": {"last_12_months": by_status, "pending": sorted(pend_rows, key=lambda r: -r["days_open"]),
                   "repeat_batches": sorted(repeats, key=lambda r: -r["value"])},
        "short_dispatch": {"lines": int(len(sh)), "value": float(sh.value.sum()), "rows": N.short_dispatch_rows(sh)},
        "evidence": [{"file": "stockist_master.csv", "row": int(s._row)}],
        "method": {"orders": "Order lines (invoice + SKU) in the window; short = ordered - (invoiced + free); a re-order "
                             "within 30 days of a cut line asks again for the same packs, so unmet counts it once.",
                   "network": f"Each C&F's stock of the SKU on {_d(day)} (cnf_stock_snapshot.csv) and months of cover "
                              "against its normal non-scheme dispatch.",
                   "cover": "ESTIMATE from purchases (no secondary sales): 1 + (bought in 3 months - 3 normal months) / "
                            "normal month. Above 2.5 months: no scheme on that SKU (§4.5)."},
        "cite": [C.cite(x) for x in ("REORDER_COUNTED_ONCE", "CNF_TARGET_MONTHS", "SCHEME_STOCK_NORM",
                                     "CN_DAYS_FROM_CLAIM", "MIN_RSL_AT_DISPATCH")],
    }
