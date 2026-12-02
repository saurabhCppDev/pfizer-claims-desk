"""Human review: a named person decides every claim the rules don't pass straight through, and every stock action
the network review proposes (an early-warning batch, a return to the CDC, an oldest-batch pick at Hooghly).

    START -> triage --(rules say Approve, nothing for a person)--> record -> END
                    --(otherwise, or reopened)--> human (interrupt: wait for a reviewer)
                                       -> validate --(missing reason / hold / ask stockist)--> human
                                                   --(approve / reject)--> record -> END

A decision made by mistake is reopened, never erased: reopen() moves it to the reopened log with who reopened it,
when and why, and runs the thread again from triage, which then always sends it to a person.

Why a checkpointer: the pause can last days, and the answer comes in a later request, maybe on another server.
The graph's state is saved by thread (one thread per claim), so the review resumes exactly where it stopped.
It is saved when a run stops (at the pause or at the end), not after every step (durability="exit"): a run takes
milliseconds, and each save is a round trip to the database.
Why a Store: decisions must outlive the thread. They are kept under ("audit",); the open queue under ("pending",).
Nothing here writes to SAP: a decision tells Commercial Finance what to do there.
"""
import operator
import os
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.store.base import BaseStore
from langgraph.types import Command, interrupt

import config as C
from agent import data as D
from agent import obs
from agent import rules as R
from agent.graph import inr

DECISIONS = {"approve": "Approve", "reject": "Reject", "hold": "Hold", "ask_stockist": "Ask the stockist"}
FINAL = {"approve", "reject"}
# Stock actions (Kavita 20-22 Nov; Hooghly 20 Nov). "hold" keeps the item open, like a claim on hold.
STOCK_DECISIONS = {
    "early_warning": {"sell_first": "Sell first", "return": "Return to the CDC", "reallocate": "Reallocate", "hold": "Hold"},
    "return": {"approve": "Approve the return", "reject": "Don't return", "hold": "Hold"},
    "pick": {"picked": "Picked first", "cannot": "Could not pick it", "hold": "Hold"},
}
NEEDS_REASON = {"cannot", "hold", "ask_stockist"}
MIN_REASON = 10
DB = Path(os.getenv("REVIEW_DB", Path(__file__).resolve().parent.parent / "store" / "reviews.sqlite"))
_LOCK = threading.RLock()


class ReviewState(TypedDict, total=False):
    thread_id: str
    package: dict                                   # the claim, the tool's recommendation, every check
    answer: dict                                    # what the reviewer sent
    error: str | None
    history: Annotated[list[dict], operator.add]    # holds, questions to the stockist and reopenings, oldest first
    record: dict | None
    reopened: dict | None                           # the latest reopening: who, when, why
    logged: float | None                            # when the item first entered the log (kept through a reopening)


def _now():
    return datetime.now().strftime("%d-%m-%Y %H:%M")


def _kind(p: dict) -> str:
    return p.get("kind", "claim")


def _allowed(p: dict) -> dict:
    return STOCK_DECISIONS.get(_kind(p), DECISIONS)


def _ns(p: dict, name: str) -> tuple:
    """Claims use ("audit",) and ("pending",); stock actions keep their own log, ("stock_audit",) and ("stock_pending",)."""
    return (f"stock_{name}",) if _kind(p) in STOCK_DECISIONS else (name,)


def _summary(state: ReviewState) -> dict:
    p = state["package"]
    if _kind(p) in STOCK_DECISIONS:
        i = p["item"]
        return {"thread_id": state["thread_id"], "ref": p["ref"], "source": "stock", "kind": _kind(p),
                "cnf_code": i.get("cnf_code"), "sku_code": i.get("sku_code"), "batch_no": i.get("batch_no"),
                "qty": i.get("qty"), "value": i.get("value"), "recommendation": p["decision"]["outcome"], "opened": _now()}
    c = p.get("claim") or {}
    return {"thread_id": state["thread_id"], "ref": p["ref"], "source": p["source"], "stockist_code": c.get("stockist_code"),
            "sku_code": c.get("sku_code"), "batch_no": c.get("batch_no"), "qty": c.get("qty"),
            "claim_date": c.get("claim_date"), "claim_type": c.get("claim_type"),
            "claim_value": c.get("claim_value"), "recommendation": p["decision"]["outcome"], "opened": _now()}


# ---------- nodes
def triage(state: ReviewState, *, store: BaseStore) -> Command:
    p = state["package"]
    logged = state.get("logged") or time.time()     # orders email claims on one batch (email_lines_logged)
    needs_person = (bool(state.get("reopened")) or _kind(p) in STOCK_DECISIONS or bool(_verification_needed(p))
                    or any(c["status"] != R.PASS for c in p.get("checks", [])))
    if p["decision"]["outcome"] == "Approve" and not needs_person:
        auto = {"decision": "approve", "reviewer": "Rules (straight through)",
                "reason": "Every check passed; no value limit applies (Neha Bansal, 20 Nov)."}
        obs.log("review_auto_approved", thread_id=state["thread_id"])
        return Command(goto="record", update={"answer": auto, "logged": logged})
    store.put(_ns(p, "pending"), state["thread_id"], _summary(state) | {"logged": logged})
    obs.log("review_opened", thread_id=state["thread_id"], recommendation=p["decision"]["outcome"])
    return Command(goto="human", update={"logged": logged})


def _no_invoice(p: dict) -> bool:
    """A claim without an invoice reference: its checks cite the rule that sends it to Finance."""
    return _kind(p) not in STOCK_DECISIONS and any(
        ct.get("rule") == "NO_INVOICE_TO_FINANCE" for ch in p.get("checks", []) for ct in ch.get("cite", []))


def _written_approval_needed(p: dict) -> dict | None:
    """Approving a claim without an invoice needs the Area Manager's written approval, naming the claim number
    (§5.4; Neha Bansal, 20 Nov). A claim read from an email has no register number yet, so its note names none.
    Approving a return to the CDC needs the Head of Supply Chain's (Schedule 2 §2.5), unless she decides it here."""
    if _kind(p) == "return":
        head = C.value("RETURN_NEEDS_HEAD_SC")
        return {"by": "Head of Supply Chain", "unless": head, "claim_no": None, "clause": "Schedule 2 §2.5"}
    if not _no_invoice(p):
        return None
    return {"by": "Area Manager", "claim_no": p["ref"] if p["source"] == "register" else None, "clause": "§5.4"}


def _verification_needed(p: dict) -> dict | None:
    """A register claim the C&F hasn't verified (a blank remark): only the verified claim goes to Commercial Finance
    for the credit note (Schedule 2 §2.6 steps 4-5). An email claim's approval already says to credit it once the
    C&F verifies the goods; a claim already credited raises nothing."""
    c = p.get("claim") or {}
    if _kind(p) in STOCK_DECISIONS or p.get("source") != "register" or c.get("status") == "Credited":
        return None
    if (c.get("remark_kind") or {}).get("kind", "none") != "none":
        return None
    return {"claim_no": p["ref"], "clause": "Schedule 2 §2.6 steps 4-5"}


def _confirmations_needed(p: dict) -> list[dict]:
    """What the tool assumed on an email line, and the value the checks used, which the person's note must name."""
    if p.get("source") != "email" or not p.get("claim"):
        return []
    c, a, out = p["claim"], p.get("assumed") or {}, []
    if any(ch["check"] == "sender" and ch["status"] != R.PASS for ch in p.get("checks", [])):
        out.append({"what": "who sent it", "name": c["stockist_code"]})
    if a.get("batch"):
        out.append({"what": "the batch, worked out from our invoices", "name": a["batch"]})
    if a.get("quantity"):
        out.append({"what": "the packs, from a unit the email leaves unclear", "name": f"{float(c['qty']):g}"})
    return out


def _names(note: str, value: str) -> bool:
    squash = lambda s: str(s).upper().replace("-", "").replace(" ", "").replace(",", "")
    return squash(value) in squash(note)


def _approval_missing(p: dict, a: dict, who: str) -> str | None:
    """Why an approval can't be recorded yet, or None. Each condition is one the documents put on the approval."""
    if p.get("source") == "email" and not p.get("claim"):
        return ("Nothing on this line could be checked (no batch, product, stockist or quantity the tool could use). "
                "Ask the stockist, or reject it.")
    need = _written_approval_needed(p)
    if need and not (need.get("unless") and _names(who, need["unless"])):
        note = (a.get("written_approval") or "").strip()
        if need["by"] == "Head of Supply Chain" and len(note) < MIN_REASON:
            return (f"A return to the CDC needs the approval of the Head of Supply Chain ({need['unless']}, Schedule 2 "
                    "§2.5). She can approve it here herself; otherwise record her written approval: when, and where "
                    "it is kept.")
        if len(note) < MIN_REASON:
            return ("This claim has no invoice reference. To approve it, record the Area Manager's written "
                    "approval: who gave it, when, and where it is kept (§5.4; Neha Bansal, 20 Nov). A phone "
                    "approval doesn't count.")
        if need["claim_no"] and not _names(note, need["claim_no"]):
            return (f"The Area Manager's written approval must name claim {need['claim_no']}. One that doesn't name "
                    "the claim isn't enough (Neha Bansal, 20 Nov).")
    if _verification_needed(p) and len((a.get("cnf_verification") or "").strip()) < MIN_REASON:
        return ("The C&F hasn't recorded its verification of this claim (the remark is blank), and only a verified "
                "claim goes to Commercial Finance for the credit note (Schedule 2 §2.6 steps 4-5). Record the C&F's "
                "result: who checked, when, and the packs found.")
    confirm = _confirmations_needed(p)
    if confirm:
        note = (a.get("confirmed") or "").strip()
        missing = [c for c in confirm if not _names(note, c["name"])]
        if len(note) < MIN_REASON or missing:
            items = "; ".join(f"{c['what']} ({c['name']})" for c in (missing or confirm))
            return (f"The tool assumed something on this line. To approve it, record what you confirmed, naming the "
                    f"value the checks used: {items}.")
    return None


def human(state: ReviewState) -> dict:
    """Pause here until a reviewer answers. On resume this node runs again from the top, so it does
    nothing before interrupt() (no model call, no write)."""
    p = state["package"]
    answer = interrupt({"thread_id": state["thread_id"], "recommendation": p["decision"],
                        "error": state.get("error"), "history": state.get("history", []),
                        "allowed": _allowed(p),
                        "needs_written_approval": _written_approval_needed(p),
                        "needs_verification": _verification_needed(p),
                        "needs_confirmation": _confirmations_needed(p) or None})
    return {"answer": answer}


def validate(state: ReviewState) -> Command:
    a, rec = state.get("answer") or {}, state["package"]["decision"]["outcome"]
    decision, reason, who = a.get("decision"), (a.get("reason") or "").strip(), (a.get("reviewer") or "").strip()
    allowed, stock = _allowed(state["package"]), _kind(state["package"]) in STOCK_DECISIONS

    def again(msg):
        obs.log("decision_refused", level="warning", thread_id=state["thread_id"], decision=decision, why=msg)
        return Command(goto="human", update={"error": msg})

    if decision not in allowed:
        return again(f"Choose one of: {', '.join(allowed)}.")
    if not who:
        return again("Say who is deciding: every decision carries a name.")
    if stock:
        override = decision != "hold" and allowed[decision] != state["package"]["decision"].get("suggested")
        final = set(allowed) - {"hold"}
    else:
        override = (rec == "Recommend reject" and decision == "approve") or (rec == "Approve" and decision == "reject")
        final = FINAL
    if (override or decision not in final or decision in NEEDS_REASON) and len(reason) < MIN_REASON:
        why = "going against the tool's recommendation" if override else f"'{allowed[decision]}'"
        return again(f"A reason of at least {MIN_REASON} characters is needed for {why}.")
    missing = _approval_missing(state["package"], a, who) if decision == "approve" else None
    if missing:
        return again(missing)
    if decision not in final:                            # hold / ask the stockist: note it, keep the item open
        note = {"decision": allowed[decision], "reviewer": who, "reason": reason, "at": _now()}
        obs.log("review_note", thread_id=state["thread_id"], decision=allowed[decision], reviewer=who)
        return Command(goto="human", update={"history": [note], "error": None})
    return Command(goto="record", update={"error": None, "answer": a | {"override": override}})


def _money(package: dict, decision: str) -> dict:
    """What the decision means in rupees, and what Commercial Finance does next (outside this tool)."""
    c = package.get("claim") or {}
    value, credit, status = c.get("claim_value") or 0, c.get("credit_value") or 0, c.get("status") or ""
    if decision == "approve":
        if status == "Credited":
            return {"action": "Already credited; nothing more to do.", "approved_inr": 0}
        what = "Log the claim; credit it once the C&F verifies the goods" if package["source"] == "email" else \
            "Raise the credit note in SAP for what the C&F verified"
        return {"action": f"{what} ({inr(value)}).", "approved_inr": value}
    if status == "Credited":
        return {"action": f"Reverse {inr(credit)} against the stockist's outstanding balance (§3.3); the RSM tells "
                          "the stockist.", "to_reverse_inr": credit}
    return {"action": f"Do not raise a credit note ({inr(value)} not paid). Send the draft reply.", "blocked_inr": value}


def _short(source: str) -> str:
    """CO-POL-014 v4.2 Trade Terms... -> CO-POL-014; other sources (discussion 58, pilot design) stay whole."""
    return source.split()[0] if source[:3] in ("CO-", "SC-", "CE-") else source


NEXT_STEP = {
    "return": "The RDM raises the return request; the Head of Supply Chain approves it (Schedule 2 §2.5).",
    "approve": "Raise the return to the CDC; 10 to 14 days in transit (Schedule 2 §2.5).",
    "reallocate": "Change the next allocation for this SKU; C&Fs never send stock to each other (Schedule 2 §2.5).",
    "sell_first": "Offer this batch first to stockists in the region while it is above 60% RSL (§7.1).",
    "picked": "Confirmed: the oldest batch was picked first.",
    "cannot": "The pick list was not followed: root cause report within 7 days (Schedule 4).",
    "reject": "The stock stays at the C&F.",
}


def _stock_record(state: ReviewState) -> dict:
    p, a = state["package"], state["answer"]
    i = p["item"]
    evidence = [f"{ev['file']} rows {', '.join(map(str, ev['rows']))}" if ev.get("rows") else f"{ev['file']} row {ev.get('row')}"
                for ev in i.get("evidence", [])]
    return {"thread_id": state["thread_id"], "ref": p["ref"], "source": "stock", "kind": _kind(p), "decided_at": _now(),
            "as_of": p.get("as_of"), "cnf_code": i.get("cnf_code"), "sku_code": i.get("sku_code"),
            "batch_no": i.get("batch_no"), "qty": i.get("qty"), "value": i.get("value"),
            "recommendation": p["decision"]["outcome"], "decision": STOCK_DECISIONS[_kind(p)][a["decision"]],
            "reviewer": a["reviewer"], "reason": a.get("reason", ""), "override": bool(a.get("override")),
            "written_approval": (a.get("written_approval") or "").strip() if a["decision"] == "approve" else "",
            "history": state.get("history", []), "evidence": evidence,
            "action": ("Offer it only to a stockist who accepts short expiry (§7.1); it can't go back to the CDC."
                       if a["decision"] == "sell_first" and i.get("band") == "below_60" else NEXT_STEP.get(a["decision"], "")),
            "clauses": [f"{_short(ct['source'])} {ct['where']}" for ct in p["decision"].get("cite", [])],
            "versions": obs.versions(), "request_id": obs.REQUEST_ID.get()}


def record(state: ReviewState, *, store: BaseStore) -> dict:
    p, a = state["package"], state["answer"]
    if _kind(p) in STOCK_DECISIONS:
        rec = _stock_record(state)
        store.put(_ns(p, "audit"), state["thread_id"], rec)
        store.delete(_ns(p, "pending"), state["thread_id"])
        obs.log("stock_decision_recorded", thread_id=state["thread_id"], decision=rec["decision"], reviewer=rec["reviewer"])
        return {"record": rec}
    c = p.get("claim") or {}
    rec = {"thread_id": state["thread_id"], "ref": p["ref"], "source": p["source"], "decided_at": _now(),
           "stockist_code": c.get("stockist_code"), "sku_code": c.get("sku_code"), "batch_no": c.get("batch_no"),
           "qty": c.get("qty"), "claim_value": c.get("claim_value"), "register_status": c.get("status"),
           "claim_date": c.get("claim_date"), "claim_type": c.get("claim_type"), "logged": state.get("logged") or time.time(),
           "recommendation": p["decision"]["outcome"], "decision": DECISIONS[a["decision"]],
           "reviewer": a["reviewer"], "reason": a.get("reason", ""), "override": bool(a.get("override")),
           "written_approval": (a.get("written_approval") or "").strip() if a["decision"] == "approve" else "",
           "cnf_verification": (a.get("cnf_verification") or "").strip() if a["decision"] == "approve" else "",
           "confirmed": (a.get("confirmed") or "").strip() if a["decision"] == "approve" else "",
           "history": state.get("history", []),
           "failed_checks": [f"{ch['check']}: {ch['detail']}" for ch in p.get("checks", []) if ch["status"] != R.PASS],
           "clauses": sorted({f"{_short(ct['source'])} {ct['where']}" for ch in p.get("checks", [])
                              for ct in ch.get("cite", []) if ch["status"] != R.PASS}),
           "evidence": [f"{ev['file']} row {ev.get('row') or ev.get('id')}" for ch in p.get("checks", [])
                        for ev in ch.get("evidence", [])],
           "versions": obs.versions(), "request_id": obs.REQUEST_ID.get()} | _money(p, a["decision"])
    store.put(("audit",), state["thread_id"], rec)
    store.delete(("pending",), state["thread_id"])
    obs.log("decision_recorded", thread_id=state["thread_id"], decision=rec["decision"], override=rec["override"],
            reviewer=rec["reviewer"], **{k: rec[k] for k in ("approved_inr", "blocked_inr", "to_reverse_inr") if k in rec})
    return {"record": rec}


def build(checkpointer, store):
    g = StateGraph(ReviewState)
    g.add_node("triage", obs.traced("review", "triage", triage), destinations=("human", "record"))
    g.add_node("human", obs.traced("review", "human", human))
    g.add_node("validate", obs.traced("review", "validate", validate), destinations=("human", "record"))
    g.add_node("record", obs.traced("review", "record", record))
    g.add_edge(START, "triage")
    g.add_edge("human", "validate")
    g.add_edge("record", END)
    return g.compile(checkpointer=checkpointer, store=store)


# ---------- the running instance
# DATABASE_URL (or POSTGRES_URL) set -> Postgres, e.g. Neon added through Vercel Storage: reviews survive restarts.
# On Vercel without it -> SQLite in /tmp: works, but reviews are lost when the function restarts (health says so).
# Locally -> store/reviews.sqlite (REVIEW_DB moves it).
_GRAPH = None
BACKEND = "not started"


def _postgres_url():
    return os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL")


_RETURNED: dict[int, float] = {}       # connection -> when it last went back to the pool (wall clock)
IDLE_CHECK_SECONDS = 30


def postgres_backend(url: str):
    """Checkpointer and store on one small connection pool (Neon's pooled URL works: no prepared statements)."""
    from langgraph.checkpoint.postgres import PostgresSaver
    from langgraph.store.postgres import PostgresStore
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    def check(conn):
        """Test a connection before use only if it sat idle: Neon drops idle connections, but testing one used a
        moment ago costs a round trip to the database for nothing. Wall clock, so a frozen server counts as idle."""
        if time.time() - _RETURNED.get(id(conn), 0) > IDLE_CHECK_SECONDS:
            ConnectionPool.check_connection(conn)

    def returned(conn):
        _RETURNED[id(conn)] = time.time()

    pool = ConnectionPool(url, min_size=0, max_size=4, open=True, timeout=10, check=check, reset=returned,
                          kwargs={"autocommit": True, "prepare_threshold": None, "row_factory": dict_row})
    saver, store = PostgresSaver(pool), PostgresStore(pool)
    saver.setup()
    store.setup()
    return saver, store


def graph():
    global _GRAPH, BACKEND
    with _LOCK:
        if _GRAPH is None:
            url = _postgres_url()
            if url:
                saver, store = postgres_backend(url)
                BACKEND = "postgres"
            else:
                from langgraph.checkpoint.sqlite import SqliteSaver
                from langgraph.store.sqlite import SqliteStore
                db = Path("/tmp/reviews.sqlite") if os.getenv("VERCEL") and "REVIEW_DB" not in os.environ else DB
                db.parent.mkdir(parents=True, exist_ok=True)
                saver = SqliteSaver(sqlite3.connect(db, check_same_thread=False))
                store = SqliteStore(sqlite3.connect(db, check_same_thread=False, isolation_level=None))
                store.setup()
                BACKEND = "sqlite (temporary: lost on restart)" if str(db).startswith("/tmp") else "sqlite"
            _GRAPH = build(saver, store)
        return _GRAPH


# ---------- what the API calls
def package_for_claim(claim_no: str, g=None) -> dict | None:
    """The claim is checked against the register and against what this log (g, or the running one) already
    decided: register claims decided here, and email claim lines (TOOL_DECISIONS_COUNT)."""
    from agent.graph import check_claim
    r = check_claim(claim_no, log=g or True)
    if r["claim"] is None:
        return None
    return D.plain({"ref": r["claim"]["claim_no"], "source": "register", "claim": r["claim"],
                    "decision": r["decision"], "checks": r["checks"]})


def package_for_email_line(email: dict, line_no: int, g=None, llm=None) -> dict | None:
    """The line is checked against the register and against email lines already in this log (g, or the running one)."""
    from agent.email_graph import check_email
    r = check_email(email, llm=llm, log=g or True)
    line = next((ln for ln in r["lines"] if ln["line_no"] == line_no), None)
    if line is None:
        return None
    return D.plain({"ref": f"{email.get('email_id', 'PASTED')}/{line_no}", "source": "email", "claim": line["claim"],
                    "as_written": line["as_written"], "decision": line["decision"], "checks": line["checks"],
                    "assumed": line.get("assumed") or {}, "email": r["email"]})


def _config(thread_id):
    return {"configurable": {"thread_id": thread_id}}


def status(thread_id: str, g=None) -> dict:
    g = g or graph()
    snap = g.get_state(_config(thread_id))
    if not snap.values:
        return {"thread_id": thread_id, "state": "not_started"}
    if snap.values.get("record"):
        return {"thread_id": thread_id, "state": "decided", "record": snap.values["record"]}
    waiting = [i.value for t in snap.tasks for i in t.interrupts]
    return {"thread_id": thread_id, "state": "awaiting_review", "prompt": waiting[0] if waiting else None,
            "package": snap.values.get("package")}


def _status_after(thread_id: str, out: dict, g) -> dict:
    """Where the review stands, read from the run's own output instead of a second trip to the database."""
    if out.get("record"):
        return {"thread_id": thread_id, "state": "decided", "record": out["record"]}
    waiting = [i.value for i in out.get("__interrupt__", [])]
    if waiting:
        return {"thread_id": thread_id, "state": "awaiting_review", "prompt": waiting[0], "package": out.get("package")}
    return status(thread_id, g)


def start(package: dict, g=None) -> dict:
    """Open a review for a claim. Starting the same claim again shows where it stands; it never re-opens a decision."""
    g = g or graph()
    tid = f"{package['source']}:{package['ref']}"
    with _LOCK:
        current = status(tid, g)
        if current["state"] != "not_started":
            return current
        out = g.invoke({"thread_id": tid, "package": package},
                       obs.run_config("review_open", configurable={"thread_id": tid}, thread_id=tid), durability="exit")
        return _status_after(tid, out, g)


def decide(thread_id: str, answer: dict, g=None) -> dict:
    g = g or graph()
    with _LOCK:
        current = status(thread_id, g)
        if current["state"] != "awaiting_review":
            return current | {"error": "This claim is not waiting for a decision."}
        out = g.invoke(Command(resume=answer), obs.run_config("review_decision", configurable={"thread_id": thread_id},
                                                              thread_id=thread_id), durability="exit")
        return _status_after(thread_id, out, g)


def _undo(rec: dict) -> str:
    """What may already have happened outside the tool on the reopened decision, and how to take it back."""
    if rec.get("source") == "stock":
        return "Tell the RDM and the C&F the decision is reopened before they act on it."
    if rec["decision"] == "Approve" and rec.get("approved_inr"):
        return "If the credit note was already raised in SAP, reverse it against the stockist's outstanding balance (§3.3)."
    if rec["decision"] == "Reject":
        return "If the reply was already sent, tell the stockist the claim is being looked at again."
    return ""


def reopen(thread_id: str, reviewer: str, reason: str, g=None) -> dict:
    """Reopen a decision made by mistake. Nothing is erased: the decision moves from the audit log to the reopened
    log, with who reopened it, when and why, and the item goes back to a person, who decides it again."""
    g = g or graph()
    who, why = (reviewer or "").strip(), (reason or "").strip()
    with _LOCK:
        current = status(thread_id, g)
        if current["state"] != "decided":
            return current | {"error": "Only a decided item can be reopened."}
        if not who:
            return current | {"error": "Say who is reopening it: every change carries a name."}
        if len(why) < MIN_REASON:
            return current | {"error": f"A reason of at least {MIN_REASON} characters is needed to reopen a decision."}
        rec, at = current["record"], _now()
        stock = rec.get("source") == "stock"
        g.store.put(("stock_reopened",) if stock else ("reopened",), f"{thread_id}@{time.time():.3f}",
                    rec | {"reopened_by": who, "reopened_at": at, "reopen_reason": why, "undo": _undo(rec)})
        g.store.delete(("stock_audit",) if stock else ("audit",), thread_id)
        note = {"decision": f"Reopened (was {rec['decision']})", "reviewer": who, "reason": why, "at": at}
        out = g.invoke({"record": None, "answer": None, "error": None, "reopened": note, "history": [note]},
                       obs.run_config("review_reopen", configurable={"thread_id": thread_id}, thread_id=thread_id),
                       durability="exit")
        obs.log("decision_reopened", thread_id=thread_id, was=rec["decision"], reviewer=who)
        return _status_after(thread_id, out, g)


def reopened(g=None, stock=False) -> list[dict]:
    g = g or graph()
    return [i.value for i in g.store.search(("stock_reopened",) if stock else ("reopened",), limit=5000)]


def pending(g=None, stock=False) -> list[dict]:
    g = g or graph()
    return [i.value for i in g.store.search(("stock_pending",) if stock else ("pending",), limit=1000)]


def email_lines_logged(stockist_code: str, g=None) -> list[dict]:
    """Email claim lines (pasted or from the mailbox) already in the log for one stockist: decided, or waiting for
    a person. A reopened decision has left ("audit",) and is back in ("pending",), so it is counted once. The email
    graph compares a new email line with these, because a pasted claim never reaches the register."""
    return logged_for(stockist_code, g)["email"]


def logged_for(stockist_code: str, g=None) -> dict:
    """What this log holds for one stockist, in two reads: email claim lines (decided or open) and the register
    claims already decided here, by claim number. The register still says Pending for those, because nothing
    writes to it, so the claims graph takes the tool's decision instead (TOOL_DECISIONS_COUNT)."""
    g = g or graph()
    decided = [i.value for i in g.store.search(("audit",), filter={"stockist_code": stockist_code}, limit=1000)]
    status = {"Approve": "Approved", "Reject": "Rejected"}
    return {"email": [r | {"state": "decided"} for r in decided if r.get("source") == "email"]
                     + [i.value | {"state": "open"} for i in g.store.search(
                         ("pending",), filter={"source": "email", "stockist_code": stockist_code}, limit=1000)],
            "register": {r["ref"]: {"status": status.get(r["decision"], r["decision"]), "reviewer": r.get("reviewer"),
                                    "decided_at": r.get("decided_at")}
                         for r in decided if r.get("source") == "register" and r.get("ref")}}


def decided_refs(source: str = "register") -> set[str]:
    """Refs that already have a final decision, so a work queue can drop them. A hold or a question to the
    stockist writes no audit record, so those items stay open."""
    g = graph()
    return {i.value["ref"] for i in g.store.search(("audit",), limit=5000)
            if i.value.get("source") == source and i.value.get("ref")}


def stock_audit(g=None) -> list[dict]:
    """Every stock decision, the reopened ones included and marked as such."""
    g = g or graph()
    rows = [i.value for i in g.store.search(("stock_audit",), limit=5000)] + reopened(g, stock=True)
    return sorted(rows, key=lambda r: r["decided_at"], reverse=True)


def package_for_stock(kind: str, cnf_code: str, sku_code: str, batch_no: str = "", as_of: str | None = None) -> dict | None:
    """A stock action from the network review: an early-warning batch, a return candidate (per SKU) or a pick."""
    import config as C
    from agent import network_graph as N
    if kind not in STOCK_DECISIONS:
        return None
    net = N.run(as_of)
    rev = next((r for r in net["reviews"] if r["cnf_code"] == cnf_code), None)
    sku = next((k for k in (rev or {}).get("skus", []) if k["sku_code"] == sku_code), None)
    if sku is None:
        return None
    ret = next((x for x in net["summary"]["returns"] if x["cnf_code"] == cnf_code and x["sku_code"] == sku_code), None)
    if kind == "return":
        if not ret or ret["status"] != "return":
            return None
        item = {"cnf_code": cnf_code, "sku_code": sku_code, "batch_no": "", "qty": ret["packs"], "value": ret["value"],
                "evidence": [ev for b in sku["batches"] for ev in b["evidence"]][:6]}
        decision = {"outcome": f"Return {ret['packs']:,.0f} packs to the CDC ({inr(ret['value'])})",
                    "suggested": STOCK_DECISIONS["return"]["approve"],
                    "cite": [C.cite("RETURN_RULE"), C.cite("RETURN_TRANSIT_DAYS")]}
    else:
        b = next((x for x in sku["batches"] if x["batch_no"] == batch_no), None)
        if b is None:
            return None
        item = {"cnf_code": cnf_code, **b}
        if kind == "pick":
            if sku["pick_first"] != batch_no:
                return None
            decision = {"outcome": f"Pick {batch_no} first for {sku_code}", "suggested": STOCK_DECISIONS["pick"]["picked"],
                        "cite": [C.cite("PICK_LIST_FOR_HOOGHLY"), C.cite("FEFO_REQUIRED")]}
        else:
            if b["band"] == "ok":
                return None
            returnable = ret and ret["status"] == "return" and b["rsl_after_transit"] >= C.value("MIN_RSL_AT_DISPATCH")
            if b["band"] == "blocked":
                sug, why = "hold", "under 60 days to expiry: blocked, cannot be dispatched (§7.2)"
            elif returnable:
                sug, why = "return", "keeps 60% shelf life after transit and another C&F is short of it"
            elif b["band"] == "below_60":
                sug, why = "sell_first", "below 60%: only to a stockist who accepts short expiry (§7.1)"
            else:
                sug = "reallocate" if (sku["months"] or 0) > C.value("CNF_TARGET_MONTHS") else "sell_first"
                why = "above 2 months of cover" if sug == "reallocate" else "within 2 months of cover"
            decision = {"outcome": f"{STOCK_DECISIONS['early_warning'][sug]}: {why} (RSL {b['rsl']:.0%}, "
                                   f"{sku['months'] or 0:.1f} months of cover)",
                        "suggested": STOCK_DECISIONS["early_warning"][sug],
                        "cite": [C.cite("EARLY_WARNING_RSL"), C.cite("MIN_RSL_AT_DISPATCH"), C.cite("CNF_TARGET_MONTHS")]}
    ref = f"{kind}/{net['as_of']}/{cnf_code}/{sku_code}" + (f"/{batch_no}" if batch_no else "")
    return D.plain({"ref": ref, "source": "stock", "kind": kind, "as_of": net["as_of"], "item": item,
                    "decision": decision, "checks": []})


def audit(g=None) -> dict:
    """Every decision standing, with totals, and every decision reopened (marked; it no longer counts in the totals)."""
    g = g or graph()
    rows = sorted((i.value for i in g.store.search(("audit",), limit=5000)), key=lambda r: r["decided_at"], reverse=True)
    gone = sorted(reopened(g), key=lambda r: r["reopened_at"], reverse=True)
    t = {"decisions": len(rows), "reopened": len(gone), "overrides": sum(r["override"] for r in rows),
         "agreed_with_tool": sum((r["decision"] == "Approve") == (r["recommendation"] == "Approve") for r in rows),
         "approved_inr": round(sum(r.get("approved_inr", 0) for r in rows), 2),
         "blocked_inr": round(sum(r.get("blocked_inr", 0) for r in rows), 2),
         "to_reverse_inr": round(sum(r.get("to_reverse_inr", 0) for r in rows), 2)}
    return {"totals": t, "records": rows, "reopened": gone}
