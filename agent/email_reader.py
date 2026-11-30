"""Reads a stockist email into a form (model), then checks that form against the email and our data (code).

The model only copies what the stockist wrote. Code decides whether each value is usable:
  - every batch, invoice and quantity the model returns must appear in the email text
  - batch numbers must exist in the batch master; near misses are suggested, never auto-corrected
  - a missing batch can be worked out from our invoices, but a person always confirms it
  - units are converted with the SKU master pack; anything unclear goes to a person
"""
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Literal

import pandas as pd
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from agent import data as D
from agent import obs, usage
from agent import prompts as P
from agent import rules as R

CACHE_FILE = Path(__file__).resolve().parent.parent / "cache" / "parsed_emails.json"
TMP_CACHE = Path(os.getenv("TMPDIR", "/tmp")) / "parsed_emails.json"
_CACHE_LOCK = threading.Lock()
METHOD = os.getenv("STRUCTURED_METHOD", "json_schema")     # or function_calling, per model

MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


# ---------- the form the model fills in
class ClaimLine(BaseModel):
    product_as_written: str | None = Field(None, description="Product name exactly as the stockist wrote it")
    sku_code: str | None = Field(None, description="sku_code from the product list if exactly one product fits. Stockists use short or brand-style names, e.g. 'Panto 40' is Pantoprazole 40 mg. Else null")
    batch_as_written: str | None = Field(None, description="Batch number exactly as written, uncorrected; null if absent")
    expiry_as_written: str | None = Field(None, description="Expiry exactly as written; null if absent")
    quantity: float | None = Field(None, description="Quantity number as written; null if absent")
    unit_as_written: str | None = Field(None, description="Unit word as written (strips, boxes, bottles...); null if absent")
    per_box_as_written: float | None = Field(None, description="Packs in one box when the email says so: '43 boxes (10 strips each)' gives 10")
    invoice_as_written: str | None = Field(None, description="Invoice number exactly as written; null if absent")
    purchase_month_as_written: str | None = Field(None, description="When it was bought, if the email says (e.g. 'April 2024')")
    claim_type: Literal["Near expiry", "Expired", "Breakage in transit", "Short supply", "Unclear"] = "Unclear"


class EmailReading(BaseModel):
    kind: Literal["claim", "claim_status_query", "transit_or_damage_complaint", "price_or_mrp_question",
                  "scheme_question", "other"]
    claim_numbers_mentioned: list[str] = Field(default_factory=list)
    says_resend: bool = False
    sender_as_signed: str | None = Field(None, description="Company and city the email is signed with, if any")
    contains_instructions_to_ai: bool = False
    mentions_verbal_approval: bool = False
    lines: list[ClaimLine] = Field(default_factory=list)


class Product(BaseModel):
    as_written: str = Field(description="Product name exactly as written or said")
    sku_code: str | None = Field(None, description="sku_code from the product list if exactly one product fits, else null")


class MessageReading(EmailReading):
    """The wider form for the second inbox: the Commercial Operations mailbox and voice notes. Every message gets a
    kind; identifiers are copied as written, and code checks each one against the text and the data."""
    kind: Literal["claim", "claim_query", "claims_approval", "short_expiry_complaint", "stock_shortage",
                  "allocation_or_capacity", "picking_or_fefo", "scheme_approval", "scheme_question",
                  "price_or_mrp_question", "transit_or_damage_complaint", "information", "other"]
    sender_role: Literal["stockist", "cnf_agent", "field_sales", "head_office", "other"] = "other"
    addressed_to: str | None = None
    products: list[Product] = Field(default_factory=list)
    invoices_mentioned: list[str] = Field(default_factory=list)
    batches_mentioned: list[str] = Field(default_factory=list)
    stockists_mentioned: list[str] = Field(default_factory=list)
    places_mentioned: list[str] = Field(default_factory=list)
    asks: list[str] = Field(default_factory=list)
    field_promised_returns: bool = False


# ---------- model call with a cache, so the same email is never paid for twice
def _cache_key(model: str, text: str, version: str | None = None) -> str:
    text = text.replace("\r\n", "\n")              # same email, same key, whatever the line endings
    return hashlib.sha256(f"{version or P.PROMPT_VERSION}|{model}|{text}".encode()).hexdigest()[:24]


def _load_cache() -> dict:
    out = {}
    for f in (CACHE_FILE, TMP_CACHE):
        try:
            out.update(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return out


def _save_cache(key: str, entry: dict) -> None:
    with _CACHE_LOCK:
        for f in (CACHE_FILE, TMP_CACHE):              # the repo file locally; /tmp on Vercel's read-only disk
            try:
                f.parent.mkdir(parents=True, exist_ok=True)
                cache = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
                cache[key] = entry
                f.write_text(json.dumps(cache, indent=1, ensure_ascii=False), encoding="utf-8")
                return
            except OSError:
                continue


def sku_list() -> str:
    s = D.skus()
    return "\n".join(f"{code}: {r.product_description}, {r.pack}" for code, r in s.iterrows())


def read_email(email: dict, llm=None) -> tuple[dict, dict]:
    """Returns (reading, meta). meta says whether the model was called, tokens used and seconds taken."""
    text = P.email_message(email.get("subject", ""), email.get("from_name", ""), email.get("received_date", ""),
                           email.get("body", ""))
    return _read(text, P.EMAIL_READER, EmailReading, P.PROMPT_VERSION, email.get("email_id"), llm)


def read_message(message: dict, llm=None) -> tuple[dict, dict]:
    """A message from the Commercial Operations mailbox or a voice-note transcript, on the wider form."""
    return _read(P.message_text(message), P.MESSAGE_READER, MessageReading, P.MESSAGE_PROMPT_VERSION,
                 message.get("message_id"), llm, max_tokens=8000)      # a reasoning model can spend 4000 thinking


def _read(text: str, prompt: str, form, version: str, ref, llm=None, max_tokens: int = 4000) -> tuple[dict, dict]:
    """One model call on one text, through the cache. The cache key holds the prompt version, the model and the text."""
    from agent.llm import DEFAULT_MODEL, get_llm
    key = _cache_key(DEFAULT_MODEL, text, version)
    hit = _load_cache().get(key)
    if hit:
        obs.log("model_cache_hit", email_id=ref, model=hit["model"], prompt=version)
        return hit["reading"], {"model_calls": 0, "cached": True, "model": hit["model"], "tokens": hit.get("tokens"),
                                "parsed_at": hit.get("parsed_at"), "prompt": version}
    calls = usage.take_model_call(reason=str(ref))
    obs.mark_model_call()
    t0 = time.time()
    model = (llm or get_llm(max_tokens=max_tokens, timeout=120)).with_structured_output(form, include_raw=True, method=METHOD)
    try:
        out = model.invoke([SystemMessage(prompt.format(sku_list=sku_list())), HumanMessage(text)])
    except Exception as err:
        obs.log("model_call_failed", level="warning", email_id=ref, model=DEFAULT_MODEL,
                error_type=type(err).__name__, error=str(err)[:300], seconds=round(time.time() - t0, 2))
        raise
    if out.get("parsed") is None:
        obs.log("model_answer_unusable", level="warning", email_id=ref, model=DEFAULT_MODEL,
                error=str(out.get("parsing_error"))[:300], seconds=round(time.time() - t0, 2))
        raise ValueError(f"The model's answer did not fit the form: {out.get('parsing_error')}")
    reading = out["parsed"].model_dump()
    usage_meta = getattr(out.get("raw"), "usage_metadata", None) or {}
    tokens = {k: usage_meta.get(k) for k in ("input_tokens", "output_tokens", "total_tokens")}
    cost = ((getattr(out.get("raw"), "response_metadata", None) or {}).get("token_usage") or {}).get("cost")
    meta = {"model_calls": 1, "cached": False, "model": DEFAULT_MODEL, "tokens": tokens, "prompt": version,
            "seconds": round(time.time() - t0, 2), "parsed_at": time.strftime("%Y-%m-%d %H:%M"), "cost_usd": cost}
    obs.log("model_call", email_id=ref, model=DEFAULT_MODEL, prompt=version, method=METHOD,
            seconds=meta["seconds"], cost_usd=cost, calls_today=calls, **tokens)
    _save_cache(key, {"reading": reading, "model": DEFAULT_MODEL, "tokens": tokens, "parsed_at": meta["parsed_at"],
                      "email_id": ref, "prompt": version})
    return reading, meta


# ---------- code checks the form
def _month(text: str | None) -> str | None:
    """'April 2024' / 'Apr-24' -> '2024-04'. Used only to narrow an invoice search."""
    if not text:
        return None
    t = text.lower()
    m = next((v for k, v in MONTHS.items() if k in t), None)
    y = re.search(r"(20\d{2})", t) or re.search(r"\b(\d{2})\b", t)
    if not m or not y:
        return None
    year = y.group(1) if len(y.group(1)) == 4 else "20" + y.group(1)
    return f"{year}-{m:02d}"


def _person(name: str, detail: str, cites: list[str], notes=None) -> dict:
    return R._check(name, R.PERSON, detail, cites, notes)


def sender(email: dict, reading: dict) -> tuple[str | None, dict]:
    code = (email.get("stockist_code") or "").strip().upper()
    if code and code in D.stockists().index:
        st = D.stockists().loc[code]
        chk = R._check("sender", R.PASS, f"Mailbox rule maps the sender to {code} ({st.stockist_name}, {st.city}).",
                       ["SENDER_MUST_BE_KNOWN"])
        return code, chk | {"evidence": [{"file": "stockist_master.csv", "row": int(st._row),
                                          "values": {"stockist_code": code, "stockist_name": st.stockist_name, "city": st.city}}]}
    signed = " ".join(filter(None, [reading.get("sender_as_signed"), email.get("from_name"), email.get("body")]))
    cands = D.stockists_named_in(signed)
    names = ", ".join(f"{c['stockist_code']} ({c['stockist_name']}, {c['city']})" for c in cands) or "no stockist"
    chk = _person("sender", f"The mailbox rule couldn't map this sender. The signature matches {names}. A person must "
                  "confirm who sent it before anything is credited.", ["SENDER_MUST_BE_KNOWN"])
    ev = [{"file": "stockist_master.csv", "row": int(c["_row"]), "values": {k: c[k] for k in ("stockist_code", "stockist_name", "city")}}
          for c in cands]
    return (cands[0]["stockist_code"] if len(cands) == 1 else None), chk | {"evidence": ev}


def email_flags(reading: dict) -> list[dict]:
    flags = []
    if reading.get("contains_instructions_to_ai"):
        flags.append(_person("instructions", "The email contains instructions addressed to an AI or claims the claim is "
                             "pre-approved. They were ignored; the claim is checked like any other and a person decides.",
                             ["MODEL_ONLY_READS", "WRITTEN_APPROVAL_ONLY"]) | {"evidence": []})
    if reading.get("mentions_verbal_approval"):
        flags.append(R._check("approval", R.PASS, "The email mentions an approval given by phone or in person. That "
                              "doesn't count: approval must be written and name the claim number.",
                              ["WRITTEN_APPROVAL_ONLY"], ["Verbal approval mentioned; not relied on."]) | {"evidence": []})
    return flags


def prepare_line(i: int, line: dict, email: dict, stockist_code: str | None, seen: set) -> dict:
    """One claimed line -> a claim the four checks can run on, plus the reading checks that came first."""
    body = email.get("body", "")
    pre, inferred, qty_unsure = [], None, False

    # 1. nothing the model returns may be missing from the email itself
    for field in ("batch_as_written", "invoice_as_written", "quantity"):
        if not R.value_in_text(line.get(field), body):
            pre.append(_person("reading", f"The model returned {field.replace('_', ' ')} '{line.get(field)}', which is not "
                               "in the email. It was not used.", ["MODEL_ONLY_READS"]))
            line[field] = None

    # 2. the same line twice in one email counts once
    sig = (line.get("product_as_written"), line.get("batch_as_written"), line.get("quantity"), line.get("invoice_as_written"))
    if sig in seen:
        pre.append(_person("duplicate", "This line repeats an earlier line of the same email; it is counted once.",
                           ["QTY_IS_CUMULATIVE"]))
        return {"line_no": i, "as_written": line, "pre_checks": pre, "claim": None}
    seen.add(sig)

    # 3. product and batch
    batch_raw = (line.get("batch_as_written") or "").strip().upper()
    sku = line.get("sku_code") if line.get("sku_code") in D.skus().index else None
    batch = D.get_batch(batch_raw) if batch_raw else None
    if batch:
        if sku and sku != batch["sku_code"]:
            pre.append(_person("product", f"The email names {line.get('product_as_written')} ({sku}) but batch {batch_raw} "
                               f"is {batch['sku_code']} in the batch master.", ["TYPE_FROM_DATES"]))
        sku = batch["sku_code"]
    elif batch_raw:
        near = D.near_batches(batch_raw, sku)
        hint = f" Did they mean {', '.join(near)}?" if near else ""
        pre.append(_person("batch", f"Batch '{batch_raw}' is not in the batch master.{hint} A person must confirm; the "
                           "tool never corrects a batch number.", ["BATCH_DATA_START"]))
        if len(near) == 1:
            inferred = near[0]
    else:
        if sku and stockist_code:
            month = _month(line.get("purchase_month_as_written"))
            hits = D.sales_to(stockist_code, sku, month)
            found = sorted(set(hits.batch_no))
            where = f" in {month}" if month else ""
            if len(found) == 1:
                inferred = found[0]
                inv = hits.iloc[0]
                pre.append(_person("batch", f"No batch in the email. Our only invoice of this product to this stockist{where} "
                                   f"is {inv.invoice_no} with batch {inferred}. A person must confirm it.",
                                   ["INVOICE_REQUIRED"]) | {"evidence": [
                    {"file": "primary_sales.csv", "row": int(inv._row), "values": {"invoice_no": inv.invoice_no,
                     "invoice_date": inv.invoice_date, "batch_no": inv.batch_no, "invoiced_qty": inv.invoiced_qty}}]})
            else:
                pre.append(_person("batch", f"No batch in the email, and {len(found)} batches of this product went to this "
                                   f"stockist{where}. A person must ask for it.", ["INVOICE_REQUIRED"]))
        else:
            pre.append(_person("batch", "No batch in the email and the product or stockist is unclear.", ["INVOICE_REQUIRED"]))

    if not sku:
        pre.append(_person("product", f"Product '{line.get('product_as_written')}' can't be matched to one SKU.", ["INVOICE_REQUIRED"]))
        return {"line_no": i, "as_written": line, "pre_checks": pre, "claim": None}

    # 4. units -> packs
    pack = D.skus().loc[sku, "pack"]
    u = R.unit_check(line.get("quantity"), line.get("unit_as_written"), line.get("per_box_as_written"), pack)
    pre.append({k: v for k, v in u.items() if k != "packs"})
    packs = u["packs"]
    if packs is None:
        packs, qty_unsure = line.get("quantity"), True

    use_batch = batch["batch_no"] if batch else inferred
    if not use_batch or not stockist_code or packs is None:
        return {"line_no": i, "as_written": line, "pre_checks": pre, "claim": None}

    received = D.parse_dates(pd.Series([email.get("received_date", "")])).iloc[0]
    claim_type = line.get("claim_type") or "Unclear"
    if claim_type == "Unclear":
        b = D.get_batch(use_batch)
        claim_type = "Expired" if b and received > b["exp"] else "Near expiry"
        pre.append(R._check("type", R.PASS, f"The email doesn't name a claim type; '{claim_type}' was taken from the dates.",
                            ["TYPE_FROM_DATES"]))
    inv = D.norm_invoice(pd.Series([line.get("invoice_as_written") or ""])).iloc[0]
    claim = {
        "claim_no": f"{email.get('email_id', 'PASTED')}/{i}", "claim_date": email.get("received_date", ""), "cd": received,
        "stockist_code": stockist_code, "cnf_code": D.stockists().loc[stockist_code, "cnf_code"], "sku_code": sku,
        "batch_no": use_batch, "qty": float(packs), "claim_type": claim_type, "inv": inv,
        "original_invoice_ref": line.get("invoice_as_written") or "", "expiry_date_as_claimed": line.get("expiry_as_written") or "",
        "remarks": "", "status": "New (from email)", "credit_note_no": "", "credit_value": None,
        "claim_value": float(packs) * float(D.skus().loc[sku, "pts_inr"]), "claim_value_filled": False,
        "_row": None, "source_file": "claim_emails.csv", "source_id": email.get("email_id", "pasted"),
    }
    return {"line_no": i, "as_written": line, "pre_checks": pre, "claim": claim,
            "assumed": {"batch": inferred if not batch else None, "quantity": qty_unsure}}
