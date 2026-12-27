"""Focused consistency checks for the calculation engine.

Run directly with: python tests/test_engine_consistency.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from calculations import (
    build_loan_amortization,
    build_seller_note_amortization,
    build_pro_forma,
    compute_irr_and_returns,
    sensitivity_irr,
)


PASSED = 0


def ok(label, condition, detail=""):
    global PASSED
    if not condition:
        raise AssertionError(f"FAIL: {label} {detail}")
    PASSED += 1
    print(f"  PASS  {label}")


BASE = dict(
    revenue=5_000_000,
    ebitda=1_000_000,
    owner_comp=400_000,
    growth_rate=0.06,
    attrition_rate=0.08,
    aum=400_000_000,
    purchase_price=25_000_000,
    pct_upfront=0.70,
    pct_seller_note=0.15,
    note_rate=0.065,
    note_term=5,
    pct_earnout=0.10,
    earnout_period=3,
    pct_equity_rollover=0.05,
    pct_self_funded=0.40,
    loan_rate=0.08,
    loan_term=10,
    integration_costs=0,
    annual_synergies=0,
    additional_staff=0,
    years=7,
    loan_io_years=1,
    loan_balloon=True,
    loan_amort_years=15,
    note_standstill_years=1,
    note_io_during_standstill=False,
    pct_recurring=90,
)


def test_sensitivity_matches_headline():
    print("\ntest_sensitivity_matches_headline")
    multiple = BASE["purchase_price"] / BASE["revenue"]
    table = sensitivity_irr(BASE, [multiple], [BASE["attrition_rate"]])
    cell = float(table.loc[multiple, BASE["attrition_rate"]])

    pf = build_pro_forma(**{k: v for k, v in BASE.items() if k in {
        "revenue", "ebitda", "owner_comp", "growth_rate", "attrition_rate",
        "aum", "purchase_price", "pct_upfront", "pct_seller_note", "note_rate",
        "note_term", "pct_earnout", "earnout_period", "pct_equity_rollover",
        "pct_self_funded", "loan_rate", "loan_term", "integration_costs",
        "annual_synergies", "additional_staff", "years", "loan_io_years",
        "loan_balloon", "loan_amort_years", "note_standstill_years",
        "note_io_during_standstill",
    }})
    loan = build_loan_amortization(
        BASE["purchase_price"] * BASE["pct_upfront"] * (1 - BASE["pct_self_funded"]),
        BASE["loan_rate"], BASE["loan_term"], io_years=BASE["loan_io_years"],
        balloon=BASE["loan_balloon"], amort_years=BASE["loan_amort_years"],
    )
    note = build_seller_note_amortization(
        BASE["purchase_price"] * BASE["pct_seller_note"], BASE["note_rate"],
        BASE["note_term"], standstill_years=BASE["note_standstill_years"],
        io_during_standstill=BASE["note_io_during_standstill"],
    )
    headline = compute_irr_and_returns(
        pf, BASE["purchase_price"], BASE["pct_upfront"], BASE["pct_self_funded"],
        BASE["pct_equity_rollover"], BASE["pct_recurring"],
        loan_schedule=loan, note_schedule=note,
        pct_seller_note=BASE["pct_seller_note"],
    )["irr_yr5"]
    ok("base sensitivity cell equals headline IRR", abs(cell - headline) <= 1e-6,
       f"cell={cell}, headline={headline}")


def test_pik_rows_are_consistent():
    print("\ntest_pik_rows_are_consistent")
    schedule = build_seller_note_amortization(1_000, 0.10, 2, standstill_years=2)
    for _, row in schedule.iloc[:2].iterrows():
        ok("PIK end balance equals beginning plus accrued interest",
           abs(row["end_balance"] - (row["beg_balance"] + row["interest"])) <= 1e-9)
        ok("PIK payment is zero", row["payment"] == 0)
    ok("first PIK beginning balance equals principal", schedule.iloc[0]["beg_balance"] == 1_000)


def test_no_standstill_example():
    print("\ntest_no_standstill_example")
    schedule = build_seller_note_amortization(1_000, 0.10, 2)
    payment = 1_000 * (0.10 * 1.10 ** 2) / (1.10 ** 2 - 1)
    expected = [
        (1, 1_000.0, payment, 100.0, payment - 100.0, 1_000.0 - (payment - 100.0)),
        (2, 1_000.0 - (payment - 100.0), payment,
         (1_000.0 - (payment - 100.0)) * 0.10, payment - (1_000.0 - (payment - 100.0)) * 0.10, 0.0),
    ]
    for row, exp in zip(schedule.itertuples(index=False), expected):
        ok(f"no-standstill year {exp[0]} matches hand calculation",
           all(abs(float(getattr(row, name)) - value) <= 1e-9
               for name, value in zip(
                   ("year", "beg_balance", "payment", "interest", "principal_paid", "end_balance"),
                   exp)))


if __name__ == "__main__":
    test_sensitivity_matches_headline()
    test_pik_rows_are_consistent()
    test_no_standstill_example()
    print(f"\nPASS: {PASSED} checks")
