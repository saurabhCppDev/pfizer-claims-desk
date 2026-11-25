"""FastAPI entrypoint. Routes only, no logic. Vercel finds the FastAPI instance named `app` in app.py.

Run locally:   uvicorn app:app --reload        then open http://127.0.0.1:8000
On Vercel:     the files in public/ are served from the CDN; /api/* reaches this app.
"""
import os
from datetime import date
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

from agent import data as D
from agent import review
from agent.email_graph import check_email, run_inbox
from agent.graph import check_claim

app = FastAPI(title="Project Sankalp pilot: claims desk")
D.warm()                                   # load the CSVs once, before the first request
ROOT = Path(__file__).resolve().parent


@app.get("/api/health")
def health():
    """Quick check that the deployment is alive, the key is set and the data loads."""
    from agent import email_reader
    from agent.llm import DEFAULT_MODEL
    try:
        review.graph()
        reviews = review.BACKEND
    except Exception as err:                     # e.g. a wrong DATABASE_URL: say so here instead of failing later
        reviews = f"error: {type(err).__name__}: {str(err)[:120]}"
    return {"ok": True, "model_key_set": bool(os.getenv("OPENROUTER_API_KEY")), "model": DEFAULT_MODEL,
            "claims_loaded": len(D.claims()), "sales_lines_loaded": len(D.sales()),
            "emails_already_read": len(email_reader._load_cache()), "reviews_store": reviews}


@app.get("/api/claims")
def list_claims(status: str | None = None, limit: int = 200):
    """The claims queue, newest first. status=Pending gives the work list."""
    return D.list_claims(status=status, limit=min(limit, 1000))


@app.get("/api/claims/{claim_no}")
def claim(claim_no: str):
    """Run one claim through the graph: recommendation, each check, and the rows behind it."""
    result = D.plain(check_claim(claim_no))
    return JSONResponse(result, status_code=404 if result["claim"] is None else 200)


class PastedEmail(BaseModel):
    body: str
    subject: str = ""
    from_name: str = ""
    stockist_code: str = ""                      # what the mailbox rule would give; blank if unknown
    received_date: str = ""                      # dd-mm-yyyy; today if blank


def _email_result(email: dict):
    try:
        return JSONResponse(D.plain(check_email(email)))
    except ValueError as err:                    # no model key, or the model's answer didn't fit the form
        return JSONResponse({"error": str(err)}, status_code=503)


@app.get("/api/emails")
def list_emails():
    """The claims mailbox extract (claim_emails.csv), read only."""
    cols = ["email_id", "received_date", "from_name", "stockist_code", "subject"]
    return D.emails().sort_values(["received", "email_id"])[cols].to_dict("records")


@app.get("/api/emails/{email_id}")
def inbox_email(email_id: str):
    email = D.get_email(email_id)
    if email is None:
        return JSONResponse({"error": f"No email {email_id} in claim_emails.csv."}, status_code=404)
    return _email_result(email)


@app.post("/api/emails/check")
def pasted_email(e: PastedEmail):
    """A pasted email is checked in memory. Nothing is written to data/."""
    email = e.model_dump() | {"email_id": "PASTED", "received_date": e.received_date or date.today().strftime("%d-%m-%Y")}
    return _email_result(email)


@app.get("/api/inbox/run")
def inbox_run():
    """Every inbox email through the email graph in parallel, with totals."""
    return JSONResponse(D.plain(run_inbox()))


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
            email = D.get_email(r.email_id) if r.email_id else (
                r.email.model_dump() | {"email_id": "PASTED", "received_date": r.email.received_date or date.today().strftime("%d-%m-%Y")}
                if r.email else None)
            pkg = review.package_for_email_line(email, r.line_no) if email else None
    except ValueError as err:
        return JSONResponse({"error": str(err)}, status_code=503)
    if pkg is None:
        return JSONResponse({"error": "Nothing to review: claim or email line not found."}, status_code=404)
    return JSONResponse(D.plain(review.start(pkg)))


@app.get("/api/reviews")
def review_queue():
    """Claims waiting for a person."""
    return JSONResponse(D.plain(review.pending()))


@app.get("/api/reviews/status")
def review_status(thread_id: str):
    return JSONResponse(D.plain(review.status(thread_id)))


@app.post("/api/reviews/decision")
def review_decision(d: Decision):
    """Resume a paused review with the person's decision. A missing name or reason sends it back with an error."""
    return JSONResponse(D.plain(review.decide(d.thread_id, d.model_dump(exclude={"thread_id"}))))


@app.get("/api/audit")
def audit_log():
    return JSONResponse(D.plain(review.audit()))


@app.get("/api/audit.csv")
def audit_csv():
    """Every decision with its checks, clauses and evidence rows, ready for the owner to file."""
    import csv
    import io
    rows = review.audit()["records"]
    cols = ["decided_at", "ref", "source", "stockist_code", "sku_code", "batch_no", "qty", "claim_value", "register_status",
            "recommendation", "decision", "override", "reviewer", "reason", "action", "approved_inr", "blocked_inr",
            "to_reverse_inr", "failed_checks", "clauses", "evidence"]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    for r in rows:
        w.writerow({k: "; ".join(map(str, r[k])) if isinstance(r.get(k), list) else r.get(k) for k in cols})
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="claims_audit_log.csv"'})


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
