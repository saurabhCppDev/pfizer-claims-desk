"""A pasted claim never reaches the register, so a resent one is caught in the review log: the repeat check lists
earlier email lines on the same stockist and batch, the quantity total counts them, and a resend keeps its first
date. STK0019 bought batch C2620417 (99 strips, INV/N01/2609/083745) and has no claim on it in the register."""
import pytest
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from agent import email_graph as G
from agent import email_reader as E
from agent import review as V
from agent import rules as R

BATCH, INV = "C2620417", "INV/N01/2609/083745"          # expires 29-02-2028


class Fake:
    """Reads every email as one Near-expiry line of PFL1204 batch C2620417."""

    def __init__(self, qty, resend=False):
        self.reading = E.EmailReading(kind="claim", says_resend=resend, lines=[E.ClaimLine(
            product_as_written="PFL1204", sku_code="PFL1204", batch_as_written=BATCH, quantity=qty,
            unit_as_written="strips", invoice_as_written=INV, claim_type="Near expiry")])

    def with_structured_output(self, schema, include_raw=False, method=None):
        return self

    def invoke(self, messages):
        raw = AIMessage(content="", usage_metadata={"input_tokens": 900, "output_tokens": 120, "total_tokens": 1020})
        return {"raw": raw, "parsed": self.reading, "parsing_error": None}


@pytest.fixture(autouse=True)
def private_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "CACHE_FILE", tmp_path / "cache.json")
    monkeypatch.setattr(E, "TMP_CACHE", tmp_path / "tmp_cache.json")


@pytest.fixture
def g():
    return V.build(InMemorySaver(), InMemoryStore())


def email(key, qty, received="30-01-2028", wording="Please take back"):
    return {"email_id": f"PASTED-{key}", "from_name": "Test stockist", "subject": "Expiry return", "stockist_code": "STK0019",
            "received_date": received, "body": f"{wording} {qty} strips of batch {BATCH}, invoice {INV}, near expiry."}


def open_review(g, e, qty, resend=False):
    return V.start(V.package_for_email_line(e, 1, g, llm=Fake(qty, resend)), g)


def checks(r):
    return {c["check"]: c for c in r["lines"][0]["checks"]}


def test_a_reworded_resend_of_an_approved_pasted_claim_goes_to_a_person(g):
    first = open_review(g, email("aaaa", 60), 60)
    assert first["state"] == "decided" and first["record"]["reviewer"] == "Rules (straight through)"
    again = G.check_email(email("bbbb", 60, wording="Resending: kindly take back"), llm=Fake(60), log=g)
    c = checks(again)
    assert c["repeat"]["status"] == R.PERSON and "PASTED-aaaa/1 (Approved, 60 packs)" in c["repeat"]["detail"]
    assert "already approved: likely the same goods claimed twice" in c["repeat"]["notes"][0]
    assert any("approved by Rules (straight through)" in n for n in c["repeat"]["notes"])
    assert c["quantity"]["status"] == R.FAIL and "120 packs claimed" in c["quantity"]["detail"]   # 99 invoiced
    assert again["lines"][0]["decision"]["outcome"] == "Recommend reject"
    assert {"file": "review log", "id": "PASTED-aaaa/1"}.items() <= c["repeat"]["evidence"][0].items()


def test_the_log_is_left_out_unless_asked_for(g):
    open_review(g, email("aaaa", 60), 60)
    c = checks(G.check_email(email("bbbb", 60, wording="Resending"), llm=Fake(60)))    # the mailbox run, the check set
    assert c["repeat"]["status"] == R.PASS


def test_a_line_is_never_its_own_repeat_and_a_later_line_is_not_earlier(g):
    open_review(g, email("aaaa", 30), 30)
    open_review(g, email("bbbb", 30, wording="Resending"), 30)
    c = checks(G.check_email(email("aaaa", 30), llm=Fake(30), log=g))
    assert c["repeat"]["status"] == R.PASS and c["quantity"]["detail"].startswith("30 packs claimed")


def test_an_open_review_is_counted_and_a_rejected_one_is_listed_but_not_counted(g):
    s = open_review(g, email("aaaa", 60), 60, resend=True)          # "a resend", nothing earlier: goes to a person
    assert s["state"] == "awaiting_review"
    c = checks(G.check_email(email("bbbb", 60, wording="Resending"), llm=Fake(60), log=g))
    assert "PASTED-aaaa/1 (Open review, 60 packs)" in c["repeat"]["detail"]
    assert any("still waiting for a person" in n and "Same quantity" in n for n in c["repeat"]["notes"])
    assert c["quantity"]["status"] == R.FAIL                         # 60 + 60 > 99
    V.decide(s["thread_id"], {"decision": "reject", "reviewer": "A. Kumar", "reason": "Stockist confirmed it was sent in error"}, g)
    c = checks(G.check_email(email("bbbb", 60, wording="Resending"), llm=Fake(60), log=g))
    assert "PASTED-aaaa/1 (Rejected, 60 packs)" in c["repeat"]["detail"] and c["repeat"]["status"] == R.PERSON
    assert c["quantity"]["status"] == R.PASS and "60 packs claimed" in c["quantity"]["detail"]


def test_a_resent_email_claim_is_judged_on_the_first_date(g):
    open_review(g, email("aaaa", 40), 40)                            # 30 days before expiry
    c = checks(G.check_email(email("bbbb", 40, received="25-03-2028", wording="Resending"), llm=Fake(40), log=g))
    assert any("Linked to an earlier claim dated 30-01-2028" in n for n in c["window"]["notes"])
    assert c["window"]["status"] == R.PASS


def test_a_decision_on_an_email_line_keeps_its_claim_date_and_order(g):
    rec = open_review(g, email("aaaa", 30), 30)["record"]
    assert rec["claim_date"] == "30-01-2028" and rec["claim_type"] == "Near expiry" and rec["logged"] > 0
    assert [x["ref"] for x in V.email_lines_logged("STK0019", g)] == ["PASTED-aaaa/1"]
