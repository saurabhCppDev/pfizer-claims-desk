"""Stock, allocation and scheme rules as plain functions. Values in, verdict out; numbers from config.py.

Each returns a small dict with `status` and the `cite` of the rule it applies, so the screen can show the clause.
"""
from datetime import date, timedelta

import config as C

BLOCKED, BELOW_60, WARNING, OK = "blocked", "below_60", "early_warning", "ok"


def rsl(as_of: date, mfg: date, exp: date) -> float:
    """Remaining shelf life as a share of total shelf life (expiry - mfg), on a given date."""
    return (exp - as_of).days / (exp - mfg).days


def shelf_band(as_of: date, mfg: date, exp: date) -> dict:
    """Where a batch at a C&F stands: blocked (< 60 days to expiry), below 60% RSL (can't be billed without the
    stockist agreeing, §7.1), early warning (below 70%, Kavita 20 Nov), or fine."""
    r, days = rsl(as_of, mfg, exp), (exp - as_of).days
    if days < C.value("BLOCK_DAYS_TO_EXPIRY"):
        band, cites = BLOCKED, ["BLOCK_DAYS_TO_EXPIRY"]
    elif r < C.value("MIN_RSL_AT_DISPATCH"):
        band, cites = BELOW_60, ["MIN_RSL_AT_DISPATCH"]
    elif r < C.value("EARLY_WARNING_RSL"):
        band, cites = WARNING, ["EARLY_WARNING_RSL"]
    else:
        band, cites = OK, []
    return {"band": band, "rsl": round(r, 4), "days_to_expiry": days, "cite": cites}


def dispatch_check(invoice_date: date, mfg: date, exp: date) -> dict:
    """§7.1 on the invoice date: under 60 days to expiry (a C&F must never dispatch it), below 60% RSL (the stockist
    may refuse it; Kavita 20 Nov: flag every one, don't block), or fine."""
    r, days = rsl(invoice_date, mfg, exp), (exp - invoice_date).days
    if days < C.value("BLOCK_DAYS_TO_EXPIRY"):
        status, cites = BLOCKED, ["BLOCK_DAYS_TO_EXPIRY", "FLAG_SHORT_DISPATCH"]
    elif r < C.value("MIN_RSL_AT_DISPATCH"):
        status, cites = BELOW_60, ["MIN_RSL_AT_DISPATCH", "FLAG_SHORT_DISPATCH"]
    else:
        status, cites = OK, ["MIN_RSL_AT_DISPATCH"]
    return {"status": status, "rsl": round(r, 4), "days_to_expiry": days, "cite": cites}


def cover(qty: float, normal_month: float) -> dict:
    """Months of stock against normal (non-scheme) monthly dispatch, and the packs above the 2-month target."""
    target = C.value("CNF_TARGET_MONTHS")
    if not normal_month:
        return {"months": None, "excess": qty if qty else 0.0, "status": "no_demand" if qty else OK,
                "cite": ["CNF_TARGET_MONTHS", "OUTWARD_FROM_SALES"]}
    months = qty / normal_month
    excess = max(0.0, qty - target * normal_month)
    return {"months": round(months, 2), "excess": excess, "status": "excess" if excess > 0 else OK,
            "cite": ["CNF_TARGET_MONTHS", "OUTWARD_FROM_SALES"]}


def return_check(excess_packs: float, eligible_packs: float, unmet_elsewhere: float, pts: float) -> dict:
    """Kavita's rule (22 Nov): return to the CDC only stock that is above 2 months, keeps >= 60% RSL after 14 days
    in transit, is wanted by another C&F (unmet orders there), and comes to at least ₹5 lakh for the SKU."""
    rule = C.value("RETURN_RULE")
    packs = max(0.0, min(excess_packs, eligible_packs, unmet_elsewhere))
    value = packs * pts
    if packs <= 0:
        why = ("nothing above 2 months" if excess_packs <= 0 else
               "no batch keeps 60% shelf life after transit" if eligible_packs <= 0 else
               "no other C&F is short of it")
        return {"status": "no", "packs": 0.0, "value": 0.0, "why": why, "cite": ["RETURN_RULE"]}
    if value < rule["min_value_per_sku"]:
        return {"status": "no", "packs": packs, "value": value, "why": "below ₹5 lakh for the SKU", "cite": ["RETURN_RULE"]}
    return {"status": "return", "packs": packs, "value": value, "why": "meets every condition",
            "cite": ["RETURN_RULE", "RETURN_TRANSIT_DAYS"]}


def after_transit(as_of: date) -> date:
    return as_of + timedelta(days=C.value("RETURN_TRANSIT_DAYS"))


def fefo_check(oldest_held: float, oldest_shipped: float, newer_shipped: float) -> dict:
    """Newer stock shipped in a month while packs of the oldest billable batch held at the previous month-end were
    left over. The out-of-order packs are the smaller of the newer packs shipped and the old packs left."""
    left = max(0.0, oldest_held - oldest_shipped)
    out_of_order = min(newer_shipped, left)
    return {"status": "breach" if out_of_order > 0 else OK, "packs": out_of_order, "left": left,
            "cite": ["FEFO_REQUIRED", "FEFO_TEST"]}


def foc_cap(foc_value: float, primary_value: float) -> dict:
    """§4.4: free goods at PTS against 3% of the quarter's primary sales at PTS."""
    cap = C.value("FOC_CAP") * primary_value
    pct = foc_value / primary_value if primary_value else 0.0
    return {"status": "over" if foc_value > cap else OK, "pct": round(pct, 4), "excess": max(0.0, foc_value - cap),
            "cite": ["FOC_CAP"]}


def stockist_cover(bought_3m: float, normal_month: float) -> dict:
    """An ESTIMATE of a stockist's closing stock in months (Arjun, 18 Nov: from purchases against his normal month).
    Assumes he held one normal month before and sold a normal month each month since:
    cover = 1 + (bought in the last 3 months - 3 x normal month) / normal month. Above 2.5: no scheme on that SKU."""
    norm = C.value("SCHEME_STOCK_NORM")
    if not normal_month:
        return {"status": "no_history", "months": None, "estimate": True, "cite": ["SCHEME_STOCK_NORM"]}
    months = 1 + (bought_3m - 3 * normal_month) / normal_month
    return {"status": "warn" if months > norm else OK, "months": round(months, 2), "estimate": True,
            "cite": ["SCHEME_STOCK_NORM"]}
