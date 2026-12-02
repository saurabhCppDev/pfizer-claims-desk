"""Observability: request ids, step logs, error ids, version stamps, the model-call log and the daily cap."""
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

import app as app_module
from agent import data as D
from agent import email_reader as E
from agent import obs, review, usage

client = TestClient(app_module.app)


def lines_for(rid, event=None):
    return [l for l in obs.recent(rid) if event is None or l["event"] == event]


def test_request_id_is_echoed_and_ties_every_step_together(monkeypatch):
    waits = []
    monkeypatch.setattr(obs, "tracing_enabled", lambda: True)
    monkeypatch.setattr("langchain_core.tracers.langchain.wait_for_all_tracers", lambda: waits.append(1))
    r = client.get("/api/claims/CLM-2510-00923", headers={"X-Request-ID": "test-trace-1"})
    assert r.headers["X-Request-ID"] == "test-trace-1" and r.json()["request_id"] == "test-trace-1"
    assert waits == []                                       # plain code: the answer doesn't wait for the upload
    steps = lines_for("test-trace-1", "step")
    assert {s["step"] for s in steps} >= {"load_claim", "window", "invoice", "quantity", "repeat", "decide", "explain"}
    assert all(s["graph"] == "claims" and s["status"] == "ok" and s["ms"] >= 0 for s in steps)
    decide = next(s for s in steps if s["step"] == "decide")
    assert decide["outcome"] == "Recommend reject"
    req = lines_for("test-trace-1", "request")[-1]
    assert req["path"] == "/api/claims/CLM-2510-00923" and req["status"] == 200


def test_unsafe_request_id_is_replaced():
    r = client.get("/api/health", headers={"X-Request-ID": "bad id; drop table"})
    assert r.headers["X-Request-ID"] != "bad id; drop table" and len(r.headers["X-Request-ID"]) == 12


def test_unexpected_error_returns_an_error_id_and_logs_the_traceback(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("simulated failure")
    monkeypatch.setattr(app_module, "check_claim", boom)
    r = client.get("/api/claims/CLM-2510-00923", headers={"X-Request-ID": "test-boom"})
    assert r.status_code == 500 and r.json()["error_id"] == "test-boom"
    failed = lines_for("test-boom", "request_failed")
    assert failed and "simulated failure" in failed[0]["error"]


def test_versions_are_stamped_on_answers_and_health():
    v = client.get("/api/claims/CLM-2510-00070").json()["versions"]
    assert set(v) == {"code", "model", "prompt", "rules", "data"} and all(v.values())
    h = client.get("/api/health").json()
    assert h["versions"] == v and h["tracing"] == "off" and h["model_calls_cap"] > 0


def test_rules_version_changes_when_a_policy_number_changes(monkeypatch):
    import config
    before = obs.versions()["rules"]
    obs.versions.cache_clear()
    monkeypatch.setitem(config.RULES["TRANSIT_CLAIM_WINDOW_DAYS"], "value", 8)
    try:
        assert obs.versions()["rules"] != before
    finally:
        obs.versions.cache_clear()


def test_audit_records_carry_versions_and_request_id(monkeypatch):
    monkeypatch.setattr(review, "_GRAPH", review.build(InMemorySaver(), InMemoryStore()))
    s = client.post("/api/reviews", json={"claim_no": "CLM-2510-00923"}).json()
    d = client.post("/api/reviews/decision", headers={"X-Request-ID": "test-decide"},
                    json={"thread_id": s["thread_id"], "decision": "reject", "reviewer": "A. Kumar"}).json()
    rec = d["record"]
    assert rec["versions"] == obs.versions() and rec["request_id"] == "test-decide"
    assert lines_for("test-decide", "decision_recorded")[0]["decision"] == "Reject"
    csv_text = client.get("/api/audit.csv").text
    assert "code_version" in csv_text.splitlines()[0] and obs.versions()["rules"] in csv_text


def test_recent_logs_endpoint_filters_by_request():
    client.get("/api/claims/CLM-2510-00070", headers={"X-Request-ID": "test-recent"})
    got = client.get("/api/logs/recent", params={"request_id": "test-recent"}).json()
    assert got and all(l["request_id"] == "test-recent" for l in got)


class OneCallFake:
    def __init__(self):
        self.calls = 0

    def with_structured_output(self, schema, include_raw=False, method=None):
        return self

    def invoke(self, messages):
        self.calls += 1
        raw = AIMessage(content="", usage_metadata={"input_tokens": 800, "output_tokens": 100, "total_tokens": 900},
                        response_metadata={"token_usage": {"cost": 0.0}})
        return {"raw": raw, "parsed": E.EmailReading(kind="other"), "parsing_error": None}


@pytest.fixture
def private_cache_and_store(tmp_path, monkeypatch):
    monkeypatch.setattr(E, "CACHE_FILE", tmp_path / "cache.json")
    monkeypatch.setattr(E, "TMP_CACHE", tmp_path / "tmp.json")
    monkeypatch.setattr(review, "_GRAPH", review.build(InMemorySaver(), InMemoryStore()))


def test_model_calls_and_cache_hits_are_logged(private_cache_and_store, monkeypatch):
    obs.new_request_id("test-model-log")
    fake = OneCallFake()
    E.read_email(D.get_email("EML-001"), llm=fake)
    E.read_email(D.get_email("EML-001"), llm=fake)
    call = lines_for("test-model-log", "model_call")
    hit = lines_for("test-model-log", "model_cache_hit")
    assert fake.calls == 1 and len(call) == 1 and len(hit) == 1
    assert call[0]["total_tokens"] == 900 and call[0]["cost_usd"] == 0.0 and call[0]["calls_today"] == 1
    waits = []                                               # a request that called the model waits for its traces
    monkeypatch.setattr(obs, "tracing_enabled", lambda: True)
    monkeypatch.setattr("langchain_core.tracers.langchain.wait_for_all_tracers", lambda: waits.append(1))
    obs.flush_traces()
    assert waits == [1]


def test_daily_cap_stops_model_calls_but_not_cached_emails(private_cache_and_store, monkeypatch):
    monkeypatch.setenv("MODEL_CALLS_PER_DAY", "1")
    fake = OneCallFake()
    E.read_email(D.get_email("EML-001"), llm=fake)                      # uses the one call
    with pytest.raises(usage.OverCap):
        E.read_email(D.get_email("EML-002"), llm=fake)                  # a new email: refused
    E.read_email(D.get_email("EML-001"), llm=fake)                      # already read: still fine
    assert fake.calls == 1 and usage.calls_today() == 1
    monkeypatch.setattr(app_module, "check_email", lambda email, **kw: (_ for _ in ()).throw(usage.OverCap("cap")))
    assert client.get("/api/emails/EML-003").status_code == 429
