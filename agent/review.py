"""Human review: a named person decides every claim the rules don't pass straight through.

    START -> triage --(rules say Approve, nothing for a person)--> record -> END
                    --(otherwise)--> human (interrupt: wait for a reviewer)
                                       -> validate --(missing reason / hold / ask stockist)--> human
                                                   --(approve / reject)--> record -> END

Why a checkpointer: the pause can last days, and the answer comes in a later request, maybe on another server.
The graph's state is saved by thread (one thread per claim), so the review resumes exactly where it stopped.
Why a Store: decisions must outlive the thread. They are kept under ("audit",); the open queue under ("pending",).
Nothing here writes to SAP: a decision tells Commercial Finance what to do there.
"""
import operator
import os
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.store.base import BaseStore
from langgraph.types import Command, interrupt

from agent import data as D
from agent import obs
from agent import rules as R
from agent.graph import inr

DECISIONS = {"approve": "Approve", "reject": "Reject", "hold": "Hold", "ask_stockist": "Ask the stockist"}
FINAL = {"approve", "reject"}
MIN_REASON = 10
DB = Path(os.getenv("REVIEW_DB", Path(__file__).resolve().parent.parent / "store" / "reviews.sqlite"))
_LOCK = threading.RLock()


class ReviewState(TypedDict, total=False):
    thread_id: str
    package: dict                                   # the claim, the tool's recommendation, every check
    answer: dict                                    # what the reviewer sent
    error: str | None
    history: Annotated[list[dict], operator.add]    # holds and questions to the stockist, oldest first
    record: dict


def _now():
    return datetime.now().strftime("%d-%m-%Y %H:%M")


def _summary(state: ReviewState) -> dict:
    p = state["package"]
    c = p.get("claim") or {}
    return {"thread_id": state["thread_id"], "ref": p["ref"], "source": p["source"], "stockist_code": c.get("stockist_code"),
            "sku_code": c.get("sku_code"), "batch_no": c.get("batch_no"), "qty": c.get("qty"),
            "claim_value": c.get("claim_value"), "recommendation": p["decision"]["outcome"], "opened": _now()}


# ---------- nodes
def triage(state: ReviewState, *, store: BaseStore) -> Command:
    p = state["package"]
    needs_person = any(c["status"] != R.PASS for c in p.get("checks", []))
    if p["decision"]["outcome"] == "Approve" and not needs_person:
        auto = {"decision": "approve", "reviewer": "Rules (straight through)",
                "reason": "Every check passed; no value limit applies (Neha Bansal, 20 Nov)."}
        obs.log("review_auto_approved", thread_id=state["thread_id"])
        return Command(goto="record", update={"answer": auto})
    store.put(("pending",), state["thread_id"], _summary(state))
    obs.log("review_opened", thread_id=state["thread_id"], recommendation=p["decision"]["outcome"])
    return Command(goto="human")


def human(state: ReviewState) -> dict:
    """Pause here until a reviewer answers. On resume this node runs again from the top, so it does
    nothing before interrupt() (no model call, no write)."""
    answer = interrupt({"thread_id": state["thread_id"], "recommendation": state["package"]["decision"],
                        "error": state.get("error"), "history": state.get("history", []),
                        "allowed": DECISIONS})
    return {"answer": answer}


def validate(state: ReviewState) -> Command:
    a, rec = state.get("answer") or {}, state["package"]["decision"]["outcome"]
    decision, reason, who = a.get("decision"), (a.get("reason") or "").strip(), (a.get("reviewer") or "").strip()

    def again(msg):
        obs.log("decision_refused", level="warning", thread_id=state["thread_id"], decision=decision, why=msg)
        return Command(goto="human", update={"error": msg})

    if decision not in DECISIONS:
        return again(f"Choose one of: {', '.join(DECISIONS)}.")
    if not who:
        return again("Say who is deciding: every decision carries a name.")
    override = (rec == "Recommend reject" and decision == "approve") or (rec == "Approve" and decision == "reject")
    if (override or decision not in FINAL) and len(reason) < MIN_REASON:
        why = "going against the tool's recommendation" if override else f"'{DECISIONS[decision]}'"
        return again(f"A reason of at least {MIN_REASON} characters is needed for {why}.")
    if decision not in FINAL:                            # hold / ask the stockist: note it, keep the claim open
        note = {"decision": DECISIONS[decision], "reviewer": who, "reason": reason, "at": _now()}
        obs.log("review_note", thread_id=state["thread_id"], decision=DECISIONS[decision], reviewer=who)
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
            "Raise the credit note in SAP"
        return {"action": f"{what} ({inr(value)}).", "approved_inr": value}
    if status == "Credited":
        return {"action": f"Reverse {inr(credit)} against the stockist's outstanding balance (§3.3); the RSM tells "
                          "the stockist.", "to_reverse_inr": credit}
    return {"action": f"Do not raise a credit note ({inr(value)} not paid). Send the draft reply.", "blocked_inr": value}


def _short(source: str) -> str:
    """CO-POL-014 v4.2 Trade Terms... -> CO-POL-014; other sources (discussion 58, pilot design) stay whole."""
    return source.split()[0] if source[:3] in ("CO-", "SC-", "CE-") else source


def record(state: ReviewState, *, store: BaseStore) -> dict:
    p, a = state["package"], state["answer"]
    c = p.get("claim") or {}
    rec = {"thread_id": state["thread_id"], "ref": p["ref"], "source": p["source"], "decided_at": _now(),
           "stockist_code": c.get("stockist_code"), "sku_code": c.get("sku_code"), "batch_no": c.get("batch_no"),
           "qty": c.get("qty"), "claim_value": c.get("claim_value"), "register_status": c.get("status"),
           "recommendation": p["decision"]["outcome"], "decision": DECISIONS[a["decision"]],
           "reviewer": a["reviewer"], "reason": a.get("reason", ""), "override": bool(a.get("override")),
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


def postgres_backend(url: str):
    """Checkpointer and store on one small connection pool (Neon's pooled URL works: no prepared statements)."""
    from langgraph.checkpoint.postgres import PostgresSaver
    from langgraph.store.postgres import PostgresStore
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool
    pool = ConnectionPool(url, min_size=0, max_size=4, open=True, timeout=10, check=ConnectionPool.check_connection,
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
def package_for_claim(claim_no: str) -> dict | None:
    from agent.graph import check_claim
    r = check_claim(claim_no)
    if r["claim"] is None:
        return None
    return D.plain({"ref": r["claim"]["claim_no"], "source": "register", "claim": r["claim"],
                    "decision": r["decision"], "checks": r["checks"]})


def package_for_email_line(email: dict, line_no: int) -> dict | None:
    from agent.email_graph import check_email
    r = check_email(email)
    line = next((ln for ln in r["lines"] if ln["line_no"] == line_no), None)
    if line is None:
        return None
    return D.plain({"ref": f"{email.get('email_id', 'PASTED')}/{line_no}", "source": "email", "claim": line["claim"],
                    "as_written": line["as_written"], "decision": line["decision"], "checks": line["checks"],
                    "email": r["email"]})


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


def start(package: dict, g=None) -> dict:
    """Open a review for a claim. Starting the same claim again shows where it stands; it never re-opens a decision."""
    g = g or graph()
    tid = f"{package['source']}:{package['ref']}"
    with _LOCK:
        current = status(tid, g)
        if current["state"] == "not_started":
            g.invoke({"thread_id": tid, "package": package},
                     obs.run_config("review_open", configurable={"thread_id": tid}, thread_id=tid))
        return status(tid, g)


def decide(thread_id: str, answer: dict, g=None) -> dict:
    g = g or graph()
    with _LOCK:
        if status(thread_id, g)["state"] != "awaiting_review":
            return status(thread_id, g) | {"error": "This claim is not waiting for a decision."}
        g.invoke(Command(resume=answer), obs.run_config("review_decision", configurable={"thread_id": thread_id},
                                                        thread_id=thread_id))
        return status(thread_id, g)


def pending(g=None) -> list[dict]:
    g = g or graph()
    return [i.value for i in g.store.search(("pending",), limit=1000)]


def audit(g=None) -> dict:
    g = g or graph()
    rows = sorted((i.value for i in g.store.search(("audit",), limit=5000)), key=lambda r: r["decided_at"], reverse=True)
    t = {"decisions": len(rows), "overrides": sum(r["override"] for r in rows),
         "agreed_with_tool": sum((r["decision"] == "Approve") == (r["recommendation"] == "Approve") for r in rows),
         "approved_inr": round(sum(r.get("approved_inr", 0) for r in rows), 2),
         "blocked_inr": round(sum(r.get("blocked_inr", 0) for r in rows), 2),
         "to_reverse_inr": round(sum(r.get("to_reverse_inr", 0) for r in rows), 2)}
    return {"totals": t, "records": rows}
