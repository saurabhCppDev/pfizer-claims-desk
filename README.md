# Project Sankalp pilot: channel desk

**Live:** https://pfizer-claims-desk.vercel.app · **Repo:** https://github.com/saurabhCppDev/pfizer-claims-desk

One LangGraph system, four desks, each for a named user with a weekly decision, and an inbox of the real messages:

- **Claims** (Neha Bansal's Commercial Finance team): checks each stockist claim against the returns policy
  (CO-POL-014 v4.2) and our sales before a credit note is raised. Recommends **Approve**, **Recommend reject** (a
  person confirms) or **Needs a person** (including data older than the extracts, which is never rejected).
- **Stock** (Kavita Rao, each RDM, Pradip at Hooghly): every batch at each C&F by shelf life, the weekly early
  warning below 70%, return-to-CDC candidates, the FEFO test by month, the oldest-batch pick list for Hooghly, and
  allocation shares against current demand. Each stock action is decided by a named person.
- **Schemes** (Arjun Sethi, the CFO): free goods against the 3% cap, the expiry each SKU's scheme stock causes,
  and which stockists already hold more than 2.5 months (an estimate) before the next scheme.
- **Money** (the CFO): every claim of the last 12 months through the claims graph, and every other pool, each
  with its method and owner.
- **Messages**: every email in the Commercial Operations mailbox export and every voice note in the case pack (32),
  read once by the model and answered in code by the desk it belongs to: a short-expiry complaint gets the shelf life
  of each batch on the invoice, a stock-out gets where that SKU sat on the last snapshot, a claim chase gets the
  claim's checks and age, a scheme for approval gets its expiry cost. A draft reply for an outside sender; a note for
  a colleague. Take-back promises go to Arjun.

The desks sit in the top bar, with **How it works** beside them: the five graphs (the same drawing as the architecture
note), the check set run on the live tool, the versions and the seven files. Every claim, email and message page shows
**How it got here** on the right: its route through the graph, where it is now and what happens next. Each desk has a
closed **How to use** panel, and search opens from the search button or `/`.

Also: one page per stockist (`#stockist/STK0007`: orders cut and where that stock is, cover, claims, short-dated
dispatches); every dispatch below 60% shelf life on the C&F page (flagged, not blocked); and each pending claim's age
against the 30 days of §5.6, with "Over 30 days" and "Clean, over 30 days" (past 30 days, every check passed)
filters on the queue. Only a claim the C&F has verified is credited (Schedule 2 §2.6 steps 4-5): every pending claim
has a blank remark, so approving one needs the C&F's result, recorded in the review. A claim leaves the queue once its decision is recorded; the register row itself stays `Pending`, because
nothing writes to SAP. A decision made by mistake is reopened, not erased: it stays in the decision log marked
reopened, with who, when and why, and the item comes back to the queue for a person. Each C&F page also shows what its claim remarks evidence (a lookup table on the ten phrases) and what each
monthly destruction certificate must list; the Money desk adds the inputs for the returns provision; the allocation
page adds the scheme overlay per SKU and C&F from the last four quarter-ends; each stockist page says per SKU what the
stockist can be told, with a draft.

Every number on screen shows the CSV row or the policy clause it came from.

```
app.py            API routes only
config.py         every policy number, with document, clause, page and status
agent/data.py     loads and cleans the CSVs once; exact lookups; cleaning log
agent/rules.py    claim rules as plain functions
agent/graph.py    the claims graph
agent/network_graph.py  the network review graph: one worker per C&F (Send), allocation, schemes
agent/stock_rules.py    stock, allocation and scheme rules as plain functions
agent/money.py    batch mode (a month of claims through the claims graph) and the annual pools
agent/llm.py      the model provider (OpenRouter)
agent/prompts.py  every prompt
agent/email_reader.py  the form the model fills in, and the code that checks it
agent/email_graph.py   email graph and inbox mode (LangGraph, Send)
agent/message_graph.py the second inbox: the mailbox export and voice notes, routed by kind (LangGraph, Send)
agent/answers.py  what each kind of message gets back, in code, with rows and clauses
agent/stockist.py one stockist on one page
agent/obs.py      logs, request ids, step timing, versions, LangSmith hooks
agent/usage.py    daily cap on model calls
agent/review.py   human review: interrupt, checkpointer, audit log (LangGraph Store)
store/            reviews.sqlite: paused reviews and decisions (git-ignored)
cache/            the model's reading of each email (so no email is paid for twice), and saved_results.json.gz: the
                  slow runs worked out once (checks/build_saved.py), used only while their fingerprint matches
data/             the seven CSVs from the data pack (read only)
messages/         real_messages.json: the 26 emails of 05_inbox_export.pdf and the 6 voice-note transcripts, as
                  received (built by checks/build_messages.py, which needs pdftotext)
public/           the page: app.js (claims, shared, How it works), desks.js (stock, schemes, money, messages), style.css,
                  graphs.svg (drawn by analysis/notes_pdf.py, the same drawing as the architecture note)
tests/            pytest; no API key needed
checks/           check set: hand_check.py (independent), check_set.csv, run_checks.py, results.md
```

## API
| Route | What it returns |
|---|---|
| `GET /api/health` | ok, whether the model key is set, rows loaded |
| `GET /api/claims?status=Pending` | the claims queue, newest first, without claims that already have a final decision; `with_outcome=true` adds each claim's verdict, first reason and `late_transit_only` (a reject that is only a late breakage or short-supply claim) |
| `GET /api/claims/{claim_no}` | recommendation, each check with its clause and evidence rows; 404 if not found. Earlier claims on the same stockist and batch count as this tool decided them (the register still says Pending), and email lines in the review log count too |
| `GET /api/emails` | the claims mailbox extract |
| `GET /api/emails/{email_id}` | one inbox email: lines checked, flags, draft reply |
| `POST /api/emails/check` | a pasted email, checked in memory; each line is also compared with email lines already in the review log, so a reworded resend is caught |
| `GET /api/inbox/run` | every inbox email in parallel, with totals |
| `POST /api/reviews` | open the review for a claim or an email line (one that passes every check, and that the C&F has verified if it is a register claim, is recorded at once) |
| `GET /api/reviews` | claims waiting for a person |
| `GET /api/reviews/status?thread_id=` | where one review stands |
| `POST /api/reviews/decision` | a person's decision: approve, reject, hold, ask the stockist. Approving needs, where it applies: `written_approval`, the Area Manager's naming the claim for a claim with no invoice (§5.4), or the Head of Supply Chain's for a return to the CDC (Schedule 2 §2.5); `cnf_verification`, the C&F's result for a register claim with a blank remark (§2.6); `confirmed`, what the person confirmed on an email line where the tool assumed the sender, the batch or the packs, naming each value |
| `POST /api/reviews/reopen` | reopen a decision made by mistake, with a name and a reason: it stays in the log, marked reopened, and the item goes back to a person |
| `GET /api/audit`, `GET /api/audit.csv` | every decision with its checks, clauses and evidence rows |
| `GET /api/logs/recent?request_id=` | this instance's recent log lines, for one request or all |
| `GET /api/cleaning-log` | every cleaning step applied to the data |
| `GET /api/system` | the seven extracts with their rows, and the number of cleaning steps (How it works) |
| `POST /api/checks/run` | the check set on the live tool: 25 records, expected against actual, no model calls |
| `GET /api/network?as_of=` | the network review for one snapshot date: totals per C&F, returns, allocation, schemes |
| `GET /api/stock/{cnf}` | one C&F: every batch with shelf life and cover, FEFO by month, the pick list |
| `GET /api/stock/warning?region=` | every batch below 70% shelf life, for one region or all |
| `POST /api/stock/actions` | open the decision on an early-warning batch, a return or a pick (a named person decides) |
| `GET /api/stock/actions`, `GET /api/stock/decisions` | open stock actions; every stock decision |
| `GET /api/money`, `GET /api/money/month/{yyyy-mm}` | the annual pools; one month of claims through the claims graph |
| `GET /api/stock.csv`, `GET /api/allocation.csv` | every batch with its band and rows; proposed shares per SKU |
| `GET /api/stockists/{code}` | one stockist: orders cut and where that stock is now, cover (estimate), claims, short-dated dispatches |
| `GET /api/destruction.csv?cnf=` | every claim credited in the 12 months, by credit-note month: what each destruction certificate must list |
| `GET /api/messages`, `GET /api/messages/{id}` | the real messages with what each was read as; one message with its checks, answer and draft |

**Queue order (Riskiest first):** recommended rejects on expiry claims, then claims that need a person (repeats, no invoice reference), then rejects that are only a late breakage or short-supply claim, then the rest; highest value first within each. The client's answer of 25 Nov: flag late transit claims but keep them in proportion, because the real leakage is repeats, claims more than 90 days after expiry and quantities above what was invoiced.

## Speed

A new server instance starts in about 4 s locally (library imports and reading the CSVs) and every screen then answers
in milliseconds, because the slow, unchanging runs (360 pending verdicts, the inbox, the network review, 12 monthly
runs) come from `cache/saved_results.json.gz`. The file carries a fingerprint of the code, rules, data, email cache and
model; if it doesn't match, the app ignores it and computes live. Rebuild it with `python checks/build_saved.py`.

## Observability

- **Logs:** one JSON line per request, per graph step (graph, step, status, ms, outcome) and per model call
  (model, prompt version, tokens, cost, seconds, calls today), on stdout. Vercel shows them under Logs (kept 1 hour
  on Hobby). Never logged: keys and email bodies.
- **Request id:** every response carries `X-Request-ID` (and `request_id` in JSON). An unexpected error returns
  `{"error", "error_id"}`; the id finds its log lines: `GET /api/logs/recent?request_id=...` (this instance's
  recent lines), or search Vercel's logs. On the page, **Show steps** under any result does the same.
- **Versions:** every answer and every audit record carries `versions`: code (git commit), model, prompt
  version, a fingerprint of the policy numbers in `config.py`, and a fingerprint of the CSVs in `data/`. The
  audit CSV has them as columns, so any past decision can be traced to what produced it.
- **Health:** `/api/health` shows versions, review store, model calls today against the cap, and tracing on/off.
- **Daily cap:** `MODEL_CALLS_PER_DAY` (default 200) real model calls per UTC day, counted in the review store.
- **LangSmith (optional):** set `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY` and `LANGSMITH_PROJECT` in Vercel.
  Every graph run is traced with its steps, inputs and outputs, tagged with the request id and versions. A request
  that called the model waits until its traces are sent; the rest send them in the background, so a person deciding a
  claim doesn't wait for the upload (such a trace can arrive a little later).
  This sends claim and email text to LangChain's cloud; the extracts are fictional, production needs IT review.
- **CI:** `.github/workflows/ci.yml` runs every test (including the review flow on a real Postgres) and the
  check set on each push. Vercel still deploys on push; check the Actions tab before trusting a deploy.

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
`OPENROUTER_API_KEY` and `MODEL`, add a Postgres database (Neon, from Vercel Storage, which sets `DATABASE_URL`) so
reviews and decisions survive between requests, deploy, then check `/api/health` (`reviews_store` should say
`postgres`).
