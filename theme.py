"""Light and dark palettes for everything the app styles itself.

Streamlit owns the theme: `.streamlit/config.toml` defines `[theme.light]` and
`[theme.dark]`, the viewer's system preference picks one, and the Settings menu
switches it. That keeps native widgets, menus and dialogs in step for free.

This module covers the rest: the app's own CSS and inline HTML. All of it
refers to the tokens below as var(--c-<token>), never to a raw hex value.

How the switch works, and why it is done this way: Streamlit changes theme in
the browser WITHOUT rerunning the script. Anything Python decides about the
mode is therefore stale until the next interaction, which is what produced the
half-light, half-dark screens of the earlier attempt. So Python decides nothing.
Each token is emitted once as `light-dark(<light>, <dark>)`, and the browser
resolves it from the `color-scheme` Streamlit sets on the app root. The switch
is instant and cannot disagree with Streamlit.

Charts follow the same rule: plotly_layout() in app.py sets no text, grid or
background colors (Streamlit's own Plotly theme supplies those reactively), and
CHART_COLORS below are mid-tones chosen to read on both backgrounds.
"""

from __future__ import annotations

try:
    import streamlit as st
except Exception:  # pragma: no cover - pure-Python consumers and tests
    st = None

# token: (dark, light)
_TOKENS = {
    # Surfaces
    "bg":            ("#0b0d12", "#f6f7f9"),
    "bg-sunken":     ("#0e1118", "#eef0f4"),
    "surface":       ("#12151c", "#ffffff"),
    "surface-2":     ("#1a1f2b", "#eef0f5"),
    # Lines
    "border":        ("#1c2230", "#e1e5ec"),
    "border-2":      ("#232938", "#d5dae3"),
    "border-strong": ("#2f3646", "#bcc3cf"),
    # Text, weakest to strongest
    "text-ghost":    ("#4d5566", "#9aa2b1"),
    "text-faint":    ("#6b7385", "#667085"),
    "text-muted":    ("#8b94a8", "#566072"),
    "text-muted-2":  ("#a0a8ba", "#4b5565"),
    "text-soft":     ("#c5cad6", "#364050"),
    "text":          ("#e5e9f0", "#1f2633"),
    "text-strong":   ("#ffffff", "#0b0d12"),
    # Accent (indigo). Light mode needs a deeper shade to hold contrast on white.
    "accent":        ("#7c8cff", "#4a57d6"),
    "accent-soft":   ("#95a3ff", "#3d4ac4"),
    "accent-softer": ("#b6c0ff", "#3440ad"),
    # Status. Same reasoning: the dark-mode pastels wash out on white.
    "positive":      ("#4ade80", "#13763a"),
    "caution":       ("#fbbf24", "#a54c08"),
    "negative":      ("#f87171", "#c02626"),
}

MODES = ("dark", "light")
DEFAULT_MODE = "dark"

# Dark hex -> token name, used once by the migration and by tests that guard
# against raw palette values creeping back into CSS.
HEX_TO_TOKEN = {dark.lower(): name for name, (dark, _light) in _TOKENS.items()}


def active_mode() -> str:
    """The theme Streamlit is rendering right now: "dark" or "light".

    Falls back to dark when Streamlit cannot say (first paint before the
    browser has reported, headless tests, bare imports).
    """
    if st is None:
        return DEFAULT_MODE
    try:
        mode = st.context.theme.type
    except Exception:
        return DEFAULT_MODE
    return mode if mode in MODES else DEFAULT_MODE


def color(token: str, mode: str | None = None) -> str:
    """Hex value of a token in the given (default: active) mode.

    Only for the old-browser fallback and tests. Do not use it to style live
    output: the value goes stale the moment the viewer switches theme.
    """
    dark, light = _TOKENS[token]
    return light if (mode or active_mode()) == "light" else dark


def css_vars() -> str:
    """CSS defining every token for both modes at once.

    Browsers without light-dark() (before early 2024) get fixed values for the
    mode Streamlit reported on this run, which is correct on load and catches
    up on the next interaction after a switch.
    """
    live = "".join(
        f"--c-{name}:light-dark({light},{dark});"
        for name, (dark, light) in _TOKENS.items()
    )
    mode = active_mode()
    fixed = "".join(f"--c-{name}:{color(name, mode)};" for name in _TOKENS)
    # Dialogs and popovers are mounted outside Streamlit's app root, so they do
    # not inherit its color-scheme and would always resolve to light. Opening
    # one reruns the script, so the mode reported here is current at exactly
    # the moment it matters. Inside the app root Streamlit's own value wins.
    return (
        ":root{color-scheme:" + mode + ";" + live + "}"
        "@supports not (color: light-dark(white, black)){:root{" + fixed + "}}"
    )


# Series colors for charts: accent, positive, caution, negative, then two
# extras. Mid-tones on purpose, so one set reads on light and dark alike and
# nothing needs recomputing when the theme changes.
CHART_COLORS = ["#6875f5", "#22a05a", "#e09f1f", "#e5534b", "#a855f7", "#1fa8c9"]
# Neutral for chart furniture (connectors, marker outlines) on either background.
CHART_NEUTRAL = "#8b94a8"
