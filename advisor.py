"""Small, deterministic guidance layer for the RIA M&A calculator.

This module deliberately has no Streamlit dependency.  It accepts the same
canonical state keys that persistence.capture_deal_state() produces and uses
the calculation engine for every preview.
"""

import math
from copy import deepcopy
from pathlib import Path

import pandas as pd

import insights as ins

from calculations import (
    auto_replacement_cost,
    build_loan_amortization,
    build_pro_forma,
    build_seller_note_amortization,
    compute_dscr,
    compute_eboc,
    compute_earnout_scenarios,
    compute_irr_and_returns,
    compute_seller_total_proceeds,
    compute_synergy_schedule,
    lookup_comps_band,
    compute_valuation_band,
    suggest_deal_structure,
)


_LABELS = {
    "aum": "AUM", "revenue": "Annual revenue", "ebitda": "EBITDA",
    "owner_comp": "Owner's compensation", "num_clients": "Number of clients",
    "rev_growth_pct": "Revenue growth", "pct_recurring": "Recurring revenue",
    "attrition_rate": "Client attrition", "purchase_price": "Purchase price",
    "pct_upfront_cash": "Upfront cash", "pct_seller_note": "Seller note",
    "pct_earnout": "Earnout", "pct_equity_rollover": "Equity rollover",
    "pct_self_funded": "Self-funded share", "loan_rate": "Loan rate",
    "loan_term": "Loan term", "loan_io": "Interest-only period",
    "loan_balloon": "Balloon payment", "loan_amort_yrs": "Loan amortization",
    "note_rate": "Seller-note rate", "note_term": "Seller-note term",
    "note_standstill": "Note standstill", "note_io": "Interest during standstill",
    "earnout_period": "Earnout period", "tax_rate": "Buyer tax rate",
}

_DEFAULTS = {
    "price_method": "Enter Price", "purchase_price": 0, "rev_multiple": 2.0,
    "pct_upfront_cash": 60, "pct_seller_note": 20, "pct_earnout": 15,
    "pct_equity_rollover": 5, "note_rate": 5.0, "note_term": 5,
    "note_standstill": 0, "note_io": False, "earnout_period": 3,
    "earnout_metric": "Revenue Retention", "earnout_floor": 0,
    "earnout_cap": 125, "earnout_cliff": False, "pct_self_funded": 50,
    "loan_rate": 6.5, "loan_term": 7, "loan_io": 0, "loan_balloon": False,
    "loan_amort_yrs": 0, "tax_rate": 0, "consulting_fee": 150_000,
    "consult_yrs": 2, "noncompete": 100_000, "nc_yrs": 3,
    "manual_integration": False, "integration": 150_000, "synergies": 100_000,
    "additional_staff": 1, "integration_months": 12, "int_expense_base": None,
    "int_cost_takeout_pct": 0.14, "int_revenue_uplift_pct": 0.07,
    "int_capture_multiple": 1.25, "int_buyer_compliance": True,
    "int_buyer_tech": True, "int_buyer_backoffice": True,
    "int_buyer_planning": False,
}


def _num(value, default=0.0):
    try:
        if value is None or (isinstance(value, str) and not value.strip()):
            return float(default)
        return float(str(value).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError):
        return float(default)


def _int(value, default=0):
    return int(round(_num(value, default)))


def _state(inputs):
    raw = dict(_DEFAULTS)
    raw.update(inputs or {})
    for key in ("aum", "revenue", "ebitda", "owner_comp", "purchase_price",
                "consulting_fee", "noncompete", "integration", "synergies",
                "buyer_aum", "buyer_rev"):
        raw[key] = _num(raw.get(key))
    for key in ("num_clients", "pct_recurring", "pct_upfront_cash",
                "pct_seller_note", "pct_earnout", "pct_equity_rollover",
                "pct_self_funded", "note_term", "note_standstill",
                "earnout_period", "earnout_floor", "earnout_cap", "loan_term",
                "loan_io", "loan_amort_yrs", "consult_yrs", "nc_yrs",
                "additional_staff", "integration_months", "tax_rate"):
        raw[key] = _int(raw.get(key))
    for key in ("rev_growth_pct", "attrition_rate", "note_rate", "loan_rate"):
        raw[key] = _num(raw.get(key))
    raw["attrition_rate"] /= 100
    raw["rev_growth"] = raw["rev_growth_pct"] / 100
    raw["note_rate"] /= 100
    raw["loan_rate"] /= 100
    for key in ("pct_upfront_cash", "pct_seller_note", "pct_earnout",
                "pct_equity_rollover", "pct_self_funded"):
        raw[key] /= 100
    raw["tax_rate"] /= 100
    if raw["price_method"] == "Select Multiple":
        raw["purchase_price"] = raw["revenue"] * _num(raw.get("rev_multiple"), 2)
    return raw


def _load_default_comps():
    path = Path(__file__).parent / "data" / "ria_ma_comps.csv"
    if not path.exists():
        return pd.DataFrame()
    try:
        return pd.read_csv(path)
    except Exception:
        return pd.DataFrame()


def build_insight_context(inputs: dict, comps_df=None, include_estimated=False) -> dict:
    """Build the exact pure context passed to insights.compute_all_insights()."""
    s = _state(inputs)
    replacement_cost = auto_replacement_cost(s["aum"])
    valuation = compute_valuation_band(
        revenue=s["revenue"], ebitda=s["ebitda"], owner_comp=s["owner_comp"],
        aum=s["aum"], pct_recurring=s["pct_recurring"],
        growth_rate=s["rev_growth"], replacement_cost=replacement_cost,
    )
    expense_base = s["int_expense_base"]
    if expense_base is None:
        expense_base = max(0.0, s["revenue"] - s["ebitda"])
    buyer_profile = {
        "has_compliance_team": bool(s["int_buyer_compliance"]),
        "has_cco_redundancy": bool(s["int_buyer_compliance"]),
        "has_tech_stack": bool(s["int_buyer_tech"]),
        "has_planning_shop": bool(s["int_buyer_planning"]),
        "has_back_office": bool(s["int_buyer_backoffice"]),
    }
    synergy_schedule = compute_synergy_schedule(
        target_revenue=s["revenue"], target_expense_base=expense_base,
        buyer_profile=buyer_profile, cost_takeout_pct=s["int_cost_takeout_pct"],
        revenue_uplift_pct=s["int_revenue_uplift_pct"],
        capture_cost_multiple=s["int_capture_multiple"], years=7,
    )
    active_schedule = None if s["manual_integration"] else synergy_schedule
    loan_amort_years = s["loan_amort_yrs"] if s["loan_balloon"] else s["loan_term"]
    pf_kwargs = dict(
        revenue=s["revenue"], ebitda=s["ebitda"], owner_comp=s["owner_comp"],
        growth_rate=s["rev_growth"], attrition_rate=s["attrition_rate"], aum=s["aum"],
        purchase_price=s["purchase_price"], pct_upfront=s["pct_upfront_cash"],
        pct_seller_note=s["pct_seller_note"], note_rate=s["note_rate"], note_term=s["note_term"],
        pct_earnout=s["pct_earnout"], earnout_period=s["earnout_period"],
        pct_equity_rollover=s["pct_equity_rollover"], pct_self_funded=s["pct_self_funded"],
        loan_rate=s["loan_rate"], loan_term=s["loan_term"],
        integration_costs=s["integration"], annual_synergies=s["synergies"],
        additional_staff=s["additional_staff"], years=7, loan_io_years=s["loan_io"],
        loan_balloon=s["loan_balloon"], loan_amort_years=loan_amort_years,
        note_standstill_years=s["note_standstill"], note_io_during_standstill=s["note_io"],
        consulting_annual=s["consulting_fee"], consulting_years=s["consult_yrs"],
        noncompete_total=s["noncompete"], noncompete_years=s["nc_yrs"],
        tax_rate=s["tax_rate"], replacement_cost=replacement_cost,
        synergy_schedule=active_schedule,
    )
    pro_forma = build_pro_forma(**pf_kwargs)
    debt = s["purchase_price"] * s["pct_upfront_cash"] * (1 - s["pct_self_funded"])
    loan = build_loan_amortization(
        debt, s["loan_rate"], s["loan_term"], io_years=s["loan_io"],
        balloon=s["loan_balloon"], amort_years=loan_amort_years,
    )
    note = build_seller_note_amortization(
        s["purchase_price"] * s["pct_seller_note"], s["note_rate"], s["note_term"],
        standstill_years=s["note_standstill"], io_during_standstill=s["note_io"],
    )
    returns = compute_irr_and_returns(
        pro_forma, s["purchase_price"], s["pct_upfront_cash"], s["pct_self_funded"],
        s["pct_equity_rollover"], pct_recurring=s["pct_recurring"],
        loan_schedule=loan, note_schedule=note, pct_seller_note=s["pct_seller_note"],
    )
    pro_forma["dscr"] = compute_dscr(pro_forma)
    frame = comps_df if comps_df is not None else _load_default_comps()
    comps = (lookup_comps_band(s["aum"], s["pct_recurring"], frame,
                               include_estimated=include_estimated)
             if len(frame) > 0 else None)
    return {
        "purchase_price": s["purchase_price"], "valuation": valuation,
        "returns": returns, "pro_forma": pro_forma,
        "synergy_schedule": active_schedule, "comps": comps,
        "inputs": {"aum": s["aum"], "revenue": s["revenue"], "ebitda": s["ebitda"],
                   "pct_recurring": s["pct_recurring"],
                   "attrition_rate": s["attrition_rate"], "growth_rate": s["rev_growth"]},
        "pro_forma_kwargs": pf_kwargs,
        "irr_kwargs": dict(
            purchase_price=s["purchase_price"], pct_upfront=s["pct_upfront_cash"],
            pct_self_funded=s["pct_self_funded"], pct_equity_rollover=s["pct_equity_rollover"],
            pct_recurring=s["pct_recurring"], loan_schedule=loan, note_schedule=note,
            pct_seller_note=s["pct_seller_note"],
        ),
    }


def _evaluate(inputs):
    s = _state(inputs)
    replacement_cost = auto_replacement_cost(s["aum"])
    valuation = compute_valuation_band(
        revenue=s["revenue"], ebitda=s["ebitda"], owner_comp=s["owner_comp"],
        aum=s["aum"], pct_recurring=s["pct_recurring"],
        growth_rate=s["rev_growth"], replacement_cost=replacement_cost,
    )
    suggested = suggest_deal_structure(
        aum=s["aum"], pct_recurring=s["pct_recurring"], growth_rate=s["rev_growth"])
    expense_base = s["int_expense_base"]
    if expense_base is None:
        expense_base = max(0.0, s["revenue"] - s["ebitda"])
    buyer_profile = {
        "has_compliance_team": bool(s["int_buyer_compliance"]),
        "has_cco_redundancy": bool(s["int_buyer_compliance"]),
        "has_tech_stack": bool(s["int_buyer_tech"]),
        "has_planning_shop": bool(s["int_buyer_planning"]),
        "has_back_office": bool(s["int_buyer_backoffice"]),
    }
    synergy_schedule = compute_synergy_schedule(
        target_revenue=s["revenue"], target_expense_base=expense_base,
        buyer_profile=buyer_profile, cost_takeout_pct=s["int_cost_takeout_pct"],
        revenue_uplift_pct=s["int_revenue_uplift_pct"],
        capture_cost_multiple=s["int_capture_multiple"], years=7,
    )
    active_schedule = None if s["manual_integration"] else synergy_schedule
    loan_amort_years = s["loan_amort_yrs"] if s["loan_balloon"] else s["loan_term"]
    pf = build_pro_forma(
        revenue=s["revenue"], ebitda=s["ebitda"], owner_comp=s["owner_comp"],
        growth_rate=s["rev_growth"], attrition_rate=s["attrition_rate"],
        aum=s["aum"], purchase_price=s["purchase_price"],
        pct_upfront=s["pct_upfront_cash"], pct_seller_note=s["pct_seller_note"],
        note_rate=s["note_rate"], note_term=s["note_term"],
        pct_earnout=s["pct_earnout"], earnout_period=s["earnout_period"],
        pct_equity_rollover=s["pct_equity_rollover"],
        pct_self_funded=s["pct_self_funded"], loan_rate=s["loan_rate"],
        loan_term=s["loan_term"], integration_costs=s["integration"],
        annual_synergies=s["synergies"], additional_staff=s["additional_staff"],
        years=7, loan_io_years=s["loan_io"], loan_balloon=s["loan_balloon"],
        loan_amort_years=loan_amort_years,
        note_standstill_years=s["note_standstill"],
        note_io_during_standstill=s["note_io"],
        consulting_annual=s["consulting_fee"], consulting_years=s["consult_yrs"],
        noncompete_total=s["noncompete"], noncompete_years=s["nc_yrs"],
        tax_rate=s["tax_rate"], replacement_cost=replacement_cost,
        synergy_schedule=active_schedule,
    )
    debt = s["purchase_price"] * s["pct_upfront_cash"] * (1 - s["pct_self_funded"])
    loan = build_loan_amortization(
        debt, s["loan_rate"], s["loan_term"], io_years=s["loan_io"],
        balloon=s["loan_balloon"], amort_years=loan_amort_years,
    )
    note = build_seller_note_amortization(
        s["purchase_price"] * s["pct_seller_note"], s["note_rate"], s["note_term"],
        standstill_years=s["note_standstill"],
        io_during_standstill=s["note_io"],
    )
    returns = compute_irr_and_returns(
        pf, s["purchase_price"], s["pct_upfront_cash"], s["pct_self_funded"],
        s["pct_equity_rollover"], pct_recurring=s["pct_recurring"],
        loan_schedule=loan, note_schedule=note, pct_seller_note=s["pct_seller_note"],
    )
    dscr_series = compute_dscr(pf)
    finite_dscr = [float(x) for x in dscr_series if x is not None and math.isfinite(float(x))]
    min_dscr = min(finite_dscr) if finite_dscr else None
    earnout = compute_earnout_scenarios(
        s["purchase_price"], s["pct_earnout"], s["earnout_period"], s["revenue"],
        s["aum"], s["num_clients"], s["rev_growth"], s["attrition_rate"],
        earnout_metric=s["earnout_metric"], earnout_floor_pct=s["earnout_floor"],
        earnout_cap_pct=s["earnout_cap"], earnout_cliff=s["earnout_cliff"],
    )
    seller = compute_seller_total_proceeds(
        s["purchase_price"], s["pct_upfront_cash"], s["pct_seller_note"],
        s["note_rate"], s["note_term"], earnout,
        note_standstill_years=s["note_standstill"],
        note_io_during_standstill=s["note_io"],
        consulting_annual=s["consulting_fee"], consulting_years=s["consult_yrs"],
        noncompete_total=s["noncompete"], noncompete_years=s["nc_yrs"],
    )
    base_seller = seller[seller["scenario"] == "Base Case"]
    total_seller = (float(base_seller.iloc[-1]["cumulative_proceeds"])
                    if len(base_seller) else s["purchase_price"])
    irr = returns.get("irr_yr5")
    irr = float(irr) if irr is not None and math.isfinite(float(irr)) else None
    return {
        "purchase_price": s["purchase_price"],
        "price_ebitda_multiple": (s["purchase_price"] / valuation["adj_ebitda"]
                                   if valuation["adj_ebitda"] else 0),
        "irr_5y": irr,
        "min_dscr": min_dscr,
        "cash_to_seller_at_close": s["purchase_price"] * s["pct_upfront_cash"],
        "total_seller_consideration": total_seller,
        "year1_buyer_cash_flow": (float(pf.iloc[0]["net_cash_flow"]) if len(pf) else 0),
        "verdict": None,  # replaced below by the real insight-layer verdict
        "valuation": valuation,
    }


def headline(inputs: dict, comps_df=None, include_estimated=False) -> dict:
    """Return headline outputs using the app's real six-insight verdict."""
    result = _evaluate(inputs)
    ctx = build_insight_context(inputs, comps_df=comps_df,
                                include_estimated=include_estimated)
    insight_set = ins.compute_all_insights(ctx)
    verdict, counts = ins.verdict_from_insights(insight_set)
    result["verdict"] = verdict
    result["verdict_counts"] = counts
    result["insights"] = {item.kind: item.severity for item in insight_set}
    return result


def _fmt_input(key, value):
    if key in {"rev_growth_pct", "attrition_rate", "note_rate", "loan_rate", "tax_rate"}:
        return f"{_num(value):.1f}%"
    if key in {"pct_recurring", "pct_upfront_cash", "pct_seller_note", "pct_earnout",
               "pct_equity_rollover", "pct_self_funded"}:
        return f"{_num(value):.0f}%"
    if key in {"loan_term", "loan_io", "loan_amort_yrs", "note_term", "note_standstill",
               "earnout_period", "consult_yrs", "nc_yrs"}:
        return f"{_int(value)} years"
    if key in {"aum", "revenue", "ebitda", "owner_comp", "purchase_price",
               "consulting_fee", "noncompete", "integration", "synergies"}:
        return f"${_num(value):,.0f}"
    if isinstance(value, bool):
        return "on" if value else "off"
    return str(value)


def diff_inputs(before: dict, after: dict) -> list[dict]:
    """Return human-readable changes in canonical deal inputs."""
    keys = list(dict.fromkeys(list(before or {}) + list(after or {})))
    changes = []
    for key in keys:
        old, new = (before or {}).get(key), (after or {}).get(key)
        if old != new:
            changes.append({"key": key, "label": _LABELS.get(key, key.replace("_", " ").title()),
                            "before": _fmt_input(key, old), "after": _fmt_input(key, new)})
    return changes


def _goals(goals):
    result = {"min_dscr": 1.25, "irr_5y": 0.20, "max_price": None}
    if goals:
        result.update(goals)
    return result


def _meets(h, goals):
    return ((h["min_dscr"] is None or h["min_dscr"] >= goals["min_dscr"])
            and (h["irr_5y"] is not None and h["irr_5y"] >= goals["irr_5y"])
            and (goals["max_price"] is None or h["purchase_price"] <= goals["max_price"]))


def _fmt_money_short(value) -> str:
    value = float(value)
    if abs(value) >= 1e9:
        return f"${value / 1e9:.2f}B"
    if abs(value) >= 1e6:
        return f"${value / 1e6:.1f}M"
    return f"${value:,.0f}"


def suggest_moves(inputs: dict, goals: dict | None = None, max_moves: int = 3,
                  comps_df=None, include_estimated=False) -> list[dict]:
    base = deepcopy(inputs or {})
    target = _goals(goals)
    cache = {}

    def evaluate(state):
        key = repr(sorted(state.items()))
        if key not in cache:
            cache[key] = headline(state, comps_df=comps_df,
                                  include_estimated=include_estimated)
        return cache[key]

    before = evaluate(base)
    if before["verdict"] == "INCOMPLETE":
        return []
    if target["max_price"] is None:
        target["max_price"] = before["valuation"]["high"]
    s = _state(base)
    candidates = []
    rank = {"RECONSIDER": 0, "CAUTION": 1, "GO": 2, "INCOMPLETE": -1}

    def add(key, title, why, changes):
        updated = dict(base)
        updated.update(changes)
        h = evaluate(updated)
        if h["verdict"] == "INCOMPLETE" or rank[h["verdict"]] < rank[before["verdict"]]:
            return
        before_insights = before.get("insights", {})
        after_insights = h.get("insights", {})
        if any(before_insights.get(kind, "info") != "negative"
               and after_insights.get(kind) == "negative"
               for kind in set(before_insights) | set(after_insights)):
            return
        if _meets(before, target) and not _meets(h, target):
            return
        candidates.append((key, title, why, changes, h))

    price = s["purchase_price"]
    for pct in (0.05, 0.10, 0.15):
        if price > 0:
            add(f"price_{int(pct * 100)}", f"Trim the price {pct * 100:.0f}%, to {_fmt_money_short(price * (1 - pct))}",
                "A little price discipline gives coverage and returns more room.",
                {"purchase_price": price * (1 - pct)})
    for points in (5, 10):
        if s["pct_upfront_cash"] >= points / 100:
            add(f"upfront_to_note_{points}", f"Shift {points}% of the price from cash to the seller note",
                "Keep more cash in the business while giving the seller a clear payment stream.",
                {"pct_upfront_cash": s["pct_upfront_cash"] * 100 - points,
                 "pct_seller_note": s["pct_seller_note"] * 100 + points})
            add(f"upfront_to_earnout_{points}", f"Shift {points}% of the price from cash to the earnout",
                "Tie more of the price to retention and performance after close.",
                {"pct_upfront_cash": s["pct_upfront_cash"] * 100 - points,
                 "pct_earnout": s["pct_earnout"] * 100 + points})
    if s["loan_term"] < 15:
        add("longer_loan", "Give the loan two more years",
            "Spread repayment out so annual debt service is easier to carry.",
            {"loan_term": min(15, s["loan_term"] + 2)})
    if s["loan_term"] > 2:
        add("shorter_loan", "Shorten the loan by two years",
            "Pay down acquisition debt faster and reduce long-tail interest.",
            {"loan_term": max(1, s["loan_term"] - 2)})
    if s["loan_io"] < 5:
        add("loan_io", "Add one year of interest-only payments",
            "Create a little breathing room while the new relationship settles in.",
            {"loan_io": min(5, s["loan_io"] + 1)})
    for points in (10, 20):
        if s["pct_self_funded"] < 100:
            add(f"less_debt_{points}", f"Borrow less: put in {points}% more of your own cash",
                "Use less acquisition debt to lift coverage and reduce repayment risk.",
                {"pct_self_funded": min(100, s["pct_self_funded"] * 100 + points)})
    if _meets(before, target):
        if s["pct_seller_note"] >= 10:
            add("more_cash", "Offer 10% more of the price in cash at close",
                "Improve the seller’s day-one certainty while keeping the screen clear.",
                {"pct_upfront_cash": s["pct_upfront_cash"] * 100 + 10,
                 "pct_seller_note": s["pct_seller_note"] * 100 - 10})

    def score(item):
        _, _, _, changes, after = item
        def gap(h):
            dscr_gap = max(0, target["min_dscr"] - (h["min_dscr"] or 0))
            irr_gap = max(0, target["irr_5y"] - (h["irr_5y"] or -1))
            price_gap = max(0, h["purchase_price"] - target["max_price"]) if target["max_price"] is not None else 0
            return dscr_gap + irr_gap + price_gap / max(abs(h["purchase_price"]), 1)
        verdict_gain = rank[after["verdict"]] - rank[before["verdict"]]
        negative_removed = sum(
            before.get("insights", {}).get(k) == "negative"
            and after.get("insights", {}).get(k) != "negative"
            for k in set(before.get("insights", {})) | set(after.get("insights", {}))
        )
        return (verdict_gain, negative_removed, gap(before) - gap(after))

    # A move has to earn its place: it improves the verdict, clears a red flag,
    # or closes a missed goal. The one exception is the seller-friendly move,
    # offered only when every goal is already met. Without this, a deal that
    # already clears the screen is told to cut the price three ways.
    candidates = [c for c in candidates
                  if c[0] == "more_cash" or any(v > 1e-9 for v in score(c))]

    # One idea per kind of move. Sizes are added smallest first, so among sizes
    # that reach the same verdict and clear the same flags, the smallest wins:
    # the least the buyer has to ask for.
    def family(key):
        return key.rstrip("0123456789").rstrip("_")

    best = {}
    for item in candidates:
        fam, tier = family(item[0]), score(item)[:2]
        if fam not in best or tier > score(best[fam])[:2]:
            best[fam] = item
    chosen = sorted(best.values(), key=score, reverse=True)
    return [{"key": key, "title": title, "why": why, "changes": changes,
             "before": before, "after": after,
             "verdict_before": before["verdict"], "verdict_after": after["verdict"]}
            for key, title, why, changes, after in chosen[:max(0, max_moves)]]


def max_price_meeting(inputs: dict, goals: dict | None = None, comps_df=None,
                      include_estimated=False) -> dict | None:
    base = deepcopy(inputs or {})
    target = _goals(goals)
    s = _state(base)
    cache = {}

    def evaluate(state):
        key = repr(sorted(state.items()))
        if key not in cache:
            cache[key] = headline(state, comps_df=comps_df,
                                  include_estimated=include_estimated)
        return cache[key]

    base_headline = evaluate(base)
    if base_headline["verdict"] == "INCOMPLETE":
        return None
    if target["max_price"] is None:
        target["max_price"] = base_headline["valuation"]["high"]
    high = max(0.0, s["purchase_price"], target["max_price"])
    # A zero purchase price has undefined equity IRR by design. Use a tiny
    # positive bid as the feasibility probe so a sound deal is not rejected
    # merely because the engine correctly returns None at exactly zero.
    low = 1.0
    low_state = dict(base, purchase_price=low)
    if not _meets(evaluate(low_state), target):
        return None
    for _ in range(16):
        mid = (low + high) / 2
        trial = dict(base, purchase_price=mid)
        trial_headline = evaluate(trial)
        if (_meets(trial_headline, target)
                and trial_headline["verdict"] != "RECONSIDER"):
            low = mid
        else:
            high = mid
    result = dict(base, purchase_price=low)
    result_headline = evaluate(result)
    if result_headline["verdict"] == "RECONSIDER":
        return None
    return {"price": low, "headline": result_headline, "goals": target}
