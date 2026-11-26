"""Problems #28-#34 (case-study-problems.md, Part 1): what the tool now does about each, checked against the data."""
import pandas as pd
import pytest
from fastapi.testclient import TestClient

import config as C
from agent import cnf_claims as K
from agent import data as D
from agent import money, obs
from agent import network_graph as N
from agent import stockist as S


def test_28_clean_claims_past_30_days_can_be_credited_now():
    with obs.quiet():
        now = money.credit_now()
    assert now["claims"] == 78 and round(now["value"] / 1e5, 1) == 21.1 and now["late"] == 129 and now["oldest_days"] == 111
    with obs.quiet():
        pools = money.pools(N.run("2026-09-30"))["rows"]
    assert pools[0]["pool"].startswith("Clean claims past 30 days") and pools[0]["view"] == "#pending"


def test_29_a_credit_note_goes_only_to_the_invoiced_stockist():
    assert C.RULES["CREDIT_ONLY_TO_INVOICED_STOCKIST"]["clause"] == "§8.3"
    from agent import answers as A
    facts, says, _ = A.claim_preview("STK0063", "H2510160", ["INV/E01/2512/057739"])
    assert "only to the stockist invoiced, STK0063 (§8.3)" in says[0] and "Neha rules" in says[0]


def test_30_every_remark_in_the_register_is_classified():
    remarks = D.claims().remarks.fillna("").str.strip()
    assert set(remarks[remarks != ""].unique()) == set(C.REMARK_EVIDENCE)          # the ten phrases, no more
    assert K.remark_kind("Verified") == "generic" and K.remark_kind("Stock counted at C&F") == "names_check"
    assert K.remark_kind(None) == "none" and K.remark_kind(float("nan")) == "none"
    v = K.verification("CF-E01", pd.Timestamp("2025-09-30"), pd.Timestamp("2026-09-30"))
    assert v["claims"] == sum(r["claims"] for r in v["rows"]) and 0.45 < v["named_share"] < 0.55


def test_31_each_monthly_certificate_lists_the_credited_claims():
    end = pd.Timestamp("2026-09-30")
    x = K.destruction_due("CF-E01", end - pd.DateOffset(months=12), end)
    rows = K.destruction_rows("CF-E01", end - pd.DateOffset(months=12), end)
    assert x["claims"] == len(rows) == sum(m["claims"] for m in x["months"]) and len(x["months"]) == 12
    assert all(r["register_row"] and r["credit_note_date"] for r in rows)


def test_32_provision_inputs_tie_to_the_register_and_quote_the_qbr():
    with obs.quiet():
        p = money.provision()
    assert p["qbr"]["closing"] == 2.45e7 and p["qbr"]["opening"] + p["qbr"]["charged"] - p["qbr"]["utilised"] == pytest.approx(2.45e7)
    assert p["pending"]["claims"] == 360 and sum(o["claims"] for o in p["pending"]["by_outcome"].values()) == 360
    q1 = next(q for q in p["quarters"] if q["quarter"] == "FY27Q1")
    assert round(q1["logged_ne"] / 1e7, 2) == 1.41                                  # the QBR's ₹1.41 cr, from the rows


def test_33_each_cut_sku_says_what_the_stockist_can_be_told():
    with obs.quiet():
        p = S.profile("STK0007")
    ans = {u["sku_code"]: u["answer"]["status"] for u in p["orders"]["cut_skus"]}
    assert ans["PFL1002"] == "cdc" and ans["PFL1101"] == "move"                     # Amox-Clav: nowhere; B-complex: Kolkata
    assert "central warehouse" in p["draft"] and p["draft"].startswith("Dear Ganesh Pharma Traders")
    net = [{"cnf_code": "CF-N01", "packs": 10.0, "months": 1.0, "return": None}]
    assert S.supply_answer(net, "CF-N01", "30-09-2026")["status"] == "now"


def test_34_the_scheme_overlay_splits_the_spike_by_cnf():
    with obs.quiet():
        a = N.run("2026-09-30")["allocation"]
    assert a["overlay_months"] == ["2025-12", "2026-03", "2026-06", "2026-09"]
    top = a["overlay"][0]
    assert top["times"] > 1.5 and abs(sum(top["by_cnf"].values()) - 1) < 0.01


def test_the_new_routes_answer():
    from app import app
    c = TestClient(app)
    assert "claims_duties" in c.get("/api/stock/CF-E01").json()
    assert c.get("/api/destruction.csv?cnf=CF-E01").text.startswith("certificate_month,cnf_code,claim_no")
    m = c.get("/api/money").json()
    assert m["credit_now"]["claims"] == 78 and "provision" in m
