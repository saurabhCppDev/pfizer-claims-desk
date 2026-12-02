"""Claims desk graph: one claim in, a recommendation with its evidence out.

    START -> load_claim --(not found)--> END
                        --(found)--> window | invoice | quantity | repeat   (parallel, plain code)
                                         -> decide (code) -> explain (template) -> END

Every node here is plain Python. The model joins in the next slice, to read stockist emails into a claim.
"""
import operator
from functools import lru_cache
from typing import Annotated, TypedDict

import pandas as pd
from langgraph.graph import END, START, StateGraph

import config as C
from agent import data as D
from agent import obs
from agent import rules as R

CHECKS = ["window", "invoice", "quantity", "repeat"]


class ClaimState(TypedDict, total=False):
    claim_no: str
    claim: dict
    found: bool
    checks: Annotated[list[dict], operator.add]      # parallel nodes each add one check
    decision: dict
    explanation: str


def _d(ts):
    return None if ts is None or pd.isna(ts) else ts.date()


def _ev(file, row, **values):
    clean = {k: (None if isinstance(v, float) and pd.isna(v) else v) for k, v in values.items()}
    return {"file": file, "row": None if row is None else int(row), "values": clean}


def _self_ev(c, **values):
    """The claim's own row: a register line, or the email it was read from."""
    if c.get("source_file") == "claim_emails.csv":
        return {"file": "claim_emails.csv", "row": None, "id": c["source_id"], "values": values}
    return _ev("expiry_claims.csv", c["_row"], **values)


def _earlier(claim, live_only=False):
    """Earlier claims on the same stockist and batch. live_only drops rejected ones (they paid nothing).
    Three checks ask for this on every claim, so it is worked out once (read only). A claim checked with the review
    log carries the tool's own decisions on register claims (tool_decisions): the register still says Pending for
    those, so the tool's decision is the status used (TOOL_DECISIONS_COUNT)."""
    before = _earlier_rows(claim["stockist_code"], claim["batch_no"], claim["cd"], claim["claim_no"])
    decided = {k: v for k, v in (claim.get("tool_decisions") or {}).items() if k in set(before.claim_no)}
    if decided:
        before = before.assign(register_status=before.status,
                               status=[decided[n]["status"] if n in decided else s
                                       for n, s in zip(before.claim_no, before.status)])
    return before[before.status != "Rejected"] if live_only else before


@lru_cache(maxsize=20000)
def _earlier_rows(stockist_code, batch_no, cd, claim_no):
    on = D.claims_on(stockist_code, batch_no)
    return on[(on.cd < cd) | ((on.cd == cd) & (on.claim_no < claim_no))]


def _tool_note(claim, r):
    """What the tool decided on an earlier register claim the register still shows as Pending."""
    t = (claim.get("tool_decisions") or {}).get(r["claim_no"])
    if not t or r.get("register_status") == r["status"]:
        return None
    return (f"{r['claim_no']}: {t['status'].lower()} in this tool by {t.get('reviewer')} on {t.get('decided_at')}; "
            f"the register still says {r['register_status']}.")


def _logged(claim, live_only=False):
    """Earlier email claim lines on the same stockist and batch from the review log: a pasted claim never reaches
    the register, so the register alone can't see it resent. Only an email claim carries these (the email graph
    puts them on it); a register claim has none. live_only drops rejected ones."""
    rows = claim.get("earlier_email") or []
    return [r for r in rows if r["status"] != "Rejected"] if live_only else rows


def _log_ev(r):
    return {"file": "review log", "row": None, "id": r["claim_no"],
            "values": {"status": r["status"], "qty_claimed": r["qty"], "claim_date": r.get("claim_date"),
                       "decided_by": r.get("reviewer"), "decided_at": r.get("decided_at")}}


def _log_note(r, this_qty):
    same = " Same quantity: likely the same goods sent twice." if r["qty"] == this_qty else ""
    if r["status"] == "Open review":
        return f"{r['claim_no']}: an email claim still waiting for a person (opened {r.get('opened')}).{same}"
    return f"{r['claim_no']}: an email claim {r['status'].lower()} by {r.get('reviewer')} on {r.get('decided_at')}."


def inr(v):
    """Rupees with Indian digit grouping: 110162.4 -> ₹1,10,162.40."""
    whole, frac = f"{float(v):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    while len(head) > 2:
        tail, head = head[-2:] + "," + tail, head[:-2]
    return "₹" + (head + "," if head else "") + tail + "." + frac


def _invoice_predates(ref):
    yymm = ref.split("/")[2] if ref.count("/") == 3 else ""
    start = C.value("SALES_DATA_START")
    return bool(yymm) and yymm < f"{start:%y%m}"


# ---------- nodes
def load_claim(state: ClaimState) -> dict:
    if state.get("claim"):                            # a claim read from an email arrives ready-made
        return {"found": True}
    claim = D.get_claim(state["claim_no"])
    if claim is None:
        return {"found": False}
    return {"found": True, "claim": claim}


def route_found(state: ClaimState):
    return CHECKS if state.get("found") else "not_found"


def not_found(state: ClaimState) -> dict:
    return {"decision": {"outcome": "Not found", "decided_by": "-",
                         "reasons": [f"No claim {state['claim_no']} in expiry_claims.csv."], "cite": []},
            "explanation": f"Claim {state['claim_no']} is not in the claims register. Nothing was guessed."}


def window(state: ClaimState) -> dict:
    c = state["claim"]
    batch = D.get_batch(c["batch_no"])
    lines = D.invoice_lines(c["inv"]) if c["inv"] else D.invoice_lines("")
    family = R.EXPIRY_TYPES if c["claim_type"] in R.EXPIRY_TYPES else R.TRANSIT_TYPES
    earlier = _earlier(c)
    resent = earlier[(earlier.qty == c["qty"]) & earlier.claim_type.isin(family)]   # same goods sent again
    linked = [r for r in _logged(c) if r["qty"] == c["qty"] and r.get("claim_type") in family and r.get("claim_date")]
    dates = list(resent.cd) + list(D.parse_dates(pd.Series([r["claim_date"] for r in linked], dtype=object)).dropna())
    original = _d(min(dates)) if dates else None
    check = R.window_check(
        claim_type=c["claim_type"], claim_date=_d(c["cd"]), expiry=_d(batch["exp"]) if batch else None,
        invoice_date=_d(lines.date.min()) if not lines.empty else None, original_claim_date=original,
        invoice_predates_data=_invoice_predates(c["inv"]), has_invoice_ref=bool(c["inv"]),
        long_transit=D.stockist_state(c["stockist_code"]) in C.LONG_TRANSIT_STATES)
    ev = [_self_ev(c, claim_no=c["claim_no"], claim_date=c["claim_date"], claim_type=c["claim_type"],
                   expiry_as_claimed=c["expiry_date_as_claimed"])]
    if batch:
        ev.append(_ev("batch_master.csv", batch["_row"], batch_no=batch["batch_no"], sku_code=batch["sku_code"],
                      mfg_date=batch["mfg_date"], expiry_date=batch["expiry_date"]))
    if c["claim_type"] in R.TRANSIT_TYPES and not lines.empty:
        first = lines.sort_values("date").iloc[0]
        ev.append(_ev("primary_sales.csv", first["_row"], invoice_no=first["invoice_no"], invoice_date=first["invoice_date"]))
    ev += [_log_ev(r) for r in linked]
    return {"checks": [check | {"evidence": ev}]}


def invoice(state: ClaimState) -> dict:
    c = state["claim"]
    lines = D.invoice_lines(c["inv"]) if c["inv"] else D.invoice_lines("")
    to_stockist = lines[lines.stockist_code == c["stockist_code"]]
    with_batch = to_stockist[to_stockist.batch_no == c["batch_no"]]
    supplied = D.supplied_lines(c["stockist_code"], c["batch_no"])
    check = R.invoice_check(
        ref=c["inv"], predates_data=_invoice_predates(c["inv"]), invoice_found=not lines.empty,
        stockist_on_invoice=not to_stockist.empty, batch_on_invoice=not with_batch.empty,
        batch_invoiced_to_stockist=not supplied.empty)
    show = with_batch if not with_batch.empty else (lines if not lines.empty else supplied)
    ev = [_self_ev(c, claim_no=c["claim_no"], original_invoice_ref=c["original_invoice_ref"], remarks=c["remarks"])]
    ev += [_ev("primary_sales.csv", r["_row"], invoice_no=r["invoice_no"], invoice_date=r["invoice_date"],
               stockist_code=r["stockist_code"], sku_code=r["sku_code"], batch_no=r["batch_no"],
               invoiced_qty=r["invoiced_qty"], free_qty=r["free_qty"]) for _, r in show.head(5).iterrows()]
    return {"checks": [check | {"evidence": ev}]}


def quantity(state: ClaimState) -> dict:
    c = state["claim"]
    supplied = D.supplied_lines(c["stockist_code"], c["batch_no"])
    earlier = _earlier(c, live_only=True)
    batch = D.get_batch(c["batch_no"])
    predates = batch is None or (batch["mfg"].date() < C.value("SALES_DATA_START"))
    logged = _logged(c, live_only=True)
    check = R.quantity_check(this_qty=c["qty"], claimed_before=float(earlier.qty.sum()) + sum(r["qty"] for r in logged),
                             supplied=float(supplied.supplied.sum()) if not supplied.empty else None,
                             batch_predates_sales=predates)
    ev = [_ev("primary_sales.csv", r["_row"], invoice_no=r["invoice_no"], invoice_date=r["invoice_date"],
              invoiced_qty=r["invoiced_qty"], free_qty=r["free_qty"]) for _, r in supplied.iterrows()]
    ev += [_ev("expiry_claims.csv", r["_row"], claim_no=r["claim_no"], claim_date=r["claim_date"], qty_claimed=r["qty"],
               status=r["status"], **_register_status(r)) for _, r in earlier.iterrows()]
    ev += [_log_ev(r) for r in logged]
    return {"checks": [check | {"evidence": ev}]}


def _unverified(c):
    """A register claim not yet credited whose remark is blank: the C&F hasn't recorded its verification
    (Schedule 2 §2.6 step 4)."""
    from agent.cnf_claims import remark_kind
    return c.get("_row") is not None and c.get("status") != "Credited" and remark_kind(c.get("remarks")) == "none"


def _register_status(r):
    """The register's own status, shown next to the tool's decision when the two differ."""
    s = r.get("register_status")
    return {"status_in_register": s} if isinstance(s, str) and s != r["status"] else {}


def repeat(state: ClaimState) -> dict:
    c = state["claim"]
    earlier = _earlier(c)
    rows = [{"claim_no": r["claim_no"], "status": r["status"], "qty": r["qty"], "credit_note_no": r["credit_note_no"],
             "note": _tool_note(c, r)} for _, r in earlier.iterrows()]
    rows += [{"claim_no": r["claim_no"], "status": r["status"], "qty": r["qty"], "credit_note_no": None,
              "note": _log_note(r, c["qty"])} for r in _logged(c)]
    check = R.repeat_check(rows, this_qty=c["qty"])
    ev = [_ev("expiry_claims.csv", r["_row"], claim_no=r["claim_no"], claim_date=r["claim_date"], qty_claimed=r["qty"],
              status=r["status"], credit_note_no=r["credit_note_no"], credit_value_inr=r["credit_value_inr"],
              **_register_status(r))
          for _, r in earlier.iterrows()]
    ev += [_log_ev(r) for r in _logged(c)]
    return {"checks": [check | {"evidence": ev}]}


def decide(state: ClaimState) -> dict:
    order = {name: i for i, name in enumerate(CHECKS)}
    checks = sorted(state["checks"], key=lambda ch: order[ch["check"]])
    d = R.decide(checks)
    c = state["claim"]
    if d["outcome"] == "Approve" and _unverified(c):              # only the verified claim is credited (§2.6)
        d["decided_by"] = "Commercial Finance, once the C&F's verification is recorded"
        d["cite"] = d["cite"] + ["VERIFIED_BEFORE_CREDIT"]
    d["cite"] = [C.cite(x) for x in d["cite"]]
    d["money"] = {"claim_value_inr": c["claim_value"], "claim_value_filled": bool(c["claim_value_filled"]),
                  "status_in_register": c["status"], "credit_value_inr": c["credit_value"],
                  "credit_note_no": c["credit_note_no"] or None}
    if c["status"] == "Credited" and d["outcome"] != "Approve":
        d["money"]["note"] = (f"Already credited {inr(c['credit_value'])}. If a person confirms, reverse it against "
                              "the stockist's outstanding balance (§3.3).")
    return {"decision": d}


def explain(state: ClaimState) -> dict:
    d, c = state["decision"], state["claim"]
    lines = [f"{d['outcome']} for claim {c['claim_no']} ({c['claim_type']}, {c['qty']:,.0f} packs of {c['sku_code']}, "
             f"batch {c['batch_no']}, stockist {c['stockist_code']})."]
    lines += [f"- {r}" for r in d["reasons"]]
    lines.append(f"Decided by: {d['decided_by']}.")
    return {"explanation": "\n".join(lines)}


def build():
    g = StateGraph(ClaimState)
    g.add_node("load_claim", obs.traced("claims", "load_claim", load_claim))
    g.add_node("not_found", obs.traced("claims", "not_found", not_found))
    for name, fn in [("window", window), ("invoice", invoice), ("quantity", quantity), ("repeat", repeat)]:
        g.add_node(name, obs.traced("claims", name, fn))
    g.add_node("decide", obs.traced("claims", "decide", decide))
    g.add_node("explain", obs.traced("claims", "explain", explain))
    g.add_edge(START, "load_claim")
    g.add_conditional_edges("load_claim", route_found, CHECKS + ["not_found"])
    g.add_edge(CHECKS, "decide")                      # waits for all four checks
    g.add_edge("decide", "explain")
    g.add_edge("explain", END)
    g.add_edge("not_found", END)
    return g.compile()


graph = build()


def check_claim(claim_no: str = "", claim: dict | None = None, log=None) -> dict:
    """Check a register claim by number, or a claim already built (from an email). log (True: the running review
    log; or a review graph) adds what the tool already decided on this stockist and batch, as on a claim's own page
    and in its review (TOOL_DECISIONS_COUNT). The queue, the saved results and the check set leave it out, so their
    worked-out verdicts don't change with each decision."""
    if log and claim is None:
        claim = D.get_claim(claim_no)
        if claim is not None:
            from agent import review
            from agent.email_graph import logged_before
            logged = review.logged_for(claim["stockist_code"], None if log is True else log)
            claim = claim | {"earlier_email": logged_before(claim, logged["email"]), "tool_decisions": logged["register"]}
    start = {"claim_no": claim["claim_no"], "claim": claim} if claim else {"claim_no": claim_no}
    out = graph.invoke(start | {"checks": []}, obs.run_config("claim_check", claim_no=start["claim_no"]))
    c = out.get("claim") or {}
    claim = {k: c.get(k) for k in ["claim_no", "claim_date", "stockist_code", "cnf_code", "sku_code", "batch_no",
                                   "qty", "claim_value", "claim_type", "original_invoice_ref", "status",
                                   "credit_note_no", "credit_value", "remarks"]} if c else None
    if claim:
        claim = {k: (None if isinstance(v, float) and pd.isna(v) else v) for k, v in claim.items()}
        claim["row"] = None if c.get("_row") is None else int(c["_row"])
        claim["claim_date"] = c["cd"].strftime("%d-%m-%Y")      # raw value stays in the evidence rows
        claim["age"] = D.claim_age(c) if c.get("_row") is not None else None   # register claims only
        if c.get("_row") is not None:                            # the C&F's verification note (Schedule 2 §2.6 step 4)
            from agent.cnf_claims import remark_kind
            k = remark_kind(c.get("remarks"))
            claim["remark_kind"] = {"kind": k, "label": C.REMARK_KINDS[k]}
    order = {name: i for i, name in enumerate(CHECKS)}
    checks = sorted(out.get("checks", []), key=lambda ch: order[ch["check"]])
    return {"claim": claim, "decision": out["decision"], "checks": checks,
            "explanation": out["explanation"], "model_calls": 0}
