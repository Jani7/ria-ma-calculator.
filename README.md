# RIA M&A Calculator

The RIA M&A Calculator is a buyer-side underwriting tool for Registered Investment Advisor acquisitions. It is intended for consulting and corporate-development teams that want a fast, transparent first pass on valuation, deal structure, financing, returns, and integration economics.

Live app: https://ria-ma-calc.streamlit.app/

## What you get

The calculator has five tabs:

- **Deal Summary** — valuation range, implied multiples, suggested structure, transaction comps, key return metrics, and the deal verdict/insights.
- **Financials** — a seven-year pro forma P&L, revenue and AUM roll-forward, EBITDA, debt service, seller-note payments, earnout payments, tax benefit, and net cash flow; it also includes loan amortization and DSCR.
- **Returns & Stress** — IRR sensitivity to revenue multiple and client attrition, plus breakeven sensitivity to growth and multiple and earnout/seller-economics analysis.
- **Integration** — a year-by-year synergy schedule for cost takeout, revenue uplift, capture cost, net synergy, cumulative synergy, and synergy NPV.
- **Deal Memo** — a five-page on-screen IC memo with valuation, structure, returns, risks, integration, and comps; download it as a PDF.

You can search the SEC bulk Form ADV data in the sidebar. After selecting a firm, a reconciliation dialog lets you apply AUM, client count, estimated revenue, and an AUM-growth proxy field by field. Share links encode the current deal inputs so another person can open the same scenario without signing in.

The app has a light and a dark theme. It follows your device setting, and the Light / Dark button at the top right of the page switches it.

The guided flow gives a quick first answer, explains what changed, and previews deterministic next moves from the existing engine.

## Two-minute quick start

1. Open the [live app](https://ria-ma-calc.streamlit.app/).
   To see a finished analysis first, click one of the **Load sample** buttons (a $500M tuck-in or a $1B platform deal).
2. Enter AUM, revenue, EBITDA, owner compensation, clients, recurring revenue, growth, and attrition in the sidebar, or search for a firm under **Auto-fill from SEC**.
3. Open **Deal Structure** and set price, upfront cash, seller note, earnout, rollover, and financing.
4. Review **Deal Summary** for the valuation range, comps context, verdict, and insights.
5. Use **Returns & Stress** and **Integration** to pressure-test the case, then open **Deal Memo** and download the PDF. Copy the share link below the calculator if you want to circulate the scenario.

## How the numbers are derived

The Python calculation engine builds debt and seller-note amortization schedules, a seven-year pro forma, earnout scenarios, DSCR, valuation bands, and sensitivity tables. EBOC adjusts EBITDA for owner compensation using an AUM-scaled replacement cost. IRR uses annual net cash flow plus an exit value based on EBITDA and a recurring-revenue-adjusted exit multiple, net of remaining loan and seller-note principal. The integration framework ramps cost takeout and revenue uplift and deducts capture cost.

These are underwriting estimates, not audited diligence. Revenue may be estimated as AUM × 0.75% when accepted from the ADV lookup; actual fee schedules and revenue mix can differ materially. The comps database contains 39 rows: 35 are flagged estimates and only four are confirmed from disclosed or arithmetically derivable deal terms. Estimated rows are excluded from benchmark bands by default and never feed the Deal Memo benchmark. The calculator is not investment, legal, tax, or accounting advice.

## Run locally

Requires Python 3.11 or newer.

```bash
pip install -r requirements.txt
streamlit run app.py
```

Run the tests from the repository root. Most suites are plain scripts that print PASS lines and exit non-zero on failure:

```bash
python tests/test_insights.py
python tests/test_irr_surfaces.py
python tests/test_engine_consistency.py
python tests/test_advisor.py
python tests/test_theme.py
python tests/test_memo.py
python tests/test_persistence.py
python tests/test_share_provenance.py
python tests/test_number_format.py
python tests/test_adv_source.py
python tests/test_app_render.py          # headless render of the whole app, about 90 seconds
python -m pytest tests/test_adv_validation.py -q
```

The ADV build and validation scripts can also be run locally; see [scripts/ci/README.md](scripts/ci/README.md) for the refresh workflow and commands.
