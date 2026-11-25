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
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

from agent import data as D
from agent import obs, queue, review, usage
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
                   "tracing": "langsmith" if obs.tracing_enabled() else "off"})


@app.get("/api/claims")
def list_claims(status: str | None = None, limit: int = 200, with_outcome: bool = False):
    """The claims queue, newest first. status=Pending gives the work list. with_outcome adds the tool's verdict
    and first reason to each row (at most 500 rows, so it stays quick)."""
    rows = D.list_claims(status=status, limit=min(limit, 1000))
    if with_outcome:
        rows = rows[:500]
        v = queue.claim_verdicts([r["claim_no"] for r in rows])
        rows = [r | v.get(r["claim_no"], {}) for r in rows]
    return JSONResponse(D.plain(rows))


@app.get("/api/claims/{claim_no}")
def claim(claim_no: str):
    """Run one claim through the graph: recommendation, each check, and the rows behind it."""
    result = check_claim(claim_no)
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
    try:
        return answer(check_email(email))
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


@app.get("/api/audit")
def audit_log():
    return answer(review.audit())


AUDIT_COLUMNS = ["decided_at", "ref", "source", "stockist_code", "sku_code", "batch_no", "qty", "claim_value",
                 "register_status", "recommendation", "decision", "override", "reviewer", "reason", "action",
                 "approved_inr", "blocked_inr", "to_reverse_inr", "failed_checks", "clauses", "evidence",
                 "code_version", "model", "prompt_version", "rules_version", "data_version", "request_id"]


@app.get("/api/audit.csv")
def audit_csv():
    """Every decision with its checks, clauses, evidence rows and the versions that produced it."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=AUDIT_COLUMNS, extrasaction="ignore")
    w.writeheader()
    for r in review.audit()["records"]:
        v = r.get("versions") or {}
        row = r | {"code_version": v.get("code"), "model": v.get("model"), "prompt_version": v.get("prompt"),
                   "rules_version": v.get("rules"), "data_version": v.get("data")}
        w.writerow({k: "; ".join(map(str, row[k])) if isinstance(row.get(k), list) else row.get(k) for k in AUDIT_COLUMNS})
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="claims_audit_log.csv"'})


@app.get("/api/logs/recent")
def recent_logs(request_id: str | None = None, limit: int = 300):
    """The last log lines this server instance wrote (all of them, or one request's). On Vercel each instance
    keeps its own; the full history is in Vercel's runtime logs (1 hour on Hobby) and LangSmith if enabled."""
    return JSONResponse(D.plain(obs.recent(request_id, min(limit, obs.RECENT_MAX))))


@app.get("/api/cleaning-log")
def cleaning_log():
    return D.cleaning_log()


@app.get("/")
def index():
    return FileResponse(ROOT / "public" / "index.html")


# On Vercel the public/ folder is served by the platform. Locally nothing serves it, so mount it here.
if not os.getenv("VERCEL"):
    from fastapi.staticfiles import StaticFiles

    app.mount("/", StaticFiles(directory=ROOT / "public"), name="public")
