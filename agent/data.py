"""Loads the CSVs once, cleans them, and answers exact lookups.

Every row keeps `_row`: its line number in the original CSV (header = line 1), so every number on
screen can point back to the file and row it came from. Nothing here writes to data/.
"""
import re
import threading
from functools import lru_cache, wraps
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path(__file__).resolve().parent.parent / "data"
NULLS = {"", "NA", "N/A", "-", "nan", "NaN", "null", "None"}
LOG: list[dict] = []
_LOCK = threading.RLock()


def once(fn):
    """Load a table once, even when the graph's parallel nodes ask for it at the same moment."""
    cached = lru_cache(maxsize=1)(fn)

    @wraps(fn)
    def wrapper():
        with _LOCK:
            return cached()
    return wrapper


def _log(file, step, rows, rule):
    LOG.append({"file": file, "issue": step, "rows": int(rows), "rule": rule})


# ---------- small normalisers (each has a test)
def parse_dates(s: pd.Series) -> pd.Series:
    """Parse dd-mm-yyyy, yyyy-mm-dd and dd-Mon-yyyy explicitly. A 'dayfirst' parser would turn
    ISO 2024-04-01 into 4 Jan 2024."""
    x = s.astype(str).str.strip()
    out = pd.to_datetime(x, format="%d-%m-%Y", errors="coerce")
    for fmt in ("%Y-%m-%d", "%d-%b-%Y"):
        out = out.fillna(pd.to_datetime(x, format=fmt, errors="coerce"))
    return out


def to_number(s: pd.Series) -> pd.Series:
    x = s.astype(str).str.replace(",", "", regex=False).str.strip()
    return pd.to_numeric(x.where(~x.isin(NULLS)), errors="coerce")


def norm_code(s: pd.Series) -> pd.Series:
    return s.astype(str).str.strip().str.upper()


def norm_sku(s: pd.Series) -> pd.Series:
    return norm_code(s).str.replace("-", "", regex=False)          # PFL-1303 -> PFL1303


def norm_cnf(s: pd.Series) -> pd.Series:
    c = norm_code(s).str.replace("CF-", "", regex=False).str.replace("CF", "", regex=False)
    return "CF-" + c                                                  # CFE01 -> CF-E01


INVOICE_PATTERN = r"^INV[-/ ]?([A-Z]\d{2})[-/ ](\d{4})[-/ ](\d{6})$"


def norm_invoice(s: pd.Series) -> pd.Series:
    """INV-S02/2409/016101 and INV-S02-2510-053444 -> INV/S02/2409/016101."""
    return norm_code(s).str.replace(INVOICE_PATTERN, r"INV/\1/\2/\3", regex=True)


def _read(name: str) -> pd.DataFrame:
    df = pd.read_csv(DATA / name, dtype=str, keep_default_na=False)
    df["_row"] = df.index + 2                                         # line number in the CSV file
    return df


def _drop_exact_duplicates(df: pd.DataFrame, file: str) -> pd.DataFrame:
    cols = [c for c in df.columns if c != "_row"]
    dup = df.duplicated(cols)
    if dup.any():
        _log(file, "exact duplicate rows", dup.sum(), "dropped; first row kept")
    return df[~dup]


# ---------- tables
@once
def skus() -> pd.DataFrame:
    df = _read("sku_master.csv")
    df["sku_code"] = norm_sku(df.sku_code)
    for c in ["pts_inr", "mrp_inr", "shelf_life_months"]:
        df[c] = to_number(df[c])
    return df.set_index("sku_code")


@once
def batches() -> pd.DataFrame:
    df = _read("batch_master.csv")
    df["batch_no"] = norm_code(df.batch_no)
    df["sku_code"] = norm_sku(df.sku_code)
    df["mfg"] = parse_dates(df.mfg_date)
    df["exp"] = parse_dates(df.expiry_date)
    return df.set_index("batch_no")


@once
def stockists() -> pd.DataFrame:
    df = _read("stockist_master.csv")
    df["stockist_code"] = norm_code(df.stockist_code)
    df["cnf_code"] = norm_cnf(df.cnf_code)
    return df.set_index("stockist_code")


@once
def sales() -> pd.DataFrame:
    df = _drop_exact_duplicates(_read("primary_sales.csv"), "primary_sales.csv")
    df["date"] = parse_dates(df.invoice_date)
    for c in ["ordered_qty", "invoiced_qty", "free_qty", "pts_inr", "net_value_inr"]:
        df[c] = to_number(df[c])
    df["invoice_no"] = norm_invoice(df.invoice_no)
    df["stockist_code"] = norm_code(df.stockist_code)
    df["cnf_code"] = norm_cnf(df.cnf_code)
    df["sku_code"] = norm_sku(df.sku_code)
    df["batch_no"] = norm_code(df.batch_no)
    sc = df.scheme_code.str.strip()
    df["scheme"] = sc.where(~sc.isin(NULLS), "")
    key = ["invoice_no", "date", "stockist_code", "sku_code", "batch_no", "ordered_qty", "invoiced_qty",
           "free_qty", "pts_inr", "net_value_inr", "scheme"]
    dup = df.duplicated(key)
    if dup.any():
        _log("primary_sales.csv", "duplicate after normalising codes and dates", dup.sum(), "dropped")
    df = df[~dup].copy()
    df["supplied"] = df.invoiced_qty + df.free_qty
    return df


@once
def claims() -> pd.DataFrame:
    raw = _read("expiry_claims.csv")
    df = _drop_exact_duplicates(raw, "expiry_claims.csv")
    df["cd"] = parse_dates(df.claim_date)
    df["cn_date"] = parse_dates(df.credit_note_date)
    hyphen = norm_code(df.sku_code).str.contains("-")
    if hyphen.any():
        _log("expiry_claims.csv", "SKU code written with a hyphen", hyphen.sum(), "hyphen removed")
    lower = df.batch_no.str.strip() != norm_code(df.batch_no)
    if lower.any():
        _log("expiry_claims.csv", "lowercase batch number", lower.sum(), "upper-cased")
    inv_dash = norm_code(df.original_invoice_ref).str.startswith("INV-")
    if inv_dash.any():
        _log("expiry_claims.csv", "invoice ref written INV-", inv_dash.sum(), "rewritten as INV/")
    df["claim_no"] = norm_code(df.claim_no)
    df["stockist_code"] = norm_code(df.stockist_code)
    df["cnf_code"] = norm_cnf(df.cnf_code)
    df["sku_code"] = norm_sku(df.sku_code)
    df["batch_no"] = norm_code(df.batch_no)
    df["inv"] = norm_invoice(df.original_invoice_ref)
    df["claim_type"] = df.claim_type.str.strip()
    df["status"] = df.status.str.strip()
    df["qty"] = to_number(df.qty_claimed)
    df["claim_value"] = to_number(df.claim_value_inr)
    df["credit_value"] = to_number(df.credit_value_inr)
    blank = df.claim_value.isna()
    df["claim_value_filled"] = blank
    if blank.any():
        pts = df.sku_code.map(skus().pts_inr)
        df.loc[blank, "claim_value"] = df.qty * pts
        _log("expiry_claims.csv", "blank claim value", blank.sum(), "filled as qty x PTS and flagged")
    return df.sort_values(["cd", "claim_no"])


@once
def snapshot() -> pd.DataFrame:
    """cnf_stock_snapshot.csv, one row per date + C&F + SKU + batch, valued at PTS, with expiry and mfg date from
    the batch master. Duplicate keys are separate receipts of the same batch and are added together (Kavita,
    25 Nov); `_rows` keeps every source line. avg_monthly_outward_packs is not used (Kavita, 21 Nov)."""
    df = _read("cnf_stock_snapshot.csv")
    df["date"] = parse_dates(df.snapshot_date)
    spellings = df.cnf_code.str.strip().nunique()
    df["cnf_code"] = norm_cnf(df.cnf_code)
    if spellings > df.cnf_code.nunique():
        _log("cnf_stock_snapshot.csv", "C&F code written two ways (CF-E01 / CFE01)", spellings, "one form")
    commas = df.qty_on_hand_packs.str.contains(",", regex=False)
    if commas.any():
        _log("cnf_stock_snapshot.csv", "quantity with commas", commas.sum(), "commas stripped")
    df["sku_code"] = norm_sku(df.sku_code)
    df["batch_no"] = norm_code(df.batch_no)
    df["qty"] = to_number(df.qty_on_hand_packs)
    blank = df.batch_no == ""
    if blank.any():
        _log("cnf_stock_snapshot.csv", "blank batch with zero quantity", blank.sum(), "dropped")
    df = df[~blank]
    key = ["date", "cnf_code", "sku_code", "batch_no"]
    dup = df.duplicated(key, keep=False)
    if dup.any():
        _log("cnf_stock_snapshot.csv", "same date + C&F + SKU + batch on several rows", dup.sum(),
             "added together: separate receipts of the same batch (Kavita, 25 Nov)")
    g = df.groupby(key, as_index=False).agg(qty=("qty", "sum"), cnf_city=("cnf_city", "first"), _rows=("_row", list))
    b, s = batches(), skus()
    g["mfg"], g["exp"], g["batch_row"] = g.batch_no.map(b.mfg), g.batch_no.map(b.exp), g.batch_no.map(b._row)
    g["pts"] = g.sku_code.map(s.pts_inr)
    g["value"] = g.qty * g.pts
    return g


@once
def order_lines() -> pd.DataFrame:
    """One order line = invoice + SKU, split batches merged; ordered_qty counted once (the highest, Kavita 21-22 Nov).
    short = ordered - invoiced - free (a cut line is a stock shortfall). A line ordered within 30 days of a cut line
    for the same stockist and SKU re-asks for min(ordered, previous shortfall): `repeat` is that part, so
    ordered - repeat is new demand and short - next repeat is unmet need counted once."""
    import config as C
    s = sales().assign(on_scheme=lambda x: x.scheme != "")
    g = s.groupby(["invoice_no", "sku_code"], as_index=False, sort=False).agg(
        date=("date", "first"), cnf_code=("cnf_code", "first"), stockist_code=("stockist_code", "first"),
        ordered=("ordered_qty", "max"), invoiced=("invoiced_qty", "sum"), free=("free_qty", "sum"),
        pts=("pts_inr", "max"), on_scheme=("on_scheme", "max"), _rows=("_row", list))
    g = g.sort_values(["stockist_code", "sku_code", "date", "invoice_no"]).reset_index(drop=True)
    g["short"] = (g.ordered - g.invoiced - g.free).clip(lower=0)
    k = g.groupby(["stockist_code", "sku_code"])
    prev_short, prev_date = k.short.shift(1).fillna(0), k.date.shift(1)
    within = (g.date - prev_date).dt.days.le(C.value("REORDER_COUNTED_ONCE"))
    g["repeat"] = np.where(within, np.minimum(g.ordered, prev_short), 0)
    g["unmet"] = (g.short - g.groupby(["stockist_code", "sku_code"]).repeat.shift(-1).fillna(0)).clip(lower=0)
    g["month"] = g.date.dt.to_period("M")
    return g


@once
def _sales_index():
    """Row labels by invoice, and by stockist + batch. groupby().groups builds them in one pass; looping over the
    87,000 groups one by one took about 17 seconds at start-up."""
    s = sales()
    return s.groupby("invoice_no").groups, s[s.batch_no != ""].groupby(["stockist_code", "batch_no"]).groups


@once
def _claims_index():
    return claims().groupby(["stockist_code", "batch_no"]).groups


# ---------- lookups used by the graph
@once
def _claim_rows() -> dict:
    """Claim number -> row label (first row if a number repeats), so finding a claim doesn't scan the register."""
    c = claims()
    return dict(zip(c.claim_no[::-1], c.index[::-1]))


def norm_claim_no(claim_no) -> str:
    """'CLM260702627' or 'clm 2607 02627' -> 'CLM-2607-02627': callers and transcripts drop the hyphens."""
    s = str(claim_no).strip().upper()
    m = re.fullmatch(r"CLM[\s-]*(\d{4})[\s-]*(\d{5})", s)
    return f"CLM-{m.group(1)}-{m.group(2)}" if m else s


def get_claim(claim_no: str) -> dict | None:
    rows = _claim_rows()
    label = rows.get(str(claim_no).strip().upper(), rows.get(norm_claim_no(claim_no)))
    return None if label is None else claims().loc[label].to_dict()


def get_batch(batch_no: str) -> dict | None:
    b = batches()
    key = str(batch_no).strip().upper()
    return b.loc[key].to_dict() | {"batch_no": key} if key in b.index else None


# The three lookups below are cached: every check on a claim asks for the same rows, and the extracts are static.
# Callers only read the frames they get back; never change them in place.
@lru_cache(maxsize=50000)
def invoice_lines(invoice_no: str) -> pd.DataFrame:
    idx = _sales_index()[0].get(invoice_no)
    return sales().loc[idx] if idx is not None else sales().iloc[0:0]


@lru_cache(maxsize=50000)
def supplied_lines(stockist_code: str, batch_no: str) -> pd.DataFrame:
    idx = _sales_index()[1].get((stockist_code, batch_no))
    return sales().loc[idx] if idx is not None else sales().iloc[0:0]


@lru_cache(maxsize=50000)
def claims_on(stockist_code: str, batch_no: str) -> pd.DataFrame:
    idx = _claims_index().get((stockist_code, batch_no))
    return claims().loc[idx].sort_values(["cd", "claim_no"]) if idx is not None else claims().iloc[0:0]


def stockist_state(stockist_code: str) -> str | None:
    s = stockists()
    return s.loc[stockist_code, "state"] if stockist_code in s.index else None


def register_date() -> pd.Timestamp:
    """The date of the extract: the latest claim date in the register (30 Sep 2026). Pending claims age to it."""
    return claims().cd.max()


def claim_age(c: dict) -> dict | None:
    """Days from the claim date to its credit note, or, while it is pending, to the register date. §5.6 allows 30."""
    import config as C
    limit = C.value("CN_DAYS_FROM_CLAIM")
    cd, cn, status = c.get("cd"), c.get("cn_date"), str(c.get("status") or "")
    if cd is None or pd.isna(cd):
        return None
    if status == "Pending":
        days, until = (register_date() - cd).days, f"the register date ({register_date():%d-%m-%Y})"
    elif cn is not None and not pd.isna(cn):
        days, until = (cn - cd).days, "the credit note"
    else:
        return None
    return {"days": int(days), "until": until, "limit": limit, "over": bool(days > limit), "pending": status == "Pending"}


def list_claims(status: str | None = None, limit: int = 200) -> list[dict]:
    c = claims()
    if status:
        c = c[c.status.str.lower() == status.lower()]
    out = c.sort_values("cd", ascending=False).head(limit).copy()
    out["claim_date"] = out.cd.dt.strftime("%d-%m-%Y")
    out["days_open"] = np.where(out.status == "Pending", (register_date() - out.cd).dt.days, np.nan)
    cols = ["claim_no", "claim_date", "stockist_code", "sku_code", "batch_no", "qty", "claim_value", "claim_type", "status",
            "days_open"]
    out = out[cols]
    return out.replace({np.nan: None}).to_dict("records")


def warm() -> None:
    """Load every table and index up front (app start-up), so the first request is fast."""
    claims(), sales(), skus(), batches(), stockists(), _sales_index(), _claims_index(), _claim_rows()


def cleaning_log() -> list[dict]:
    warm()
    return LOG


# ---------- email inbox and the lookups the email step needs
@once
def emails() -> pd.DataFrame:
    """claim_emails.csv. Bodies span several lines, so rows are referenced by email_id, not line number."""
    df = pd.read_csv(DATA / "claim_emails.csv", dtype=str, keep_default_na=False)
    df["received"] = parse_dates(df.received_date)
    df["stockist_code"] = norm_code(df.stockist_code_by_mailbox_rule)
    blank = df.stockist_code == ""
    if blank.any():
        _log("claim_emails.csv", "blank stockist code from the mailbox rule", blank.sum(), "a person identifies the sender")
    df.index = df.email_id.values                       # look up by id; email_id stays a plain column too
    return df


def get_email(email_id: str) -> dict | None:
    e = emails()
    key = str(email_id).strip().upper()
    return e.loc[key].to_dict() if key in e.index else None


def stockists_named_in(text: str) -> list[dict]:
    """Stockists whose name appears in the text; the city narrows it when it appears too."""
    t = text.lower()
    s = stockists().reset_index()
    named = s[s.stockist_name.str.lower().apply(lambda n: n in t)]
    with_city = named[named.city.str.lower().apply(lambda c: bool(c) and c in t)]
    return (with_city if not with_city.empty else named)[["stockist_code", "stockist_name", "city", "_row"]].to_dict("records")


def stockists_like(text: str) -> list[dict]:
    """Stockists named the way people say them: 'Royal Pharma, Gorakhpur' for Royal Pharma Traders, 'New Enterprise in
    Guntur' for New Enterprises. The city must appear and so must the first two words of the name (a plural 's'
    ignored). Falls back to the full name anywhere in the text. Candidates only: a person confirms who it is."""
    t = text.lower()
    words = {w.rstrip("s") for w in re.findall(r"[a-z]+", t)}
    s = stockists().reset_index()

    def hit(r) -> bool:
        city = r.city.lower() if isinstance(r.city, str) else ""
        name = [w.rstrip("s") for w in re.findall(r"[a-z]+", str(r.stockist_name).lower())][:2]
        return bool(city) and bool(re.search(rf"\b{re.escape(city)}\b", t)) and all(w in words for w in name)

    found = s[s.apply(hit, axis=1)]
    if found.empty:
        named = stockists_named_in(text)
        # two stockists share a name (Ganesh Pharma Traders: Punjab, and Coimbatore): a recorded city that the text
        # doesn't mention rules a namesake out; a blank city doesn't
        keep = [c for c in named if not c["city"] or str(c["city"]).lower() in t]
        return keep if keep else named
    return found[["stockist_code", "stockist_name", "city", "_row"]].to_dict("records")


def near_batches(batch_no: str, sku_code: str | None = None) -> list[str]:
    """Batch numbers one character away from what was written (O for 0, a slipped digit). Suggestions only."""
    b = str(batch_no).strip().upper()
    out = []
    for cand in batches().index:
        if len(cand) == len(b) and sum(x != y for x, y in zip(cand, b)) == 1:
            if sku_code is None or batches().loc[cand, "sku_code"] == sku_code:
                out.append(cand)
    return out


def sales_to(stockist_code: str, sku_code: str, month: str | None = None) -> pd.DataFrame:
    """Supplied lines of one SKU to one stockist, optionally in one month (YYYY-MM)."""
    s = sales()
    hit = s[(s.stockist_code == stockist_code) & (s.sku_code == sku_code) & (s.batch_no != "")]
    if month:
        hit = hit[hit.date.dt.strftime("%Y-%m") == month]
    return hit


def plain(o):
    """Make a result safe for JSON: numpy scalars -> Python, NaN -> None. Applied once, at the API boundary."""
    if isinstance(o, dict):
        return {k: plain(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [plain(v) for v in o]
    if isinstance(o, np.generic):
        o = o.item()
    if isinstance(o, float) and np.isnan(o):
        return None
    if isinstance(o, pd.Timestamp):
        return o.strftime("%d-%m-%Y")
    return o
