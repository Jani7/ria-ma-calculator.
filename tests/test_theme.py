"""Guards for the light/dark palette (theme.py).

Run:  python tests/test_theme.py

What these protect:
  * one source of truth: no raw palette hex in the UI modules' CSS/HTML, and
    Streamlit's config agrees with the tokens for the surfaces it paints;
  * the switch stays browser-resolved (light-dark()), never Python-decided,
    which is what made the earlier attempt render half-light, half-dark;
  * text stays readable in both modes (WCAG contrast).
"""
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import theme  # noqa: E402

FAILS = []


def ok(label, cond, detail=""):
    print(f"  {'PASS' if cond else 'FAIL'}  {label}{(' - ' + detail) if detail and not cond else ''}")
    if not cond:
        FAILS.append(label)


def _lum(hex_color):
    rgb = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(fg, bg):
    a, b = sorted((_lum(fg), _lum(bg)), reverse=True)
    return (a + 0.05) / (b + 0.05)


print("tokens")
hex6 = re.compile(r"^#[0-9a-f]{6}$")
ok("every token has a valid hex for both modes",
   all(hex6.match(v) for pair in theme._TOKENS.values() for v in pair))
ok("dark values are unique (the hex->token map is lossless)",
   len(theme.HEX_TO_TOKEN) == len(theme._TOKENS))

print("css_vars")
css = theme.css_vars()
ok("every token is emitted as light-dark(light, dark)",
   all(f"--c-{n}:light-dark({light},{dark});" in css
       for n, (dark, light) in theme._TOKENS.items()))
ok("old browsers get a fixed-value fallback",
   "@supports not (color: light-dark(white, black))" in css)
ok("root color-scheme is set so dialogs outside the app root follow",
   ":root{color-scheme:dark;" in css or ":root{color-scheme:light;" in css)

print("no raw palette colors in UI modules")
hexre = re.compile(r"#[0-9a-fA-F]{6}\b")
for name in ("app.py", "insights.py", "memo_mode.py", "persistence.py", "comps_editor.py"):
    src = (ROOT / name).read_text(encoding="utf-8")
    stray = sorted({m.group(0).lower() for m in hexre.finditer(src)
                    if m.group(0).lower() in theme.HEX_TO_TOKEN})
    ok(f"{name} uses tokens, not palette hex", not stray, f"found {stray}")
app_src = (ROOT / "app.py").read_text(encoding="utf-8")
ok("app.py never styles live output from a Python-side mode",
   "theme.color(" not in app_src and "theme.active_mode(" not in app_src)

print("visible switch")
js = theme.switch_script("light", "?d=abc&ts=1")
ok("writes the choice under Streamlit's own storage key",
   "'stActiveTheme-' + window.location.pathname" in js and "'-v2'" in js
   and 'var choice = "Light";' in js)
ok("reloads with the caller's query so the deal survives",
   'u.search = "?d=abc&ts=1";' in js and "window.location.replace" in js)
ok("dark target stores Dark", 'var choice = "Dark";' in theme.switch_script("dark"))
ok("a hostile query cannot break out of the script",
   theme.switch_script("dark", "</script><b>").count("</script>") == 1)
try:
    theme.switch_script("sepia")
    ok("unknown mode is rejected", False)
except ValueError:
    ok("unknown mode is rejected", True)
ok("both pages render the toggle",
   'theme.render_toggle("theme_toggle_welcome")' in app_src
   and '"theme_toggle_calc"' in app_src)

print("Streamlit config agrees with the tokens")
cfg = tomllib.loads((ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8"))["theme"]
ok("no top-level base (so the system preference and Settings menu apply)",
   "base" not in cfg)
for mode in theme.MODES:
    section = cfg[mode]
    for key, token in (("backgroundColor", "bg"), ("textColor", "text"),
                       ("primaryColor", "accent"), ("secondaryBackgroundColor", "surface")):
        ok(f"[theme.{mode}] {key} == token {token}",
           section[key].lower() == theme.color(token, mode))

print("contrast (WCAG)")
for mode in theme.MODES:
    c = lambda t: theme.color(t, mode)  # noqa: E731
    for bg in ("bg", "surface", "bg-sunken"):
        for fg, floor in (("text-strong", 7.0), ("text", 7.0), ("text-soft", 4.5),
                          ("text-muted", 4.5), ("text-faint", 3.0),
                          ("accent", 4.5), ("positive", 4.5), ("caution", 4.5),
                          ("negative", 4.5)):
            r = contrast(c(fg), c(bg))
            ok(f"{mode}: {fg} on {bg} >= {floor}", r >= floor, f"{r:.2f}")
    # Primary buttons: page-background-colored text on the accent fill.
    r = contrast(c("bg"), c("accent"))
    ok(f"{mode}: primary button label on accent >= 4.5", r >= 4.5, f"{r:.2f}")

print()
if FAILS:
    print(f"{len(FAILS)} FAILURE(S)")
    sys.exit(1)
print("ALL THEME TESTS PASSED")
