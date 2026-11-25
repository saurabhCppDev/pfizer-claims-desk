# Project Sankalp pilot: claims desk

Checks each stockist claim against the returns policy (CO-POL-014 v4.2) and our sales before a credit
note is raised. Recommends **Approve**, **Recommend reject** (a person confirms), **Needs a person**, or
**Escalate** (data older than the extracts), and shows the CSV row and policy clause behind every fact.

```
app.py            API routes only
config.py         every policy number, with document, clause, page and status
agent/data.py     loads and cleans the CSVs once; exact lookups; cleaning log
agent/rules.py    claim rules as plain functions
agent/graph.py    the LangGraph graph
agent/llm.py      the model provider (OpenRouter)
agent/prompts.py  every prompt
agent/email_reader.py  the form the model fills in, and the code that checks it
agent/email_graph.py   email graph and inbox mode (LangGraph, Send)
agent/review.py   human review: interrupt, checkpointer, audit log (LangGraph Store)
store/            reviews.sqlite: paused reviews and decisions (git-ignored)
cache/            the model's reading of each email (so no email is paid for twice)
data/             the seven CSVs from the data pack (read only)
public/           the claims-desk page
tests/            pytest; no API key needed
checks/           check set: hand_check.py (independent), check_set.csv, run_checks.py, results.md
```

## API
| Route | What it returns |
|---|---|
| `GET /api/health` | ok, whether the model key is set, rows loaded |
| `GET /api/claims?status=Pending` | the claims queue, newest first |
| `GET /api/claims/{claim_no}` | recommendation, each check with its clause and evidence rows; 404 if not found |
| `GET /api/emails` | the claims mailbox extract |
| `GET /api/emails/{email_id}` | one inbox email: lines checked, flags, draft reply |
| `POST /api/emails/check` | a pasted email, checked in memory |
| `GET /api/inbox/run` | every inbox email in parallel, with totals |
| `POST /api/reviews` | open the review for a claim or an email line (straight-through claims are recorded at once) |
| `GET /api/reviews` | claims waiting for a person |
| `GET /api/reviews/status?thread_id=` | where one review stands |
| `POST /api/reviews/decision` | a person's decision: approve, reject, hold, ask the stockist |
| `GET /api/audit`, `GET /api/audit.csv` | every decision with its checks, clauses and evidence rows |
| `GET /api/cleaning-log` | every cleaning step applied to the data |

## Run it
```
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements.txt uvicorn pytest httpx
cp .env.example .env               # then put your OpenRouter key in .env
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m uvicorn app:app --reload   # http://127.0.0.1:8000
```

## Deploy
Follow the Build and Deploy Guide: push to a private GitHub repo, import into Vercel, set
`OPENROUTER_API_KEY` and `MODEL`, deploy, then check `/api/health`.
