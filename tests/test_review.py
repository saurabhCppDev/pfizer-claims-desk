"""Human review: pause, validate, resume, record. In-memory saver for speed; a SQLite file to prove that a
paused review survives a restart."""
import sqlite3

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.store.memory import InMemoryStore
from langgraph.store.sqlite import SqliteStore

import config as C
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


CLEAN = "CLM-2609-01581"                          # pending, passes every check, blank remark: the C&F hasn't verified it
VERIFIED = {"cnf_verification": "Rakesh at CF-E01 counted the goods on 30 Sep: all packs present"}


def approve_clean(g, claim_no=CLEAN):
    tid = open_review(g, claim_no)["thread_id"]
    return tid, V.decide(tid, {"decision": "approve", "reviewer": "Neha Bansal"} | VERIFIED, g)


def test_a_reopened_decision_stays_in_the_log_and_the_claim_goes_to_a_person(g):
    tid, _ = approve_clean(g)
    s = V.reopen(tid, "Neha Bansal", "Approved the wrong claim by mistake.", g)
    assert s["state"] == "awaiting_review"                             # not approved straight through again
    assert [h["decision"] for h in s["prompt"]["history"]] == ["Reopened (was Approve)"]
    assert [p["ref"] for p in V.pending(g)] == [CLEAN]
    assert [i.key for i in g.store.search(("audit",))] == []           # so the claim is back in the Pending queue
    log = V.audit(g)
    assert log["totals"]["decisions"] == 0 and log["totals"]["reopened"] == 1
    was = log["reopened"][0]
    assert was["decision"] == "Approve" and was["reviewer"] == "Neha Bansal" and was["cnf_verification"]
    assert was["reopened_by"] == "Neha Bansal" and "§3.3" in was["undo"]


def test_a_reopened_claim_is_decided_again_with_the_reopening_in_its_history(g):
    tid, _ = approve_clean(g)
    V.reopen(tid, "Neha Bansal", "Approved the wrong claim by mistake.", g)
    s = V.decide(tid, {"decision": "reject", "reviewer": "Neha Bansal", "reason": "Wrong stockist on the claim form."}, g)
    assert s["state"] == "decided" and s["record"]["decision"] == "Reject"
    assert s["record"]["history"][0]["decision"] == "Reopened (was Approve)"
    t = V.audit(g)["totals"]
    assert t["decisions"] == 1 and t["reopened"] == 1 and t["approved_inr"] == 0


NO_INVOICE = "CLM-2607-02976"                     # pending, no invoice reference, batch invoiced to the stockist


def test_approving_a_claim_without_an_invoice_needs_the_area_managers_written_approval(g):
    s = open_review(g, NO_INVOICE)
    assert s["state"] == "awaiting_review" and s["prompt"]["needs_written_approval"]["claim_no"] == NO_INVOICE
    tid, who = s["thread_id"], {"decision": "approve", "reviewer": "Neha Bansal"}
    s = V.decide(tid, who, g)
    assert s["state"] == "awaiting_review" and "no invoice reference" in s["prompt"]["error"]
    s = V.decide(tid, who | {"written_approval": "R. Singh, AM North, email of 28 Nov"}, g)    # names no claim
    assert s["state"] == "awaiting_review" and f"must name claim {NO_INVOICE}" in s["prompt"]["error"]
    am = {"written_approval": f"R. Singh, AM North, email of 28 Nov approving {NO_INVOICE}"}
    s = V.decide(tid, who | am, g)                     # pending with a blank remark: the C&F's result is needed too
    assert s["state"] == "awaiting_review" and "verification" in s["prompt"]["error"]
    s = V.decide(tid, who | am | VERIFIED, g)
    assert s["state"] == "decided" and s["record"]["written_approval"].endswith(NO_INVOICE)
    assert V.audit(g)["records"][0]["written_approval"].startswith("R. Singh")


def test_rejecting_a_claim_without_an_invoice_needs_no_written_approval(g):
    tid = open_review(g, NO_INVOICE)["thread_id"]
    s = V.decide(tid, {"decision": "reject", "reviewer": "Neha Bansal"}, g)
    assert s["state"] == "decided" and s["record"]["written_approval"] == ""


def test_a_claim_with_an_invoice_asks_for_no_written_approval(g):
    s = open_review(g, "CLM-2510-00923")
    assert s["prompt"]["needs_written_approval"] is None


def test_an_email_claim_without_an_invoice_needs_a_written_approval_but_no_claim_number(g):
    pkg = {"ref": "PASTED-noinv/1", "source": "email", "decision": {"outcome": "Needs a person"},
           "checks": [{"check": "invoice", "status": "person", "detail": "No invoice reference, so Finance decides.",
                       "cite": [C.cite("NO_INVOICE_TO_FINANCE")], "evidence": []}],
           "claim": {"stockist_code": "STK0019", "batch_no": "C2620417", "qty": 10.0, "claim_value": 100.0}}
    s = V.start(pkg, g)
    assert s["prompt"]["needs_written_approval"]["claim_no"] is None
    s = V.decide(s["thread_id"], {"decision": "approve", "reviewer": "Neha Bansal",
                                  "written_approval": "R. Singh, AM North, email of 28 Nov"}, g)
    assert s["state"] == "decided"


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


# ---- the C&F's verification (Schedule 2 §2.6 steps 4-5)
def test_a_clean_claim_the_cnf_hasnt_verified_waits_for_a_person(g):
    s = open_review(g, CLEAN)
    assert s["state"] == "awaiting_review" and s["prompt"]["needs_verification"]["claim_no"] == CLEAN
    s = V.decide(s["thread_id"], {"decision": "approve", "reviewer": "Neha Bansal"}, g)
    assert s["state"] == "awaiting_review" and "Schedule 2 §2.6" in s["prompt"]["error"]
    s = V.decide(s["thread_id"], {"decision": "approve", "reviewer": "Neha Bansal"} | VERIFIED, g)
    rec = s["record"]
    assert s["state"] == "decided" and rec["cnf_verification"].startswith("Rakesh") and "C&F verified" in rec["action"]


def test_rejecting_an_unverified_claim_needs_no_verification(g):
    tid = open_review(g, CLEAN)["thread_id"]
    s = V.decide(tid, {"decision": "reject", "reviewer": "Neha Bansal", "reason": "Goods never reached the C&F."}, g)
    assert s["state"] == "decided" and s["record"]["cnf_verification"] == ""


def test_a_claim_with_a_cnf_remark_needs_no_verification(g):
    s = open_review(g, "CLM-2510-00923")                         # credited, remark recorded
    assert s["prompt"]["needs_verification"] is None


# ---- what the tool assumed on an email line
def _email_pkg(checks=(), assumed=None, claim=True):
    sender = {"check": "sender", "status": "person", "detail": "The mailbox rule couldn't map this sender.",
              "cite": [C.cite("SENDER_MUST_BE_KNOWN")], "evidence": []}
    return {"ref": "PASTED-assumed/1", "source": "email", "decision": {"outcome": "Needs a person"},
            "checks": [sender, *checks], "assumed": assumed or {},
            "claim": {"stockist_code": "STK0019", "batch_no": "C2620417", "qty": 12.0, "claim_value": 100.0} if claim else None}


def test_approving_an_email_line_needs_what_was_assumed_confirmed_by_name(g):
    s = V.start(_email_pkg(assumed={"batch": "C2620417", "quantity": True}), g)
    assert [c["name"] for c in s["prompt"]["needs_confirmation"]] == ["STK0019", "C2620417", "12"]
    who = {"decision": "approve", "reviewer": "Neha Bansal"}
    s = V.decide(s["thread_id"], who, g)
    assert "STK0019" in s["prompt"]["error"] and "C2620417" in s["prompt"]["error"]
    s = V.decide(s["thread_id"], who | {"confirmed": "Called the stockist STK0019 on 1 Dec: batch C2620417"}, g)
    assert s["state"] == "awaiting_review" and "(12)" in s["prompt"]["error"] and "STK0019" not in s["prompt"]["error"]
    note = "Called STK0019 on 1 Dec: batch C2620417, 12 packs"
    s = V.decide(s["thread_id"], who | {"confirmed": note}, g)
    assert s["state"] == "decided" and s["record"]["confirmed"] == note


def test_an_email_line_the_tool_couldnt_check_cant_be_approved(g):
    s = V.start(_email_pkg(claim=False), g)
    s = V.decide(s["thread_id"], {"decision": "approve", "reviewer": "Neha Bansal", "confirmed": "Looks fine to me"}, g)
    assert s["state"] == "awaiting_review" and "Nothing on this line could be checked" in s["prompt"]["error"]
    s = V.decide(s["thread_id"], {"decision": "reject", "reviewer": "Neha Bansal"}, g)
    assert s["state"] == "decided"


def test_an_email_line_with_a_known_sender_and_nothing_assumed_needs_no_confirmation(g):
    pkg = _email_pkg() | {"checks": []}
    assert V._confirmations_needed(pkg) == []


# ---- a return to the CDC needs the Head of Supply Chain (Schedule 2 §2.5)
RETURN = {"ref": "return/30-09-2026/CF-E01/PFL1101", "source": "stock", "kind": "return", "as_of": "30-09-2026",
          "item": {"cnf_code": "CF-E01", "sku_code": "PFL1101", "batch_no": "", "qty": 900.0, "value": 600000.0,
                   "evidence": []},
          "decision": {"outcome": "Return 900 packs to the CDC", "suggested": "Approve the return", "cite": []}, "checks": []}


def test_an_rdm_approving_a_return_records_the_head_of_supply_chains_approval(g):
    tid = V.start(RETURN, g)["thread_id"]
    who = {"decision": "approve", "reviewer": "Subhajit Banerjee"}
    s = V.decide(tid, who, g)
    assert s["state"] == "awaiting_review" and "Head of Supply Chain" in s["prompt"]["error"]
    s = V.decide(tid, who | {"written_approval": "Kavita Rao, email of 1 Dec, filed in the returns folder"}, g)
    assert s["state"] == "decided" and s["record"]["written_approval"].startswith("Kavita Rao")


def test_the_head_of_supply_chain_approves_a_return_herself(g):
    tid = V.start(RETURN, g)["thread_id"]
    s = V.decide(tid, {"decision": "approve", "reviewer": "Kavita Rao"}, g)
    assert s["state"] == "decided" and s["record"]["written_approval"] == ""


# ---- register claims see what the tool decided (the register still says Pending)
FIRST, SECOND = "CLM-2609-00672", "CLM-2609-04394"     # STK0075, batch M2350450, 450 packs each, both pending


def test_a_later_claim_sees_an_earlier_claim_approved_in_the_tool(g):
    approve_clean(g, FIRST)
    rep = next(c for c in V.package_for_claim(SECOND, g)["checks"] if c["check"] == "repeat")
    assert any("already approved" in n for n in rep["notes"])
    assert any("approved in this tool by Neha Bansal" in n and "still says Pending" in n for n in rep["notes"])
    ev = next(e for e in rep["evidence"] if e["values"].get("claim_no") == FIRST)
    assert ev["values"]["status"] == "Approved" and ev["values"]["status_in_register"] == "Pending"


def test_a_claim_rejected_in_the_tool_leaves_the_later_claims_quantity_total(g):
    def counted():
        q = next(c for c in V.package_for_claim(SECOND, g)["checks"] if c["check"] == "quantity")
        return [e["values"].get("claim_no") for e in q["evidence"] if e["file"] == "expiry_claims.csv"]
    assert counted() == [FIRST]
    tid = open_review(g, FIRST)["thread_id"]
    V.decide(tid, {"decision": "reject", "reviewer": "Neha Bansal", "reason": "The C&F found no such goods."}, g)
    assert counted() == []


def test_a_register_claim_sees_an_email_line_already_approved(g):
    g.store.put(("audit",), "email:PASTED-x/1", {"ref": "PASTED-x/1", "source": "email", "stockist_code": "STK0075",
                                                 "batch_no": "M2350450", "qty": 450.0, "claim_date": "01-09-2026",
                                                 "claim_type": "Near expiry", "decision": "Approve",
                                                 "reviewer": "Neha Bansal", "decided_at": "01-12-2026 10:00"})
    rep = next(c for c in V.package_for_claim(FIRST, g)["checks"] if c["check"] == "repeat")
    assert rep["status"] == "person" and any("PASTED-x/1" in n for n in rep["notes"])


def test_the_queue_verdict_leaves_the_log_out(g):
    from agent.graph import check_claim
    approve_clean(g, FIRST)
    rep = next(c for c in check_claim(SECOND)["checks"] if c["check"] == "repeat")
    assert not any("approved in this tool" in n for n in rep.get("notes", []))
