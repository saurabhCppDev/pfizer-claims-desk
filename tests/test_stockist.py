"""One stockist on one page, checked against what the stockists themselves said in the pack."""
from agent import obs
from agent import stockist as K


def test_ganesh_pharma_traders_matches_gurvits_voice_note():
    """AUD-20261001-WA0004: Amox-Clav orders cancelled 'on the 22nd and the 30th'; '2 to 3 months' of Monte-LC held."""
    with obs.quiet():
        p = K.profile("STK0007")
    cut = {u["sku_code"]: u for u in p["orders"]["cut_skus"]}
    assert {"22-09-2026", "30-09-2026"} <= set(cut["PFL1002"]["cut_on"])
    assert all(n["packs"] == 0 for n in cut["PFL1002"]["network"])            # no C&F held any Amox-Clav on 30 Sep
    cover = {w["sku_code"]: w["months"] for w in p["cover"]}
    assert 2.5 < cover["PFL1301"] < 3                                          # Monte-LC: 2.94 months on the estimate
    rep = {r["batch_no"]: r for r in p["claims"]["repeat_batches"]}
    assert rep["B2430142"]["credited"] == 3                                    # the batch they 'resent' on 14 Aug


def test_royal_pharma_traders_unmet_orders_since_july():
    with obs.quiet():
        p = K.profile("STK0152")
    assert len(p["orders"]["cut_skus"]) == 8 and round(p["orders"]["unmet_value"] / 1e5, 1) == 7.9
    assert K.profile("STK9999") is None


def test_the_snapshot_used_is_the_last_one_on_or_before_the_date():
    import pandas as pd
    assert K.snapshot_on_or_before(pd.Timestamp("2026-10-16")) == "2026-09-30"
    assert K.snapshot_on_or_before(pd.Timestamp("2026-08-05")) == "2026-07-31"
