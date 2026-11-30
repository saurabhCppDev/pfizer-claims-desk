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
