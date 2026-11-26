"""The network review, the money summary and stock decisions. Expected figures were worked out separately by the
analysis scripts in ../analysis (figures.py, answers_25nov.py, savings.py), which share no code with the pilot."""
import pytest
from fastapi.testclient import TestClient

from agent import money
from agent import network_graph as N

cr = lambda v: round(v / 1e7, 2)


@pytest.fixture(scope="module")
def net():
    return N.run("2026-09-30")


def test_stock_on_30_sep_matches_the_analysis(net):
    t = net["summary"]["totals"]
    assert cr(t["stock"]) == 12.95 and cr(t["below_60"] + t["blocked"]) == 1.22 and cr(t["excess_value"]) == 1.20
    e01 = next(c for c in net["summary"]["cnfs"] if c["cnf_code"] == "CF-E01")
    assert cr(e01["stock"]) == 3.91 and cr(e01["below_60"]) == 1.14


def test_return_candidates_are_four_kolkata_skus_worth_058_cr(net):
    ok = [r for r in net["summary"]["returns"] if r["status"] == "return"]
    assert {r["cnf_code"] for r in ok} == {"CF-E01"} and len(ok) == 4 and cr(net["summary"]["return_value"]) == 0.58


def test_fefo_breaks_only_at_kolkata_and_only_after_february(net):
    for r in net["reviews"]:
        hist = {h["month"]: h["pct"] for h in r["fefo"]["history"]}
        assert all(v == 0 for m, v in hist.items() if m < "2026-02")
        if r["cnf_code"] != "CF-E01":
            assert all(v == 0 for v in hist.values())
    e01 = next(r for r in net["reviews"] if r["cnf_code"] == "CF-E01")
    assert round({h["month"]: h["pct"] for h in e01["fefo"]["history"]}["2026-04"] * 100, 1) == 59.4


def test_every_batch_line_carries_its_snapshot_and_batch_master_rows(net):
    lines = [b for r in net["reviews"] for k in r["skus"] for b in k["batches"]]
    assert lines and all({e["file"] for e in b["evidence"]} == {"cnf_stock_snapshot.csv", "batch_master.csv"} for b in lines)


def test_allocation_shares_now_vs_fy25(net):
    rows = {r["cnf_code"]: r for r in net["allocation"]["rows"]}
    assert round(rows["CF-E01"]["current_share"] * 100, 1) == 18.5 and round(rows["CF-E01"]["demand_share"] * 100, 1) == 14.7
    assert round(rows["CF-N02"]["demand_share"] * 100, 1) == 19.7 and cr(net["allocation"]["unmet_last_4q"]) == 24.33


def test_expiry_split_and_free_goods(net):
    q1 = next(e for e in net["schemes"]["expiry"] if e["quarter"] == "FY27Q1")
    assert round(q1["pct"] * 100, 2) == 2.75 and round(q1["scheme_pp"], 2) == 1.50
    assert cr(net["schemes"]["foc_excess_last_4q"]) == 0.68


def test_unknown_snapshot_date_is_refused():
    with pytest.raises(ValueError):
        N.run("2026-01-01")


def test_a_month_of_claims_adds_up_and_finds_the_double_credits():
    m = money.month_run("2026-09")
    cred = [l for l in m["lines"] if l["status"] == "Credited"]
    assert m["credited"]["claims"] == len(cred)
    assert sum(m[k]["claims"] for k in ("would_have_stopped", "would_have_sent_to_a_person")) <= len(cred)
    # the double credits, worked out without the graph: same stockist + batch + quantity as an earlier credited claim
    from agent import data as D
    c = D.claims()
    cc = c[c.status == "Credited"].sort_values(["cd", "claim_no"])
    cc = cc.assign(n=cc.groupby(["stockist_code", "batch_no", "qty"]).cumcount())
    hand = cc[(cc.n > 0) & (cc.cd.dt.strftime("%Y-%m") == "2026-09")]
    assert m["double_credits"]["claims"] == len(hand)


def test_stock_actions_need_a_name_and_go_to_their_own_log(monkeypatch):
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.store.memory import InMemoryStore
    from agent import review as V
    from app import app
    monkeypatch.setattr(V, "_GRAPH", V.build(InMemorySaver(), InMemoryStore()))
    c = TestClient(app)
    s = c.post("/api/stock/actions", json={"kind": "return", "cnf_code": "CF-E01", "sku_code": "PFL1004"}).json()
    assert s["state"] == "awaiting_review" and list(s["prompt"]["allowed"]) == ["approve", "reject", "hold"]
    nameless = c.post("/api/reviews/decision", json={"thread_id": s["thread_id"], "decision": "approve"}).json()
    assert nameless["state"] == "awaiting_review" and "name" in nameless["prompt"]["error"]
    no_reason = c.post("/api/reviews/decision", json={"thread_id": s["thread_id"], "decision": "reject", "reviewer": "K. Rao"}).json()
    assert "reason" in no_reason["prompt"]["error"]
    done = c.post("/api/reviews/decision", json={"thread_id": s["thread_id"], "decision": "approve", "reviewer": "Kavita Rao"}).json()
    assert done["state"] == "decided" and "CDC" in done["record"]["action"]
    assert [r["ref"] for r in c.get("/api/stock/decisions").json()["records"]] == [s["prompt"]["thread_id"].split(":", 1)[1]]
    assert c.get("/api/audit").json()["totals"]["decisions"] == 0           # the claims log is untouched
    assert c.post("/api/stock/actions", json={"kind": "return", "cnf_code": "CF-N02", "sku_code": "PFL1004"}).status_code == 404


def test_an_early_warning_batch_below_60_is_never_suggested_for_return(net):
    from agent import review as V
    e01 = next(r for r in net["reviews"] if r["cnf_code"] == "CF-E01")
    low = next(b for b in e01["warning"] if b["band"] == "below_60")
    pkg = V.package_for_stock("early_warning", "CF-E01", low["sku_code"], low["batch_no"])
    assert pkg["decision"]["suggested"] == "Sell first" and "§7.1" in pkg["decision"]["outcome"]
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.store.memory import InMemoryStore
    g = V.build(InMemorySaver(), InMemoryStore())
    s = V.start(pkg, g)
    done = V.decide(s["thread_id"], {"decision": "sell_first", "reviewer": "Subhajit Banerjee"}, g)
    assert done["state"] == "decided" and "accepts short expiry" in done["record"]["action"]


def test_dispatches_below_60_percent_come_to_425_cr_in_the_last_4_quarters(net):
    """Problem #14: ₹4.25 cr shipped below 60% shelf life, Oct 2025 - Sep 2026; flagged, not blocked."""
    t = net["summary"]["totals"]
    assert cr(t["shipped_below_60"]) == 4.25
    e01 = next(r for r in net["reviews"] if r["cnf_code"] == "CF-E01")
    assert cr(e01["short_dispatch"]["value"]) == 1.06 and e01["short_dispatch"]["from"] == "01-10-2025"
    assert sum(r["short_dispatch"]["lines"] for r in net["reviews"]) == 796


def test_the_bulk_dispatch_test_agrees_with_the_rule_line_by_line():
    from agent import data as D
    from agent import stock_rules as S
    sh = N.shipped_short()
    for r in sh.sample(40, random_state=1).itertuples():
        b = D.get_batch(r.batch_no)
        assert S.dispatch_check(r.date.date(), b["mfg"].date(), b["exp"].date())["status"] == r.status


def test_annapurna_was_sent_both_batches_below_60_percent():
    """Inbox 26 Jun: 'one batch expires April 2027, which is only 10 months'. The 'fresh' one was just under 60% too."""
    lines = {x["batch_no"]: x for x in N.invoice_shelf_life("INV/E01/2606/076199")}
    assert round(lines["E2540483"]["rsl"], 3) == 0.435 and lines["E2540483"]["status"] == "below_60"
    assert round(lines["J2540485"]["rsl"], 3) == 0.599 and lines["J2540485"]["status"] == "below_60"
