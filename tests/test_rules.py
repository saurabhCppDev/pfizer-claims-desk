"""One test per rule, at the limit and either side of it. No data files, no model."""
from datetime import date, timedelta

from agent import rules as R

EXP = date(2026, 6, 30)


def win(days_from_expiry, claim_type="Near expiry", **kw):
    return R.window_check(claim_type, EXP + timedelta(days=days_from_expiry), expiry=EXP, **kw)


# ---- §5.2 expiry windows
def test_near_expiry_window_opens_90_days_before_expiry():
    assert win(-91)["status"] == R.FAIL
    assert win(-90)["status"] == R.PASS
    assert win(-89)["status"] == R.PASS


def test_expired_window_closes_90_days_after_expiry():
    assert win(89, "Expired")["status"] == R.PASS
    assert win(90, "Expired")["status"] == R.PASS
    assert win(91, "Expired")["status"] == R.FAIL


def test_type_comes_from_dates_not_label():
    on_expiry_day = win(0, "Near expiry")
    day_after = win(1, "Near expiry")
    assert on_expiry_day["status"] == R.PASS and not on_expiry_day["notes"]
    assert day_after["status"] == R.PASS
    assert "dates make it 'Expired'" in day_after["notes"][0]


def old_data(check):
    return "PREDATES_DATA_TO_PERSON" in [c["rule"] for c in check["cite"]]


def test_unknown_expiry_goes_to_a_person_not_rejected():
    r = R.window_check("Expired", date(2024, 7, 1), expiry=None)
    assert r["status"] == R.PERSON and old_data(r) and "batch predates the data" in r["detail"]


def test_resent_claim_is_judged_on_original_date():
    late = EXP + timedelta(days=120)
    r = R.window_check("Expired", late, expiry=EXP, original_claim_date=EXP + timedelta(days=30))
    assert r["status"] == R.PASS
    assert "judged on that date" in r["notes"][0]


# ---- §5.2 breakage / short supply: 7 days from invoice
INV = date(2026, 8, 20)


def transit(days, **kw):
    return R.window_check("Breakage in transit", INV + timedelta(days=days), invoice_date=INV, **kw)


def test_transit_claim_window_is_7_days_from_invoice():
    assert transit(7)["status"] == R.PASS
    assert transit(8)["status"] == R.FAIL


def test_long_transit_stockist_gets_a_note_but_still_fails():
    r = transit(9, long_transit=True)
    assert r["status"] == R.FAIL
    assert "long road route" in r["notes"][0] and "still runs from the invoice" in r["notes"][0]


def test_late_transit_claim_cites_the_keep_it_in_proportion_answer():
    assert "TRANSIT_FLAG_IN_PROPORTION" in [c["rule"] for c in transit(8)["cite"]]


def test_transit_claim_without_invoice_goes_to_person():
    r = R.window_check("Short supply", INV, has_invoice_ref=False)
    assert r["status"] == R.PERSON
    assert "NO_INVOICE_TO_FINANCE" in [c["rule"] for c in r["cite"]]


def test_transit_claim_on_old_invoice_goes_to_a_person():
    r = R.window_check("Short supply", INV, invoice_predates_data=True)
    assert r["status"] == R.PERSON and old_data(r)


# ---- §5.3 / §5.4 invoice
def inv(**kw):
    base = dict(ref="INV/E01/2508/000001", predates_data=False, invoice_found=True, stockist_on_invoice=True,
                batch_on_invoice=True, batch_invoiced_to_stockist=True)
    return R.invoice_check(**(base | kw))


def test_invoice_that_matches_passes():
    assert inv()["status"] == R.PASS


def test_no_invoice_reference_always_needs_a_person():
    r = inv(ref="")
    assert r["status"] == R.PERSON and "Finance decides" in r["detail"]
    assert r["cite"][0]["rule"] == "NO_INVOICE_TO_FINANCE" and r["cite"][0]["status"] == "confirmed"
    assert "was NOT invoiced" in inv(ref="", batch_invoiced_to_stockist=False)["detail"]


def test_invoice_before_april_2024_goes_to_a_person():
    r = inv(predates_data=True)
    assert r["status"] == R.PERSON and old_data(r)


def test_wrong_invoice_fails():
    assert inv(invoice_found=False)["status"] == R.FAIL
    assert inv(stockist_on_invoice=False)["status"] == R.FAIL
    assert inv(batch_on_invoice=False)["status"] == R.FAIL


# ---- §5.5 quantity, cumulative
def test_quantity_at_limit_passes_one_over_fails():
    assert R.quantity_check(60, 40, supplied=100, batch_predates_sales=False)["status"] == R.PASS
    assert R.quantity_check(61, 40, supplied=100, batch_predates_sales=False)["status"] == R.FAIL


def test_batch_never_sold_to_stockist_fails_unless_it_predates_sales():
    assert R.quantity_check(10, 0, supplied=None, batch_predates_sales=False)["status"] == R.FAIL
    r = R.quantity_check(10, 0, supplied=None, batch_predates_sales=True)
    assert r["status"] == R.PERSON and old_data(r)


# ---- repeat
def test_no_earlier_claim_passes():
    assert R.repeat_check([])["status"] == R.PASS


def test_earlier_claim_goes_to_person_and_same_qty_is_called_out():
    earlier = [{"claim_no": "CLM-1", "status": "Credited", "qty": 272, "credit_note_no": "CN/1"}]
    r = R.repeat_check(earlier, this_qty=272)
    assert r["status"] == R.PERSON
    assert "likely the same goods claimed twice" in r["notes"][0]


# ---- decide
def ck(status):
    return {"check": "x", "status": status, "detail": status}


def test_decide_precedence():
    assert R.decide([ck("pass")] * 4)["outcome"] == "Approve"
    assert R.decide([ck("pass"), ck("person")])["outcome"] == "Needs a person"
    assert R.decide([ck("person"), ck("fail")])["outcome"] == "Recommend reject"


def test_data_older_than_the_extracts_goes_to_a_person_and_cites_why():
    old = R.invoice_check("INV/W01/2302/002323", predates_data=True, invoice_found=False, stockist_on_invoice=False,
                          batch_on_invoice=False, batch_invoiced_to_stockist=False)
    d = R.decide([ck("pass"), old])
    assert d["outcome"] == "Needs a person" and "PREDATES_DATA_TO_PERSON" in d["cite"]
    assert "PREDATES_DATA_TO_PERSON" not in R.decide([ck("pass"), ck("person")])["cite"]


def test_every_rule_cites_a_source():
    for r in [win(0), inv(), R.quantity_check(1, 0, 5, False), R.repeat_check([])]:
        assert r["cite"] and all(c["source"] and c["where"] for c in r["cite"])
