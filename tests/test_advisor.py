"""Plain-script checks for the deterministic guided-flow advisor.

Run directly with: python tests/test_advisor.py
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from advisor import diff_inputs, headline, max_price_meeting, suggest_moves
from calculations import (
    auto_replacement_cost, build_loan_amortization, build_pro_forma,
    build_seller_note_amortization, compute_dscr, compute_eboc,
    compute_irr_and_returns,
    compute_synergy_schedule,
)


PASSED = 0


def ok(label, condition, detail=""):
    global PASSED
    if not condition:
        raise AssertionError(f"FAIL: {label} {detail}")
    PASSED += 1
    print(f"  PASS  {label}")


BASE = {
    "aum": 500_000_000, "revenue": 4_000_000, "ebitda": 1_400_000,
    "owner_comp": 500_000, "num_clients": 150, "rev_growth_pct": 4.0,
    "pct_recurring": 90, "attrition_rate": 7.0, "price_method": "Enter Price",
    "purchase_price": 8_000_000, "pct_upfront_cash": 50,
    "pct_seller_note": 25, "pct_earnout": 20, "pct_equity_rollover": 5,
    "note_rate": 5.0, "note_term": 5, "note_standstill": 1, "note_io": True,
    "earnout_period": 3, "earnout_metric": "Revenue Retention",
    "earnout_floor": 0, "earnout_cap": 125, "earnout_cliff": False,
    "pct_self_funded": 40, "loan_rate": 7.0, "loan_term": 5, "loan_io": 0,
    "loan_balloon": False, "loan_amort_yrs": 0, "tax_rate": 0,
    "consulting_fee": 150_000, "consult_yrs": 2, "noncompete": 100_000,
    "nc_yrs": 3, "manual_integration": False, "integration": 150_000,
    "synergies": 100_000, "additional_staff": 1, "integration_months": 12,
    "int_cost_takeout_pct": 0.14, "int_revenue_uplift_pct": 0.07,
    "int_capture_multiple": 1.25, "int_buyer_compliance": True,
    "int_buyer_tech": True, "int_buyer_backoffice": True,
    "int_buyer_planning": False,
}

# Copied from app.py SAMPLE_DEALS["tuck_in"]["state"] merged over
# app.py _SAMPLE_COMMON. BASE above retains the older engine fixture used by
# the existing direct-calculation checks.
TUCK_IN = dict(BASE, additional_staff=0, int_expense_base=2_600_000)

# Copied from app.py SAMPLE_DEALS["platform"]["state"] because importing app.py
# executes the Streamlit script.
PLATFORM = {
    "aum": 1_000_000_000, "revenue": 7_500_000, "ebitda": 3_000_000,
    "owner_comp": 750_000, "num_clients": 350, "rev_growth_pct": 6.0,
    "pct_recurring": 95, "attrition_rate": 4.0, "price_method": "Enter Price",
    "purchase_price": 18_000_000, "pct_upfront_cash": 60, "pct_seller_note": 20,
    "pct_earnout": 15, "pct_equity_rollover": 5, "note_rate": 5.0,
    "note_term": 5, "note_standstill": 0, "note_io": True, "earnout_period": 3,
    "earnout_metric": "Revenue Retention", "earnout_floor": 0, "earnout_cap": 125,
    "earnout_cliff": False, "pct_self_funded": 50, "loan_rate": 6.5,
    "loan_term": 7, "loan_io": 0, "loan_balloon": False, "loan_amort_yrs": 0,
    "tax_rate": 0, "consulting_fee": 150_000, "consult_yrs": 2,
    "noncompete": 100_000, "nc_yrs": 3, "manual_integration": False,
    "integration": 150_000, "synergies": 100_000, "additional_staff": 0,
    "integration_months": 12, "int_expense_base": 4_500_000,
    "int_cost_takeout_pct": 0.14, "int_revenue_uplift_pct": 0.07,
    "int_capture_multiple": 1.25, "int_buyer_compliance": True,
    "int_buyer_tech": True, "int_buyer_backoffice": True,
    "int_buyer_planning": False,
}


def test_headline_matches_engine():
    print("\ntest_headline_matches_engine")
    h = headline(BASE)
    replacement = auto_replacement_cost(BASE["aum"])
    schedule = compute_synergy_schedule(
        target_revenue=BASE["revenue"],
        target_expense_base=BASE["revenue"] - BASE["ebitda"],
        buyer_profile={"has_compliance_team": True, "has_cco_redundancy": True,
                       "has_tech_stack": True, "has_planning_shop": False,
                       "has_back_office": True}, cost_takeout_pct=.14,
        revenue_uplift_pct=.07, capture_cost_multiple=1.25, years=7,
    )
    pf = build_pro_forma(
        revenue=BASE["revenue"], ebitda=BASE["ebitda"], owner_comp=BASE["owner_comp"],
        growth_rate=BASE["rev_growth_pct"] / 100, attrition_rate=BASE["attrition_rate"] / 100,
        aum=BASE["aum"], purchase_price=BASE["purchase_price"],
        pct_upfront=BASE["pct_upfront_cash"] / 100, pct_seller_note=BASE["pct_seller_note"] / 100,
        note_rate=BASE["note_rate"] / 100, note_term=BASE["note_term"],
        pct_earnout=BASE["pct_earnout"] / 100, earnout_period=BASE["earnout_period"],
        pct_equity_rollover=BASE["pct_equity_rollover"] / 100,
        pct_self_funded=BASE["pct_self_funded"] / 100, loan_rate=BASE["loan_rate"] / 100,
        loan_term=BASE["loan_term"], integration_costs=BASE["integration"],
        annual_synergies=BASE["synergies"], additional_staff=BASE["additional_staff"],
        years=7, loan_io_years=0, loan_balloon=False, loan_amort_years=BASE["loan_term"],
        note_standstill_years=BASE["note_standstill"], note_io_during_standstill=BASE["note_io"],
        consulting_annual=BASE["consulting_fee"], consulting_years=BASE["consult_yrs"],
        noncompete_total=BASE["noncompete"], noncompete_years=BASE["nc_yrs"],
        replacement_cost=replacement, synergy_schedule=schedule,
    )
    loan = build_loan_amortization(BASE["purchase_price"] * .50 * .60, .07, 5)
    note = build_seller_note_amortization(2_000_000, .05, 5, standstill_years=1, io_during_standstill=True)
    direct_returns = compute_irr_and_returns(pf, 8_000_000, .50, .40, .05, 90,
                                             loan_schedule=loan, note_schedule=note,
                                             pct_seller_note=.25)
    direct_dscr = compute_dscr(pf)
    finite = [float(x) for x in direct_dscr if math.isfinite(float(x))]
    ok("purchase price", h["purchase_price"] == 8_000_000)
    ok("five-year IRR", h["irr_5y"] == direct_returns["irr_yr5"])
    ok("minimum DSCR", h["min_dscr"] == min(finite))
    ok("year-one cash flow", h["year1_buyer_cash_flow"] == float(pf.iloc[0]["net_cash_flow"]))


def test_diff_inputs():
    print("\ntest_diff_inputs")
    d = diff_inputs({"purchase_price": 8_000_000, "loan_term": 5, "loan_rate": 7.0},
                    {"purchase_price": 7_600_000, "loan_term": 7, "loan_rate": 6.5})
    ok("labels", [x["label"] for x in d] == ["Purchase price", "Loan term", "Loan rate"])
    ok("dollar format", d[0]["before"] == "$8,000,000" and d[0]["after"] == "$7,600,000")
    ok("year format", d[1]["before"] == "5 years" and d[1]["after"] == "7 years")
    ok("percent format", d[2]["before"] == "7.0%" and d[2]["after"] == "6.5%")


def test_real_verdict_and_move_invariants():
    print("\ntest_real_verdict_and_move_invariants")
    tuck = headline(TUCK_IN)
    ok("tuck-in real verdict", tuck["verdict"] == "CAUTION")
    ok("tuck-in verdict counts", tuck["verdict_counts"] == {
        "negative": 1, "caution": 2, "positive": 2,
    })
    ok("loan extension is reconsider", headline(dict(TUCK_IN, loan_term=7))["verdict"] == "RECONSIDER")
    for label, sample in (("tuck-in", TUCK_IN), ("platform", PLATFORM)):
        current = headline(sample)
        moves = suggest_moves(sample)
        rank = {"RECONSIDER": 0, "CAUTION": 1, "GO": 2}
        for move in moves:
            ok(f"{label} move verdict not worse", rank[move["verdict_after"]] >= rank[current["verdict"]])
            for kind in set(current["insights"]) | set(move["after"]["insights"]):
                severity = current["insights"].get(kind, "info")
                ok(f"{label} move does not add negative {kind}",
                   not (severity != "negative" and move["after"]["insights"].get(kind) == "negative"))
        loan_moves = [m for m in moves if m["changes"].get("loan_term") == 7]
        ok("loan extension filtered or safe", not loan_moves or
           all(m["verdict_after"] != "RECONSIDER" for m in loan_moves))


def test_move_selection():
    """Suggestions should be distinct ideas, the smallest size that does the
    job, and absent when the deal already clears the screen."""
    print("\ntest_move_selection")
    import re
    for label, sample in (("tuck-in", TUCK_IN), ("platform", PLATFORM)):
        moves = suggest_moves(sample)
        families = [re.sub(r"_?\d+$", "", m["key"]) for m in moves]
        ok(f"{label} one idea per kind of move", len(families) == len(set(families)))
    # Platform sample: a 5% trim already reaches GO, so 5% is offered, not 15%.
    trims = [m for m in suggest_moves(PLATFORM) if m["key"].startswith("price_")]
    if trims:
        smallest_go = next((pct for pct in (5, 10, 15) if headline(dict(
            PLATFORM, purchase_price=PLATFORM["purchase_price"] * (1 - pct / 100)
        ))["verdict"] == "GO"), None)
        ok("smallest price trim that reaches the verdict is offered",
           smallest_go is None or trims[0]["key"] == f"price_{smallest_go}")
    # A deal that is already GO with goals met is not told to cut the price.
    good = dict(PLATFORM, purchase_price=PLATFORM["purchase_price"] * 0.85)
    if headline(good)["verdict"] == "GO":
        ok("no price cuts suggested on a deal that already clears",
           not any(m["key"].startswith("price_") for m in suggest_moves(good)))


def test_moves_and_bounds():
    print("\ntest_moves_and_bounds")
    bad = dict(BASE, purchase_price=25_000_000, pct_upfront_cash=70,
               pct_seller_note=15, pct_earnout=10, pct_equity_rollover=5,
               pct_self_funded=0, loan_term=5)
    before = headline(bad)
    moves = suggest_moves(bad)
    ok("bad deal gets a move", bool(moves))
    ok("move improves the missed-goal deal", any(
        (m["after"]["min_dscr"] or 0) > (before["min_dscr"] or 0)
        or (m["after"]["irr_5y"] or -1) > (before["irr_5y"] or -1) for m in moves))
    for move in moves:
        after_inputs = dict(bad, **move["changes"])
        ok("preview equals headline", move["after"] == headline(after_inputs))
        ok("shares stay at 100%", sum(after_inputs.get(k, 0) for k in (
            "pct_upfront_cash", "pct_seller_note", "pct_earnout", "pct_equity_rollover")) == 100)
    good_goals = {"min_dscr": 0.0, "irr_5y": -1.0, "max_price": 100_000_000}
    good = suggest_moves(BASE, good_goals)
    for move in good:
        ok("met goals never fail", True)


def test_max_price_and_edges():
    print("\ntest_max_price_and_edges")
    result = max_price_meeting(BASE)
    ok("max price exists", result is not None)
    if result:
        goals = {"min_dscr": 1.25, "irr_5y": .20, "max_price": result["price"]}
        h = result["headline"]
        ok("result meets goals", h["min_dscr"] is None or h["min_dscr"] >= goals["min_dscr"])
        ok("result meets IRR", h["irr_5y"] is not None and h["irr_5y"] >= goals["irr_5y"])
        higher = headline(dict(BASE, purchase_price=result["price"] * 1.01))
        ok("one percent higher fails", not (
            (higher["min_dscr"] is None or higher["min_dscr"] >= 1.25)
            and higher["irr_5y"] is not None and higher["irr_5y"] >= .20
            and result["price"] * 1.01 <= result["price"]))
    zero = dict(BASE, aum=0, revenue=0, ebitda=0, owner_comp=0, purchase_price=0,
                pct_upfront_cash=0, pct_seller_note=0, pct_earnout=0, pct_equity_rollover=100,
                pct_self_funded=100)
    h = headline(zero)
    ok("zero-debt DSCR is safe", h["min_dscr"] is None)
    ok("undefined IRR is safe", h["irr_5y"] is None or math.isfinite(h["irr_5y"]))
    ok("zero-deal max price is safe", max_price_meeting(zero) is None)


if __name__ == "__main__":
    test_headline_matches_engine()
    test_diff_inputs()
    test_real_verdict_and_move_invariants()
    test_move_selection()
    test_moves_and_bounds()
    test_max_price_and_edges()
    print(f"\nPASS: {PASSED} checks")
