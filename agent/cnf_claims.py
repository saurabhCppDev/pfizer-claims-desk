"""What each C&F owes on the claims it handles, beyond the four checks (problems #30 and #31).

  - The verification note (Schedule 2 §2.6 step 4): the result goes in the remarks column. The register holds only ten
    stock phrases, so a lookup table in config.py says what each one evidences; no model is needed.
  - The destruction certificate (§2.6 step 6, §2.7): claimed stock is held in quarantine and destroyed monthly, with a
    certificate listing every batch and quantity. No certificate is in the pack, so the tool can't match one; it lists
    what each month's certificate must cover, for Finance and for QA's November inspection.
Plain code: filters and counts on expiry_claims.csv.
"""
import pandas as pd

import config as C
from agent import data as D


def _d(ts):
    return None if ts is None or pd.isna(ts) else pd.Timestamp(ts).strftime("%d-%m-%Y")


def remark_kind(remark) -> str:
    r = str(remark if remark is not None and not (isinstance(remark, float) and pd.isna(remark)) else "").strip()
    return C.REMARK_EVIDENCE.get(r, "none" if not r else "generic")


def verification(cnf: str, start: pd.Timestamp, end: pd.Timestamp) -> dict:
    """The claims a C&F logged in a window, by what its remark says about the verification."""
    c = D.claims()
    c = c[(c.cnf_code == cnf) & (c.cd > start) & (c.cd <= end)]
    kinds = c.remarks.map(remark_kind)
    rows = [{"kind": k, "label": label, "claims": int((kinds == k).sum()),
             "share": float((kinds == k).mean()) if len(c) else 0.0, "value": float(c.claim_value[kinds == k].sum())}
            for k, label in C.REMARK_KINDS.items()]
    phrases = c.remarks.fillna("").str.strip().replace("", "(blank)").value_counts()
    named = next(r for r in rows if r["kind"] == "names_check")
    return {"from": _d(start + pd.Timedelta(days=1)), "to": _d(end), "claims": int(len(c)), "rows": rows,
            "named_share": named["share"], "phrases": [{"remark": k, "claims": int(v)} for k, v in phrases.items()],
            "cite": [C.cite("VERIFICATION_IN_REMARKS"), C.cite("NO_INVOICE_CONDITIONS")]}


def _credited(cnf: str | None, start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    c = D.claims()
    c = c[(c.status == "Credited") & c.cn_date.notna() & (c.cn_date > start) & (c.cn_date <= end)]
    return c[c.cnf_code == cnf] if cnf else c


def destruction_due(cnf: str, start: pd.Timestamp, end: pd.Timestamp) -> dict:
    """Credited claims by credit-note month: the batches and packs each monthly destruction certificate must list."""
    c = _credited(cnf, start, end)
    months = [{"month": str(m), "claims": int(len(g)), "batches": int(g.batch_no.nunique()), "packs": float(g.qty.sum()),
               "value": float(g.claim_value.sum())}
              for m, g in c.groupby(c.cn_date.dt.to_period("M"))]
    return {"from": _d(start + pd.Timedelta(days=1)), "to": _d(end), "claims": int(len(c)),
            "batches": int(c.batch_no.nunique()), "packs": float(c.qty.sum()), "value": float(c.claim_value.sum()),
            "months": months, "cite": [C.cite("DESTRUCTION_CERTIFICATE")]}


def destruction_rows(cnf: str | None, start: pd.Timestamp, end: pd.Timestamp) -> list[dict]:
    """One row per credited claim: what the certificate for its month must show, with the register row."""
    c = _credited(cnf, start, end).sort_values(["cnf_code", "cn_date", "batch_no"])
    return [{"certificate_month": r["cn_date"].strftime("%Y-%m"), "cnf_code": r["cnf_code"], "claim_no": r["claim_no"],
             "stockist_code": r["stockist_code"], "sku_code": r["sku_code"], "batch_no": r["batch_no"], "packs": r["qty"],
             "claim_type": r["claim_type"], "credit_note_no": r["credit_note_no"], "credit_note_date": _d(r["cn_date"]),
             "register_row": int(r["_row"])} for r in c.to_dict("records")]


def duties(cnf: str, as_of: str) -> dict:
    """Both, for the 12 months to a snapshot date (the C&F page)."""
    end = pd.Timestamp(as_of)
    start = end - pd.DateOffset(months=12)
    return {"verification": verification(cnf, start, end), "destruction": destruction_due(cnf, start, end)}
