"""Email graph: one stockist email in, checked claim lines and a draft reply out.

    START -> read (model, structured output, cached, retried once)
          -> verify (code: sender, flags, each line checked against the email and our data)
          -> route by kind:
               claim with lines   --Send per line--> check_line (claims graph as a subgraph) -> reply
               claim, no details  -> no_details -> reply
               status question    -> status (register lookup) -> reply
               anything else      -> other (route to an owner) -> reply
          -> END

Inbox mode: a second graph sends every email in claim_emails.csv through this graph in parallel (Send) and
totals what it would have caught.
"""
import operator
from datetime import date, datetime
from typing import Annotated, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy, Send

import config as C
from agent import data as D
from agent import email_reader as E
from agent import obs
from agent import rules as R
from agent.graph import check_claim, inr

OWNERS = {
    "transit_or_damage_complaint": "the Regional Distribution Manager for the stockist's C&F (transport)",
    "price_or_mrp_question": "Commercial Operations / Regulatory (policy §6, price revisions)",
    "scheme_question": "the stockist's RSM (Sales, Arjun Sethi's team)",
    "other": "Commercial Finance to triage",
}


class EmailState(TypedDict, total=False):
    email: dict
    reading: dict
    meta: dict
    stockist_code: str | None
    email_checks: list[dict]
    lines: list[dict]
    results: Annotated[list[dict], operator.add]        # one per claim line, from parallel check_line runs
    answer: dict
    reply: str


def read(state: EmailState, config: RunnableConfig) -> dict:
    llm = (config.get("configurable") or {}).get("llm")      # tests pass a fake model; None = the real one
    reading, meta = E.read_email(state["email"], llm=llm)
    return {"reading": reading, "meta": meta}


def verify(state: EmailState, config: RunnableConfig) -> dict:
    email, reading = state["email"], state["reading"]
    code, sender_check = E.sender(email, reading)
    seen: set = set()
    usable = [l for l in reading.get("lines", []) if l.get("batch_as_written") or l.get("quantity") is not None]
    lines = [E.prepare_line(i, dict(l), email, code, seen) for i, l in enumerate(usable, 1)]
    log = (config.get("configurable") or {}).get("log")     # True: the running review log; a review graph: that one
    if log and code and any(ln["claim"] for ln in lines):
        from agent import review
        logged = review.logged_for(code, None if log is True else log)
        for ln in lines:
            if ln["claim"]:
                ln["claim"]["earlier_email"] = logged_before(ln["claim"], logged["email"])
                ln["claim"]["tool_decisions"] = logged["register"]
    return {"stockist_code": code, "email_checks": [sender_check] + E.email_flags(reading), "lines": lines}


def _when(x: dict) -> tuple:
    """When a logged email line was claimed and entered the log. Older records carry only the minute."""
    stamp = x.get("opened") or x.get("decided_at") or ""
    try:
        t = datetime.strptime(stamp, "%d-%m-%Y %H:%M")
    except ValueError:
        t = None
    day = D.parse_dates(D.pd.Series([x.get("claim_date") or ""])).iloc[0]
    day = day.date() if not D.pd.isna(day) else (t.date() if t else date.min)
    return day, x.get("logged") or (t.timestamp() if t else 0.0), x["ref"]


def logged_before(claim: dict, logged: list[dict]) -> list[dict]:
    """Email claim lines in the review log on the same stockist and batch that came before this one: an earlier
    claim date, or the same date and logged first (a line not yet in the log comes after all of them). The line
    itself is left out, so the same email pasted twice opens the same review and is never its own repeat."""
    mine = next((x for x in logged if x["ref"] == claim["claim_no"]), None)
    me = _when(mine) if mine else (claim["cd"].date(), float("inf"), claim["claim_no"])
    status = {"Approve": "Approved", "Reject": "Rejected"}
    return [{"claim_no": x["ref"], "status": status.get(x.get("decision"), x.get("decision"))
             if x["state"] == "decided" else "Open review", "qty": float(x.get("qty") or 0),
             "claim_date": x.get("claim_date"), "claim_type": x.get("claim_type"), "reviewer": x.get("reviewer"),
             "decided_at": x.get("decided_at"), "opened": x.get("opened")}
            for x in sorted(logged, key=_when)
            if x["ref"] != claim["claim_no"] and x.get("batch_no") == claim["batch_no"] and _when(x) < me]


def route(state: EmailState):
    kind = state["reading"]["kind"]
    if kind == "claim":
        if not state["lines"]:
            # no line with a batch or a quantity: a vague return request, or a question the model mislabelled
            return "no_details" if not state["reading"].get("lines") else "other"
        resend = bool(state["reading"].get("says_resend"))
        return [Send("check_line", {"line": ln, "email_checks": state["email_checks"], "says_resend": resend})
                for ln in state["lines"]]
    return "status" if kind == "claim_status_query" else "other"


def check_line(payload: dict) -> dict:
    """Runs one claim line through the claims graph (a subgraph), then folds in what reading the email found."""
    ln, email_checks = payload["line"], payload["email_checks"]
    pre = [c for c in email_checks + ln["pre_checks"] if c]
    if ln["claim"] is None:
        decision = R.decide(pre or [R._check("reading", R.PERSON, "Not enough in the email to check this line.", [])])
        decision["cite"] = [C.cite(x) for x in decision["cite"]]
        return {"results": [{"line_no": ln["line_no"], "as_written": ln["as_written"], "claim": None,
                             "checks": pre, "decision": decision}]}
    res = check_claim(claim=ln["claim"])
    checks = [c | ({"notes": c["notes"] + ["Provisional: the window counts from when the goods reach the C&F; "
                                             "this used the email's date."],
                   "cite": c["cite"] + [C.cite("EMAIL_DATE_IS_PROVISIONAL")]} if c["check"] == "window" else {})
              for c in res["checks"]]
    assumed = ln.get("assumed") or {}
    depends = {"window", "invoice", "quantity", "repeat"} if assumed.get("batch") else {"quantity"} if assumed.get("quantity") else set()
    what = f"batch {assumed['batch']}" if assumed.get("batch") else "the quantity as written"
    checks = [c | ({"status": R.PERSON, "detail": f"If it is {what}: {c['detail']}"}
                   if c["status"] == R.FAIL and c["check"] in depends else {}) for c in checks]
    if payload.get("says_resend") and all(c["status"] == R.PASS for c in checks if c["check"] == "repeat"):
        checks.append(R._check("resend", R.PERSON, "The stockist says this is a resend, but no earlier claim on this "
                               "stockist and batch is in the register. A person checks the C&F's log before crediting.",
                               ["QTY_IS_CUMULATIVE", "EARLIER_CLAIM_NEEDS_PERSON"]))
    decision = R.decide(pre + checks)
    decision["cite"] = [C.cite(x) for x in decision["cite"]]
    return {"results": [{"line_no": ln["line_no"], "as_written": ln["as_written"], "claim": res["claim"],
                         "checks": pre + checks, "decision": decision, "assumed": assumed}]}


def no_details(state: EmailState) -> dict:
    return {"answer": {"type": "needs_details", "text": "The stockist wants to return stock but gives no product, batch, "
                       "quantity or invoice. Ask for them before anything is logged."}}


def status(state: EmailState) -> dict:
    found, nums = [], state["reading"].get("claim_numbers_mentioned") or []
    for n in nums:
        c = D.get_claim(n)
        if c is None:
            found.append({"claim_no": n.upper(), "status": "Not found in the claims register", "row": None})
        else:
            days = (D.parse_dates(D.pd.Series([state["email"].get("received_date", "")])).iloc[0] - c["cd"]).days
            found.append({"claim_no": c["claim_no"], "status": c["status"], "claim_date": c["claim_date"],
                          "credit_note_no": c["credit_note_no"] or None, "credit_value": c["credit_value"],
                          "days_since_claim": days, "row": int(c["_row"])})
    if not nums and state.get("stockist_code"):
        for ln in state["reading"].get("lines", []):
            b = (ln.get("batch_as_written") or "").upper()
            for _, c in D.claims_on(state["stockist_code"], b).iterrows():
                found.append({"claim_no": c.claim_no, "status": c.status, "claim_date": c.claim_date,
                              "credit_note_no": c.credit_note_no or None, "credit_value": c.credit_value, "row": int(c._row)})
    return {"answer": {"type": "status", "claims": found}}


def other(state: EmailState) -> dict:
    kind = state["reading"]["kind"]
    return {"answer": {"type": "route", "topic": kind.replace("_", " "), "owner": OWNERS.get(kind, OWNERS["other"])}}


def _n(v):
    return "?" if v is None else f"{v:g}" if isinstance(v, float) else str(v)


def _asks(r: dict) -> list[str]:
    """What to ask the stockist for. Internal reasoning stays internal."""
    w, asks = r["as_written"], []
    for c in r["checks"]:
        if c["status"] not in (R.PERSON, R.ESCALATE):
            continue
        if c["check"] == "batch":
            asks.append(f"please re-check the batch number: we could not find '{w['batch_as_written']}'" if w.get("batch_as_written")
                        else "please send the batch number printed on the pack")
        elif c["check"] == "units":
            asks.append("please confirm the quantity in packs (strips, bottles or tubes)")
        elif c["check"] == "invoice" and not w.get("invoice_as_written"):
            asks.append("please send the Pfizer invoice number this stock was supplied on")
        elif c["check"] == "product":
            asks.append("please confirm the product name and strength")
        elif c["check"] == "repeat":
            asks.append("we already have a claim from you on this batch, so we are checking the two together")
    return list(dict.fromkeys(asks))


def reply(state: EmailState) -> dict:
    """A draft for Commercial Finance to edit and send. Plain template: no model call."""
    e, results, ans = state["email"], sorted(state.get("results", []), key=lambda r: r["line_no"]), state.get("answer")
    out = [f"DRAFT reply to {e.get('from_name', 'the stockist')} (Commercial Finance sends it):", "", "Dear Sir/Madam,", ""]
    if ans and ans["type"] == "status":
        for c in ans["claims"]:
            line = f"Claim {c['claim_no']}: {c['status']}"
            if c.get("credit_note_no"):
                line += f", credit note {c['credit_note_no']} for {inr(c['credit_value'])}"
            out.append(line + ".")
    elif ans and ans["type"] == "route":
        out.append(f"Thank you. We have passed your message to {ans['owner']}.")
    elif ans and ans["type"] == "needs_details":
        out.append("To process a return we need, for each product: the product name, batch number, expiry, quantity in "
                   "strips/bottles, and the Pfizer invoice number it was supplied on.")
    out += line_replies(results)
    out += ["", "Regards,", "Commercial Finance"]
    return {"reply": "\n".join(out)}


def line_replies(results: list[dict]) -> list[str]:
    """One sentence per checked claim line, for the stockist. Internal reasoning stays internal."""
    out = []
    for r in results:
        w = r["as_written"]
        name = w.get("product_as_written") or "the product"
        what = f"{name}, batch {w.get('batch_as_written') or '(not given)'}, {_n(w.get('quantity'))} {w.get('unit_as_written') or ''}".strip()
        o = r["decision"]["outcome"]
        if o == "Approve":
            out.append(f"- {what}: in order. It will be credited once the goods reach the C&F and are verified.")
        elif o == "Recommend reject":
            out.append(f"- {what}: cannot be accepted under our returns policy: {r['decision']['reasons'][0]}")
        else:
            asks = _asks(r)
            out.append(f"- {what}: " + ("; ".join(asks).capitalize() + "." if asks else "we are checking this and will contact you."))
    return out


def build():
    g = StateGraph(EmailState)
    g.add_node("read", obs.traced("email", "read", read), retry_policy=RetryPolicy(max_attempts=2))
    g.add_node("verify", obs.traced("email", "verify", verify))
    g.add_node("check_line", obs.traced("email", "check_line", check_line))
    for name, fn in [("no_details", no_details), ("status", status), ("other", other), ("reply", reply)]:
        g.add_node(name, obs.traced("email", name, fn))
    g.add_edge(START, "read")
    g.add_edge("read", "verify")
    g.add_conditional_edges("verify", route, ["check_line", "no_details", "status", "other"])
    for n in ["check_line", "no_details", "status", "other"]:
        g.add_edge(n, "reply")
    g.add_edge("reply", END)
    return g.compile()


email_graph = build()


def summarise(out: dict) -> dict:
    results = sorted(out.get("results", []), key=lambda r: r["line_no"])
    return {"email": {k: out["email"].get(k) for k in ("email_id", "received_date", "from_name", "subject", "body")},
            "kind": out["reading"]["kind"], "meta": out["meta"], "email_checks": out["email_checks"],
            "lines": results, "answer": out.get("answer"), "reply": out["reply"]}


def check_email(email: dict, llm=None, log=None) -> dict:
    """log: None leaves the review log out (the mailbox run, the saved results, the check set, so they don't change
    with each decision); True compares each line with email lines in the running log; a review graph, with that one's."""
    cfg = obs.run_config("email_check", configurable={"llm": llm, "log": log}, email_id=email.get("email_id"))
    return summarise(email_graph.invoke({"email": email}, config=cfg))


# ---------- inbox mode: every email in parallel
class InboxState(TypedDict, total=False):
    emails: list[dict]
    done: Annotated[list[dict], operator.add]
    totals: dict


def fan_out(state: InboxState):
    return [Send("one_email", {"email": e}) for e in state["emails"]]


def one_email(payload: dict, config: RunnableConfig) -> dict:
    llm = (config.get("configurable") or {}).get("llm")
    try:
        return {"done": [check_email(payload["email"], llm=llm)]}
    except Exception as err:                         # one bad email must not stop the inbox
        return {"done": [{"email": {"email_id": payload["email"].get("email_id")}, "error": str(err)}]}


def totals(state: InboxState) -> dict:
    t = {"emails": len(state["done"]), "model_calls": 0, "cached": 0, "errors": 0, "by_kind": {}, "lines": {}, "rupees": {}}
    for r in state["done"]:
        if "error" in r:
            t["errors"] += 1
            continue
        t["model_calls"] += r["meta"]["model_calls"]
        t["cached"] += int(r["meta"]["cached"])
        t["by_kind"][r["kind"]] = t["by_kind"].get(r["kind"], 0) + 1
        for ln in r["lines"]:
            o = ln["decision"]["outcome"]
            t["lines"][o] = t["lines"].get(o, 0) + 1
            if ln.get("claim"):
                t["rupees"][o] = round(t["rupees"].get(o, 0) + (ln["claim"]["claim_value"] or 0), 2)
    return {"totals": t}


def build_inbox():
    g = StateGraph(InboxState)
    g.add_node("one_email", obs.traced("inbox", "one_email", one_email))
    g.add_node("totals", obs.traced("inbox", "totals", totals))
    g.add_conditional_edges(START, fan_out, ["one_email"])
    g.add_edge("one_email", "totals")
    g.add_edge("totals", END)
    return g.compile()


inbox_graph = build_inbox()


def run_inbox(llm=None, max_concurrency: int = 4) -> dict:
    emails = D.emails().drop(columns=["received"]).to_dict("records")
    cfg = obs.run_config("inbox_run", configurable={"llm": llm}, emails=len(emails)) | {"max_concurrency": max_concurrency}
    out = inbox_graph.invoke({"emails": emails}, config=cfg)
    done = sorted(out["done"], key=lambda r: r["email"].get("email_id") or "")
    return {"totals": out["totals"], "emails": done}
