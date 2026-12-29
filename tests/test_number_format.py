"""Focused number-format checks. Run directly with Python from the repo root."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from advisor import diff_inputs
from number_format import format_dollar_full, format_number
from streamlit.testing.v1 import AppTest


APP = str(Path(__file__).resolve().parents[1] / "app.py")
FAILURES = []


def ok(label, condition, detail=""):
    if condition:
        print(f"PASS  {label}")
    else:
        FAILURES.append(label)
        print(f"FAIL  {label}: {detail}")


for raw in ("1000000", "1,000,000", "$1,000,000", " 1000000 "):
    ok(f"formats {raw!r}", format_number(raw) == "1,000,000")
ok("junk input does not raise", format_number("not a number", default=None) is None)
change = diff_inputs({"purchase_price": 420674}, {"purchase_price": 1000000})
ok("advisor dollar diff uses separators", change[0]["after"] == "$1,000,000")
ok("negative full dollar format", format_dollar_full(-420674) == "-$420,674")


def rendered_value(at, key):
    return next(widget.value for widget in at.text_input if widget.key == key)


sidebar_at = AppTest.from_file(APP, default_timeout=120)
sidebar_at.run()
sidebar_at.session_state["show_calculator"] = True
sidebar_at.run()
sidebar_at.sidebar.text_input(key="aum").set_value("1000000")
sidebar_at.run()
ok("sidebar currency input formats after one run",
   rendered_value(sidebar_at, "aum") == "1,000,000",
   rendered_value(sidebar_at, "aum"))

quick_at = AppTest.from_file(APP, default_timeout=120)
quick_at.run()
quick_at.session_state["show_calculator"] = True
quick_at.run()
quick_at.text_input(key="_quick_aum").set_value("1000000")
quick_at.run()
ok("quick-start AUM formats after one run",
   rendered_value(quick_at, "_quick_aum") == "1,000,000",
   rendered_value(quick_at, "_quick_aum"))

if FAILURES:
    print(f"FAILURES: {len(FAILURES)}")
    raise SystemExit(1)
print("ALL NUMBER-FORMAT TESTS PASSED")
