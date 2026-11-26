r"""Network review: where stock stands at each C&F, what to do about it, and whether allocation and schemes still fit.
One weekly run serves several people, each with a decision:
  - each RDM: the early warning for their region (sell first, return or reallocate within a week; Kavita 20 Nov)
  - Pradip at Hooghly: the oldest-batch pick list (Hooghly, 20 Nov)
  - Kavita: return-to-CDC candidates and the allocation shares (Kavita 20-22 Nov)
  - Arjun and the CFO: free goods against the cap, and the expiry each SKU's scheme stock causes

    START -> load --Send, one per C&F--> cnf_review --\
                  \-> allocation ---------------------> summary -> END
                  \-> schemes -----------------------/

Every node is plain code: these are sums, windows and joins, so no model is used. Each C&F is independent, so they
run as parallel workers (Send); allocation and schemes look at the whole network and run alongside.
"""
import operator
from functools import lru_cache
from typing import Annotated, TypedDict

import numpy as np
import pandas as pd
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

import config as C
from agent import data as D
from agent import obs, saved
from agent import stock_rules as S

L4 = ("2025-10-01", "2026-09-30")                         # last 4 quarters of the extract
FY25 = ("2024-04-01", "2025-03-31")
QUARTER_END = (3, 6, 9, 12)                               # months with a quarter-end scheme


class NetworkState(TypedDict, total=False):
    as_of: str                                            # snapshot date, yyyy-mm-dd
    cnfs: list[str]
    reviews: Annotated[list[dict], operator.add]          # one per C&F, from the parallel workers
    allocation: dict
    schemes: dict
    summary: dict


def _ts(s):
    return pd.Timestamp(s)


def _d(ts):
    return None if ts is None or pd.isna(ts) else pd.Timestamp(ts).strftime("%d-%m-%Y")


def _fy_q(d: pd.Series) -> pd.Series:
    fy = d.dt.year + (d.dt.month >= 4)
    return "FY" + (fy % 100).astype(str) + "Q" + (((d.dt.month - 4) % 12) // 3 + 1).astype(str)


# ---------- shared lookups (cached: the extracts are static)
@lru_cache(maxsize=1)
def dispatches() -> pd.DataFrame:
    s = D.sales()
    d = s[(s.batch_no != "") & (s.supplied > 0)].copy()
    b = D.batches()
    d["exp"], d["mfg"] = d.batch_no.map(b.exp), d.batch_no.map(b.mfg)
    d["value"] = d.supplied * d.pts_inr
    d["month"] = d.date.dt.to_period("M")
    return d


@lru_cache(maxsize=1)
def shipped_short() -> pd.DataFrame:
    """Every dispatch line billed below 60% shelf life, or under 60 days to expiry, on its invoice date (§7.1).
    The same test as stock_rules.dispatch_check, done on all lines at once; tests/test_network.py holds them equal."""
    d = dispatches()
    d = d[d.exp.notna() & d.mfg.notna()].copy()
    d["days_to_expiry"] = (d.exp - d.date).dt.days
    d["rsl"] = d.days_to_expiry / (d.exp - d.mfg).dt.days
    d["status"] = np.where(d.days_to_expiry < C.value("BLOCK_DAYS_TO_EXPIRY"), S.BLOCKED,
                           np.where(d.rsl < C.value("MIN_RSL_AT_DISPATCH"), S.BELOW_60, S.OK))
    return d[d.status != S.OK].sort_values(["date", "invoice_no"], ascending=False)


def invoice_shelf_life(invoice_no: str) -> list[dict]:
    """Each batch line of one invoice with its shelf life on the invoice date: the answer to 'you sent me short
    expiry stock'."""
    out = []
    for _, r in D.invoice_lines(D.norm_invoice(pd.Series([invoice_no])).iloc[0]).iterrows():
        b = D.get_batch(r.batch_no) if r.batch_no else None
        if not b:
            continue
        chk = S.dispatch_check(r.date.date(), b["mfg"].date(), b["exp"].date())
        out.append({"invoice_no": r.invoice_no, "invoice_date": _d(r.date), "stockist_code": r.stockist_code,
                    "cnf_code": r.cnf_code, "sku_code": r.sku_code, "batch_no": r.batch_no, "packs": float(r.supplied),
                    "value": float(r.supplied * r.pts_inr), "expiry": _d(b["exp"]), **chk,
                    "evidence": [{"file": "primary_sales.csv", "row": int(r._row)}, {"file": "batch_master.csv", "row": int(b["_row"])}]})
    return out


def scheme_overlay(as_of: str) -> list[dict]:
    """#34: the scheme spike per SKU and C&F from history: the last four quarter-end months' dispatches above each C&F's
    normal (non-scheme) month. It replaces one national number per SKU from Sales (Vaishali, 23 Oct). History, not a
    forecast; Kavita doesn't want S&OP to chase the spike, so it is shown, not planned against."""
    d, end = dispatches(), _ts(as_of)
    n = C.value("OVERLAY_FROM_HISTORY")
    qe = sorted(m for m in d.month.unique() if m.month in QUARTER_END and m.end_time.normalize() <= end)[-n:]
    if not qe:
        return []
    normal = normal_month(as_of)
    x = d[d.month.isin(qe)].groupby(["sku_code", "cnf_code", "month"]).supplied.sum().groupby(level=[0, 1]).sum() / len(qe)
    skus = D.skus()
    out = []
    for sku in sorted(set(x.index.get_level_values(0))):
        per = {c: max(0.0, float(v) - float(normal.get((c, sku), 0.0))) for c, v in x.loc[sku].items()}
        up, norm = sum(per.values()), float(sum(normal.get((c, sku), 0.0) for c in x.loc[sku].index))
        if up <= 0:
            continue
        out.append({"sku_code": sku, "product": skus.loc[sku, "product_description"], "normal_month": round(norm),
                    "quarter_end_month": round(float(x.loc[sku].sum())), "uplift": round(up),
                    "times": round(float(x.loc[sku].sum()) / norm, 2) if norm else None,
                    "uplift_value": up * float(skus.loc[sku, "pts_inr"]),
                    "by_cnf": {c: round(v / up, 3) for c, v in per.items() if v > 0}})
    return sorted(out, key=lambda r: -r["uplift_value"])


def short_dispatch_rows(d: pd.DataFrame) -> list[dict]:
    return [{"date": _d(r["date"]), "invoice_no": r["invoice_no"], "stockist_code": r["stockist_code"],
             "cnf_code": r["cnf_code"], "sku_code": r["sku_code"], "batch_no": r["batch_no"], "packs": float(r["supplied"]),
             "value": float(r["value"]), "rsl": round(float(r["rsl"]), 4), "days_to_expiry": int(r["days_to_expiry"]),
             "status": r["status"], "row": int(r["_row"])} for r in d.to_dict("records")]


def snapshot_dates() -> list[str]:
    return [pd.Timestamp(x).strftime("%Y-%m-%d") for x in sorted(D.snapshot().date.unique())]


@lru_cache(maxsize=16)
def normal_month(as_of: str) -> pd.Series:
    """Normal monthly dispatch per C&F and SKU: dispatches (incl. free) in the 6 months to the snapshot, averaged over
    the months without a quarter-end scheme (Kavita 21 Nov: outward from primary_sales; scheme spikes don't last)."""
    end = _ts(as_of)
    s = D.sales()
    w = s[(s.date > end - pd.DateOffset(months=6)) & (s.date <= end)]
    mon = w.groupby(["cnf_code", "sku_code", w.date.dt.to_period("M")]).supplied.sum().unstack(fill_value=0)
    cols = [c for c in mon.columns if c.month not in QUARTER_END]
    return mon[cols].mean(axis=1)


@lru_cache(maxsize=1)
def fefo_history() -> pd.DataFrame:
    """For each month with a snapshot at the previous month-end: per C&F and SKU, the oldest batch it held that could
    still be billed (>= 60% RSL), what it shipped, and the packs shipped out of FEFO order (Kavita, 25 Nov)."""
    snap, d = D.snapshot(), dispatches()
    min_rsl = C.value("MIN_RSL_AT_DISPATCH")
    out = []
    for sd in sorted(snap.date.unique()):
        sd = pd.Timestamp(sd)
        month = (sd + pd.Timedelta(days=1)).to_period("M")
        sale = d[d.month == month]
        if sale.empty:
            continue
        held = snap[(snap.date == sd) & (snap.qty > 0)]
        held = held[(held.exp - sd).dt.days / (held.exp - held.mfg).dt.days >= min_rsl]
        oldest = held.sort_values("exp").groupby(["cnf_code", "sku_code"]).head(1)
        x = sale.merge(oldest[["cnf_code", "sku_code", "batch_no", "exp", "qty", "_rows"]],
                       on=["cnf_code", "sku_code"], suffixes=("", "_old"))
        x["newer"] = x.exp > x.exp_old
        for (cnf, sku), y in x.groupby(["cnf_code", "sku_code"]):
            old_shipped, newer = y.supplied[~y.newer].sum(), y.supplied[y.newer].sum()
            chk = S.fefo_check(float(y.qty.iloc[0]), float(old_shipped), float(newer))
            pts = float(y.pts_inr.iloc[0])
            out.append({"month": str(month), "held_on": sd, "cnf_code": cnf, "sku_code": sku,
                        "oldest_batch": y.batch_no_old.iloc[0], "oldest_exp": y.exp_old.iloc[0],
                        "oldest_held": float(y.qty.iloc[0]), "oldest_rows": y._rows.iloc[0],
                        "shipped_value": float(y.value.sum()), "out_of_order": chk["packs"],
                        "out_of_order_value": chk["packs"] * pts,
                        "newer_batches": sorted(set(y.batch_no[y.newer])), "newer_rows": [int(r) for r in y._row[y.newer]]})
    return pd.DataFrame(out)


# ---------- nodes
def load(state: NetworkState) -> dict:
    dates = snapshot_dates()
    as_of = state.get("as_of") or dates[-1]
    if as_of not in dates:
        raise ValueError(f"No stock snapshot on {as_of}. Snapshots: {', '.join(dates)}.")
    cnfs = sorted(D.snapshot().cnf_code.unique())
    normal_month(as_of), fefo_history(), D.order_lines()        # build the shared tables once, before the workers
    return {"as_of": as_of, "cnfs": cnfs}


def fan_out(state: NetworkState):
    return [Send("cnf_review", {"as_of": state["as_of"], "cnf": c}) for c in state["cnfs"]] + ["allocation", "schemes"]


def cnf_review(task: dict) -> dict:
    """One C&F: every batch with its shelf-life band and cover, the early warning, the pick list and FEFO."""
    as_of, cnf = task["as_of"], task["cnf"]
    day = _ts(as_of)
    snap = D.snapshot()
    held = snap[(snap.date == day) & (snap.cnf_code == cnf) & (snap.qty > 0)].sort_values(["sku_code", "exp"])
    normal = normal_month(as_of)
    skus = D.skus()
    batches, sku_rows = [], []
    for sku, g in held.groupby("sku_code"):
        nm = float(normal.get((cnf, sku), 0.0))
        cov = S.cover(float(g.qty.sum()), nm)
        pts = float(skus.loc[sku, "pts_inr"])
        lines = []
        for _, r in g.iterrows():
            band = S.shelf_band(day.date(), r.mfg.date(), r.exp.date())
            after = S.rsl(S.after_transit(day.date()), r.mfg.date(), r.exp.date())
            lines.append({"sku_code": sku, "batch_no": r.batch_no, "qty": float(r.qty), "value": float(r.value),
                          "mfg": _d(r.mfg), "expiry": _d(r.exp), **band, "rsl_after_transit": round(after, 4),
                          "evidence": [{"file": "cnf_stock_snapshot.csv", "rows": [int(x) for x in r._rows]},
                                       {"file": "batch_master.csv", "row": int(r.batch_row)}]})
        billable = [ln for ln in lines if ln["band"] in (S.OK, S.WARNING)]
        sku_rows.append({"sku_code": sku, "product": skus.loc[sku, "product_description"],
                         "shelf_life_months": int(skus.loc[sku, "shelf_life_months"]), "pts": pts,
                         "qty": float(g.qty.sum()), "value": float(g.value.sum()), "normal_month": round(nm, 1),
                         "months": cov["months"], "excess_packs": cov["excess"], "excess_value": cov["excess"] * pts,
                         "eligible_for_return": sum(ln["qty"] for ln in lines if ln["rsl_after_transit"] >= C.value("MIN_RSL_AT_DISPATCH")),
                         "pick_first": billable[0]["batch_no"] if billable else None, "batches": lines})
        batches += lines
    f = fefo_history()
    mine = f[f.cnf_code == cnf] if not f.empty else f
    hist = (mine.groupby("month").agg(shipped=("shipped_value", "sum"), ooo=("out_of_order_value", "sum"))
            .assign(pct=lambda x: (x.ooo / x.shipped).round(4)).reset_index()) if not mine.empty else pd.DataFrame()
    latest_month = (day + pd.Timedelta(days=1) - pd.DateOffset(months=1)).to_period("M")   # the month ending on as_of
    breaches = mine[(mine.month == str(day.to_period("M"))) & (mine.out_of_order > 0)] if not mine.empty else mine
    tot = lambda band: sum(b["value"] for b in batches if b["band"] == band)
    start = day - pd.DateOffset(months=12)                    # the 12 months to the snapshot: last 4 quarters on 30 Sep
    sh = shipped_short()
    sh = sh[(sh.cnf_code == cnf) & (sh.date > start) & (sh.date <= day)]
    return {"reviews": [{
        "cnf_code": cnf, "city": held.cnf_city.iloc[0] if not held.empty else None, "region": C.REGIONS.get(cnf),
        "as_of": _d(day),
        "totals": {"stock": sum(b["value"] for b in batches), "blocked": tot(S.BLOCKED), "below_60": tot(S.BELOW_60),
                   "early_warning": tot(S.WARNING), "excess_value": sum(s["excess_value"] for s in sku_rows),
                   "shipped_below_60": float(sh.value.sum()), "batches": len(batches), "skus": len(sku_rows)},
        "short_dispatch": {"from": _d(start + pd.Timedelta(days=1)), "to": _d(day), "lines": len(sh),
                           "value": float(sh.value.sum()), "stockists": int(sh.stockist_code.nunique()),
                           "rows": short_dispatch_rows(sh),
                           "cite": [C.cite("MIN_RSL_AT_DISPATCH"), C.cite("FLAG_SHORT_DISPATCH")]},
        "skus": sku_rows,
        "warning": [b for b in batches if b["band"] != S.OK],
        "fefo": {"history": hist.to_dict("records"),
                 "month": str(day.to_period("M")),
                 "breaches": [{"sku_code": r.sku_code, "oldest_batch": r.oldest_batch, "oldest_expiry": _d(r.oldest_exp),
                               "oldest_held_on": _d(r.held_on), "out_of_order_packs": r.out_of_order,
                               "out_of_order_value": r.out_of_order_value, "newer_batches": r.newer_batches,
                               "evidence": [{"file": "cnf_stock_snapshot.csv", "rows": [int(x) for x in r.oldest_rows]},
                                            {"file": "primary_sales.csv", "rows": r.newer_rows}]}
                              for r in breaches.itertuples()],
                 "cite": [C.cite("FEFO_REQUIRED"), C.cite("FEFO_TEST")]},
        "cite": [C.cite(x) for x in ("CNF_TARGET_MONTHS", "OUTWARD_FROM_SALES", "MIN_RSL_AT_DISPATCH",
                                     "BLOCK_DAYS_TO_EXPIRY", "EARLY_WARNING_RSL")]}]}


def allocation(state: NetworkState) -> dict:
    """Current split (FY25 dispatch shares) against demand now (orders, repeats once, last 6 months, scheme months
    capped at a normal month). The gap is stock sent to the wrong C&F every month (Kavita 20 Nov; reply 25 Nov)."""
    end = _ts(state["as_of"])
    months = C.value("ALLOCATION_BASIS")
    o = D.order_lines()
    o = o.assign(new_value=(o.ordered - o.repeat) * o.pts, new_packs=o.ordered - o.repeat, unmet_value=o.unmet * o.pts)
    win = o[(o.month > end.to_period("M") - months) & (o.date <= end)]          # the last 6 calendar months

    def smoothed(df, col, by):
        mon = df.groupby(by + ["month"])[col].sum().unstack(fill_value=0)
        normal_cols = [c for c in mon.columns if c.month not in QUARTER_END]
        normal = mon[normal_cols].mean(axis=1)
        for c in mon.columns:
            if c.month in QUARTER_END:
                mon[c] = np.minimum(mon[c], normal)
        return mon.sum(axis=1)

    now_v = smoothed(win, "new_value", ["cnf_code"])
    s = D.sales()
    fy25 = s[(s.date >= FY25[0]) & (s.date <= FY25[1])]
    cur_v = fy25.assign(v=fy25.supplied * fy25.pts_inr).groupby("cnf_code").v.sum()
    share_now, share_cur = now_v / now_v.sum(), cur_v / cur_v.sum()
    per_month = now_v.sum() / months
    snap = D.snapshot()
    st = snap[snap.date == end].groupby("cnf_code").value.sum()
    l4 = o[(o.date >= L4[0]) & (o.date <= L4[1])].groupby("cnf_code").unmet_value.sum()
    rows = [{"cnf_code": c, "region": C.REGIONS.get(c), "current_share": float(share_cur.get(c, 0)),
             "demand_share": float(share_now.get(c, 0)), "gap_pp": float(share_now.get(c, 0) - share_cur.get(c, 0)) * 100,
             "gap_value_per_month": float(share_now.get(c, 0) - share_cur.get(c, 0)) * per_month,
             "stock_share": float(st.get(c, 0) / st.sum()) if st.sum() else None,
             "unmet_last_4q": float(l4.get(c, 0)), "order_lines_used": int((win.cnf_code == c).sum())}
            for c in sorted(set(share_now.index) | set(share_cur.index))]
    # proposed shares per SKU, in packs (Schedule 2 §2.2: a share per Agent per SKU)
    now_p = smoothed(win, "new_packs", ["sku_code", "cnf_code"])
    cur_p = fy25.groupby(["sku_code", "cnf_code"]).supplied.sum()
    per_sku = []
    for sku in sorted(set(now_p.index.get_level_values(0))):
        n, c = now_p.loc[sku], cur_p.loc[sku] if sku in cur_p.index.get_level_values(0) else pd.Series(dtype=float)
        per_sku.append({"sku_code": sku, "proposed": (n / n.sum()).round(4).to_dict() if n.sum() else {},
                        "current": (c / c.sum()).round(4).to_dict() if c.sum() else {}})
    misplaced = sum(max(0.0, r["gap_value_per_month"]) for r in rows)
    return {"allocation": {
        "as_of": _d(end), "window": f"{(end.to_period('M') - months + 1).start_time:%d-%m-%Y} to {_d(end)}",
        "orders_per_month": per_month, "misplaced_per_month": misplaced, "rows": rows, "per_sku": per_sku,
        "unmet_last_4q": float(l4.sum()),
        "overlay": scheme_overlay(state["as_of"]),
        "overlay_months": [str(m) for m in sorted(m for m in dispatches().month.unique() if m.month in QUARTER_END
                                                   and m.end_time.normalize() <= end)[-C.value("OVERLAY_FROM_HISTORY"):]],
        "method": "Current share = each C&F's share of dispatch value at PTS in FY25 (primary_sales.csv, Apr 2024-Mar 2025). "
                  "Demand share = share of ordered value at PTS over the last 6 months, re-orders after a cut line "
                  "counted once, March/June/September/December capped at the average of the other months.",
        "cite": [C.cite(x) for x in ("ALLOCATION_BASIS", "CURRENT_SHARES_FY25", "REORDER_COUNTED_ONCE", "CNF_TARGET_MONTHS")]}}


def schemes(state: NetworkState) -> dict:
    """Free goods against the 3% cap per quarter; the NE/expiry claim rate split by scheme origin and shelf life;
    per SKU, how much of its expiry comes from scheme stock; and which stockists already hold too much (an estimate)."""
    s, cl, skus = D.sales(), D.claims(), D.skus()
    s = s.assign(q=_fy_q(s.date), paid_v=s.invoiced_qty * s.pts_inr, foc_v=s.free_qty * s.pts_inr)
    qt = s.groupby("q")[["paid_v", "foc_v"]].sum()
    quarters = [{"quarter": q, "primary": float(r.paid_v), "foc": float(r.foc_v), **S.foc_cap(float(r.foc_v), float(r.paid_v))}
                for q, r in qt.iterrows()]
    # scheme share of each stockist + batch, then each NE/expiry claim split by it
    sch = s[s.scheme != ""].groupby(["stockist_code", "batch_no"]).supplied.sum()
    allp = s.groupby(["stockist_code", "batch_no"]).supplied.sum()
    ne = cl[cl.claim_type.isin(["Near expiry", "Expired"])].copy()
    keys = list(zip(ne.stockist_code, ne.batch_no))
    ne["share"] = [float(sch.get(k, 0) / allp[k]) if allp.get(k, 0) > 0 else 0.0 for k in keys]
    ne["q"], ne["life"] = _fy_q(ne.cd), ne.sku_code.map(skus.shelf_life_months)
    ne["scheme_v"], ne["off_v"] = ne.claim_value * ne.share, ne.claim_value * (1 - ne.share)
    by_q = ne.groupby("q")[["scheme_v", "off_v", "claim_value"]].sum()
    expiry = [{"quarter": q, "claims": float(by_q.claim_value.get(q, 0)), "primary": float(qt.paid_v[q]),
               "pct": float(by_q.claim_value.get(q, 0) / qt.paid_v[q]), "scheme_pp": float(by_q.scheme_v.get(q, 0) / qt.paid_v[q] * 100),
               "off_scheme_pp": float(by_q.off_v.get(q, 0) / qt.paid_v[q] * 100)} for q in qt.index if q in by_q.index]
    l4n = ne[(ne.cd >= L4[0]) & (ne.cd <= L4[1])]
    l4p = s[(s.date >= L4[0]) & (s.date <= L4[1])]
    prim_life = l4p.groupby(l4p.sku_code.map(skus.shelf_life_months)).paid_v.sum()
    life = [{"shelf_life_months": int(k), "scheme_pp": float(g.scheme_v.sum() / l4p.paid_v.sum() * 100),
             "off_scheme_pp": float(g.off_v.sum() / l4p.paid_v.sum() * 100),
             "share_of_primary": float(prim_life.get(k, 0) / prim_life.sum()), "skus": int((skus.shelf_life_months == k).sum()),
             "rate_in_group": float(g.claim_value.sum() / prim_life.get(k, np.nan))} for k, g in l4n.groupby("life")]
    # per SKU over the 30 months: claim rate on stock received on a scheme line vs off it
    sv = s[s.scheme != ""].assign(v=lambda x: x.supplied * x.pts_inr).groupby("sku_code").v.sum()
    nv = s[s.scheme == ""].assign(v=lambda x: x.invoiced_qty * x.pts_inr).groupby("sku_code").v.sum()
    per = ne.groupby("sku_code").agg(scheme_claims=("scheme_v", "sum"), all_claims=("claim_value", "sum"))
    sku_rows = []
    for sku, r in skus.iterrows():
        sc, ac = float(per.scheme_claims.get(sku, 0)), float(per.all_claims.get(sku, 0))
        sku_rows.append({"sku_code": sku, "product": r.product_description, "shelf_life_months": int(r.shelf_life_months),
                         "scheme_sales": float(sv.get(sku, 0)), "scheme_claims": sc, "off_scheme_claims": ac - sc,
                         "rate_on_scheme": sc / float(sv[sku]) if sv.get(sku, 0) else None,
                         "rate_off_scheme": (ac - sc) / float(nv[sku]) if nv.get(sku, 0) else None})
    sku_rows.sort(key=lambda x: -x["scheme_claims"])
    # stockist cover estimate before the next scheme (Arjun, 18 Nov: from purchases, labelled an estimate)
    end = _ts(state["as_of"])
    yr = s[(s.date > end - pd.DateOffset(months=12)) & (s.date <= end)].assign(on_scheme=lambda x: x.scheme != "")
    mon = yr.groupby(["stockist_code", "sku_code", yr.date.dt.to_period("M")]).agg(bought=("supplied", "sum"),
                                                                                  scheme=("on_scheme", "max"))
    normal = mon[~mon.scheme].groupby(level=[0, 1]).bought.mean()
    last3 = yr[yr.date > end - pd.DateOffset(months=3)].groupby(["stockist_code", "sku_code"]).supplied.sum()
    st = D.stockists()
    warn = []
    for (stk, sku), b3 in last3.items():
        est = S.stockist_cover(float(b3), float(normal.get((stk, sku), 0)))
        if est["status"] == "warn":
            warn.append({"stockist_code": stk, "stockist_name": st.loc[stk, "stockist_name"] if stk in st.index else None,
                         "cnf_code": st.loc[stk, "cnf_code"] if stk in st.index else None, "sku_code": sku,
                         "bought_3m": float(b3), "normal_month": float(normal.get((stk, sku), 0)), "months": est["months"]})
    warn.sort(key=lambda x: -x["months"])
    l4q = [q for q in qt.index if q in ("FY26Q3", "FY26Q4", "FY27Q1", "FY27Q2")]
    return {"schemes": {
        "quarters": quarters, "expiry": expiry, "shelf_life": life, "skus": sku_rows,
        "foc_excess_last_4q": float(sum(q["excess"] for q in quarters if q["quarter"] in l4q)),
        "cover_warnings": warn, "cover_as_of": _d(end),
        "method": {"foc": "FOC and primary at PTS per quarter from primary_sales.csv (§4.4).",
                   "expiry": "NE/expiry claims logged (expiry_claims.csv, claim value) ÷ primary at PTS. Each claim is split "
                             "by the share of that stockist + batch received on scheme lines.",
                   "cover": "ESTIMATE. Normal month = average monthly packs bought (incl. free) in the last 12 months that "
                            "had no scheme line for that stockist and SKU; cover = 1 + (packs bought in the last 3 months "
                            "- 3 normal months) / normal month."},
        "cite": [C.cite(x) for x in ("FOC_CAP", "SCHEME_STOCK_NORM", "EXPIRY_TARGET")]}}


def summary(state: NetworkState) -> dict:
    revs = sorted(state["reviews"], key=lambda r: r["cnf_code"])
    as_of = _ts(state["as_of"])
    returns = []
    order = D.order_lines()
    recent = order[(order.date > as_of - pd.DateOffset(months=3)) & (order.date <= as_of)]
    unmet = recent.groupby(["cnf_code", "sku_code"]).unmet.sum()
    for r in revs:
        for k in r["skus"]:
            if k["excess_value"] < C.value("RETURN_RULE")["min_value_per_sku"]:
                continue
            elsewhere = float(unmet[(unmet.index.get_level_values(1) == k["sku_code"]) &
                                    (unmet.index.get_level_values(0) != r["cnf_code"])].sum())
            chk = S.return_check(k["excess_packs"], k["eligible_for_return"], elsewhere, k["pts"])
            returns.append({"cnf_code": r["cnf_code"], "sku_code": k["sku_code"], "product": k["product"],
                            "excess_packs": k["excess_packs"], "eligible_packs": k["eligible_for_return"],
                            "unmet_elsewhere": elsewhere, **chk,
                            "short_at": sorted({c for c, sku in unmet.index if sku == k["sku_code"] and c != r["cnf_code"]
                                                and unmet[(c, sku)] > 0})})
    t = {k: sum(r["totals"][k] for r in revs) for k in ("stock", "blocked", "below_60", "early_warning", "excess_value",
                                                         "shipped_below_60")}
    return {"summary": {"as_of": _d(as_of), "totals": t,
                        "returns": sorted(returns, key=lambda x: -x["value"]),
                        "return_value": sum(x["value"] for x in returns if x["status"] == "return"),
                        "cnfs": [{"cnf_code": r["cnf_code"], "city": r["city"], "region": r["region"], **r["totals"],
                                  "fefo_out_of_order": sum(b["out_of_order_value"] for b in r["fefo"]["breaches"])}
                                 for r in revs],
                        "return_cite": [C.cite("RETURN_RULE"), C.cite("RETURN_TRANSIT_DAYS")]}}


def build():
    g = StateGraph(NetworkState)
    g.add_node("load", obs.traced("network", "load", load))
    g.add_node("cnf_review", obs.traced("network", "cnf_review", cnf_review))
    g.add_node("allocation", obs.traced("network", "allocation", allocation))
    g.add_node("schemes", obs.traced("network", "schemes", schemes))
    g.add_node("summary", obs.traced("network", "summary", summary))
    g.add_edge(START, "load")
    g.add_conditional_edges("load", fan_out, ["cnf_review", "allocation", "schemes"])
    g.add_edge(["cnf_review", "allocation", "schemes"], "summary")      # waits for every worker
    g.add_edge("summary", END)
    return g.compile()


graph = build()
_RUNS: dict[str, dict] = {}


def run(as_of: str | None = None) -> dict:
    """The whole network review for one snapshot date (the latest by default). Kept in memory: the extracts are static."""
    key = as_of or snapshot_dates()[-1]
    if key not in snapshot_dates():
        raise ValueError(f"No stock snapshot on {key}. Snapshots: {', '.join(snapshot_dates())}.")
    if key not in _RUNS and saved.get("network").get(key):
        _RUNS[key] = saved.get("network")[key]
    if key not in _RUNS:
        out = graph.invoke({"as_of": key, "reviews": []}, obs.run_config("network_review", as_of=key))
        _RUNS[key] = D.plain({k: out[k] for k in ("as_of", "reviews", "allocation", "schemes", "summary")})
    return _RUNS[key]
