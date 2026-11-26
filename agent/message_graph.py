"""Message graph: the second inbox. Every message in the Commercial Operations mailbox export and every voice-note
transcript in the case pack (messages/real_messages.json), answered by the desk it belongs to.

    START -> read (model: the wider MessageReading form, cached, retried once)
          -> verify (code: identifiers checked against the text and the data, who sent it, the thread, flags)
          -> route by kind:
               claim                 --Send per line--> check_line (the claims graph, as for claim emails)
                                     (+ claim_query when it is a resend or names claims or batches)
               claim_query | claims_approval | short_expiry_complaint | stock_shortage | allocation_or_capacity |
               picking_or_fefo | scheme_approval | scheme_question | price_or_mrp_question |
               transit_or_damage_complaint | information | other   -> that answer (code, agent/answers.py)
          -> reply (a draft for an outside sender, a note for a colleague; template, no model) -> END

Inbox mode sends every message through in parallel (Send) and totals them by kind and desk. The model only sorts
each message and copies what it names; code checks every identifier and works out every number.
"""
import json
import operator
import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, TypedDict

import pandas as pd
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy, Send

import config as C
from agent import answers as A
from agent import data as D
from agent import email_graph as EG
from agent import email_reader as E
from agent import obs
from agent import rules as R
from agent import stockist as K

FILE = Path(__file__).resolve().parent.parent / "messages" / "real_messages.json"
CLAIM_RE = re.compile(r"\bCLM[\s-]?\d{4}[\s-]?\d{5}\b", re.I)
INVOICE_RE = re.compile(r"\bINV[/-][A-Z]\d{2}[/-]\d{4}[/-]\d{6}\b", re.I)
BATCH_RE = re.compile(r"\b[A-Z]\d{7}\b")
SKU_RE = re.compile(r"\bPFL-?\d{4}\b", re.I)
STK_RE = re.compile(r"\bSTK\d{4}\b", re.I)
CNF_RE = re.compile(r"\bCF-[A-Z]\d{2}\b", re.I)
PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")


@lru_cache(maxsize=1)
def _load() -> tuple:
    return tuple(json.loads(FILE.read_text(encoding="utf-8"))["messages"]) if FILE.exists() else ()


def messages() -> list[dict]:
    return [dict(m) for m in _load()]


def get_message(message_id: str) -> dict | None:
    key = str(message_id).strip().upper()
    return next((m for m in messages() if m["message_id"] == key), None)


def _subject_key(s: str) -> str:
    return re.sub(r"^((re|fw|fwd)\s*:\s*)+", "", (s or "").strip(), flags=re.I).lower()


def thread(m: dict) -> list[dict]:
    """Earlier messages with the same subject (RE:/FW: removed): a reply often names nothing but its subject."""
    key = _subject_key(m.get("subject"))
    if not key:
        return []
    return [x for x in messages() if _subject_key(x.get("subject")) == key and x["message_id"] < m["message_id"]
            and x["channel"] == m["channel"]]


class MessageState(TypedDict, total=False):
    message: dict
    reading: dict
    meta: dict
    ctx: dict
    email_checks: list[dict]
    lines: list[dict]
    results: Annotated[list[dict], operator.add]          # claim lines, from parallel check_line runs
    answers: Annotated[list[dict], operator.add]          # one per answer node that ran
    reply: str


def read(state: MessageState, config: RunnableConfig) -> dict:
    llm = (config.get("configurable") or {}).get("llm")    # tests pass a fake model; None = the real one
    reading, meta = E.read_message(state["message"], llm=llm)
    return {"reading": reading, "meta": meta}


def _in_text(values, text) -> list[str]:
    return [v for v in values or [] if v and R.value_in_text(v, text)]


def verify(state: MessageState) -> dict:
    """Code checks the reading: every identifier must be in the text and in the data. It also works out who sent it,
    which stockists, C&Fs and SKUs it is about, and which stock snapshot answers it (the last one before it arrived)."""
    m, rd = state["message"], state["reading"]
    text = f"{m.get('subject', '')}\n{m.get('body', '')}"
    head = f"{m.get('from_name', '')} {m.get('from_code', '')} | {m.get('to', '')} | {m.get('cc', '')}"
    day = D.parse_dates(pd.Series([m["received_date"]])).iloc[0]
    earlier = thread(m)
    checks = []

    claims = list(dict.fromkeys(D.norm_claim_no(x) for x in CLAIM_RE.findall(text) + _in_text(rd.get("claim_numbers_mentioned"), text)
                                if CLAIM_RE.fullmatch(str(x).strip())))
    invoices = list(dict.fromkeys(D.norm_invoice(pd.Series(INVOICE_RE.findall(text) + _in_text(rd.get("invoices_mentioned"), text)))))
    batches = [b for b in dict.fromkeys(x.upper() for x in BATCH_RE.findall(text.upper()) + _in_text(rd.get("batches_mentioned"), text))
               if D.get_batch(b)]
    model_skus = [p.get("sku_code") for p in rd.get("products") or []] + [ln.get("sku_code") for ln in rd.get("lines") or []]
    skus = [s for s in dict.fromkeys([D.norm_sku(pd.Series([x])).iloc[0] for x in SKU_RE.findall(text)] + model_skus)
            if s and s in D.skus().index]
    for b in batches:                                          # a batch names its SKU
        sku = D.get_batch(b)["sku_code"]
        if sku not in skus:
            skus.append(sku)

    # who sent it: the export's code, else the signature or the speaker's own words
    code = m.get("stockist_code") or ""
    cnf_sender = m.get("from_code") if (m.get("from_code") or "").startswith("CF-") else None
    matched = []
    if not code and not cnf_sender:
        who = " ".join(filter(None, [rd.get("sender_as_signed"), m.get("from_name")]))
        matched = D.stockists_like(who) if who.strip() else []
        if len(matched) == 1 and rd.get("sender_role") in ("stockist", "other"):
            code = matched[0]["stockist_code"]
    if code:
        st = D.stockists().loc[code]
        how = "the mailbox export names the code" if m.get("stockist_code") else \
            f"the sender says '{rd.get('sender_as_signed')}'; a person confirms before anything is credited"
        checks.append(R._check("sender", R.PASS if m.get("stockist_code") else R.PERSON,
                               f"From {code} ({st.stockist_name}): {how}.", ["SENDER_MUST_BE_KNOWN"])
                      | {"evidence": [{"file": "stockist_master.csv", "row": int(st._row),
                                       "values": {"stockist_code": code, "stockist_name": st.stockist_name, "city": st.city}}]})
    elif rd.get("sender_role") == "stockist":
        names = ", ".join(f"{c['stockist_code']} ({c['stockist_name']})" for c in matched) or "no stockist"
        checks.append(R._check("sender", R.PERSON, f"A stockist, but not one the tool can name for sure: {names}.",
                               ["SENDER_MUST_BE_KNOWN"]) | {"evidence": []})

    # the stockists, C&Fs and SKUs it is about
    named = [s.upper() for s in STK_RE.findall(text + " " + " ".join(x.get("subject", "") for x in earlier))]
    for s in rd.get("stockists_mentioned") or []:
        hits = D.stockists_like(s)
        if len(hits) == 1:
            named.append(hits[0]["stockist_code"])
    stockists = [s for s in dict.fromkeys(named) if s in D.stockists().index and s != code]
    places = " ".join([text, head] + list(rd.get("places_mentioned") or []) + [f"{x.get('from_code', '')} {x.get('to', '')}" for x in earlier]).lower()
    cnfs = [c.upper() for c in CNF_RE.findall(places)]
    cnfs += [cnf for cnf, (_, names) in C.CNF_NAMES.items() if any(re.search(rf"\b{n}\b", places) for n in names)]
    if cnf_sender:
        cnfs.insert(0, cnf_sender)
    cnfs = list(dict.fromkeys(cnfs))

    # flags: instructions to an AI, approval by phone, and promises to take stock back (Arjun wants to know who)
    checks += [c | {"evidence": c.get("evidence", [])} for c in E.email_flags(rd)]
    if rd.get("field_promised_returns"):
        checks.append(R._check("promise", R.PERSON, "The message says a company salesperson told a stockist that stock "
                               "will be taken back. That is not policy (§5.1); it goes to Arjun Sethi, who wants to know "
                               "who is doing it.", ["NO_SALEABLE_RETURNS", "TAKE_BACK_TO_ARJUN"]) | {"evidence": []})

    # claim lines, exactly as for a claim email
    lines = []
    if rd["kind"] == "claim":
        as_email = {"email_id": m["message_id"], "body": m.get("body", ""), "received_date": m["received_date"],
                    "stockist_code": code, "from_name": m.get("from_name", "")}
        seen: set = set()
        usable = [ln for ln in rd.get("lines") or [] if ln.get("batch_as_written") or ln.get("quantity") is not None]
        lines = [E.prepare_line(i, dict(ln), as_email, code or None, seen) for i, ln in enumerate(usable, 1)]
        for ln in lines:
            if ln["claim"]:
                ln["claim"]["source_file"] = "messages/real_messages.json"

    ctx = {"message_id": m["message_id"], "day": day, "as_of": K.snapshot_on_or_before(day), "reading": rd,
           "stockist": code or None, "stockists": stockists, "cnfs": cnfs, "skus": skus, "claims": claims,
           "invoices": [i for i in invoices if i], "batches": batches,
           "percents": [float(p) for p in PCT_RE.findall(m.get("body", ""))],
           "month": A.month_in(f"{m.get('subject', '')} {m.get('body', '')}", day),
           "external": bool(code) or (rd.get("sender_role") == "stockist" and m.get("channel") == "email" and not cnf_sender),
           "thread": [x["message_id"] for x in earlier]}
    return {"ctx": ctx, "email_checks": checks, "lines": lines}


def route(state: MessageState):
    kind, ctx = state["reading"]["kind"], state["ctx"]
    if kind == "claim":
        resend = bool(state["reading"].get("says_resend"))
        sends = [Send("check_line", {"line": ln, "email_checks": [c for c in state["email_checks"] if c["check"] != "promise"],
                                     "says_resend": resend}) for ln in state["lines"]]
        more = ["claim_query"] if (resend or ctx["claims"] or (ctx["batches"] and ctx["stockist"]) or not sends) else []
        return sends + more + (["scheme_question"] if state["reading"].get("field_promised_returns") else [])
    first = kind if kind in A.ANSWERS else "other"
    also = []
    if state["reading"].get("field_promised_returns") and first != "scheme_question":
        also.append("scheme_question")
    if first == "scheme_question" and ctx["batches"] and ctx["stockist"]:
        also.append("claim_query")
    return [first] + also


def _answer_node(fn):
    def node(state: MessageState) -> dict:
        return {"answers": [fn(state["ctx"])]}
    return node


def reply(state: MessageState) -> dict:
    """A draft for an outside sender, or a note for the colleague who owns it. Template only: no model call."""
    m, ctx, answers = state["message"], state["ctx"], state.get("answers", [])
    results = sorted(state.get("results", []), key=lambda r: r["line_no"])
    who = m.get("from_name") or (A.stockist_label(ctx["stockist"]) if ctx["stockist"] else None)         or state["reading"].get("sender_as_signed") or "the sender"
    if ctx["external"]:
        out = [f"DRAFT reply to {who} (the owner edits and sends it):", "", "Dear Sir/Madam,", ""]
        body = [s for a in answers for s in (a.get("draft") or [])] + EG.line_replies(results)
        out += body or ["Thank you for your message. We have passed it to the team concerned, who will reply."]
        out += ["", "Regards,", "Pfizer Commercial Operations"]
    else:
        owners = "; ".join(dict.fromkeys(a["owner"] for a in answers if a["owner"] != "nobody")) or "nobody: filed"
        out = [f"NOTE for {owners}", ""]
        for a in answers:
            out += [a["summary"]] + ([f"Next: {a['next_step']}"] if a.get("next_step") else []) + [""]
        if results:
            out += ["Claim lines:"] + [f"- line {r['line_no']}: {r['decision']['outcome']}" for r in results]
    flags = [c for c in state.get("email_checks", []) if c["check"] == "promise"]
    if flags:
        out += ["", "Also for Arjun Sethi: " + flags[0]["detail"]]
    return {"reply": "\n".join(out).strip()}


def build():
    g = StateGraph(MessageState)
    g.add_node("read", obs.traced("message", "read", read), retry_policy=RetryPolicy(max_attempts=2))
    g.add_node("verify", obs.traced("message", "verify", verify))
    g.add_node("check_line", obs.traced("message", "check_line", EG.check_line))
    for name, fn in A.ANSWERS.items():
        g.add_node(name, obs.traced("message", name, _answer_node(fn)))
    g.add_node("reply", obs.traced("message", "reply", reply))
    g.add_edge(START, "read")
    g.add_edge("read", "verify")
    g.add_conditional_edges("verify", route, ["check_line", *A.ANSWERS])
    for n in ["check_line", *A.ANSWERS]:
        g.add_edge(n, "reply")
    g.add_edge("reply", END)
    return g.compile()


message_graph = build()


def summarise(out: dict) -> dict:
    ctx = out["ctx"]
    return {"message": out["message"], "kind": out["reading"]["kind"], "reading": out["reading"], "meta": out["meta"],
            "checks": out.get("email_checks", []), "lines": sorted(out.get("results", []), key=lambda r: r["line_no"]),
            "answers": out.get("answers", []), "reply": out["reply"],
            "found": {k: ctx[k] for k in ("stockist", "stockists", "cnfs", "skus", "claims", "invoices", "batches",
                                          "thread", "external")} | {"as_of": pd.Timestamp(ctx["as_of"]).strftime("%d-%m-%Y")}}


def check_message(message: dict, llm=None) -> dict:
    cfg = obs.run_config("message_check", configurable={"llm": llm}, email_id=message.get("message_id"))
    return D.plain(summarise(message_graph.invoke({"message": message}, config=cfg)))


# ---------- inbox mode: every message in parallel
class InboxState(TypedDict, total=False):
    messages: list[dict]
    done: Annotated[list[dict], operator.add]
    totals: dict


def fan_out(state: InboxState):
    return [Send("one_message", {"message": m}) for m in state["messages"]]


def one_message(payload: dict, config: RunnableConfig) -> dict:
    llm = (config.get("configurable") or {}).get("llm")
    try:
        return {"done": [check_message(payload["message"], llm=llm)]}
    except Exception as err:                          # one bad message must not stop the inbox
        obs.log("message_failed", level="warning", message_id=payload["message"].get("message_id"),
                error_type=type(err).__name__, error=str(err)[:300])
        return {"done": [{"message": payload["message"], "error": f"{type(err).__name__}: {str(err)[:200]}"}]}


def totals(state: InboxState) -> dict:
    t = {"messages": len(state["done"]), "model_calls": 0, "cached": 0, "errors": 0, "by_kind": {}, "by_desk": {}}
    for r in state["done"]:
        if "error" in r:
            t["errors"] += 1
            continue
        t["model_calls"] += r["meta"]["model_calls"]
        t["cached"] += int(bool(r["meta"]["cached"]))
        t["by_kind"][r["kind"]] = t["by_kind"].get(r["kind"], 0) + 1
        for a in r["answers"] or [{"desk": "Claims"}]:
            t["by_desk"][a["desk"]] = t["by_desk"].get(a["desk"], 0) + 1
    return {"totals": t}


def build_inbox():
    g = StateGraph(InboxState)
    g.add_node("one_message", obs.traced("messages", "one_message", one_message))
    g.add_node("totals", obs.traced("messages", "totals", totals))
    g.add_conditional_edges(START, fan_out, ["one_message"])
    g.add_edge("one_message", "totals")
    g.add_edge("totals", END)
    return g.compile()


inbox_graph = build_inbox()


def run_messages(llm=None, max_concurrency: int = 2, only: list[str] | None = None) -> dict:
    msgs = [m for m in messages() if not only or m["message_id"] in only]
    cfg = obs.run_config("messages_run", configurable={"llm": llm}, emails=len(msgs)) | {"max_concurrency": max_concurrency}
    out = inbox_graph.invoke({"messages": msgs}, config=cfg)
    done = sorted(out["done"], key=lambda r: r["message"]["message_id"])
    return {"totals": out["totals"], "messages": done}
