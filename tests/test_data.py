"""Cleaning rules: each data trap in the pack has a test. Reads data/, never writes to it."""
import csv

import pandas as pd

from agent import data as D


def test_three_date_formats_parse_and_iso_is_not_swapped():
    s = D.parse_dates(pd.Series(["01-04-2024", "2024-04-01", "01-Apr-2024"]))
    assert s.nunique() == 1 and s.iloc[0] == pd.Timestamp("2024-04-01")


def test_code_normalisers():
    assert D.norm_sku(pd.Series([" pfl-1303"])).iloc[0] == "PFL1303"
    assert D.norm_cnf(pd.Series(["CFE01", "cf-e01 "])).tolist() == ["CF-E01", "CF-E01"]
    assert D.norm_invoice(pd.Series(["inv-s02/2409/016101"])).iloc[0] == "INV/S02/2409/016101"
    assert D.to_number(pd.Series(["3,936.80", "", "NA"])).tolist()[0] == 3936.8


def test_duplicates_are_dropped():
    assert len(D.sales()) == 93063          # 93,809 raw - 745 exact - 1 after normalising
    assert len(D.claims()) == 4503          # 4,526 raw - 23 exact
    assert D.claims().claim_no.is_unique


def test_all_codes_join_their_masters_after_cleaning():
    s, c = D.sales(), D.claims()
    assert set(s.stockist_code) <= set(D.stockists().index)
    assert set(c.stockist_code) <= set(D.stockists().index)
    assert set(c.sku_code) <= set(D.skus().index)          # PFL-1303 style codes fixed


def test_blank_claim_values_are_filled_and_flagged():
    c = D.claims()
    assert c.claim_value.notna().all()
    assert int(c.claim_value_filled.sum()) == 135


def test_row_numbers_point_at_the_original_csv_line():
    with open(D.DATA / "expiry_claims.csv", newline="", encoding="utf-8") as f:
        lines = list(csv.reader(f))
    claim = D.get_claim("CLM-2510-00923")
    assert lines[claim["_row"] - 1][0] == "CLM-2510-00923"


def test_unknown_lookups_return_nothing_rather_than_a_guess():
    assert D.get_claim("CLM-0000-00000") is None
    assert D.get_batch("ZZ999") is None
    assert D.invoice_lines("INV/X00/0000/000000").empty


def test_claim_age_counts_to_the_credit_note_or_the_register_date():
    """§5.6: a credit note within 30 days. Matrix Medicos chased CLM-2607-02627 (claimed 29 Jul) on 10 Sep and 7 Oct."""
    assert D.register_date().strftime("%d-%m-%Y") == "30-09-2026"
    age = D.claim_age(D.get_claim("CLM260702627"))                 # hyphens dropped, as said on the call
    assert age == {"days": 63, "until": "the register date (30-09-2026)", "limit": 30, "over": True, "pending": True}
    rows = {r["claim_no"]: r for r in D.list_claims(status="Pending", limit=500)}
    assert rows["CLM-2607-02627"]["days_open"] == 63 and sum(r["days_open"] > 30 for r in rows.values()) == 129
