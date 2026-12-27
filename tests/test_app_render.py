"""Headless render smoke test for the integrated app.

Executes app.py in-process via streamlit.testing.v1.AppTest — catches the
class of runtime failures that AST checks and module imports can't see
(bad kwargs at render time, Streamlit API misuse, session-state key
collisions). Passes: welcome page, empty-state calculator, sample-deal load,
structure guard, calculator with scenario-1 firm data.

Run: python tests/test_app_render.py   (from ria_ma_calculator/)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[1] / "app.py")
FAILURES = []


def check(label, at):
    if at.exception:
        FAILURES.append((label, [str(e.value) for e in at.exception]))
        print(f"FAIL  {label}: {[str(e.value)[:200] for e in at.exception]}")
    else:
        print(f"PASS  {label}")


# Pass 1 — welcome page (default session state)
at = AppTest.from_file(APP, default_timeout=120)
at.run()
check("welcome page renders", at)

# Pass 2 — calculator, zero firm data (the empty state)
at.session_state["show_calculator"] = True
at.run()
check("calculator renders at zero inputs", at)
# The empty state shows ways to start, never a wall of $0 tiles: no tabs yet.
n_tabs = len(at.tabs)
print(f"      tabs found: {n_tabs} (expect 0 - empty state)")
if n_tabs != 0:
    FAILURES.append(("empty-state tab count", n_tabs))

# Pass 2b — one click on a sample deal lands on a full analysis
_sample_btn = [b for b in at.button if b.key == "empty_sample_tuck_in"]
if not _sample_btn:
    FAILURES.append(("sample-deal button missing", None))
else:
    _sample_btn[0].click()
    at.run()
    check("sample deal loads", at)
    if len(at.tabs) != 5:
        FAILURES.append(("sample-deal tab count", len(at.tabs)))
    if at.session_state["aum"] != "500,000,000":
        FAILURES.append(("sample-deal AUM", at.session_state["aum"]))
    print(f"      tabs found: {len(at.tabs)} (expect 5), AUM {at.session_state['aum']}")

    # Pass 2c — a structure that does not total 100% hides the results
    at.session_state["pct_earnout"] = 40
    at.run()
    check("structure guard renders", at)
    if len(at.tabs) != 0 or not any("not 100%" in e.value for e in at.error):
        FAILURES.append(("structure guard did not block", len(at.tabs)))
    print(f"      structure guard: tabs {len(at.tabs)} (expect 0), errors {len(at.error)}")
    at.session_state["pct_earnout"] = 20

# Pass 3 — calculator with scenario-1 firm data via session state
# (comma strings for currency/count keys — the widget contract)
for k, v in {
    "aum": "500,000,000", "revenue": "4,000,000", "ebitda": "1,600,000",
    "owner_comp": "500,000", "num_clients": "200",
    "purchase_price": "8,000,000",
}.items():
    at.session_state[k] = v
at.session_state["rev_growth_pct"] = 5.0
at.session_state["pct_recurring"] = 90
at.session_state["attrition_rate"] = 5.0
at.run()
check("calculator renders with scenario-1 data", at)
if len(at.tabs) != 5:
    FAILURES.append(("scenario-1 tab count", len(at.tabs)))

print()
if FAILURES:
    print(f"{len(FAILURES)} FAILURE(S)")
    sys.exit(1)
print("ALL RENDER SMOKE TESTS PASSED")
