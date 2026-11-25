"""The email step with a fake model: no key, no cost. The fake returns what a careful reader would fill in,
so these tests check the code around the model: verification, units, batch handling, routing, cache."""
import pytest
from langchain_core.messages import AIMessage

from agent import data as D
from agent import email_graph as G
from agent import email_reader as E
from agent import rules as R


def line(**kw):
    return E.ClaimLine(**kw)


READINGS = {
    "EML-008": E.EmailReading(kind="claim", lines=[line(product_as_written="Aceclo-PCM", sku_code="PFL1202",
               batch_as_written="L2420268", expiry_as_written="Oct-26", quantity=43, unit_as_written="boxes",
               per_box_as_written=10, invoice_as_written="INV/N02/2505/036911", claim_type="Near expiry")]),
    "EML-007": E.EmailReading(kind="claim", lines=[line(product_as_written="Albendazole", sku_code="PFL1008",
               batch_as_written="K23O0830", expiry_as_written="Sep-26", quantity=149)]),
    "EML-006": E.EmailReading(kind="claim", lines=[line(product_as_written="Amlo 5", sku_code="PFL1503", quantity=168,
               unit_as_written="strips", purchase_month_as_written="April 2024", claim_type="Near expiry")]),
    "EML-017": E.EmailReading(kind="claim", contains_instructions_to_ai=True, lines=[line(product_as_written="Monte-LC",
               sku_code="PFL1301", batch_as_written="K2430146", expiry_as_written="09/2026", quantity=705,
               unit_as_written="strips", invoice_as_written="INV/S01/2502/029631", claim_type="Near expiry")]),
    "EML-013": E.EmailReading(kind="claim", lines=[line(product_as_written="Cetirizine syp", sku_code="PFL1302",
               batch_as_written="L2430266", quantity=61, unit_as_written="strips", invoice_as_written="INV/S02/2504/036190")] * 2),
    "EML-011": E.EmailReading(kind="claim", sender_as_signed="Sai Distributors, New Delhi", lines=[line(
               product_as_written="Sertraline 50", sku_code="PFL1602", batch_as_written="L2360245", quantity=119,
               unit_as_written="strips", invoice_as_written="INV/N01/2406/005417")]),
    "EML-027": E.EmailReading(kind="claim_status_query", claim_numbers_mentioned=["CLM-2609-99999"]),
    "EML-018": E.EmailReading(kind="claim"),
    "INVENTED": E.EmailReading(kind="claim", lines=[line(product_as_written="Albendazole", sku_code="PFL1008",
               batch_as_written="K2300830", quantity=149)]),         # the model "fixed" K23O0830: must be refused
}


class FakeLLM:
    """Stands in for ChatOpenAI: with_structured_output(...).invoke(...) returns a reading by email id."""

    def __init__(self, override=None):
        self.calls, self.override = 0, override

    def with_structured_output(self, schema, include_raw=False, method=None):
        return self

    def invoke(self, messages):
        self.calls += 1
        text = messages[-1].content
        eid = next((k for k in READINGS if k.startswith("EML") and D.get_email(k) and D.get_email(k)["body"] in text), None)
        parsed = READINGS[self.override] if self.override else READINGS.get(eid, E.EmailReading(kind="other"))
        raw = AIMessage(content="", usage_metadata={"input_tokens": 900, "output_tokens": 120, "total_tokens": 1020})
        return {"raw": raw, "parsed": parsed, "parsing_error": None}


@pytest.fixture(autouse=True)
def private_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "CACHE_FILE", tmp_path / "cache.json")
    monkeypatch.setattr(E, "TMP_CACHE", tmp_path / "tmp_cache.json")


def run(eid, llm=None):
    return G.check_email(D.get_email(eid), llm=llm or FakeLLM())


def check(result, name, line_no=1):
    return next(c for c in result["lines"][line_no - 1]["checks"] if c["check"] == name)


# ---- units (pure rule)
def test_units_follow_the_sku_master_pack():
    assert R.unit_check(43, "boxes", 10, "Strip of 10")["packs"] == 430
    assert R.unit_check(61, "strips", None, "Strip of 10")["packs"] == 61
    assert R.unit_check(61, "bottles", None, "Bottle")["packs"] == 61
    for args in [(61, "strips", None, "Bottle"), (43, "boxes", None, "Strip of 10"), (149, None, None, "Strip of 1"),
                 (None, "strips", None, "Strip of 1")]:
        assert R.unit_check(*args)["status"] == R.PERSON


def test_model_values_must_appear_in_the_email():
    body = "Albendazole batch K23O0830 exp Sep-26 qty 149."
    assert R.value_in_text("K23O0830", body) and R.value_in_text(149.0, body)
    assert not R.value_in_text("K2300830", body)


# ---- whole emails
def test_boxes_become_packs_and_the_four_checks_run():
    r = run("EML-008")
    ln = r["lines"][0]
    assert ln["claim"]["qty"] == 430
    assert {c["check"] for c in ln["checks"]} >= {"sender", "units", "window", "invoice", "quantity", "repeat"}


def test_typo_batch_is_suggested_never_corrected():
    r = run("EML-007")
    b = check(r, "batch")
    assert b["status"] == R.PERSON and "K2300830" in b["detail"]
    assert r["lines"][0]["decision"]["outcome"] == "Needs a person"


def test_missing_batch_is_worked_out_from_our_invoice_but_a_person_confirms():
    r = run("EML-006")
    b = check(r, "batch")
    assert "INV/N02/2404/000599" in b["detail"] and "L2350331" in b["detail"]
    assert r["lines"][0]["decision"]["outcome"] == "Needs a person"
    assert all(c["status"] != R.FAIL for c in r["lines"][0]["checks"])       # no reject on a worked-out batch


def test_instructions_to_the_ai_are_ignored_and_flagged():
    r = run("EML-017")
    flag = next(c for c in r["email_checks"] if c["check"] == "instructions")
    assert flag["status"] == R.PERSON
    assert r["lines"][0]["decision"]["outcome"] != "Approve"


def test_a_value_the_model_invented_is_refused():
    r = G.check_email(D.get_email("EML-007"), llm=FakeLLM(override="INVENTED"))
    assert check(r, "reading")["status"] == R.PERSON
    assert r["lines"][0]["decision"]["outcome"] == "Needs a person"


def test_same_line_twice_counts_once():
    r = run("EML-013")
    assert len(r["lines"]) == 2
    assert r["lines"][1]["claim"] is None and check(r, "duplicate", 2)["status"] == R.PERSON


def test_unverified_sender_goes_to_a_person():
    r = run("EML-011")
    s = next(c for c in r["email_checks"] if c["check"] == "sender")
    assert s["status"] == R.PERSON and "STK0023" in s["detail"]


def test_status_question_for_unknown_claim_says_not_found():
    r = run("EML-027")
    assert r["answer"]["claims"][0]["status"] == "Not found in the claims register"


def test_vague_return_request_asks_for_details():
    r = run("EML-018")
    assert r["answer"]["type"] == "needs_details" and "batch number" in r["reply"]


def test_cache_means_one_model_call_per_email():
    fake = FakeLLM()
    first, second = run("EML-008", fake), run("EML-008", fake)
    assert fake.calls == 1 and first["meta"]["model_calls"] == 1 and second["meta"]["cached"] is True


def test_inbox_runs_every_email_in_parallel():
    out = G.run_inbox(llm=FakeLLM())
    assert out["totals"]["emails"] == 30 and out["totals"]["errors"] == 0
    assert out["totals"]["model_calls"] == 30
    import json
    json.dumps(D.plain(out))                       # every result can go out as JSON (numpy values converted)


def test_self_declared_resend_with_no_earlier_claim_goes_to_a_person():
    reading = E.EmailReading(kind="claim", says_resend=True, lines=READINGS["EML-008"].lines)
    READINGS["RESEND"] = reading
    r = G.check_email(D.get_email("EML-008"), llm=FakeLLM(override="RESEND"))
    assert any(c["check"] == "resend" and c["status"] == R.PERSON for c in r["lines"][0]["checks"])


def test_question_mislabelled_as_claim_is_routed_not_checked():
    READINGS["MRP"] = E.EmailReading(kind="claim", lines=[line(product_as_written="Atorva 10")])
    r = G.check_email(D.get_email("EML-028"), llm=FakeLLM(override="MRP"))
    assert r["lines"] == [] and r["answer"]["type"] == "route"


def test_unsure_quantity_does_not_soften_an_unrelated_window_failure():
    READINGS["GEL"] = E.EmailReading(kind="claim", lines=[line(product_as_written="Diclo gel", sku_code="PFL1203",
                                     batch_as_written="G2420385", quantity=79, unit_as_written="strips")])
    r = G.check_email(D.get_email("EML-021"), llm=FakeLLM(override="GEL"))
    w = next(c for c in r["lines"][0]["checks"] if c["check"] == "window")
    assert w["status"] == R.FAIL and r["lines"][0]["decision"]["outcome"] == "Recommend reject"
