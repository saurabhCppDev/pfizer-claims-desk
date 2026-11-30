"""The API runs with no model key: the claims desk is plain code."""
from fastapi.testclient import TestClient

from app import app

client = TestClient(app)


def test_health():
    assert client.get("/api/health").json()["ok"] is True


def test_check_a_claim():
    r = client.get("/api/claims/CLM-2510-00923")
    assert r.status_code == 200
    body = r.json()
    assert body["decision"]["outcome"] == "Recommend reject"
    assert body["claim"]["row"] >= 2


def test_unknown_claim_is_404_with_reason():
    r = client.get("/api/claims/CLM-0000-00000")
    assert r.status_code == 404
    assert r.json()["decision"]["outcome"] == "Not found"


def test_pending_queue_lists_pending_only():
    rows = client.get("/api/claims", params={"status": "Pending", "limit": 20}).json()
    assert 0 < len(rows) <= 20 and all(r["status"] == "Pending" for r in rows)


def test_cleaning_log_is_exposed():
    log = client.get("/api/cleaning-log").json()
    assert any(e["issue"] == "SKU code written with a hyphen" for e in log)


def test_email_routes_without_a_model_key(monkeypatch, tmp_path):
    from agent import email_reader as E
    monkeypatch.setattr(E, "CACHE_FILE", tmp_path / "c.json")
    monkeypatch.setattr(E, "TMP_CACHE", tmp_path / "t.json")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert len(client.get("/api/emails").json()) == 30
    assert client.get("/api/emails/EML-999").status_code == 404
    r = client.get("/api/emails/EML-001")             # uncached and no key: a clear 503, not a crash or a guess
    assert r.status_code == 503 and "OPENROUTER_API_KEY" in r.json()["error"]


def test_review_routes(monkeypatch):
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.store.memory import InMemoryStore
    from agent import review as V
    monkeypatch.setattr(V, "_GRAPH", V.build(InMemorySaver(), InMemoryStore()))
    s = client.post("/api/reviews", json={"claim_no": "CLM-2510-00923"}).json()
    assert s["state"] == "awaiting_review"
    assert [p["ref"] for p in client.get("/api/reviews").json()] == ["CLM-2510-00923"]
    d = client.post("/api/reviews/decision", json={"thread_id": s["thread_id"], "decision": "reject", "reviewer": "A. Kumar"}).json()
    assert d["state"] == "decided" and d["record"]["to_reverse_inr"] > 0
    assert client.get("/api/audit").json()["totals"]["decisions"] == 1
    csv_text = client.get("/api/audit.csv").text
    assert csv_text.startswith("decided_at,ref") and "CLM-2510-00923" in csv_text
    assert client.post("/api/reviews", json={"claim_no": "CLM-0000-00000"}).status_code == 404


def test_a_decided_claim_leaves_the_pending_queue(monkeypatch):
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.store.memory import InMemoryStore
    from agent import review as V
    monkeypatch.setattr(V, "_GRAPH", V.build(InMemorySaver(), InMemoryStore()))
    before = {r["claim_no"] for r in client.get("/api/claims", params={"status": "Pending", "limit": 1000}).json()}
    assert "CLM-2609-03036" in before
    s = client.post("/api/reviews", json={"claim_no": "CLM-2609-03036"}).json()
    assert s["state"] == "awaiting_review"
    d = client.post("/api/reviews/decision", json={"thread_id": s["thread_id"], "decision": "reject", "reviewer": "A. Kumar"}).json()
    assert d["state"] == "decided"
    after = {r["claim_no"] for r in client.get("/api/claims", params={"status": "Pending", "limit": 1000}).json()}
    assert "CLM-2609-03036" not in after and len(after) == len(before) - 1


def test_the_check_set_runs_on_the_live_site_without_the_model():
    import agent.llm
    real = agent.llm.get_llm
    r = client.post("/api/checks/run").json()
    assert len(r["results"]) == 25 and r["model_calls"] == 0
    assert not [x for x in r["results"] if x["verdict"] in ("wrong", "not run")]
    assert r["totals"]["right"] >= 23
    assert agent.llm.get_llm is real                        # switched off only while it ran: pasted emails still work


def test_system_lists_the_seven_extracts():
    r = client.get("/api/system").json()
    assert len(r["files"]) == 7 and all(f["rows"] > 0 for f in r["files"])
    assert {f["file"] for f in r["files"]} >= {"expiry_claims.csv", "primary_sales.csv", "claim_emails.csv"}
    assert r["cleaning_steps"] > 0


def test_a_reopened_claim_returns_to_the_queue_and_stays_in_the_audit_csv(monkeypatch):
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.store.memory import InMemoryStore
    from agent import review as V
    monkeypatch.setattr(V, "_GRAPH", V.build(InMemorySaver(), InMemoryStore()))
    s = client.post("/api/reviews", json={"claim_no": "CLM-2609-03036"}).json()
    client.post("/api/reviews/decision", json={"thread_id": s["thread_id"], "decision": "reject", "reviewer": "A. Kumar"})
    r = client.post("/api/reviews/reopen", json={"thread_id": s["thread_id"], "reviewer": "Neha Bansal",
                                                 "reason": "Rejected the wrong claim."}).json()
    assert r["state"] == "awaiting_review"
    queue = {x["claim_no"] for x in client.get("/api/claims", params={"status": "Pending", "limit": 1000}).json()}
    assert "CLM-2609-03036" in queue
    import csv, io
    rows = list(csv.DictReader(io.StringIO(client.get("/api/audit.csv").text)))
    assert [(x["status"], x["decision"], x["reopened_by"], x["reopen_reason"]) for x in rows] == \
        [("reopened", "Reject", "Neha Bansal", "Rejected the wrong claim.")]


def test_queue_rows_carry_the_tools_verdict_without_flooding_the_logs():
    from agent import obs
    rows = client.get("/api/claims", params={"status": "Pending", "limit": 20, "with_outcome": True},
                      headers={"X-Request-ID": "test-queue"}).json()
    assert len(rows) == 20 and all(r["outcome"] in {"Approve", "Recommend reject", "Needs a person",
                                                    "Escalate: data predates the extract"} for r in rows)
    lines = obs.recent("test-queue")
    assert not [l for l in lines if l["event"] == "step"]                 # bulk work is quiet


def test_a_reject_that_is_only_a_late_breakage_claim_is_marked_so_it_sorts_lower():
    from agent import queue
    v = queue.claim_verdicts(["CLM-2609-04352", "CLM-2609-02999"])
    assert v["CLM-2609-04352"]["outcome"] == "Recommend reject" and v["CLM-2609-04352"]["late_transit_only"]
    assert v["CLM-2609-02999"]["outcome"] == "Recommend reject" and not v["CLM-2609-02999"]["late_transit_only"]


def test_inbox_rows_carry_results_from_the_cache():
    rows = client.get("/api/emails", params={"with_results": True}).json()
    by = {r["email_id"]: r for r in rows}
    assert len(rows) == 30 and by["EML-017"]["outcomes"] == ["Recommend reject"] and by["EML-027"]["answer"] == "status"


def test_two_pasted_emails_get_different_ids():
    from app import PastedEmail, _pasted
    one = _pasted(PastedEmail(body="Monte-LC batch K2430146, 10 strips", from_name="A"))
    two = _pasted(PastedEmail(body="Doxy 100 batch M2400719, 5 strips", from_name="A"))
    assert one["email_id"].startswith("PASTED-") and one["email_id"] != two["email_id"]
    assert _pasted(PastedEmail(body="Monte-LC batch K2430146, 10 strips", from_name="A"))["email_id"] == one["email_id"]
