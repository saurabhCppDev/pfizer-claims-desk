"""Human review: pause, validate, resume, record. In-memory saver for speed; a SQLite file to prove that a
paused review survives a restart."""
import sqlite3

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.store.memory import InMemoryStore
from langgraph.store.sqlite import SqliteStore

from agent import review as V


@pytest.fixture
def g():
    return V.build(InMemorySaver(), InMemoryStore())


def open_review(g, claim_no):
    return V.start(V.package_for_claim(claim_no), g)


def test_rule_failure_pauses_for_a_person(g):
    s = open_review(g, "CLM-2510-00923")                     # 1,013 packs claimed vs 928 invoiced
    assert s["state"] == "awaiting_review"
    assert s["prompt"]["recommendation"]["outcome"] == "Recommend reject"
    assert [p["ref"] for p in V.pending(g)] == ["CLM-2510-00923"]


def test_straight_through_claim_is_recorded_without_pausing(g):
    s = open_review(g, "CLM-2510-00070")
    assert s["state"] == "decided" and s["record"]["reviewer"] == "Rules (straight through)"
    assert V.pending(g) == []


def test_override_needs_a_reason_then_is_recorded_as_one(g):
    tid = open_review(g, "CLM-2510-00923")["thread_id"]
    s = V.decide(tid, {"decision": "approve", "reviewer": "A. Kumar"}, g)
    assert s["state"] == "awaiting_review" and "reason" in s["prompt"]["error"]
    s = V.decide(tid, {"decision": "approve", "reviewer": "A. Kumar", "reason": "C&F recount found 81 more packs invoiced"}, g)
    assert s["state"] == "decided" and s["record"]["override"] is True


def test_every_decision_needs_a_name(g):
    tid = open_review(g, "CLM-2510-00923")["thread_id"]
    s = V.decide(tid, {"decision": "reject"}, g)
    assert s["state"] == "awaiting_review" and "who" in s["prompt"]["error"]


def test_hold_keeps_the_claim_open_with_a_history(g):
    tid = open_review(g, "CLM-2510-04398")["thread_id"]           # no invoice reference
    s = V.decide(tid, {"decision": "hold", "reviewer": "A. Kumar", "reason": "Waiting for the AM's written approval"}, g)
    assert s["state"] == "awaiting_review" and s["prompt"]["history"][0]["decision"] == "Hold"
    s = V.decide(tid, {"decision": "reject", "reviewer": "A. Kumar", "reason": "No written approval received"}, g)
    assert s["state"] == "decided" and len(s["record"]["history"]) == 1


def test_rejecting_an_already_credited_claim_means_a_reversal(g):
    tid = open_review(g, "CLM-2510-00923")["thread_id"]           # credited Rs 1,10,162.40 in the register
    s = V.decide(tid, {"decision": "reject", "reviewer": "A. Kumar"}, g)
    rec = s["record"]
    assert rec["to_reverse_inr"] == pytest.approx(110162.4) and "§3.3" in rec["action"]
    assert any("expiry_claims.csv" in e for e in rec["evidence"])
    t = V.audit(g)["totals"]
    assert t["decisions"] == 1 and t["to_reverse_inr"] == pytest.approx(110162.4)


def test_decided_claim_is_not_reopened(g):
    tid = open_review(g, "CLM-2510-00923")["thread_id"]
    V.decide(tid, {"decision": "reject", "reviewer": "A. Kumar"}, g)
    assert open_review(g, "CLM-2510-00923")["state"] == "decided"
    assert "not waiting" in V.decide(tid, {"decision": "approve", "reviewer": "B"}, g)["error"]


def test_reopening_needs_a_decided_item_a_name_and_a_reason(g):
    tid = open_review(g, "CLM-2510-00923")["thread_id"]
    assert "Only a decided item" in V.reopen(tid, "Neha Bansal", "Approved the wrong claim.", g)["error"]
    V.decide(tid, {"decision": "reject", "reviewer": "A. Kumar"}, g)
    assert "who is reopening" in V.reopen(tid, "", "Approved the wrong claim.", g)["error"]
    assert "at least" in V.reopen(tid, "Neha Bansal", "oops", g)["error"]
    assert V.audit(g)["totals"]["decisions"] == 1 and V.audit(g)["reopened"] == []


def test_a_reopened_decision_stays_in_the_log_and_the_claim_goes_to_a_person(g):
    tid = open_review(g, "CLM-2609-01581")["thread_id"]               # pending, passed every check: approved straight through
    s = V.reopen(tid, "Neha Bansal", "Approved the wrong claim by mistake.", g)
    assert s["state"] == "awaiting_review"                             # not approved straight through again
    assert [h["decision"] for h in s["prompt"]["history"]] == ["Reopened (was Approve)"]
    assert [p["ref"] for p in V.pending(g)] == ["CLM-2609-01581"]
    assert [i.key for i in g.store.search(("audit",))] == []           # so the claim is back in the Pending queue
    log = V.audit(g)
    assert log["totals"]["decisions"] == 0 and log["totals"]["reopened"] == 1
    was = log["reopened"][0]
    assert was["decision"] == "Approve" and was["reviewer"] == "Rules (straight through)"
    assert was["reopened_by"] == "Neha Bansal" and "§3.3" in was["undo"]


def test_a_reopened_claim_is_decided_again_with_the_reopening_in_its_history(g):
    tid = open_review(g, "CLM-2609-01581")["thread_id"]
    V.reopen(tid, "Neha Bansal", "Approved the wrong claim by mistake.", g)
    s = V.decide(tid, {"decision": "reject", "reviewer": "Neha Bansal", "reason": "Wrong stockist on the claim form."}, g)
    assert s["state"] == "decided" and s["record"]["decision"] == "Reject"
    assert s["record"]["history"][0]["decision"] == "Reopened (was Approve)"
    t = V.audit(g)["totals"]
    assert t["decisions"] == 1 and t["reopened"] == 1 and t["approved_inr"] == 0


def test_paused_review_survives_a_restart(tmp_path):
    db = tmp_path / "reviews.sqlite"

    def fresh():                                   # a new process: new connections, new graph, same file
        store = SqliteStore(sqlite3.connect(db, check_same_thread=False, isolation_level=None))
        store.setup()
        return V.build(SqliteSaver(sqlite3.connect(db, check_same_thread=False)), store)

    tid = V.start(V.package_for_claim("CLM-2510-00923"), fresh())["thread_id"]
    s = V.decide(tid, {"decision": "reject", "reviewer": "A. Kumar"}, fresh())
    assert s["state"] == "decided"
    assert V.audit(fresh())["totals"]["decisions"] == 1
