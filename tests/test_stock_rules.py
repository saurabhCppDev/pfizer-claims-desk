"""Stock, allocation and scheme rules: at the limit and either side of it. No data files, no model."""
from datetime import date, timedelta

from agent import stock_rules as S

MFG, EXP = date(2025, 1, 1), date(2027, 1, 1)          # 730 days of shelf life
LIFE = (EXP - MFG).days


def on(rsl_share):
    """The date on which a batch has exactly this share of its shelf life left."""
    return EXP - timedelta(days=round(rsl_share * LIFE))


def test_rsl_is_the_share_of_total_shelf_life_left():
    assert S.rsl(MFG, MFG, EXP) == 1.0 and S.rsl(EXP, MFG, EXP) == 0.0
    assert S.rsl(MFG + timedelta(days=365), MFG, EXP) == 0.5
    assert S.rsl(EXP + timedelta(days=73), MFG, EXP) == -0.1                 # past expiry goes negative


def test_a_return_is_judged_14_days_on_the_road():
    assert S.after_transit(date(2026, 9, 30)) == date(2026, 10, 14)        # Schedule 2 §2.5: 10 to 14 days
    on_arrival = S.rsl(S.after_transit(on(0.60) - timedelta(days=14)), MFG, EXP)
    assert round(on_arrival, 2) == 0.60                                       # leaves at 62%, arrives at 60%


def test_shelf_bands_at_70_and_60_percent():
    assert S.shelf_band(on(0.70), MFG, EXP)["band"] == S.OK
    assert S.shelf_band(on(0.70) + timedelta(days=1), MFG, EXP)["band"] == S.WARNING
    assert S.shelf_band(on(0.60), MFG, EXP)["band"] == S.WARNING
    assert S.shelf_band(on(0.60) + timedelta(days=1), MFG, EXP)["band"] == S.BELOW_60


def test_under_60_days_to_expiry_is_blocked():
    assert S.shelf_band(EXP - timedelta(days=60), MFG, EXP)["band"] == S.BELOW_60
    assert S.shelf_band(EXP - timedelta(days=59), MFG, EXP)["band"] == S.BLOCKED


def test_cover_above_two_months_is_excess():
    assert S.cover(200, 100)["status"] == S.OK and S.cover(200, 100)["excess"] == 0
    c = S.cover(201, 100)
    assert c["status"] == "excess" and c["excess"] == 1 and c["months"] == 2.01


def test_stock_with_no_normal_demand_is_all_excess():
    assert S.cover(50, 0) == {"months": None, "excess": 50, "status": "no_demand", "cite": ["CNF_TARGET_MONTHS", "OUTWARD_FROM_SALES"]}


def test_return_needs_every_condition_and_five_lakh():
    assert S.return_check(1000, 1000, 1000, 500)["status"] == "return"            # ₹5,00,000 exactly
    assert S.return_check(999, 1000, 1000, 500)["status"] == "no"                 # ₹4,99,500
    assert S.return_check(0, 1000, 1000, 500)["why"] == "nothing above 2 months"
    assert S.return_check(1000, 0, 1000, 500)["why"] == "no batch keeps 60% shelf life after transit"
    assert S.return_check(1000, 1000, 0, 500)["why"] == "no other C&F is short of it"
    assert S.return_check(3000, 2000, 1500, 500)["packs"] == 1500                 # the smallest of the three


def test_fefo_breach_only_when_old_stock_is_left_and_newer_is_shipped():
    assert S.fefo_check(oldest_held=100, oldest_shipped=100, newer_shipped=50)["status"] == S.OK
    assert S.fefo_check(oldest_held=100, oldest_shipped=40, newer_shipped=0)["status"] == S.OK
    b = S.fefo_check(oldest_held=100, oldest_shipped=40, newer_shipped=80)
    assert b["status"] == "breach" and b["packs"] == 60


def test_foc_cap_at_three_percent():
    assert S.foc_cap(3, 100)["status"] == S.OK
    o = S.foc_cap(3.01, 100)
    assert o["status"] == "over" and round(o["excess"], 2) == 0.01


def test_stockist_cover_estimate_at_two_and_a_half_months():
    assert S.stockist_cover(bought_3m=450, normal_month=100)["months"] == 2.5
    assert S.stockist_cover(450, 100)["status"] == S.OK
    assert S.stockist_cover(451, 100)["status"] == "warn" and S.stockist_cover(451, 100)["estimate"]
    assert S.stockist_cover(100, 0)["status"] == "no_history"


def test_dispatch_below_60_percent_or_60_days_is_flagged_on_the_invoice_date():
    assert S.dispatch_check(on(0.60), MFG, EXP)["status"] == S.OK                         # exactly 60%: fine
    assert S.dispatch_check(on(0.60) + timedelta(days=1), MFG, EXP)["status"] == S.BELOW_60
    assert "FLAG_SHORT_DISPATCH" in S.dispatch_check(on(0.30), MFG, EXP)["cite"]          # flag every one (Kavita, 20 Nov)
    assert S.dispatch_check(EXP - timedelta(days=60), MFG, EXP)["status"] == S.BELOW_60   # 60 days left: not blocked yet
    assert S.dispatch_check(EXP - timedelta(days=59), MFG, EXP)["status"] == S.BLOCKED    # under 60 days: never dispatch
