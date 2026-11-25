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
