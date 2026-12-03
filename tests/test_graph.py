"""Real claims from the register through the whole graph. These are also the first rows of the check set."""
import pytest

from agent.graph import check_claim

CASES = [
    ("CLM-2510-00070", "Approve", None),
    ("CLM-2510-00923", "Recommend reject", "quantity"),          # 1,013 packs claimed vs 928 invoiced
    ("CLM-2506-00615", "Recommend reject", "window"),            # 152 days after expiry
    ("CLM-2510-04216", "Recommend reject", "window"),            # breakage 21 days after invoice
    ("CLM-2510-04398", "Needs a person", "invoice"),             # no invoice reference
    ("CLM-2605-04488", "Needs a person", "repeat"),              # STK0025 / F2440122, inbox 11-12 Aug
    ("CLM-2407-03249", "Needs a person", "invoice"),            # batch and invoice older than the extracts
]


@pytest.mark.parametrize("claim_no,outcome,check", CASES)
def test_known_claims(claim_no, outcome, check):
    r = check_claim(claim_no)
    assert r["decision"]["outcome"] == outcome
    if check:
        assert any(c["check"] == check and c["status"] != "pass" for c in r["checks"])


def test_claim_older_than_the_extracts_goes_to_a_person_never_rejected():
    r = check_claim("CLM-2407-03249")
    assert r["decision"]["outcome"] == "Needs a person"
    assert "PREDATES_DATA_TO_PERSON" in [c["rule"] for c in r["decision"]["cite"]]
    assert {c["check"]: c["status"] for c in r["checks"]} == {"window": "person", "invoice": "person",
                                                              "quantity": "person", "repeat": "pass"}


def test_stk0025_double_claim_is_called_out():
    r = check_claim("CLM-2605-04488")
    rep = next(c for c in r["checks"] if c["check"] == "repeat")
    assert "CLM-2603-01616" in rep["detail"]
    assert "likely the same goods claimed twice" in rep["notes"][0]
    assert "reverse it against" in r["decision"]["money"]["note"]


def test_unrelated_earlier_claim_does_not_move_the_window_date():
    # STK0006 / D2410389: a breakage claim a year earlier must not be treated as the original of this expiry claim
    w = next(c for c in check_claim("CLM-2510-00837")["checks"] if c["check"] == "window")
    assert w["status"] == "pass"


def test_unknown_claim_is_not_found_not_guessed():
    r = check_claim("CLM-0000-00000")
    assert r["decision"]["outcome"] == "Not found" and r["claim"] is None and r["checks"] == []


def test_every_check_shows_where_its_facts_came_from():
    r = check_claim("CLM-2510-00923")
    assert len(r["checks"]) == 4
    for c in r["checks"]:
        assert c["cite"]
        for ev in c["evidence"]:
            assert ev["file"].endswith(".csv") and ev["row"] >= 2


def test_checks_come_back_in_a_fixed_order_and_rupees_use_indian_grouping():
    from agent.graph import inr
    r = check_claim("CLM-2510-00923")
    assert [c["check"] for c in r["checks"]] == ["window", "invoice", "quantity", "repeat"]
    assert inr(110162.4) == "₹1,10,162.40" and inr(999) == "₹999.00" and inr(12345678) == "₹1,23,45,678.00"
