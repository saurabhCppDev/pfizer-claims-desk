"""The saved results (agent/saved.py) must match the code, rules and data they were built from, and must say exactly
what the graphs say. If the first test fails, rebuild them: .venv/Scripts/python.exe checks/build_saved.py"""
import gzip
import json

from agent import saved


def _blob():
    return json.loads(gzip.decompress(saved.FILE.read_bytes()))


def test_saved_results_match_the_current_code_rules_and_data():
    assert saved.FILE.exists(), "No saved results: run checks/build_saved.py"
    assert _blob()["fingerprint"] == saved.fingerprint(), "Saved results are stale: run checks/build_saved.py"


def test_saved_verdicts_are_what_the_claims_graph_says():
    from agent import obs
    from agent.graph import check_claim
    from agent.queue import late_transit_only
    verdicts = _blob()["results"]["claim_verdicts"]
    assert len(verdicts) == 360
    with obs.quiet():
        for claim_no in list(verdicts)[::40]:                       # a spread of 9 claims, checked live
            r = check_claim(claim_no)
            assert verdicts[claim_no]["outcome"] == r["decision"]["outcome"]
            assert verdicts[claim_no]["late_transit_only"] == late_transit_only(r)


def test_saved_results_cover_what_the_first_screens_ask_for():
    from agent import money
    from agent import network_graph as N
    res = _blob()["results"]
    assert set(res) == {"claim_verdicts", "inbox", "network", "months", "messages"}
    assert len(res["messages"]) == 32
    assert len(res["inbox"]) == 30 and N.snapshot_dates()[-1] in res["network"]
    assert list(res["months"]) == money.L4_MONTHS


def test_a_stale_file_is_ignored(monkeypatch):
    saved._load.cache_clear()
    monkeypatch.setattr(saved, "fingerprint", lambda: "not-the-same")
    try:
        assert saved.get("claim_verdicts") == {} and saved.status() == "stale"
    finally:
        saved._load.cache_clear()
