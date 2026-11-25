"""Hand-check sheet for the check set: the raw rows and the arithmetic behind each expected answer.

Deliberately independent of the pilot: it imports nothing from agent/ and reads data/ with its own few lines
of cleaning, so the expected answers in check_set.csv don't come from the tool they are used to test.
Run:  python checks/hand_check.py   -> writes checks/hand_checks.md
"""
import re
from pathlib import Path

import pandas as pd

D = Path(__file__).resolve().parent.parent / "data"
OUT = Path(__file__).resolve().parent / "hand_checks.md"
PENDING_SAMPLE_SEED, PENDING_SAMPLE_SIZE = 7, 5


def rd(name):
    df = pd.read_csv(D / name, dtype=str, keep_default_na=False)
    df["LINE"] = df.index + 2                       # line number in the CSV file
    return df


def dt(s):
    s = str(s).strip()
    for f in ("%d-%m-%Y", "%Y-%m-%d", "%d-%b-%Y"):
        try:
            return pd.to_datetime(s, format=f)
        except (ValueError, TypeError):
            pass
    return None


def up(s):
    return str(s).strip().upper()


def inv(s):
    return re.sub(r"^INV[-/ ]?([A-Z]\d{2})[-/ ](\d{4})[-/ ](\d{6})$", r"INV/\1/\2/\3", up(s))


def n(s):
    s = str(s).replace(",", "").strip()
    return None if s in ("", "NA", "-") else float(s)


claims = rd("expiry_claims.csv")
claims = claims.drop_duplicates(subset=[c for c in claims.columns if c != "LINE"]).copy()
sales = rd("primary_sales.csv")
sales = sales.drop_duplicates(subset=[c for c in sales.columns if c != "LINE"]).copy()
batches, skus, stock = rd("batch_master.csv"), rd("sku_master.csv"), rd("stockist_master.csv")
emails = pd.read_csv(D / "claim_emails.csv", dtype=str, keep_default_na=False).set_index("email_id")
for df in (claims, sales):
    df["STK"], df["BATCH"] = df.stockist_code.map(up), df.batch_no.map(up)
claims["SKU"] = claims.sku_code.map(lambda s: up(s).replace("-", ""))
claims["INV"], claims["CD"] = claims.original_invoice_ref.map(inv), claims.claim_date.map(dt)
sales["INVNO"], sales["ID"] = sales.invoice_no.map(up), sales.invoice_date.map(dt)
batches["BATCH"], batches["EXP"] = batches.batch_no.map(up), batches.expiry_date.map(dt)
B, S = batches.set_index("BATCH"), skus.set_index("sku_code")


def supplied(stk, b):
    s = sales[(sales.STK == stk) & (sales.BATCH == b)]
    return sum((n(a) or 0) + (n(c) or 0) for a, c in zip(s.invoiced_qty, s.free_qty)), list(s.LINE)


def prior_claims(stk, b):
    return claims[(claims.STK == stk) & (claims.BATCH == b)].sort_values("CD")


# ---------- register claims
def claim_sheet(cn):
    c = claims[claims.claim_no.str.strip() == cn].iloc[0]
    out = [f"### {cn}",
           f"- **Claim** (expiry_claims.csv line {c.LINE}): {c.claim_date}, {c.STK}, {c.SKU}, batch {c.BATCH}, "
           f"{c.qty_claimed} packs, {c.claim_type}, invoice ref '{c.original_invoice_ref}', {c.status}"
           + (f", {c.credit_note_no} ₹{c.credit_value_inr}" if c.status.strip() == "Credited" else "")
           + f", value ₹{c.claim_value_inr or '(blank)'}"]
    if c.BATCH in B.index:
        b = B.loc[c.BATCH]
        d = (c.CD - b.EXP).days
        out.append(f"- **Batch** (batch_master.csv line {b.LINE}): {b.sku_code}, mfg {b.mfg_date}, expiry {b.expiry_date}"
                   f" → claim is {abs(d)} days {'before' if d <= 0 else 'after'} expiry")
    else:
        out.append(f"- **Batch**: {c.BATCH} not in batch_master.csv")
    if c.INV:
        iv = sales[sales.INVNO == c.INV]
        if iv.empty:
            out.append(f"- **Invoice** {c.INV}: not in primary_sales.csv")
        else:
            hit = iv[(iv.STK == c.STK) & (iv.BATCH == c.BATCH)]
            transit = c.claim_type.strip() in ("Breakage in transit", "Short supply")
            out.append(f"- **Invoice** {c.INV} (primary_sales.csv lines {', '.join(map(str, iv.LINE.head(4)))}): dated "
                       f"{iv.invoice_date.iloc[0]}, to {', '.join(sorted(set(iv.STK)))}; carries this batch for this "
                       f"stockist: {'yes (line ' + str(hit.LINE.iloc[0]) + ')' if not hit.empty else 'NO'}"
                       + (f"; claim is {(c.CD - iv.ID.min()).days} days after the invoice" if transit else ""))
    tot, lines = supplied(c.STK, c.BATCH)
    out.append(f"- **Supplied** to {c.STK}, batch {c.BATCH} (primary_sales.csv lines {', '.join(map(str, lines)) or 'none'}): "
               f"{tot:,.0f} packs incl. free")
    oth = prior_claims(c.STK, c.BATCH)
    prev = oth[(oth.CD < c.CD) | ((oth.CD == c.CD) & (oth.claim_no < c.claim_no))]
    live = prev[prev.status.str.strip() != "Rejected"]
    out.append(f"- **Earlier claims** on {c.STK}/{c.BATCH}: "
               + ("; ".join(f"{r.claim_no} line {r.LINE} {r.claim_date} {r.qty_claimed} packs {r.status}" for r in prev.itertuples()) or "none")
               + f" → cumulative claimed {sum(n(q) for q in live.qty_claimed) + n(c.qty_claimed):,.0f} packs")
    return "\n".join(out)


# ---------- emails
def batch_line(b):
    if b in B.index:
        r = B.loc[b]
        return (f"batch_master.csv line {r.LINE}: {b} = {r.sku_code} ({S.loc[r.sku_code, 'product_description']}, "
                f"pack '{S.loc[r.sku_code, 'pack']}'), expiry {r.expiry_date}")
    near = [x for x in B.index if len(x) == len(b) and sum(p != q for p, q in zip(x, b)) == 1]
    return f"{b} not in batch_master.csv; one character away: {', '.join(f'{x} ({B.loc[x].sku_code})' for x in near) or 'none'}"


def email_sheet(eid, stk=None, b=None, i=None):
    e = emails.loc[eid]
    out = [f"### {eid} ({e.received_date}, from {e.from_name}, mailbox code '{e.stockist_code_by_mailbox_rule or 'blank'}')",
           "> " + e.body.replace("\n", "\n> ")]
    if b:
        out.append("- " + batch_line(b))
        if b in B.index:
            d = (dt(e.received_date) - B.loc[b].EXP).days
            out.append(f"- Email date vs expiry: {abs(d)} days {'before' if d <= 0 else 'after'} expiry")
        if stk:
            tot, lines = supplied(stk, b)
            out.append(f"- Supplied to {stk}, batch {b}: {tot:,.0f} packs incl. free (primary_sales.csv lines {', '.join(map(str, lines)) or 'none'})")
            p = prior_claims(stk, b)
            out.append(f"- Earlier claims on {stk}/{b}: " + ("; ".join(f"{r.claim_no} line {r.LINE} {r.claim_date} {r.qty_claimed} packs {r.status}" for r in p.itertuples()) or "none"))
        if i:
            iv = sales[sales.INVNO == inv(i)]
            hit = iv[(iv.STK == (stk or "")) & (iv.BATCH == b)]
            out.append(f"- Invoice {i}: " + ("not in primary_sales.csv" if iv.empty else
                       f"lines {', '.join(map(str, iv.LINE.head(3)))}, to {', '.join(sorted(set(iv.STK)))}, dated {iv.invoice_date.iloc[0]}; "
                       f"carries {b}{' for ' + stk if stk else ''}: {'yes' if not hit.empty else 'NO'}"))
    return "\n".join(out)


CLAIMS = ["CLM-2510-00070", "CLM-2510-00923", "CLM-2506-00615", "CLM-2510-04216", "CLM-2510-04398",
          "CLM-2605-04488", "CLM-2407-03249", "CLM-2607-02627", "CLM-2510-01222", "CLM-2606-02423"]
EMAILS = [("EML-008", "STK0047", "L2420268", "INV/N02/2505/036911"), ("EML-007", "STK0148", "K23O0830", None),
          ("EML-006", "STK0043", None, None), ("EML-017", "STK0110", "K2430146", "INV/S01/2502/029631"),
          ("EML-014", "STK0119", "M2400719", "INV/S01/2506/041964"), ("EML-021", "STK0102", "G2420385", None),
          ("EML-011", None, "L2360245", "INV/N01/2406/005417"), ("EML-013", "STK0146", "L2430266", "INV/S02/2504/036190"),
          ("EML-027", None, None, None), ("EML-028", None, None, None)]


def pending_sample():
    p = claims[claims.status.str.strip() == "Pending"].sort_values("claim_no")
    return list(p.sample(PENDING_SAMPLE_SIZE, random_state=PENDING_SAMPLE_SEED).claim_no.str.strip())


def main():
    parts = ["# Hand checks", "",
             "Raw rows and arithmetic behind each expected answer in `check_set.csv`. Produced by `checks/hand_check.py`, "
             "which imports nothing from the pilot. Line numbers are lines in the original CSV (header = line 1).", "",
             "## Register claims", ""] + [claim_sheet(c) + "\n" for c in CLAIMS]
    parts += ["## Emails", ""] + [email_sheet(*e) + "\n" for e in EMAILS]
    a = sales[(sales.STK == "STK0043") & (sales.sku_code.str.strip() == "PFL1503") & (sales.ID.dt.strftime("%Y-%m") == "2024-04")]
    parts += ["### Extra facts", f"- EML-006: STK0043 bought PFL1503 (Amlodipine 5 mg) in April 2024 on "
              + "; ".join(f"{r.invoice_no} line {r.LINE}, batch {r.batch_no}, {r.invoiced_qty} packs" for r in a.itertuples()),
              "- EML-011: 'Sai Distributors' in stockist_master.csv: " + "; ".join(
                  f"{r.stockist_code} {r.city} (line {r.LINE})" for r in stock[stock.stockist_name.str.strip() == "Sai Distributors"].itertuples()),
              f"- EML-027: CLM-2609-99999 in the register: {(claims.claim_no.str.strip() == 'CLM-2609-99999').any()}",
              f"- EML-013: PFL1302 Cetirizine syrup pack is '{S.loc['PFL1302', 'pack']}'", ""]
    sample = pending_sample()
    parts += [f"## Pending queue sample (random {PENDING_SAMPLE_SIZE}, seed {PENDING_SAMPLE_SEED})", ""] + [claim_sheet(c) + "\n" for c in sample]
    OUT.write_text("\n".join(parts), encoding="utf-8")
    print(f"wrote {OUT} ({len(CLAIMS)} claims, {len(EMAILS)} emails, pending sample {sample})")


if __name__ == "__main__":
    main()
