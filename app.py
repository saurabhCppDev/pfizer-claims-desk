"""FastAPI entrypoint. Routes only, no logic. Vercel finds the FastAPI instance named `app` in app.py.

Run locally:   uvicorn app:app --reload        then open http://127.0.0.1:8000
On Vercel:     the files in public/ are served from the CDN; /api/* reaches this app.

Every request gets a request id (X-Request-ID header, echoed back), one JSON log line, and version stamps on
its JSON answer. An unexpected error returns {"error", "error_id"} instead of a bare 500; the error id is the
request id, so the log lines behind it can be found (/api/logs/recent?request_id=...).
"""
import csv
import hashlib
import io
import os
import time
from datetime import date
from functools import lru_cache
from pathlib import Path

import pandas as pd
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

from agent import data as D
from agent import obs, queue, review, saved, usage
from agent.email_graph import check_email, run_inbox
from agent.graph import check_claim

app = FastAPI(title="Project Sankalp pilot: claims desk")
D.warm()                                   # load the CSVs once, before the first request
ROOT = Path(__file__).resolve().parent
obs.log("app_started", **obs.versions(), tracing=obs.tracing_enabled())


@app.middleware("http")
async def observe(request: Request, call_next):
    rid = obs.new_request_id(request.headers.get("x-request-id"))
    t0 = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception as err:
        obs.log("request_failed", level="error", exc_info=True, method=request.method, path=request.url.path,
                error_type=type(err).__name__)
        response = JSONResponse({"error": "Something went wrong on our side. Quote this error id when reporting it.",
                                 "error_id": rid}, status_code=500)
    response.headers["X-Request-ID"] = rid
    if request.url.path.startswith("/api/"):
        obs.log("request", method=request.method, path=request.url.path, query=str(request.url.query)[:200],
                status=response.status_code, ms=round((time.perf_counter() - t0) * 1000, 1))
        obs.flush_traces()
    return response


def answer(result, status_code=200):
    """JSON with the versions that produced it and the request id, so any screen can be traced back."""
    body = D.plain(result)
    if isinstance(body, dict):
        body = body | {"versions": obs.versions(), "request_id": obs.REQUEST_ID.get()}
    return JSONResponse(body, status_code=status_code)


def refused(err: Exception):
    """Model not available: over today's cap (429), or no key / unusable answer (503)."""
    code = 429 if isinstance(err, usage.OverCap) else 503
    return answer({"error": str(err)}, status_code=code)


@app.get("/api/health")
def health():
    """Is the deployment alive, configured and on the right versions?"""
    from agent import email_reader
    try:
        review.graph()
        reviews = review.BACKEND
    except Exception as err:                     # e.g. a wrong DATABASE_URL: say so here instead of failing later
        reviews = f"error: {type(err).__name__}: {str(err)[:120]}"
    return answer({"ok": True, "model_key_set": bool(os.getenv("OPENROUTER_API_KEY")),
                   "claims_loaded": len(D.claims()), "sales_lines_loaded": len(D.sales()),
                   "emails_already_read": len(email_reader._load_cache()), "reviews_store": reviews,
                   "model_calls_today": usage.calls_today(), "model_calls_cap": usage.cap(),
                   "saved_results": saved.status(),
                   "tracing": "langsmith" if obs.tracing_enabled() else "off"})


@app.get("/api/claims")
def list_claims(status: str | None = None, limit: int = 200, with_outcome: bool = False):
    """The claims queue, newest first. status=Pending gives the work list. with_outcome adds the tool's verdict
    and first reason to each row (at most 500 rows, so it stays quick)."""
    rows = D.list_claims(status=status, limit=min(limit, 1000))
    if status and status.lower() == "pending":
        try:
            decided = review.decided_refs()
        except Exception:
            obs.log("pending_filter_failed", level="warning", exc_info=True)
            decided = set()
        rows = [r for r in rows if r["claim_no"] not in decided]
    if with_outcome:
        rows = rows[:500]
        v = queue.claim_verdicts([r["claim_no"] for r in rows])
        rows = [r | v.get(r["claim_no"], {}) for r in rows]
    return JSONResponse(D.plain(rows))


@app.get("/api/claims/{claim_no}")
def claim(claim_no: str):
    """Run one claim through the graph: recommendation, each check, and the rows behind it."""
    result = check_claim(claim_no, log=True)
    return answer(result, status_code=404 if result["claim"] is None else 200)


class PastedEmail(BaseModel):
    body: str
    subject: str = ""
    from_name: str = ""
    stockist_code: str = ""                      # what the mailbox rule would give; blank if unknown
    received_date: str = ""                      # dd-mm-yyyy; today if blank


def _pasted(e: "PastedEmail") -> dict:
    """A pasted email gets an id from its own text, so two different pasted emails never share a review."""
    key = hashlib.sha256(f"{e.from_name}|{e.subject}|{e.body}".encode()).hexdigest()[:8]
    return e.model_dump() | {"email_id": f"PASTED-{key}", "received_date": e.received_date or date.today().strftime("%d-%m-%Y")}


def _email_result(email: dict):
    """One email on its own page: its lines are also compared with email lines already in the review log."""
    try:
        return answer(check_email(email, log=True))
    except (ValueError, PermissionError) as err:  # no key, unusable answer, or over today's cap
        return refused(err)


@app.get("/api/emails")
def list_emails(with_results: bool = False):
    """The claims mailbox extract (claim_emails.csv), read only. with_results adds what each email was read as
    and the outcome of each claim line (from the parse cache; no new model calls for emails already read)."""
    cols = ["email_id", "received_date", "from_name", "stockist_code", "subject"]
    rows = D.emails().sort_values(["received", "email_id"])[cols].to_dict("records")
    if with_results:
        res = queue.inbox_results()
        rows = [r | res.get(r["email_id"], {}) for r in rows]
    return JSONResponse(D.plain(rows))


@app.get("/api/emails/{email_id}")
def inbox_email(email_id: str):
    email = D.get_email(email_id)
    if email is None:
        return answer({"error": f"No email {email_id} in claim_emails.csv."}, status_code=404)
    return _email_result(email)


@app.post("/api/emails/check")
def pasted_email(e: PastedEmail):
    """A pasted email is checked in memory. Nothing is written to data/."""
    return _email_result(_pasted(e))


@app.get("/api/inbox/run")
def inbox_run():
    """Every inbox email through the email graph in parallel, with totals."""
    return answer(run_inbox())


@app.get("/api/messages")
def list_messages():
    """The second inbox: every message in the Commercial Operations mailbox export and every voice-note transcript
    in the case pack, with what each was read as and which desk answers it."""
    from agent import message_graph as MG
    res = queue.message_results()
    rows = []
    for m in MG.messages():
        r = res.get(m["message_id"], {})
        ans = r.get("answers") or []
        rows.append({k: m.get(k) for k in ("message_id", "channel", "received_date", "from_name", "subject", "language")}
                    | {"sender": m.get("from_name") or (r.get("reading") or {}).get("sender_as_signed"),
                       "opening": " ".join(m.get("body", "").split()[:14]), "kind": r.get("kind"), "error": r.get("error"),
                       "desk": ans[-1]["desk"] if ans else ("Claims" if r.get("lines") else None),
                       "title": ans[-1]["title"] if ans else None,
                       "take_back": any(c["check"] == "promise" for c in r.get("checks") or [])})
    return JSONResponse(D.plain(rows))


@app.get("/api/messages/{message_id}")
def one_message(message_id: str):
    """One real message: the reading, the checks, the desk's answer with its rows and clauses, and the draft."""
    from agent import message_graph as MG
    m = MG.get_message(message_id)
    if m is None:
        return answer({"error": f"No message {message_id} in messages/real_messages.json."}, status_code=404)
    r = queue.message_results().get(m["message_id"])
    if r is None or "error" in r:
        try:
            r = MG.check_message(m)
        except (ValueError, PermissionError) as err:
            return refused(err)
    return answer(r)


class OpenReview(BaseModel):
    claim_no: str = ""                           # a register claim, or
    email_id: str = ""                           # an inbox email line, or
    email: PastedEmail | None = None             # a pasted email line
    line_no: int = 1


class Decision(BaseModel):
    thread_id: str
    decision: str                                # approve | reject | hold | ask_stockist
    reviewer: str = ""
    reason: str = ""
    written_approval: str = ""                   # the Area Manager's, to approve a claim with no invoice (§5.4);
                                                 # the Head of Supply Chain's, to approve a return (Schedule 2 §2.5)
    cnf_verification: str = ""                   # the C&F's result, to approve an unverified register claim (§2.6)
    confirmed: str = ""                          # what the person confirmed on an email line the tool assumed about


class Reopen(BaseModel):
    thread_id: str
    reviewer: str = ""
    reason: str = ""


@app.post("/api/reviews")
def open_review(r: OpenReview):
    """Open (or show) the review for one claim. Straight-through claims are recorded at once; others wait."""
    try:
        if r.claim_no:
            pkg = review.package_for_claim(r.claim_no)
        else:
            email = D.get_email(r.email_id) if r.email_id else (_pasted(r.email) if r.email else None)
            pkg = review.package_for_email_line(email, r.line_no) if email else None
    except (ValueError, PermissionError) as err:
        return refused(err)
    if pkg is None:
        return answer({"error": "Nothing to review: claim or email line not found."}, status_code=404)
    return answer(review.start(pkg))


@app.get("/api/reviews")
def review_queue():
    """Claims waiting for a person."""
    return JSONResponse(D.plain(review.pending()))


@app.get("/api/reviews/status")
def review_status(thread_id: str):
    return answer(review.status(thread_id))


@app.post("/api/reviews/decision")
def review_decision(d: Decision):
    """Resume a paused review with the person's decision. A missing name or reason sends it back with an error."""
    return answer(review.decide(d.thread_id, d.model_dump(exclude={"thread_id"})))


@app.post("/api/reviews/reopen")
def review_reopen(r: Reopen):
    """Reopen a decision made by mistake: it moves to the reopened log with a name and a reason, and the item goes
    back to a person. Nothing is erased."""
    return answer(review.reopen(r.thread_id, r.reviewer, r.reason))


@app.get("/api/audit")
def audit_log():
    return answer(review.audit())


AUDIT_COLUMNS = ["decided_at", "ref", "source", "stockist_code", "sku_code", "batch_no", "qty", "claim_value",
                 "register_status", "recommendation", "decision", "override", "reviewer", "reason",
                 "written_approval", "cnf_verification", "confirmed", "action",
                 "approved_inr", "blocked_inr", "to_reverse_inr", "failed_checks", "clauses", "evidence",
                 "code_version", "model", "prompt_version", "rules_version", "data_version", "request_id",
                 "status", "reopened_at", "reopened_by", "reopen_reason", "undo"]


@app.get("/api/audit.csv")
def audit_csv():
    """Every decision with its checks, clauses, evidence rows and the versions that produced it; a reopened one stays,
    marked 'reopened' with who reopened it, when and why."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=AUDIT_COLUMNS, extrasaction="ignore")
    w.writeheader()
    log = review.audit()
    for r in [x | {"status": "decided"} for x in log["records"]] + [x | {"status": "reopened"} for x in log["reopened"]]:
        v = r.get("versions") or {}
        row = r | {"code_version": v.get("code"), "model": v.get("model"), "prompt_version": v.get("prompt"),
                   "rules_version": v.get("rules"), "data_version": v.get("data")}
        w.writerow({k: "; ".join(map(str, row[k])) if isinstance(row.get(k), list) else row.get(k) for k in AUDIT_COLUMNS})
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="claims_audit_log.csv"'})


# ---------- network review: stock (Kavita, the RDMs, Hooghly), allocation, schemes (Arjun, the CFO), money
def _network(as_of: str | None):
    from agent import network_graph as N
    try:
        return N.run(as_of), None
    except ValueError as err:
        return None, answer({"error": str(err)}, status_code=404)


@app.get("/api/network")
def network(as_of: str | None = None):
    """The weekly network review for one snapshot date (latest by default): totals per C&F, return candidates,
    allocation shares, schemes. Each C&F's batches are at /api/stock/{cnf}."""
    from agent import network_graph as N
    net, err = _network(as_of)
    if err:
        return err
    sch = net["schemes"] | {"cover_warnings": net["schemes"]["cover_warnings"][:300],
                            "cover_warnings_total": len(net["schemes"]["cover_warnings"])}
    return answer({"as_of": net["as_of"], "dates": N.snapshot_dates(), "summary": net["summary"],
                   "allocation": net["allocation"], "schemes": sch})


@app.get("/api/stock/warning")
def stock_warning(region: str | None = None, as_of: str | None = None):
    """The weekly early warning: every batch below 70% RSL, for one region (an RDM's view) or all (Kavita's)."""
    net, err = _network(as_of)
    if err:
        return err
    order = {"blocked": 0, "below_60": 1, "early_warning": 2}
    lines = [b | {"cnf_code": r["cnf_code"], "city": r["city"], "region": r["region"]}
             for r in net["reviews"] if not region or (r["region"] or "").lower() == region.lower() for b in r["warning"]]
    lines.sort(key=lambda b: (order.get(b["band"], 9), b["rsl"], -b["value"]))
    return answer({"as_of": net["as_of"], "region": region or "all", "lines": lines,
                   "value": sum(b["value"] for b in lines), "cite": net["reviews"][0]["cite"] if net["reviews"] else []})


class StockAction(BaseModel):
    kind: str                                    # early_warning | return | pick
    cnf_code: str
    sku_code: str
    batch_no: str = ""
    as_of: str | None = None


@app.post("/api/stock/actions")
def open_stock_action(a: StockAction):
    """Open (or show) the decision on one stock action. A named person decides it, like a claim."""
    pkg = review.package_for_stock(a.kind, a.cnf_code.upper(), a.sku_code.upper(), a.batch_no.upper(), a.as_of)
    if pkg is None:
        return answer({"error": "Nothing to decide: no such early-warning batch, return candidate or pick."}, status_code=404)
    return answer(review.start(pkg))


@app.get("/api/stock/actions")
def stock_actions():
    return JSONResponse(D.plain(review.pending(stock=True)))


@app.get("/api/stock/decisions")
def stock_decisions():
    return answer({"records": review.stock_audit()})


@app.get("/api/stock/{cnf_code}")
def stock_cnf(cnf_code: str, as_of: str | None = None):
    """One C&F: every batch with shelf life and cover, the early warning, the oldest-batch pick list, FEFO by month."""
    net, err = _network(as_of)
    if err:
        return err
    rev = next((r for r in net["reviews"] if r["cnf_code"] == cnf_code.upper()), None)
    if rev is None:
        return answer({"error": f"No C&F {cnf_code} in cnf_stock_snapshot.csv."}, status_code=404)
    from agent import cnf_claims
    return answer(rev | {"returns": [x for x in net["summary"]["returns"] if x["cnf_code"] == rev["cnf_code"]],
                         "claims_duties": cnf_claims.duties(rev["cnf_code"], net["as_of"])})     # as_of is yyyy-mm-dd


@app.get("/api/stockists/{code}")
def stockist_page(code: str, as_of: str | None = None):
    """One stockist: orders cut and where that stock sits now, cover (an estimate), claims, short-dated dispatches."""
    from agent import stockist
    try:
        page = stockist.profile(code, as_of)
    except ValueError as err:
        return answer({"error": str(err)}, status_code=404)
    if page is None:
        return answer({"error": f"No stockist {code} in stockist_master.csv."}, status_code=404)
    return answer(page)


@app.get("/api/money")
def money_pools(as_of: str | None = None):
    """The annual pools for the CFO, each with its method and owner. The claims rows come from /api/money/month."""
    from agent import money
    net, err = _network(as_of)
    if err:
        return err
    return answer(money.pools(net) | {"months": money.months(), "provision": money.provision(), "credit_now": money.credit_now()})


@app.get("/api/money/month/{month}")
def money_month(month: str):
    """Batch mode: every claim logged in one month through the claims graph, and what it would have caught."""
    from agent import money
    try:
        return answer(money.month_run(month))
    except ValueError as err:
        return answer({"error": str(err)}, status_code=404)


def _csv(rows: list[dict], cols: list[str], name: str):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({k: "; ".join(map(str, r[k])) if isinstance(r.get(k), list) else r.get(k) for k in cols})
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/stock.csv")
def stock_csv(as_of: str | None = None):
    """Every batch at every C&F on the snapshot date, with its band and the rows behind it."""
    net, err = _network(as_of)
    if err:
        return err
    rows = [b | {"cnf_code": r["cnf_code"], "snapshot_date": net["as_of"],
                 "source_rows": "; ".join(f"{e['file']} " + (",".join(map(str, e["rows"])) if e.get("rows") else str(e.get("row")))
                                          for e in b["evidence"])}
            for r in net["reviews"] for k in r["skus"] for b in k["batches"]]
    cols = ["snapshot_date", "cnf_code", "sku_code", "batch_no", "qty", "value", "mfg", "expiry", "rsl", "days_to_expiry",
            "band", "rsl_after_transit", "source_rows"]
    return _csv(rows, cols, f"cnf_stock_{net['as_of']}.csv")


@app.get("/api/destruction.csv")
def destruction_csv(cnf: str | None = None, as_of: str | None = None):
    """What each monthly destruction certificate must list (Schedule 2 §2.7): every credited claim in the 12 months to
    the snapshot date, by credit-note month, with its register row. For QA's November inspection."""
    from agent import cnf_claims
    from agent import network_graph as N
    end = pd.Timestamp(as_of or N.snapshot_dates()[-1])
    rows = cnf_claims.destruction_rows(cnf.upper() if cnf else None, end - pd.DateOffset(months=12), end)
    cols = ["certificate_month", "cnf_code", "claim_no", "stockist_code", "sku_code", "batch_no", "packs", "claim_type",
            "credit_note_no", "credit_note_date", "register_row"]
    return _csv(rows, cols, f"destruction_certificates_due_{(cnf or 'all').upper()}_{end:%Y-%m-%d}.csv")


@app.get("/api/allocation.csv")
def allocation_csv(as_of: str | None = None):
    """Proposed allocation share per SKU and C&F (last 6 months of demand) next to the current FY25 share."""
    net, err = _network(as_of)
    if err:
        return err
    rows = [{"sku_code": p["sku_code"], "cnf_code": c, "current_share": p["current"].get(c), "proposed_share": p["proposed"].get(c)}
            for p in net["allocation"]["per_sku"] for c in sorted(set(p["current"]) | set(p["proposed"]))]
    return _csv(rows, ["sku_code", "cnf_code", "current_share", "proposed_share"], f"allocation_shares_{net['as_of']}.csv")


@app.get("/api/logs/recent")
def recent_logs(request_id: str | None = None, limit: int = 300):
    """The last log lines this server instance wrote (all of them, or one request's). On Vercel each instance
    keeps its own; the full history is in Vercel's runtime logs (1 hour on Hobby) and LangSmith if enabled."""
    return JSONResponse(D.plain(obs.recent(request_id, min(limit, obs.RECENT_MAX))))


@app.get("/api/cleaning-log")
def cleaning_log():
    return D.cleaning_log()


@lru_cache(maxsize=1)
def _files() -> list[dict]:
    """The seven extracts as shipped: rows (records, as pandas reads them) and size. Read only."""
    return [{"file": f.name, "rows": len(pd.read_csv(f, dtype=str)), "kb": round(f.stat().st_size / 1024)}
            for f in sorted(D.DATA.glob("*.csv"))]


@app.get("/api/system")
def system():
    """For the How it works page: the data the tool reads and the cleaning applied to it."""
    return answer({"files": _files(), "cleaning_steps": len(D.cleaning_log())})


@app.post("/api/checks/run")
def run_check_set():
    """The check set (checks/check_set.csv: 20 records + 5 pending claims, answers worked out by hand), run on the
    live tool. No model calls: emails come from the parse cache, and the model is switched off while it runs."""
    import importlib.util
    from collections import Counter
    spec = importlib.util.spec_from_file_location("run_checks", ROOT / "checks" / "run_checks.py")
    rc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rc)
    t0 = time.perf_counter()
    rows = rc.run()
    keep = ("id", "group", "kind", "ref", "line_no", "expected_outcome", "got", "verdict", "note", "why")
    return answer({"results": [{k: r.get(k, "") for k in keep} for r in rows], "totals": dict(Counter(r["verdict"] for r in rows)),
                   "seconds": round(time.perf_counter() - t0, 2), "model_calls": 0})


@app.get("/")
def index():
    return FileResponse(ROOT / "public" / "index.html")


# On Vercel the public/ folder is served by the platform. Locally nothing serves it, so mount it here.
if not os.getenv("VERCEL"):
    from fastapi.staticfiles import StaticFiles

    app.mount("/", StaticFiles(directory=ROOT / "public"), name="public")
