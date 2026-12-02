# Instructions for the coding agent

Read this file before every task. Keep it short and keep it true.

## What we are building
One system, four desks, each for a named user with a weekly decision. The first and main one is the claims desk
for Neha Bansal's Commercial Finance team. Every week they decide which stockist expiry, breakage and short-supply
claims get a credit note. Today two people handle ~4,000 lines a year and do not check claims against billing, so
duplicates, out-of-window claims and over-quantity claims get credited (last 4 quarters, through the claims graph:
217 claims, ₹0.59 cr paid against hard rules, and a further ₹1.09 cr that should have reached a person). The tool
checks each claim against the returns policy and our sales, recommends approve / reject / needs a person, and shows
the file, row and clause behind every fact. A person decides; nothing is written to SAP. The other desks: Stock
(Kavita Rao, the RDMs, Pradip at Hooghly), Schemes (Arjun Sethi) and Money (Rohan Mehta, the CFO).

## Architecture
Claims graph (`agent/graph.py`), all plain code:
```
START -> load_claim --(not found)--> not_found -> END
                    --(found)--> window | invoice | quantity | repeat   (parallel)
                                     -> decide -> explain (template) -> END
```
Email graph (`agent/email_graph.py`):
```
START -> read (model: structured output, cached, retried once) -> verify (code) -> route by kind
      claim lines  --Send per line--> check_line (claims graph as a subgraph) --> reply (template) -> END
      no details / status question / anything else  -> no_details | status | other -> reply -> END
Inbox mode: Send every email in claim_emails.csv through the email graph in parallel, then total.
```
A pasted claim never reaches the register, so on an email's own page and in its review (`check_email(log=True)`)
each line is also compared with email lines already in the review log on the same stockist and batch
(`review.email_lines_logged`): the repeat check lists them, the quantity total counts them (not rejected ones),
and a resend keeps its first date. The inbox run, the saved results and the check set leave the log out.
A register claim's own page and its review (`check_claim(claim_no, log=True)`) read the log the same way
(`review.logged_for`): earlier register claims count as this tool decided them, since the register still says Pending
(rejected here: out of the §5.5 total; approved here: listed as approved), and email lines in the log count too
(TOOL_DECISIONS_COUNT). The queue and the saved results don't, so their verdicts don't change with each decision.
Message graph (`agent/message_graph.py`): the real messages in `messages/real_messages.json` (the mailbox export and
the voice-note transcripts). Its own form (`MessageReading`) and prompt version (`message-reader-v1`), so the claim
emails' cached readings stay valid.
```
START -> read (model, cached) -> verify (code: identifiers in the text and the data, sender, thread, flags)
      -> route by kind: claim lines (check_line, as for emails) | one of 12 answers in agent/answers.py -> reply -> END
```
Review graph (`agent/review.py`): a named person decides anything the rules don't pass straight through.
```
START -> triage --(Approve, every check passed, verified by the C&F)--> record -> END
                --(otherwise, or reopened)--> human (interrupt) -> validate --(no name / no reason / hold / ask stockist)--> human
                                                             --(approve / reject)--> record -> END
```
Approving a claim with no invoice reference (its checks cite NO_INVOICE_TO_FINANCE) needs `written_approval`: the
Area Manager's written approval, naming the claim number for a register claim (§5.4; Neha, 20 Nov); validate refuses
without it and the record keeps it. `review._approval_missing` holds every such condition, each from a document:
- a register claim with a blank remark hasn't been verified by the C&F, and only a verified claim is credited
  (Schedule 2 §2.6 steps 4-5): triage never passes it straight through, and approving it needs `cnf_verification`;
- an email line where the tool assumed the sender, a batch worked out from our invoices, or the packs needs `confirmed`,
  naming each value the checks used (CONFIRM_WHAT_WAS_ASSUMED); a line the tool couldn't check can't be approved;
- a return to the CDC needs the Head of Supply Chain (Kavita Rao, Schedule 2 §2.5): her own decision, or her
  written approval in `written_approval`.
A decision made by mistake is reopened (`review.reopen`, a name and a reason): it moves from ("audit",) to
("reopened",) (stock: ("stock_reopened",)), never deleted, and the thread runs again from triage to a person.
Network review graph (`agent/network_graph.py`), all plain code, run once per snapshot date and kept in memory:
```
START -> load --Send, one per C&F--> cnf_review (shelf-life bands, cover, FEFO, pick list) -----------+
              \-> allocation (FY25 shares vs last 6 months of orders) ------------------------------+-> summary -> END
              \-> schemes (free goods vs cap, expiry by scheme origin and shelf life, cover) --------+
```
Stock actions (early warning, return, pick) go through the same review graph as claims, with their own
decisions and their own log, ("stock_audit",). `agent/money.py` runs a month of claims through the claims graph
(batch mode) and builds the annual pools from the network review.

A checkpointer keeps paused reviews across requests and restarts; a LangGraph Store keeps the audit log
("audit",) and the open queue ("pending",). Locally both live in store/reviews.sqlite (SqliteSaver; git-ignored;
REVIEW_DB moves it). On Vercel the disk is temporary, so with DATABASE_URL set they use PostgresSaver and
PostgresStore on Neon. The claims queue drops anything already in ("audit",).
- `agent/data.py`  loads and cleans the CSVs once (cleaning log at /api/cleaning-log); every row keeps `_row`.
- `agent/rules.py` the rules as plain functions; numbers come from `config.py`.
- `agent/email_reader.py` the form the model fills in, the model call, and the code that checks the form:
  every batch, invoice and quantity must appear in the email; batches must exist; near misses are suggested,
  never corrected; a missing batch is worked out from our invoices but a person confirms it.
- `agent/prompts.py` every prompt. Bump PROMPT_VERSION when a prompt changes (it is part of the cache key).
- `cache/parsed_emails.json` the model's reading of each email, keyed by model + prompt version + text.
- `config.py` every policy number with its document, clause, page and status (policy / confirmed / assumed).
- `agent/answers.py` what each kind of message gets back: plain code on the desks' own functions. `agent/stockist.py`
  one stockist on one page.
- Model: MODEL in .env (now a free OpenRouter model; the account has no credit). STRUCTURED_METHOD=json_schema.

## Rules
- Facts come from `agent/data.py`. The model never writes a batch number, date, quantity or amount that did
  not come from the data.
- Business rules live in plain Python in `agent/rules.py`, each with a pytest test at and either side of the limit.
- Policy numbers live in `config.py` with their source. Never put a policy number in a rule or a prompt.
- Never write to `data/`. Clean in memory and log the step in `data.LOG`.
- Unknown claim, batch or invoice: say "not found" or send to a person. Never guess.
- One small change per task. Run `pytest -q` after each change.
- Do not add a database, a vector store, a new framework or a new folder without asking.
- Tests never call the real model (tests/conftest.py blocks it). Use the FakeLLM in tests/test_email.py.
- The frontend stays in `public/` as plain HTML, CSS and JavaScript. Desks are in the top bar; How it works (`#how`)
  shows public/graphs.svg, which analysis/notes_pdf.py writes from the architecture note's drawing: change the drawing
  there, never by hand. Claim, email and message pages build their "How it got here" path from their own result.
- Secrets live only in `.env` locally and in Vercel environment variables. Never commit them.
- Log with `obs.log(event, **fields)`, never print. New graph nodes are wrapped with `obs.traced(graph, step, fn)`.
  Never log keys or email bodies. Every JSON answer goes out through `answer()` in app.py (adds versions).
- CI (.github/workflows/ci.yml) must stay green: tests, the Postgres review test and the check set.
- After any change to agent/, config.py, data/ or cache/parsed_emails.json, rebuild the saved results:
  `.venv/Scripts/python.exe checks/build_saved.py` (tests/test_saved.py fails until you do). They hold the pending
  verdicts, inbox, network review and monthly runs, so a new server instance doesn't recompute them for seconds.

## How to run
```
uv venv --python 3.12 .venv
uv pip install --python .venv/Scripts/python.exe -r requirements.txt uvicorn pytest httpx
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m uvicorn app:app --reload
```

## Check set
`checks/check_set.csv`: 20 records + 5 random pending claims, expected answers worked out from raw rows by
`checks/hand_check.py` (imports nothing from agent/). `checks/run_checks.py` scores them (right / partly right /
safe miss / wrong) and writes results.md; `tests/test_check_set.py` fails the build on any wrong answer.
Run both after every change.

## Current state
Four desks and the real-messages inbox on one system: Claims, Stock (Kavita, the RDMs, Hooghly), Schemes (Arjun,
the CFO) and Money (the CFO). Client answers of 25 Nov applied; laws researched; the discovery note, architecture
note and deck are written. Deployed at https://pfizer-claims-desk.vercel.app (Neon Postgres for reviews). Pushing
to main deploys, so a change goes live only after the tests and the check set pass.
