"""Claim rules as plain functions. No data access, no model: values in, verdict out.

Each rule returns a check: {check, status, detail, cite, notes}. status is one of:
  pass      - the rule holds
  fail      - the rule is broken: recommend reject, citing the clause (a person confirms)
  person    - a person must look (no invoice reference, likely repeat, or the data needed is older than the
              extracts: "batch predates the data", never a reject)
"""
from datetime import date

import config as C

PASS, FAIL, PERSON = "pass", "fail", "person"
EXPIRY_TYPES = {"Near expiry", "Expired"}
TRANSIT_TYPES = {"Breakage in transit", "Short supply"}


def _check(name, status, detail, cites, notes=None):
    return {"check": name, "status": status, "detail": detail,
            "cite": [C.cite(c) for c in cites], "notes": notes or []}


def window_check(claim_type: str, claim_date: date, expiry: date | None = None,
                 invoice_date: date | None = None, original_claim_date: date | None = None,
                 invoice_predates_data: bool = False, has_invoice_ref: bool = True,
                 long_transit: bool = False) -> dict:
    """§5.2. Expiry claims are judged on batch-master expiry and the claim date; the type comes from the
    dates. Breakage and short supply are judged on the invoice date. A resent claim is judged on the
    original claim date (Neha, 20 Nov)."""
    judged_on = original_claim_date or claim_date
    notes = []
    if original_claim_date and original_claim_date != claim_date:
        notes.append(f"Linked to an earlier claim dated {original_claim_date:%d-%m-%Y}; window judged on that date.")

    if claim_type in EXPIRY_TYPES:
        if expiry is None:
            return _check("window", PERSON, "Batch is not in the batch master, so its expiry is unknown: "
                          "batch predates the data.", ["BATCH_DATA_START", "PREDATES_DATA_TO_PERSON"], notes)
        before, after = C.value("NE_WINDOW_DAYS_BEFORE_EXPIRY"), C.value("EXPIRED_WINDOW_DAYS_AFTER_EXPIRY")
        d = (judged_on - expiry).days
        by_dates = "Near expiry" if d <= 0 else "Expired"
        if by_dates != claim_type:
            notes.append(f"Labelled '{claim_type}' but the dates make it '{by_dates}'.")
        cites = ["NE_WINDOW_DAYS_BEFORE_EXPIRY", "EXPIRED_WINDOW_DAYS_AFTER_EXPIRY", "TYPE_FROM_DATES", "WINDOW_FROM"]
        if d < -before:
            return _check("window", FAIL, f"Claimed {-d} days before expiry ({expiry:%d-%m-%Y}); the near-expiry "
                          f"window opens {before} days before expiry.", cites, notes)
        if d > after:
            return _check("window", FAIL, f"Claimed {d} days after expiry ({expiry:%d-%m-%Y}); nothing more than "
                          f"{after} days after expiry is accepted.", cites, notes)
        return _check("window", PASS, f"{by_dates}: claimed {abs(d)} days {'before' if d <= 0 else 'after'} "
                      f"expiry ({expiry:%d-%m-%Y}), inside the window.", cites, notes)

    if claim_type in TRANSIT_TYPES:
        limit = C.value("TRANSIT_CLAIM_WINDOW_DAYS")
        if not has_invoice_ref:
            return _check("window", PERSON, "No invoice reference, so the 7-day window from the invoice can't be "
                          "measured.", ["TRANSIT_CLAIM_WINDOW_DAYS", "NO_INVOICE_TO_FINANCE"], notes)
        if invoice_predates_data or invoice_date is None:
            return _check("window", PERSON, "Invoice date is not in the sales extract.",
                          ["TRANSIT_CLAIM_WINDOW_DAYS", "SALES_DATA_START"]
                          + (["PREDATES_DATA_TO_PERSON"] if invoice_predates_data else []), notes)
        d = (judged_on - invoice_date).days
        if d > limit:
            if long_transit:
                notes.append("Stockist is on a long road route from Kolkata (5-7 days in transit), so the goods may "
                             "have arrived late. The window still runs from the invoice (Neha, 25 Nov).")
            return _check("window", FAIL, f"Claimed {d} days after the invoice ({invoice_date:%d-%m-%Y}); the "
                          f"limit is {limit} days.",
                          ["TRANSIT_CLAIM_WINDOW_DAYS", "TRANSIT_FLAG_IN_PROPORTION", "WINDOW_FROM"], notes)
        return _check("window", PASS, f"Claimed {d} days after the invoice ({invoice_date:%d-%m-%Y}), within "
                      f"{limit} days.", ["TRANSIT_CLAIM_WINDOW_DAYS", "WINDOW_FROM"], notes)

    return _check("window", PERSON, f"Unknown claim type '{claim_type}'.", ["WINDOW_FROM"], notes)


def invoice_check(ref: str, predates_data: bool, invoice_found: bool, stockist_on_invoice: bool,
                  batch_on_invoice: bool, batch_invoiced_to_stockist: bool) -> dict:
    """§5.3 and §5.4. The invoice must be ours, to this stockist, and carry this batch."""
    if not ref:
        held = "was" if batch_invoiced_to_stockist else "was NOT"
        return _check("invoice", PERSON, f"No invoice reference, so Finance decides. This batch {held} invoiced to "
                      "this stockist in our sales, and the quantity check compares the claim with what was "
                      "invoiced. It can pass only with a written Area Manager approval naming the claim number.",
                      ["NO_INVOICE_TO_FINANCE", "NO_INVOICE_CONDITIONS", "INVOICE_REQUIRED"])
    if predates_data:
        return _check("invoice", PERSON, f"Invoice {ref} is from before April 2024, outside the sales extract.",
                      ["SALES_DATA_START", "PREDATES_DATA_TO_PERSON"])
    if not invoice_found:
        return _check("invoice", FAIL, f"Invoice {ref} is not in our billing.", ["INVOICE_REQUIRED"])
    if not stockist_on_invoice:
        return _check("invoice", FAIL, f"Invoice {ref} was raised to a different stockist.", ["INVOICE_REQUIRED"])
    if not batch_on_invoice:
        return _check("invoice", FAIL, f"Invoice {ref} does not carry this batch.", ["INVOICE_REQUIRED"])
    return _check("invoice", PASS, f"Invoice {ref} is ours, to this stockist, and carries this batch.",
                  ["INVOICE_REQUIRED"])


def quantity_check(this_qty: float, claimed_before: float, supplied: float | None,
                   batch_predates_sales: bool) -> dict:
    """§5.5, counted across every earlier live claim on the same stockist and batch."""
    cites = ["QTY_LIMIT_INCLUDES_FREE", "QTY_IS_CUMULATIVE"]
    total = claimed_before + this_qty
    if supplied is None or supplied == 0:
        if batch_predates_sales:
            return _check("quantity", PERSON, "No sales of this batch to this stockist in the extract; the batch "
                          "may have been invoiced before April 2024.",
                          cites + ["SALES_DATA_START", "PREDATES_DATA_TO_PERSON"])
        return _check("quantity", FAIL, "This batch was never invoiced to this stockist.", cites)
    detail = (f"{total:,.0f} packs claimed on this batch so far ({this_qty:,.0f} now + {claimed_before:,.0f} "
              f"earlier) against {supplied:,.0f} packs invoiced including free.")
    return _check("quantity", FAIL if total > supplied else PASS, detail, cites)


def repeat_check(earlier: list[dict], this_qty: float | None = None) -> dict:
    """Schedule 2 §2.6 step 3: any earlier claim on the same stockist and batch goes to a person. Earlier claims
    come from the register (Credited, Pending, Rejected) and, for an email claim, from email lines in the review
    log (Approved, Rejected, Open review), each with a note saying who decided it."""
    if not earlier:
        return _check("repeat", PASS, "No earlier claim on this stockist and batch.", ["EARLIER_CLAIM_NEEDS_PERSON"])
    agreed = [e for e in earlier if e["status"] in ("Credited", "Approved")]
    parts = ", ".join(f"{e['claim_no']} ({e['status']}, {e['qty']:,.0f} packs)" for e in earlier)
    notes = [f"{e['claim_no']} already credited on {e['credit_note_no']}." for e in agreed if e.get("credit_note_no")]
    notes += [e["note"] for e in earlier if e.get("note")]
    same = [e for e in agreed if this_qty is not None and e["qty"] == this_qty]
    if same:
        done = "credited" if same[0]["status"] == "Credited" else "approved"
        notes.insert(0, f"Same quantity ({this_qty:,.0f} packs) as {same[0]['claim_no']}, already {done}: "
                        "likely the same goods claimed twice.")
    return _check("repeat", PERSON, f"Earlier claim(s) on this stockist and batch: {parts}.",
                  ["EARLIER_CLAIM_NEEDS_PERSON", "QTY_IS_CUMULATIVE"], notes)


def decide(checks: list[dict]) -> dict:
    """Straight through only if every check passes (Neha, 20 Nov). Any failure: recommend reject, a person
    confirms. Otherwise a person looks, including when the data is older than the extracts (never a reject)."""
    failed = [c for c in checks if c["status"] == FAIL]
    person = [c for c in checks if c["status"] == PERSON]
    old_data = any(x["rule"] == "PREDATES_DATA_TO_PERSON" for c in person for x in c.get("cite", []))
    if failed:
        return {"outcome": "Recommend reject", "decided_by": "A person confirms (Commercial Finance)",
                "reasons": [c["detail"] for c in failed], "cite": ["PERSON_MAY_REJECT"]}
    if person:
        return {"outcome": "Needs a person", "decided_by": "Commercial Finance",
                "reasons": [c["detail"] for c in person],
                "cite": ["EARLIER_CLAIM_NEEDS_PERSON"] + (["PREDATES_DATA_TO_PERSON"] if old_data else [])}
    return {"outcome": "Approve", "decided_by": "Straight through; no value limit applies",
            "reasons": ["Inside the window, invoice matches, quantity within what was invoiced, no earlier claim."],
            "cite": ["NO_VALUE_LIMIT"]}


# ---------- email claims (slice 2)
PACK_UNITS = {"strip": {"strip", "strips", "strp", "strips."}, "bottle": {"bottle", "bottles", "btl", "btls"},
              "tube": {"tube", "tubes"}, "pack": {"pack", "packs"}}
BOX_UNITS = {"box", "boxes", "carton", "cartons"}


def unit_check(qty: float | None, unit: str | None, per_box: float | None, pack: str) -> dict:
    """Turn the stockist's quantity into SKU-master packs (Neha, 20 Nov). Unclear -> a person."""
    cites = ["UNITS_FROM_SKU_MASTER"]
    if qty is None:
        return _check("units", PERSON, "The email gives no quantity.", cites) | {"packs": None}
    kind = pack.split()[0].lower()                         # "Strip of 10" -> strip, "Bottle" -> bottle
    u = (unit or "").strip().lower()
    if not u:
        return _check("units", PERSON, f"Quantity {qty:,.0f} has no unit; the pack is '{pack}'.", cites) | {"packs": None}
    if u in BOX_UNITS:
        if per_box:
            packs = qty * per_box
            return _check("units", PASS, f"{qty:,.0f} {u} × {per_box:,.0f} = {packs:,.0f} packs ('{pack}').", cites) | {"packs": packs}
        return _check("units", PERSON, f"{qty:,.0f} {u}, but not how many packs are in a box.", cites) | {"packs": None}
    if u in PACK_UNITS["pack"] or u in PACK_UNITS.get(kind, set()):
        return _check("units", PASS, f"{qty:,.0f} {u} = {qty:,.0f} packs ('{pack}').", cites) | {"packs": qty}
    return _check("units", PERSON, f"Unit '{u}' doesn't fit this product's pack ('{pack}').", cites) | {"packs": None}


def value_in_text(value, text: str) -> bool:
    """Every batch, invoice and quantity the model returns must appear in the email itself."""
    if value is None:
        return True
    norm = lambda s: "".join(str(s).upper().split())
    v = norm(value)
    if isinstance(value, (int, float)):
        v = norm(f"{value:g}")
    return v in norm(text).replace(",", "")
