"""The second inbox: the real messages in the case pack (inbox export and voice notes), with a fake model that fills
in what a careful reader would. These check the code around the model: identifiers, sender, routing and the answers,
against what the data says about each situation."""
import pytest
from langchain_core.messages import AIMessage

from agent import email_reader as E
from agent import message_graph as M

P = E.Product
READINGS = {
    "MSG-01": E.MessageReading(kind="short_expiry_complaint", sender_role="stockist", invoices_mentioned=["INV/E01/2606/076199"],
                               batches_mentioned=["E2540483"], products=[P(as_written="Ondansetron 4 ODT", sku_code="PFL1404")]),
    "MSG-02": E.MessageReading(kind="stock_shortage", sender_role="stockist", places_mentioned=["Lucknow C&F"],
                               products=[P(as_written="Amoxicillin Clav 625", sku_code="PFL1002"),
                                         P(as_written="Azithromycin 500", sku_code="PFL1001"),
                                         P(as_written="B-complex", sku_code="PFL1101")]),
    "MSG-05": E.MessageReading(kind="allocation_or_capacity", sender_role="head_office", asks=["Send the SKU list"]),
    "MSG-07": E.MessageReading(kind="claim_query", sender_role="cnf_agent", asks=["How to recover the second credit"]),
    "MSG-08": E.MessageReading(kind="claim", sender_role="stockist", says_resend=True, mentions_verbal_approval=True,
                               lines=[E.ClaimLine(product_as_written="Montelukast Levocetirizine", sku_code="PFL1301",
                                                  batch_as_written="B2430142", claim_type="Near expiry")]),
    "MSG-11": E.MessageReading(kind="scheme_approval", sender_role="head_office"),
    "MSG-15": E.MessageReading(kind="claims_approval", sender_role="head_office"),
    "MSG-19": E.MessageReading(kind="claim_query", sender_role="stockist", claim_numbers_mentioned=["CLM-2607-02627"]),
    "MSG-25": E.MessageReading(kind="scheme_question", sender_role="stockist", field_promised_returns=True,
                               invoices_mentioned=["INV/E01/2512/057739"], batches_mentioned=["H2510160"],
                               products=[P(as_written="B-complex", sku_code="PFL1101")]),
    "VOICE-01": E.MessageReading(kind="stock_shortage", sender_role="stockist", sender_as_signed="Gupta, Royal Pharma, Gorakhpur",
                                 products=[P(as_written="Amox-Clav", sku_code="PFL1002"), P(as_written="Azithro", sku_code="PFL1001")]),
    "VOICE-03": E.MessageReading(kind="scheme_question", sender_role="field_sales", sender_as_signed="Kiran",
                                 field_promised_returns=True, stockists_mentioned=["New Enterprise, Guntur"]),
    "VOICE-04": E.MessageReading(kind="claim_query", sender_role="stockist", says_resend=True, mentions_verbal_approval=True,
                                 sender_as_signed="Srinivas, Accounts, Matrix Medicos, Vijayawada",
                                 claim_numbers_mentioned=["CLM260702627"]),
    "VOICE-06": E.MessageReading(kind="picking_or_fefo", sender_role="cnf_agent", places_mentioned=["Hooghly godown"]),
    "INVENTED": E.MessageReading(kind="claim_query", claim_numbers_mentioned=["CLM-2607-99999"]),   # not in the text
}


class FakeLLM:
    def __init__(self, override=None):
        self.calls, self.override = 0, override

    def with_structured_output(self, schema, include_raw=False, method=None):
        assert schema is E.MessageReading
        return self

    def invoke(self, messages):
        self.calls += 1
        text = messages[-1].content
        mid = next((k for k in READINGS if M.get_message(k) and M.get_message(k)["body"] in text), None)
        parsed = READINGS[self.override] if self.override else READINGS.get(mid, E.MessageReading(kind="information"))
        raw = AIMessage(content="", usage_metadata={"input_tokens": 1200, "output_tokens": 150, "total_tokens": 1350})
        return {"raw": raw, "parsed": parsed, "parsing_error": None}


@pytest.fixture(autouse=True)
def private_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "CACHE_FILE", tmp_path / "cache.json")
    monkeypatch.setattr(E, "TMP_CACHE", tmp_path / "tmp_cache.json")


def run(mid, override=None):
    return M.check_message(M.get_message(mid), llm=FakeLLM(override))


def one(r, kind=None):
    """The answer of one kind (a message can get two: a take-back promise always goes to the scheme desk too)."""
    assert len(r["answers"]) >= 1
    return next(a for a in r["answers"] if kind is None or a["kind"] == kind) if kind else r["answers"][0]


def said(r):
    return " ".join(a["summary"] for a in r["answers"])


def test_the_file_holds_every_message_of_the_export_and_every_voice_note():
    ms = M.messages()
    assert sum(m["channel"] == "email" for m in ms) == 26 and sum(m["channel"] != "email" for m in ms) == 6
    assert M.get_message("MSG-15")["body"] == "Approved." and M.get_message("VOICE-06")["language"] == "Bengali"
    assert [x["message_id"] for x in M.thread(M.get_message("MSG-05"))] == ["MSG-03", "MSG-04"]


def test_annapurna_short_expiry_is_answered_from_the_invoice():
    a = one(run("MSG-01"))
    assert a["desk"] == "Stock" and "2 of 2 batch lines" in a["summary"] and "refuse" in a["summary"]
    assert any("43.5%" in f["value"] for f in a["facts"]) and a["draft"]


def test_a_stock_out_shows_that_no_cnf_held_amox_clav():
    r = run("VOICE-01")
    assert r["found"]["stockist"] == "STK0152"                         # 'Royal Pharma, Gorakhpur' -> Royal Pharma Traders
    a = one(r)
    assert "No C&F held any" in a["summary"] and "PFL1002" in a["summary"] and "CDC" in a["summary"]
    assert run("MSG-02")["found"]["as_of"] == "31-07-2026"              # 3 Aug: the snapshot before it, not today's


def test_a_reply_in_a_thread_takes_the_cnf_from_the_first_message():
    r = run("MSG-05")                                                   # 'Send me the SKU list.' and nothing else
    assert r["found"]["cnfs"] == ["CF-E01"] and "SKU list" in " ".join(f["label"] for f in one(r)["facts"])


def test_recovery_of_a_double_credit_names_the_batches():
    a = one(run("MSG-07"))                                              # subject: RE: Query on claims STK0025
    assert "STK0025" in a["summary"] and "§3.3" in a["summary"]


def test_a_resent_claim_finds_three_earlier_credits_and_flags_the_phone_approval():
    r = run("MSG-08")
    assert r["lines"] and r["lines"][0]["decision"]["outcome"] == "Needs a person"
    q = next(a for a in r["answers"] if a["kind"] == "claim_query")
    assert "credited to STK0007 3 times" in q["summary"] and "phone" in q["summary"]
    assert any(c["check"] == "approval" for c in r["checks"])


def test_a_scheme_for_approval_gets_its_expiry_cost():
    a = one(run("MSG-11"))
    assert a["desk"] == "Schemes" and "FY27Q1" in a["summary"] and "returns as NE/expiry" in a["summary"]
    assert any(f["label"].startswith("Free goods at 4.1%") for f in a["facts"])


def test_a_bare_approved_can_pass_no_claim():
    a = one(run("MSG-15"))
    assert "names no claim" in a["summary"] and "CF-N02" in a["facts"][0]["label"] and "August 2026" in a["facts"][0]["label"]


def test_matrix_medicos_claim_passes_every_check_and_is_overdue():
    a = one(run("MSG-19"))
    assert "passes every check" in a["summary"] and "43 days old on 10-09-2026" in a["summary"]
    v = one(run("VOICE-04"))                                            # the call: hyphens dropped, resend and phone approval
    assert "passes every check" in v["summary"] and "Don't send the claim again" not in v["summary"]
    assert any("don't send the claim again" in d for d in v["draft"]) and "phone" in v["summary"]


def test_om_distributors_claim_window_and_the_salesmans_promise():
    r = run("MSG-25")                                                  # read as a scheme question naming a batch
    assert {a["kind"] for a in r["answers"]} == {"scheme_question", "claim_query"}
    assert "02-11-2026" in said(r) and "6,048 packs" in said(r) and "Arjun" in said(r)
    assert any(c["check"] == "promise" for c in r["checks"]) and "Also for Arjun Sethi" in r["reply"]


def test_kirans_voice_note_finds_new_enterprises_and_its_cover():
    r = run("VOICE-03")
    assert r["found"]["stockists"] == ["STK0140"] and not r["found"]["external"] and r["reply"].startswith("NOTE for")
    assert "QS-FY27Q2" in " ".join(f["value"] for f in one(r, "scheme_question")["facts"])


def test_hooghly_is_told_to_pick_the_oldest_lots():
    a = one(run("VOICE-06"))
    assert a["summary"].startswith("Yes: pick the oldest lots") and a["desk"] == "Stock"


def test_gurvit_hears_about_his_monte_lc_not_just_amox_clav():
    READINGS["VOICE-02"] = E.MessageReading(kind="stock_shortage", sender_role="stockist",
                                            sender_as_signed="Gurvit, Ganesh Pharma Traders, Ludhiana",
                                            products=[P(as_written="Monte-LC", sku_code="PFL1301"), P(as_written="Amox-Clav", sku_code="PFL1002")])
    r = run("VOICE-02")
    assert r["found"]["stockist"] == "STK0007"                         # a namesake in Coimbatore is ruled out
    assert "PFL1002" in said(r) and "estimated 2.9 months of Montelukast" in said(r)


def test_a_cnf_or_a_colleague_gets_a_note_not_a_reply():
    READINGS["MSG-07"] = E.MessageReading(kind="claim_query", sender_role="stockist", claim_numbers_mentioned=["STK0025"])
    r = run("MSG-07")                                                   # the model mistook a stockist code for a claim
    assert r["found"]["claims"] == [] and not r["found"]["external"] and r["reply"].startswith("NOTE for")
    assert "STK0025 has" in said(r) and "credited more than once" in said(r)


def test_a_claim_number_the_model_invents_is_not_used():
    r = run("MSG-19", override="INVENTED")
    assert "CLM-2607-99999" not in r["found"]["claims"] and r["found"]["claims"] == ["CLM-2607-02627"]


def test_a_message_read_once_is_never_paid_for_again():
    llm = FakeLLM()
    M.check_message(M.get_message("MSG-23"), llm=llm)
    M.check_message(M.get_message("MSG-23"), llm=llm)
    assert llm.calls == 1
