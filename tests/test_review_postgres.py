"""The review flow on a real Postgres, as on Vercel + Neon. Runs only when TEST_DATABASE_URL is set (CI starts
a Postgres service for it); skipped on a laptop without one."""
import os
import uuid

import pytest

from agent import review as V

URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


def fresh():
    """A new instance, as a new serverless function would be: new pool, same database."""
    return V.build(*V.postgres_backend(URL))


def test_review_pauses_survives_a_new_instance_and_is_recorded():
    pkg = V.package_for_claim("CLM-2510-00923")
    pkg["ref"] = f"{pkg['ref']}-ci-{uuid.uuid4().hex[:6]}"          # unique thread, so reruns don't collide
    s = V.start(pkg, fresh())
    assert s["state"] == "awaiting_review"
    s = V.decide(s["thread_id"], {"decision": "hold", "reviewer": "CI", "reason": "checking the hold is saved"}, fresh())
    assert s["state"] == "awaiting_review" and len(s["prompt"]["history"]) == 1
    s = V.decide(s["thread_id"], {"decision": "reject", "reviewer": "CI"}, fresh())
    assert s["state"] == "decided" and s["record"]["to_reverse_inr"] > 0
    assert any(r["thread_id"] == s["thread_id"] for r in V.audit(fresh())["records"])
    s = V.reopen(s["thread_id"], "CI", "checking a reopening is saved", fresh())       # a mistake: reopen it
    assert s["state"] == "awaiting_review"
    log = V.audit(fresh())
    assert not any(r["thread_id"] == s["thread_id"] for r in log["records"])
    assert any(r["thread_id"] == s["thread_id"] and r["reopened_by"] == "CI" for r in log["reopened"])
    s = V.decide(s["thread_id"], {"decision": "reject", "reviewer": "CI"}, fresh())
    assert s["state"] == "decided" and s["record"]["history"][-1]["decision"] == "Reopened (was Reject)"


def test_email_lines_in_the_log_are_found_for_the_repeat_check():
    """The lookup behind a resent pasted claim (a filtered search) on Postgres: one line decided, one still open."""
    tag = uuid.uuid4().hex[:6]
    code = f"STK-CI-{tag}"

    def pkg(n, checks):
        return {"ref": f"PASTED-ci{tag}{n}/1", "source": "email", "checks": checks, "decision": {"outcome": "Approve"},
                "claim": {"stockist_code": code, "batch_no": "B1", "sku_code": "PFL1204", "qty": 10.0, "claim_value": 100.0,
                          "claim_date": "30-01-2028", "claim_type": "Near expiry", "status": "New (from email)"}}

    assert V.start(pkg("a", []), fresh())["state"] == "decided"                       # every check passed
    unclear = [{"check": "units", "status": "person", "detail": "no unit", "cite": [], "evidence": []}]
    assert V.start(pkg("b", unclear), fresh())["state"] == "awaiting_review"
    found = {x["ref"]: x["state"] for x in V.email_lines_logged(code, fresh())}
    assert found == {f"PASTED-ci{tag}a/1": "decided", f"PASTED-ci{tag}b/1": "open"}


def test_register_decisions_in_the_log_are_found_for_later_claims():
    """The lookup behind TOOL_DECISIONS_COUNT on Postgres: a register claim decided here, found by its stockist."""
    tag = uuid.uuid4().hex[:6]
    code = f"STK-CI-{tag}"
    pkg = {"ref": f"CLM-CI-{tag}", "source": "register", "checks": [], "decision": {"outcome": "Approve"},
           "claim": {"stockist_code": code, "batch_no": "B1", "sku_code": "PFL1204", "qty": 10.0, "claim_value": 100.0,
                     "claim_date": "30-01-2028", "claim_type": "Near expiry", "status": "Pending",
                     "remark_kind": {"kind": "names_check"}}}
    assert V.start(pkg, fresh())["state"] == "decided"                                   # verified, every check passed
    assert V.logged_for(code, fresh())["register"][f"CLM-CI-{tag}"]["status"] == "Approved"
