"""
RIA M&A Calculator — Streamlit Application
Buyer-side economics for acquiring a Registered Investment Advisor.
"""

import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
import plotly.express as px
from calculations import (
    compute_eboc, implied_multiples, build_pro_forma,
    compute_irr_and_returns, build_loan_amortization,
    build_seller_note_amortization, compute_dscr,
    compute_valuation_band, auto_replacement_cost,
    suggest_deal_structure,
    compute_earnout_scenarios, compute_seller_total_proceeds,
    sensitivity_irr, sensitivity_breakeven,
    compute_synergy_schedule,
    lookup_comps_band,
)
import sec_lookup
import adv_source
import insights as ins
import advisor
from comps_editor import get_active_comps_df, render_comps_editor
from memo_mode import render_memo_tab, MEMO_CSS
import theme
import auth
import persistence
from number_format import parse_number, format_number, format_dollar_full
import html as _html
import tempfile
import threading
import urllib.parse
from pathlib import Path

# Where the runtime-downloaded parquet lives. /tmp on Streamlit Cloud is
# writable and persists for the container's lifetime (cold starts re-fetch).
_ADV_CACHE_PATH = Path(tempfile.gettempdir()) / "ria_adv_cache" / "adv_current.parquet"

# ETag of the bytes currently in _ADV_CACHE_PATH. Lets the periodic re-check be
# a conditional GET that costs a 304 instead of re-downloading ~700KB.
_ADV_ETAG_PATH = _ADV_CACHE_PATH.with_name("adv_current.etag")

# Local dev fallback — gitignored, populated by scripts/build_adv_data.py.
_ADV_LOCAL_PATH = Path(__file__).parent / "data" / "adv_current.parquet"

# How often a long-lived container re-checks the data repo. The refresh
# pipeline publishes monthly, so this only has to be frequent enough that
# nobody has to reboot the app to make a new snapshot visible — previously
# nothing short of a container cold start would do it. It also bounds how long
# a transient failure sticks: without a TTL, one network blip during the first
# lookup meant "SEC data unavailable" for the life of the container.
_ADV_RECHECK_TTL_SEC = 900

# Resolution, download, validation and install all live in adv_source so they
# can be tested headlessly — that path only ever executes in production, since
# local dev short-circuits to the on-disk parquet. app.py keeps just the caching.


def _adv_secrets() -> dict:
    """st.secrets as a plain dict, tolerating its total absence.

    Missing secrets (or no secrets file at all) is the normal local case and
    st.secrets raises rather than returning empty, so every read is guarded.
    """
    out = {}
    # Key list owned by adv_source, which is what consumes them — two copies
    # would drift the first time a secret is added on one side only.
    for key in adv_source.SECRET_KEYS:
        try:
            if key in st.secrets:
                out[key] = st.secrets[key]
        except Exception:
            break
    return out


@st.cache_resource(ttl=_ADV_RECHECK_TTL_SEC, show_spinner="Fetching SEC ADV data…")
def _resolve_adv() -> dict:
    """Cached ADV resolution. See adv_source.resolve for the resolution order
    and why the remote is consulted before the local cache."""
    return adv_source.resolve(
        local_path=_ADV_LOCAL_PATH,
        cache_path=_ADV_CACHE_PATH,
        etag_path=_ADV_ETAG_PATH,
        secrets=_adv_secrets(),
    )


def _adv_resolution_status() -> str:
    return _resolve_adv()["status"]


@st.cache_data(show_spinner=False)
def _load_adv_df_by_path(path_str: str, version: str):
    """Cached by path AND content version.

    Path alone was not enough: the refresh pipeline replaces the file at a
    fixed path, so a new snapshot with an unchanged path kept serving the
    previous dataframe for the life of the container. `version` is the
    remote ETag (or mtime+size for the local dev file)."""
    if not path_str:
        return sec_lookup.load_adv_data(None)
    return sec_lookup.load_adv_data(Path(path_str))


def _load_adv_df():
    _r = _resolve_adv()
    p = _r["path"]
    return _load_adv_df_by_path(str(p) if p else "", _r.get("version", ""))


def _adv_data_as_of(df) -> str:
    return adv_source.data_as_of(df)


def _fmt_data_as_of(iso_date: str) -> str:
    return adv_source.fmt_data_as_of(iso_date)


# Comps loading moved to comps_editor.get_active_comps_df() — mtime-keyed
# cache plus the user's session edits overlaid on the bundled CSV.

# -- Page config ---------------------------------------------------------------
st.set_page_config(page_title="RIA M&A Calculator", page_icon="📊", layout="wide")

# Light and dark themes. Streamlit owns the switch: .streamlit/config.toml
# defines [theme.light] and [theme.dark], the viewer's system preference picks
# one, and Settings in the top-right menu overrides it. Native widgets, menus
# and dialogs therefore always match.
#
# The CSS below never names a raw color. It refers to tokens (var(--c-...))
# defined in theme.py; theme.css_vars() emits both modes at once and the browser
# picks, so a switch is instant with no rerun. An earlier runtime toggle (removed May 2026) kept its own
# overrides that fought Streamlit's variables; do not reintroduce a second
# source of truth for the mode or the palette.
_THEME_CSS = """
<style>
    /* ---- Web fonts ----------------------------------------------------- */
    /* Inter for body + headings; IBM Plex Mono for digit-aligned inputs.
       display=swap so first paint uses system fallback rather than blocking. */
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500&display=swap');

    /* ---- Typography ---------------------------------------------------- */
    html, body, [class*="css"] {
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', system-ui, sans-serif;
        -webkit-font-smoothing: antialiased;
        font-feature-settings: "ss01", "cv11", "tnum", "lnum";
    }
    .stApp { background-color: var(--c-bg); color: var(--c-text); }

    /* ---- Hide Streamlit's own header chrome (cleaner first paint) ----- */
    header[data-testid="stHeader"] {
        background: transparent;
    }
    footer { visibility: hidden; }

    /* ---- Sidebar ------------------------------------------------------- */
    section[data-testid="stSidebar"] > div {
        background-color: var(--c-bg-sunken);
        border-right: 1px solid var(--c-border);
        padding-top: 12px;
    }
    section[data-testid="stSidebar"] hr {
        margin: 14px 0 12px 0;
        border-color: var(--c-border);
    }
    section[data-testid="stSidebar"] h3 {
        font-size: 0.72rem;
        font-weight: 600;
        letter-spacing: 0.08em;
        text-transform: uppercase;
        color: var(--c-text-muted);
        margin: 4px 0 10px 0;
    }
    section[data-testid="stSidebar"] label p {
        font-size: 0.82rem;
        color: var(--c-text-soft);
        margin-bottom: 4px;
    }
    section[data-testid="stSidebar"] [data-testid="stCaptionContainer"] p,
    section[data-testid="stSidebar"] .stCaption {
        font-size: 0.72rem;
        color: var(--c-text-faint);
        line-height: 1.45;
    }
    /* Tighter spacing between sidebar widgets so we can fit more density
       without it feeling crammed. */
    section[data-testid="stSidebar"] [data-testid="stVerticalBlock"] > div {
        gap: 0.45rem;
    }

    /* ---- Inputs (text, number, select) -------------------------------- */
    .stTextInput input,
    .stNumberInput input,
    div[data-baseweb="input"] input,
    div[data-baseweb="select"] > div {
        background-color: var(--c-surface) !important;
        border: 1px solid var(--c-border-2) !important;
        border-radius: 6px !important;
        color: var(--c-text) !important;
        transition: border-color 0.15s ease, box-shadow 0.15s ease;
    }
    .stTextInput input:focus,
    .stNumberInput input:focus,
    div[data-baseweb="input"]:focus-within,
    div[data-baseweb="select"] > div:focus-within {
        border-color: var(--c-accent) !important;
        box-shadow: 0 0 0 3px color-mix(in srgb, var(--c-accent) 15%, transparent) !important;
        outline: none !important;
    }
    section[data-testid="stSidebar"] .stTextInput input {
        font-family: 'IBM Plex Mono', ui-monospace, 'SF Mono', 'Consolas', 'Menlo', monospace;
        font-size: 0.88rem;
        font-feature-settings: "tnum", "zero";
    }
    /* Tooltip — constrain width so the help-icon popover doesn't overflow
       on narrow viewports / sidebar. */
    div[role="tooltip"] {
        max-width: 280px !important;
        white-space: normal !important;
        word-wrap: break-word !important;
        background: var(--c-surface-2) !important;
        border: 1px solid var(--c-border-strong) !important;
        color: var(--c-text) !important;
    }

    /* ---- Sliders ------------------------------------------------------- */
    /* Streamlit's slider track and thumb don't pick up the theme accent
       reliably across versions — pin them explicitly. */
    .stSlider [data-baseweb="slider"] [role="slider"] {
        background-color: var(--c-accent) !important;
        border-color: var(--c-accent) !important;
    }
    .stSlider [data-baseweb="slider"] > div > div > div {
        background-color: var(--c-accent) !important;
    }

    /* ---- Buttons ------------------------------------------------------- */
    .stButton > button {
        border-radius: 6px;
        font-weight: 500;
        font-size: 0.88rem;
        padding: 0.45rem 0.95rem;
        transition: all 0.15s ease;
        border: 1px solid var(--c-border-2);
        background-color: var(--c-surface);
        color: var(--c-text);
    }
    .stButton > button:hover {
        background-color: var(--c-surface-2);
        border-color: var(--c-border-strong);
        color: var(--c-text-strong);
    }
    .stButton > button[kind="primary"] {
        background-color: var(--c-accent);
        color: var(--c-bg);
        border: 1px solid var(--c-accent);
        font-weight: 600;
    }
    .stButton > button[kind="primary"]:hover {
        background-color: var(--c-accent-soft);
        border-color: var(--c-accent-soft);
        color: var(--c-bg);
        box-shadow: 0 4px 14px color-mix(in srgb, var(--c-accent) 30%, transparent);
    }
    .stDownloadButton > button {
        border-radius: 6px;
        background-color: var(--c-surface);
        border: 1px solid var(--c-border-strong);
        color: var(--c-text);
    }
    .stDownloadButton > button:hover {
        background-color: var(--c-surface-2);
        border-color: var(--c-accent);
        color: var(--c-text-strong);
    }

    /* ---- Tabs ---------------------------------------------------------- */
    .stTabs [data-baseweb="tab-list"] {
        gap: 4px;
        border-bottom: 1px solid var(--c-border);
        margin-bottom: 8px;
    }
    .stTabs [data-baseweb="tab"] {
        background-color: transparent;
        border-radius: 6px 6px 0 0;
        padding: 10px 16px;
        color: var(--c-text-muted);
        font-size: 0.88rem;
        font-weight: 500;
        border: 1px solid transparent;
        border-bottom: none;
        transition: color 0.15s ease, background-color 0.15s ease;
    }
    .stTabs [data-baseweb="tab"]:hover {
        color: var(--c-text);
        background-color: color-mix(in srgb, var(--c-accent) 6%, transparent);
    }
    .stTabs [aria-selected="true"] {
        background-color: var(--c-surface);
        color: var(--c-text-strong);
        border-color: var(--c-border);
        position: relative;
    }
    .stTabs [aria-selected="true"]::after {
        content: "";
        position: absolute;
        left: 12px;
        right: 12px;
        bottom: -1px;
        height: 2px;
        background: var(--c-accent);
        border-radius: 1px;
    }

    /* ---- Metric cards (the top of Deal Summary) ----------------------- */
    .metric-card {
        background: var(--c-surface);
        border: 1px solid var(--c-border);
        border-radius: 10px;
        padding: 14px 14px 16px 14px;
        margin: 0;
        min-height: 92px;
        display: flex;
        flex-direction: column;
        justify-content: space-between;
        transition: border-color 0.15s ease, transform 0.15s ease, box-shadow 0.15s ease;
    }
    .metric-card:hover {
        border-color: var(--c-border-strong);
        transform: translateY(-1px);
        box-shadow: 0 6px 16px rgba(0,0,0,0.25);
    }
    .metric-card h3 {
        color: var(--c-text-faint);
        font-size: 0.66rem;
        font-weight: 600;
        margin: 0 0 8px 0;
        text-transform: uppercase;
        letter-spacing: 0.08em;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
    }
    /* Guided flow: "your last change" strip and suggestion cards. */
    .wc-strip {
        background: var(--c-surface);
        border: 1px solid var(--c-border);
        border-left: 3px solid var(--c-accent);
        border-radius: 8px;
        padding: 12px 16px;
        margin: 4px 0 14px 0;
    }
    .wc-head {
        color: var(--c-text-faint);
        font-size: 0.66rem; font-weight: 600;
        text-transform: uppercase; letter-spacing: 0.08em;
        margin-bottom: 4px;
    }
    .wc-what { color: var(--c-text); font-size: 0.92rem; margin-bottom: 8px; }
    .wc-chips { display: flex; flex-wrap: wrap; gap: 6px 10px; }
    .wc-chips--stack { flex-direction: column; gap: 4px; margin: 8px 0 4px 0; }
    .wc-chip {
        color: var(--c-text-muted);
        font-size: 0.84rem;
        font-variant-numeric: tabular-nums lining-nums;
        background: var(--c-bg-sunken);
        border: 1px solid var(--c-border);
        border-radius: 6px;
        padding: 3px 9px;
    }
    .wc-chips--stack .wc-chip { background: none; border: none; padding: 0; }
    .wc-same { color: var(--c-text-faint); }
    .wc-move-title { color: var(--c-text-strong); font-weight: 600; font-size: 0.95rem; }
    .wc-move-why { color: var(--c-text-muted); font-size: 0.84rem; margin-top: 3px; }
    .wc-chips--stack .wc-chip { white-space: nowrap; }
    .wc-strip { margin-bottom: 0; }
    .st-key-advisor_undo button { white-space: nowrap; }
    /* Header action row (Home / Help / Light-Dark): compact, one line each. */
    .st-key-hdr_actions button, .st-key-welcome_actions button {
        padding: 0.3rem 0.7rem !important;
        min-height: 2.25rem !important;
        white-space: nowrap !important;
    }
    .st-key-hdr_actions button p, .st-key-welcome_actions button p {
        white-space: nowrap !important;
        font-size: 0.88rem !important;
    }
    .st-key-hdr_actions { flex-wrap: nowrap !important; }
    .metric-card h2 {
        color: var(--c-text-strong);
        font-size: 1.55rem;
        font-weight: 600;
        margin: 0;
        white-space: nowrap;
        letter-spacing: -0.015em;
        font-feature-settings: "tnum", "lnum", "zero";
        font-variant-numeric: tabular-nums lining-nums;
    }
    .metric-card .positive { color: var(--c-positive); }
    .metric-card .negative { color: var(--c-negative); }
    .metric-card .neutral  { color: var(--c-text-strong); }
    .metric-card .accent   { color: var(--c-accent-soft); }

    /* ---- Empty-state preview of the five tabs --------------------------- */
    .empty-preview {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
        gap: 12px;
        margin-bottom: 8px;
    }
    .empty-preview > div {
        background: var(--c-surface);
        border: 1px solid var(--c-border);
        border-radius: 10px;
        padding: 14px;
    }
    .empty-preview h4 {
        color: var(--c-text);
        font-size: 0.9rem;
        font-weight: 600;
        margin: 0 0 6px 0;
        padding: 0;
    }
    .empty-preview p {
        color: var(--c-text-muted);
        font-size: 0.82rem;
        line-height: 1.45;
        margin: 0;
    }

    /* ---- Section headers ---------------------------------------------- */
    .section-header {
        color: var(--c-text);
        margin: 28px 0 14px 0;
        font-size: 0.78rem;
        font-weight: 600;
        text-transform: uppercase;
        letter-spacing: 0.10em;
        display: flex;
        align-items: center;
        gap: 10px;
    }
    .section-header::before {
        content: "";
        width: 3px;
        height: 14px;
        background: var(--c-accent);
        border-radius: 2px;
    }

    /* ---- Streamlit alert callouts ------------------------------------- */
    div[data-testid="stAlert"] {
        background-color: var(--c-surface);
        border: 1px solid var(--c-border);
        border-radius: 8px;
        color: var(--c-text);
    }
    div[data-testid="stAlert"][data-baseweb="notification"]:has(svg[data-testid="stIconWarning"]),
    div[data-testid="stAlert"]:has([data-baseweb="icon"][data-testid="stIcon"]) {
        /* warning state uses a left accent — see narrower selector below */
    }
    /* Targeted warning, info, error tints — Streamlit doesn't expose a
       clean variant class, so we lean on the icon's title for matching. */
    div[data-testid="stAlertContentWarning"] { color: var(--c-text) !important; }
    div[data-testid="stAlertContentInfo"]    { color: var(--c-text) !important; }
    div[data-testid="stAlertContentSuccess"] { color: var(--c-text) !important; }
    div[data-testid="stAlertContentError"]   { color: var(--c-text) !important; }

    /* ---- DataFrames --------------------------------------------------- */
    .stDataFrame, [data-testid="stDataFrame"] {
        border: 1px solid var(--c-border);
        border-radius: 8px;
        overflow: hidden;
    }
    /* Tabular figures inside data tables — column digits stack consistently
       so the eye reads down a column instead of zig-zagging. */
    .stDataFrame [role="gridcell"],
    [data-testid="stDataFrame"] [role="gridcell"],
    .stDataFrame [role="grid"],
    [data-testid="stDataFrame"] [role="grid"] {
        font-feature-settings: "tnum", "lnum", "zero";
        font-variant-numeric: tabular-nums lining-nums;
    }

    /* ---- Dialogs (reconciliation modal) ------------------------------- */
    div[role="dialog"] {
        background-color: var(--c-surface) !important;
        border: 1px solid var(--c-border-2) !important;
        border-radius: 12px !important;
    }
    div[role="dialog"] h2,
    div[role="dialog"] [data-testid="stMarkdownContainer"] h2 {
        /* Long firm names overflow the default title — clamp to two lines
           with ellipsis, smaller font. */
        font-size: 1.1rem !important;
        font-weight: 600 !important;
        line-height: 1.35 !important;
        margin: 0 0 8px 0 !important;
        display: -webkit-box !important;
        -webkit-line-clamp: 2 !important;
        -webkit-box-orient: vertical !important;
        overflow: hidden !important;
        word-break: break-word !important;
    }

    /* ---- Radio rows inside the reconciliation dialog ------------------ */
    div[role="dialog"] .stRadio > div {
        background-color: var(--c-bg-sunken);
        border: 1px solid var(--c-border);
        border-radius: 6px;
        padding: 6px 10px;
    }
    div[role="dialog"] .stRadio label {
        font-size: 0.84rem;
    }

    /* ---- Site footer -------------------------------------------------- */
    .site-footer {
        border-top: 1px solid var(--c-border);
        margin: 56px auto 0 auto;
        padding: 22px 12px 32px 12px;
        text-align: center;
        color: var(--c-text-faint);
        font-size: 0.76rem;
        line-height: 1.6;
        max-width: 880px;
    }
    .site-footer a { color: var(--c-accent-soft); text-decoration: none; }
    .site-footer a:hover { color: var(--c-accent-softer); text-decoration: underline; }
    .site-footer .footer-meta {
        color: var(--c-text-ghost);
        margin-top: 10px;
        font-size: 0.72rem;
    }

    /* ---- Mega-RIA warning banner ------------------------------------- */
    .mega-banner {
        background: linear-gradient(180deg, color-mix(in srgb, var(--c-caution) 8%, transparent) 0%, color-mix(in srgb, var(--c-caution) 4%, transparent) 100%);
        border: 1px solid color-mix(in srgb, var(--c-caution) 35%, transparent);
        border-left: 3px solid var(--c-caution);
        border-radius: 8px;
        padding: 12px 16px;
        margin: 8px 0 16px 0;
        color: var(--c-text);
        font-size: 0.86rem;
        line-height: 1.55;
    }
    .mega-banner strong { color: var(--c-caution); }

    /* ---- Mobile / narrow viewport ------------------------------------ */
    @media (max-width: 640px) {
        .metric-card { min-height: 78px; padding: 10px; }
        .metric-card h2 { font-size: 1.2rem; }
        .section-header { font-size: 0.72rem; }
        .stTabs [data-baseweb="tab"] { padding: 8px 10px; font-size: 0.8rem; }
    }
</style>
"""

# Token values (both modes, resolved by the browser) come first; every rule
# below refers to them.
st.markdown(f"<style>{theme.css_vars()}</style>", unsafe_allow_html=True)
st.markdown(_THEME_CSS, unsafe_allow_html=True)
# Insight + memo component styles ship with their modules (single source of
# truth beside the code that emits the markup). One injection per rerun,
# never per render — spec implementation note 2.
st.markdown(f"<style>{ins.INSIGHT_CSS}{MEMO_CSS}</style>", unsafe_allow_html=True)


def render_site_footer():
    """Render the site footer. Single dark-theme styling lives in the
    .site-footer rule in the global stylesheet."""
    sec_url = (
        "https://www.sec.gov/data-research/sec-markets-data/"
        "information-about-registered-investment-advisers-exempt-reporting-advisers"
    )
    st.markdown(
        f"""
        <div class="site-footer">
            RIA M&amp;A Calculator &middot;
            Source: <a href="{sec_url}" target="_blank" rel="noopener">SEC Form ADV</a><br>
            All information is derived from publicly available SEC Form ADV filings and is
            provided for informational purposes only. Firm data and other metrics are
            inferred from filing records and are not guaranteed to be accurate or complete.
            Nothing on this site constitutes investment, legal, or professional advice and
            should not be used as the basis for any decision.
            <div class="footer-meta">
                Built by Dhruv Jani &middot; &copy; 2026 Dhruv Jani &middot;
                Site design, code, and original analysis protected by copyright.
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


# -- Session state -------------------------------------------------------------
if "show_calculator" not in st.session_state:
    st.session_state.show_calculator = False
if "sec_data" not in st.session_state:
    st.session_state.sec_data = None  # sec_lookup.FirmData or None
if "pending_reconcile" not in st.session_state:
    st.session_state.pending_reconcile = False
if "pending_apply" not in st.session_state:
    st.session_state.pending_apply = {}  # {widget_key: value}
if "sec_lookup_history" not in st.session_state:
    st.session_state.sec_lookup_history = []  # epoch seconds of past loads

# Above the revenue cap the 0.75% blended-fee proxy is too unreliable to offer,
# and the growth slider clamps the AUM-proxy figure. Both are needed to work
# out what a field WOULD hold if its SEC value were applied, so they sit up
# here with the provenance gate rather than down beside the dialog.
_REV_ESTIMATE_AUM_CAP = 10e9
_GROWTH_SLIDER_MAX = 30.0


def _parse_count(raw, default):
    """Read a currency/count widget's session value, a comma-formatted string."""
    return parse_number(raw, default)


# Provenance is recorded, not inferred. Each apply stores the CRD it came from
# and the exact value it put into each field; the gate then asks whether any of
# those values is STILL in its widget. Equality alone was not enough — it proves
# a number matches, not that it came from this firm. Look up A and apply it,
# then look up B and walk away: if B's client count happened to equal A's, the
# memo started naming B while carrying A's economics.
_SEC_PROV_CRD = "_sec_prov_crd"
_SEC_PROV_VALUES = "_sec_prov_values"


def _record_sec_applied(crd, values: dict) -> None:
    """Remember what an apply actually put into the widgets, and for whom."""
    if not values:
        return
    if st.session_state.get(_SEC_PROV_CRD) != crd:
        st.session_state[_SEC_PROV_CRD] = crd
        st.session_state[_SEC_PROV_VALUES] = {}
    st.session_state[_SEC_PROV_VALUES] = {
        **st.session_state.get(_SEC_PROV_VALUES, {}), **values}


def _clear_sec_applied() -> None:
    st.session_state.pop(_SEC_PROV_CRD, None)
    st.session_state.pop(_SEC_PROV_VALUES, None)


def _sec_is_applied() -> bool:
    """Whether the app may claim this deal's numbers came from SEC filings.

    The gate behind the green chip, the mega-firm banner and the memo's firm
    name. Four earlier versions of this question were each wrong in a way a
    reviewer had to find, so the reasoning is worth keeping:

      * "a firm was looked up" showed a firm over an empty deal;
      * "the dialog closed" showed a firm over the user's own numbers, because
        declining every row closes the dialog too;
      * a flag set at apply time outlived the value it described — editing the
        applied number away, or opening a shared ?d= link over the session,
        left a memo stamped with a firm whose numbers were gone;
      * comparing widgets against the firm's values proved equality rather than
        origin, so one coincidental match (a shared client count between two
        firms) misattributed the whole deal.

    So: recorded per CRD, re-checked against the widgets every render. A value
    that was never applied cannot match, and a value that has been overwritten
    stops matching. Matching a single field is enough — someone who auto-fills
    a firm and then tunes one assumption is still modelling that firm.
    """
    sec = st.session_state.get("sec_data")
    if sec is None:
        return False
    if st.session_state.get(_SEC_PROV_CRD) != getattr(sec, "crd", None):
        return False  # what we applied belongs to a different firm
    for key, applied in (st.session_state.get(_SEC_PROV_VALUES) or {}).items():
        current = st.session_state.get(key)
        if current is None:
            continue
        if isinstance(applied, float):
            try:
                if abs(float(current) - applied) < 1e-9:
                    return True
            except (TypeError, ValueError):
                continue
        elif _parse_count(current, None) == applied:
            return True
    return False


# Per-session rate limit for SEC lookups. The bulk Form ADV data is itself
# public (we just preprocess it), so this isn't about gating access — it's
# about making automated harvesting of the live UI uneconomical. A human
# evaluating M&A targets won't bump up against 25/30min.
SEC_LOOKUP_LIMIT = 25
SEC_LOOKUP_WINDOW_SEC = 30 * 60

# Module-level IP -> [epoch seconds] history, guarded by a lock so concurrent
# Streamlit script reruns (separate threads in the same process) don't race.
# Used in addition to the per-session history so a single client can't open
# multiple tabs/sessions to bypass the cap.
_IP_LOOKUP_HISTORY: dict[str, list[float]] = {}
_IP_LOOKUP_LOCK = threading.Lock()


def _client_ip() -> "str | None":
    """Best-effort client IP from the X-Forwarded-For header.

    Streamlit ≥1.31 exposes request headers via st.context.headers. Returns
    None if the header is missing or the runtime doesn't support it — callers
    should then fall back to session-only quota."""
    try:
        headers = st.context.headers  # type: ignore[attr-defined]
    except Exception:
        return None
    if not headers:
        return None
    xff = headers.get("X-Forwarded-For") or headers.get("x-forwarded-for")
    if not xff:
        return None
    first = xff.split(",", 1)[0].strip()
    return first or None


def _ip_quota(ip: str) -> tuple[int, int]:
    """Returns (remaining_for_ip, seconds_until_oldest_expires) for the given IP.

    Prunes the history list in place under the module lock."""
    import time
    now = time.time()
    with _IP_LOOKUP_LOCK:
        hist = [t for t in _IP_LOOKUP_HISTORY.get(ip, []) if now - t < SEC_LOOKUP_WINDOW_SEC]
        _IP_LOOKUP_HISTORY[ip] = hist
        used = len(hist)
        remaining = max(0, SEC_LOOKUP_LIMIT - used)
        wait = 0
        if used >= SEC_LOOKUP_LIMIT:
            wait = int(SEC_LOOKUP_WINDOW_SEC - (now - min(hist)))
    return remaining, wait


def _sec_lookup_quota() -> tuple[bool, int, int]:
    """Returns (allowed, remaining, seconds_until_oldest_expires).

    Combined check: the binding quota is the lower of the session-keyed and
    (when available) the IP-keyed counters. If X-Forwarded-For is absent we
    fall through to session-only — this avoids accidentally permitting more
    than the cap on dev/local runs that lack a proxy header."""
    import time
    now = time.time()
    st.session_state.sec_lookup_history = [
        t for t in st.session_state.sec_lookup_history
        if now - t < SEC_LOOKUP_WINDOW_SEC
    ]
    used = len(st.session_state.sec_lookup_history)
    sess_remaining = max(0, SEC_LOOKUP_LIMIT - used)
    sess_wait = 0
    if used >= SEC_LOOKUP_LIMIT:
        sess_wait = int(SEC_LOOKUP_WINDOW_SEC - (now - min(st.session_state.sec_lookup_history)))

    ip = _client_ip()
    if ip is None:
        return sess_remaining > 0, sess_remaining, sess_wait

    ip_remaining, ip_wait = _ip_quota(ip)
    # Binding constraint is whichever is tighter.
    remaining = min(sess_remaining, ip_remaining)
    wait = max(sess_wait, ip_wait) if remaining == 0 else 0
    return remaining > 0, remaining, wait


def _record_sec_lookup():
    import time
    now = time.time()
    st.session_state.sec_lookup_history.append(now)
    ip = _client_ip()
    if ip is not None:
        with _IP_LOOKUP_LOCK:
            _IP_LOOKUP_HISTORY.setdefault(ip, []).append(now)


def _queue_apply(widget_key: str, value):
    """Stage a value to be written into a widget's session_state on the next
    rerun. We do this in a queue rather than writing directly because Streamlit
    forbids mutating a widget's session_state value after the widget has rendered."""
    st.session_state.pending_apply[widget_key] = value


def _apply_pending():
    """Flush queued values into widget session_state. Call BEFORE rendering
    the affected widgets."""
    for key, value in list(st.session_state.pending_apply.items()):
        st.session_state[key] = value
    st.session_state.pending_apply.clear()


# -- Sample deals ---------------------------------------------------------------
# A first-time visitor should see a finished analysis within one click, not a
# form. Each sample is a full deal-state dict (same shape as a share link), so
# it loads through persistence.restore_deal_state and inherits its clamping.
# Both carry every structure key so switching samples never leaves a stale
# term behind from the previous one.
# Settings both samples reset to their app defaults. restore_deal_state only
# writes the keys it is given, so anything left out would carry over from
# whatever deal was on screen before (a balloon loan, a tax rate, a manual
# integration override) and quietly change the sample's numbers.
_SAMPLE_COMMON = {
    "loan_io": 0, "loan_balloon": False, "tax_rate": 0,
    "manual_integration": False, "additional_staff": 0, "show_combined": False,
    "int_cost_takeout_pct": 0.14, "int_revenue_uplift_pct": 0.07,
    "int_capture_multiple": 1.25,
    "int_buyer_compliance": True, "int_buyer_tech": True,
    "int_buyer_backoffice": True, "int_buyer_planning": False,
}

SAMPLE_DEALS = {
    "tuck_in": {
        "label": "$500M tuck-in",
        "blurb": "Mature, relationship-driven practice. Heavier note and "
                 "earnout to protect against client attrition.",
        "state": {
            "aum": 500_000_000, "revenue": 4_000_000, "ebitda": 1_400_000,
            "owner_comp": 500_000, "num_clients": 150,
            "rev_growth_pct": 4.0, "pct_recurring": 90, "attrition_rate": 7.0,
            "price_method": "Enter Price", "purchase_price": 8_000_000,
            "pct_upfront_cash": 50, "pct_seller_note": 25,
            "pct_earnout": 20, "pct_equity_rollover": 5,
            "note_rate": 5.0, "note_term": 5, "note_standstill": 1, "note_io": True,
            "earnout_period": 3, "earnout_metric": "Revenue Retention",
            "earnout_floor": 0, "earnout_cap": 125, "earnout_cliff": False,
            "pct_self_funded": 40, "loan_rate": 7.0, "loan_term": 5,
            "consulting_fee": 150_000, "consult_yrs": 2,
            "noncompete": 100_000, "nc_yrs": 3,
            "int_expense_base": 2_600_000,  # revenue less EBITDA
        },
    },
    "platform": {
        "label": "$1B platform deal",
        "blurb": "Well-run firm with an institutional book and a departing "
                 "founder. Mostly cash, moderate leverage.",
        "state": {
            "aum": 1_000_000_000, "revenue": 7_500_000, "ebitda": 3_000_000,
            "owner_comp": 750_000, "num_clients": 350,
            "rev_growth_pct": 6.0, "pct_recurring": 95, "attrition_rate": 4.0,
            "price_method": "Enter Price", "purchase_price": 18_000_000,
            "pct_upfront_cash": 60, "pct_seller_note": 20,
            "pct_earnout": 15, "pct_equity_rollover": 5,
            "note_rate": 5.0, "note_term": 5, "note_standstill": 0, "note_io": True,
            "earnout_period": 3, "earnout_metric": "Revenue Retention",
            "earnout_floor": 0, "earnout_cap": 125, "earnout_cliff": False,
            "pct_self_funded": 50, "loan_rate": 6.5, "loan_term": 7,
            "consulting_fee": 150_000, "consult_yrs": 2,
            "noncompete": 100_000, "nc_yrs": 3,
            "int_expense_base": 4_500_000,  # revenue less EBITDA
        },
    },
}


def _load_sample_deal(sample_key: str) -> None:
    """Replace the current deal with a sample and land on the calculator.

    A sample is nobody's SEC filing, so any firm provenance from an earlier
    lookup is retired first; otherwise the memo would stamp a real firm's name
    on illustrative numbers.
    """
    st.session_state.sec_data = None
    st.session_state.pending_reconcile = False
    st.session_state.last_loaded_crd = None
    _clear_sec_applied()
    st.session_state["_advisor_reset_snapshot"] = True
    _queue_apply("sec_search", "")
    persistence.restore_deal_state(
        {**_SAMPLE_COMMON, **SAMPLE_DEALS[sample_key]["state"]}, _queue_apply)
    st.session_state.show_calculator = True
    st.session_state["_scroll_top"] = True
    st.rerun()


def _render_sample_deal_buttons(key_prefix: str) -> None:
    """Two side-by-side sample-deal buttons with a one-line description each."""
    _cols = st.columns(len(SAMPLE_DEALS))
    for _col, (_skey, _sample) in zip(_cols, SAMPLE_DEALS.items()):
        with _col:
            if st.button(f"Load sample: {_sample['label']}",
                         key=f"{key_prefix}_{_skey}", use_container_width=True):
                _load_sample_deal(_skey)
            st.caption(_sample["blurb"])


def plotly_layout() -> dict:
    """Plotly layout kwargs shared by every chart.

    Deliberately sets no text, grid or plot-background colors: Streamlit's
    Plotly theme supplies those in the browser and re-applies them the instant
    the viewer switches between light and dark. Anything hard-coded here would
    stay behind in the old mode until the next rerun.
    """
    # NB: callers pass their own `title=...` kwarg via update_layout, so we
    # must NOT include `title` here (would collide with multiple kwargs).
    return dict(
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(size=12, family="-apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif"),
        margin=dict(l=40, r=40, t=50, b=40),
        legend=dict(bgcolor="rgba(0,0,0,0)"),
    )

# Indigo / green / amber / red / violet / cyan, in step with the accent and
# status tokens. See theme.CHART_COLORS for why these are mode-independent.
COLORS = theme.CHART_COLORS


# -- Helpers -------------------------------------------------------------------
def fmt_dollar(val):
    # Sign goes outside the currency symbol: "-$200K", never "$-200K".
    sign = "-" if val < 0 else ""
    mag = abs(val)
    if mag >= 1e9:
        return f"{sign}${mag/1e9:,.1f}B"
    if mag >= 1e6:
        return f"{sign}${mag/1e6:,.1f}M"
    if mag >= 1e3:
        return f"{sign}${mag/1e3:,.0f}K"
    return f"{sign}${mag:,.0f}"


def fmt_dollar_full(val):
    """Whole dollars with separators for tables: "-$420,674", never "$-420,674"."""
    return format_dollar_full(val)


def fmt_pct(val):
    return f"{val*100:.1f}%"


def metric_card(label, value, css_class="neutral"):
    return f"""
    <div class="metric-card">
        <h3>{label}</h3>
        <h2 class="{css_class}">{value}</h2>
    </div>
    """


def render_welcome_page():
    """Render the welcome/landing page with the sidebar hidden."""
    with st.container(horizontal=True, horizontal_alignment="right", key="welcome_actions"):
        theme.render_toggle("theme_toggle_welcome", stretch=False)
    st.markdown("""
    <style>
        @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
        html, body, .stApp {
            font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', system-ui, sans-serif;
            -webkit-font-smoothing: antialiased;
            font-feature-settings: "ss01", "cv11";
        }
        [data-testid="stSidebar"] { display: none; }
        [data-testid="stSidebarCollapsedControl"] { display: none; }
        .block-container { padding-top: 3.5rem !important; }

        .welcome-container {
            max-width: 940px;
            margin: 0 auto;
            padding: 8px 20px 40px 20px;
        }
        .welcome-eyebrow {
            display: inline-flex;
            align-items: center;
            gap: 8px;
            padding: 5px 12px;
            background: color-mix(in srgb, var(--c-accent) 10%, transparent);
            border: 1px solid color-mix(in srgb, var(--c-accent) 30%, transparent);
            border-radius: 999px;
            color: var(--c-accent-soft);
            font-size: 0.72rem;
            font-weight: 600;
            letter-spacing: 0.08em;
            text-transform: uppercase;
            margin-bottom: 20px;
        }
        .welcome-eyebrow .dot {
            width: 6px; height: 6px; border-radius: 50%;
            background: var(--c-accent); box-shadow: 0 0 0 3px color-mix(in srgb, var(--c-accent) 20%, transparent);
        }
        .welcome-header {
            text-align: center;
            margin-bottom: 56px;
        }
        .welcome-header h1 {
            color: var(--c-text-strong);
            font-size: 3.2rem;
            font-weight: 700;
            letter-spacing: -0.03em;
            margin: 0 0 16px 0;
            line-height: 1.05;
            background: linear-gradient(180deg, var(--c-text-strong) 0%, var(--c-text-soft) 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            background-clip: text;
        }
        @media (max-width: 640px) {
            .welcome-header h1 { font-size: 2.2rem; }
        }
        .welcome-header .subtitle {
            color: var(--c-text-muted);
            font-size: 1.08rem;
            font-weight: 400;
            line-height: 1.6;
            max-width: 580px;
            margin: 0 auto;
        }
        .welcome-header .subtitle strong { color: var(--c-text); font-weight: 500; }

        .feature-grid {
            display: grid;
            grid-template-columns: repeat(3, 1fr);
            gap: 14px;
            margin-bottom: 48px;
        }
        @media (max-width: 768px) {
            .feature-grid { grid-template-columns: repeat(2, 1fr); }
        }
        @media (max-width: 480px) {
            .feature-grid { grid-template-columns: 1fr; }
        }
        @keyframes cardFadeUp {
            from { opacity: 0; transform: translateY(12px); }
            to   { opacity: 1; transform: translateY(0); }
        }
        .feature-card {
            background: var(--c-surface);
            border: 1px solid var(--c-border);
            border-radius: 10px;
            padding: 20px 18px;
            transition: transform 0.20s ease, border-color 0.20s ease, box-shadow 0.20s ease;
            animation: cardFadeUp 0.45s ease both;
        }
        .feature-card:nth-child(1) { animation-delay: 0.02s; }
        .feature-card:nth-child(2) { animation-delay: 0.06s; }
        .feature-card:nth-child(3) { animation-delay: 0.10s; }
        .feature-card:nth-child(4) { animation-delay: 0.14s; }
        .feature-card:nth-child(5) { animation-delay: 0.18s; }
        .feature-card:nth-child(6) { animation-delay: 0.22s; }
        .feature-card:hover {
            transform: translateY(-2px);
            border-color: var(--c-border-strong);
            box-shadow: 0 10px 26px rgba(0,0,0,0.30);
        }
        .feature-icon {
            width: 30px;
            height: 30px;
            border-radius: 6px;
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 0.88rem;
            margin-bottom: 14px;
            background: color-mix(in srgb, var(--c-accent) 10%, transparent);
            color: var(--c-accent-soft);
        }
        .feature-card h3 {
            color: var(--c-text-strong);
            font-size: 0.92rem;
            font-weight: 600;
            margin: 0 0 6px 0;
        }
        .feature-card p {
            color: var(--c-text-muted);
            font-size: 0.82rem;
            line-height: 1.55;
            margin: 0;
        }

        .how-it-works {
            margin: 0 0 44px 0;
        }
        .how-it-works .eyebrow {
            text-align: center;
            color: var(--c-text-faint);
            font-size: 0.72rem;
            font-weight: 600;
            letter-spacing: 0.10em;
            text-transform: uppercase;
            margin-bottom: 18px;
        }
        .how-grid {
            display: grid;
            grid-template-columns: repeat(4, 1fr);
            gap: 14px;
        }
        @media (max-width: 768px) {
            .how-grid { grid-template-columns: repeat(2, 1fr); }
        }
        @media (max-width: 480px) {
            .how-grid { grid-template-columns: 1fr; }
        }
        .how-step {
            background: var(--c-bg-sunken);
            border: 1px solid var(--c-border);
            border-radius: 8px;
            padding: 16px 16px 18px 16px;
        }
        .how-step .num {
            display: inline-flex;
            width: 22px; height: 22px;
            background: color-mix(in srgb, var(--c-accent) 12%, transparent);
            color: var(--c-accent-soft);
            border: 1px solid color-mix(in srgb, var(--c-accent) 30%, transparent);
            border-radius: 50%;
            align-items: center;
            justify-content: center;
            font-size: 0.72rem;
            font-weight: 600;
            margin-bottom: 10px;
        }
        .how-step h4 {
            color: var(--c-text-strong);
            font-size: 0.88rem;
            font-weight: 600;
            margin: 0 0 6px 0;
        }
        .how-step p {
            color: var(--c-text-muted);
            font-size: 0.80rem;
            line-height: 1.55;
            margin: 0;
        }

        .cta-row {
            display: flex;
            justify-content: center;
            gap: 12px;
            margin-bottom: 28px;
        }
        .cta-hint {
            text-align: center;
            color: var(--c-text-faint);
            font-size: 0.78rem;
            margin-bottom: 32px;
        }
        .cta-hint kbd {
            background: var(--c-surface);
            border: 1px solid var(--c-border-2);
            border-radius: 4px;
            padding: 1px 6px;
            font-size: 0.72rem;
            color: var(--c-text-soft);
            font-family: 'SF Mono', 'Consolas', monospace;
        }
    </style>
    """, unsafe_allow_html=True)

    st.markdown("""
    <div class="welcome-container">
        <div class="welcome-header">
            <div class="welcome-eyebrow"><span class="dot"></span>RIA M&amp;A Toolkit</div>
            <h1>Model the deal before<br>you make the offer.</h1>
            <p class="subtitle">
                Buyer-side acquisition economics for Registered Investment Advisors.
                Structure consideration, stress-test returns, and pressure-check financing &mdash;
                with live SEC Form ADV auto-fill for <strong>~16K registered firms</strong>.
            </p>
        </div>
        <div class="feature-grid">
            <div class="feature-card">
                <div class="feature-icon">&#9670;</div>
                <h3>Deal Structuring</h3>
                <p>Upfront cash, seller notes, earnouts, and equity rollover splits</p>
            </div>
            <div class="feature-card">
                <div class="feature-icon">&#9638;</div>
                <h3>Pro Forma P&amp;L</h3>
                <p>5-year forecast with growth, attrition, and cost synergies</p>
            </div>
            <div class="feature-card">
                <div class="feature-icon">&#9686;</div>
                <h3>Return Metrics</h3>
                <p>IRR, cash-on-cash, breakeven year, and DSCR by year</p>
            </div>
            <div class="feature-card">
                <div class="feature-icon">&#9649;</div>
                <h3>Sensitivity Tables</h3>
                <p>Two-way heatmaps across multiple, growth, and attrition</p>
            </div>
            <div class="feature-card">
                <div class="feature-icon">&#9655;</div>
                <h3>Earnout Modeling</h3>
                <p>Floor, cap, cliff vesting, and revenue/AUM/client metrics</p>
            </div>
            <div class="feature-card">
                <div class="feature-icon">&#9744;</div>
                <h3>Debt Analysis</h3>
                <p>Amortization with I/O periods, balloons, and standstill terms</p>
            </div>
        </div>
        <div class="how-it-works">
            <div class="eyebrow">How it works &mdash; 60 seconds</div>
            <div class="how-grid">
                <div class="how-step">
                    <div class="num">1</div>
                    <h4>Find the firm</h4>
                    <p>Search by name in the sidebar &mdash; SEC Form ADV auto-fills AUM, client count, and an estimated fee-based revenue.</p>
                </div>
                <div class="how-step">
                    <div class="num">2</div>
                    <h4>Shape the deal</h4>
                    <p>Set purchase price, then split it across upfront cash, seller note, earnout, and equity rollover. Suggested splits are one click away on Deal Summary.</p>
                </div>
                <div class="how-step">
                    <div class="num">3</div>
                    <h4>Stress-test it</h4>
                    <p>Everything recalculates live. Returns &amp; Stress tab shows where the deal breaks under different attrition, growth, and multiple assumptions.</p>
                </div>
                <div class="how-step">
                    <div class="num">4</div>
                    <h4>Export the memo</h4>
                    <p>Open the Deal Memo tab for a committee-ready summary you can download as a PDF, or copy a share link that opens this exact deal.</p>
                </div>
            </div>
        </div>
    </div>
    """, unsafe_allow_html=True)

    _l, col_btn, _r = st.columns([1, 1, 1])
    with col_btn:
        if st.button("Open the calculator  →", type="primary", use_container_width=True):
            st.session_state.show_calculator = True
            st.session_state["_scroll_top"] = True
            st.rerun()
    st.markdown(
        '<div class="cta-hint" style="margin-bottom: 10px;">'
        'Or see a finished analysis first:</div>',
        unsafe_allow_html=True,
    )
    _l2, _samples_col, _r2 = st.columns([1, 2, 1])
    with _samples_col:
        _render_sample_deal_buttons("welcome_sample")

    # "Inputs are session-only" stopped being true the moment save/share
    # shipped. The honest version still leads with the same promise (no
    # sign-up to use it) without claiming nothing is ever stored.
    st.markdown(
        '<div class="cta-hint">Free, no sign-up required. Nothing is stored '
        'unless you save or share a deal. '
        'Free SEC ADV lookups for ~16K registered RIAs.</div>',
        unsafe_allow_html=True,
    )

    render_site_footer()


def render_instructions_tab():
    """Render the instructions/help tab with navigation guide and scenarios."""
    st.markdown("""
    <style>
        .guide-card {
            background: var(--c-surface);
            border: 1px solid var(--c-border);
            border-radius: 10px;
            padding: 22px 24px;
            margin-bottom: 14px;
        }
        .guide-card h3 {
            color: var(--c-text-strong);
            font-size: 0.98rem;
            font-weight: 600;
            margin-bottom: 14px;
            padding-bottom: 10px;
            border-bottom: 1px solid var(--c-border);
        }
        .guide-card p, .guide-card li {
            color: var(--c-text-muted-2);
            font-size: 0.86rem;
            line-height: 1.65;
        }
        .guide-card strong { color: var(--c-text); }
        .guide-card code {
            background: var(--c-bg);
            color: var(--c-accent-soft);
            padding: 2px 6px;
            border-radius: 4px;
            font-size: 0.8rem;
            border: 1px solid var(--c-border);
        }
        .step-row {
            display: flex;
            align-items: flex-start;
            gap: 14px;
            margin-bottom: 14px;
        }
        .step-num {
            flex-shrink: 0;
            width: 26px;
            height: 26px;
            background: color-mix(in srgb, var(--c-accent) 15%, transparent);
            color: var(--c-accent-soft);
            border: 1px solid color-mix(in srgb, var(--c-accent) 35%, transparent);
            border-radius: 50%;
            display: flex;
            align-items: center;
            justify-content: center;
            font-weight: 600;
            font-size: 0.78rem;
            margin-top: 1px;
        }
        .step-content { flex: 1; }
        .step-content strong { color: var(--c-text); }
        .step-content p {
            color: var(--c-text-muted-2);
            font-size: 0.86rem;
            line-height: 1.6;
            margin: 0;
        }
        .scenario-box {
            background: var(--c-surface);
            border: 1px solid var(--c-border);
            border-radius: 10px;
            padding: 22px 24px;
            margin-bottom: 14px;
        }
        .scenario-box h4 {
            font-size: 0.95rem;
            font-weight: 600;
            margin-bottom: 16px;
        }
        .scenario-blue h4 { color: var(--c-accent-soft); border-left: 3px solid var(--c-accent); padding-left: 12px; }
        .scenario-green h4 { color: var(--c-positive); border-left: 3px solid var(--c-positive); padding-left: 12px; }
        .scenario-box table {
            width: 100%;
            border-collapse: collapse;
            margin-bottom: 14px;
        }
        .scenario-box th {
            text-align: left;
            color: var(--c-text-faint);
            font-size: 0.70rem;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.06em;
            padding: 6px 10px;
            border-bottom: 1px solid var(--c-border);
        }
        .scenario-box td {
            color: var(--c-text);
            font-size: 0.84rem;
            padding: 7px 10px;
            border-bottom: 1px solid var(--c-border);
        }
        .scenario-box .note {
            color: var(--c-text-muted);
            font-size: 0.80rem;
            font-style: italic;
            line-height: 1.65;
            margin-top: 8px;
        }
        .nav-grid {
            display: grid;
            grid-template-columns: repeat(2, 1fr);
            gap: 10px;
            margin-top: 8px;
        }
        @media (max-width: 768px) {
            .nav-grid { grid-template-columns: 1fr; }
        }
        .nav-item {
            background: var(--c-bg-sunken);
            border: 1px solid var(--c-border);
            border-radius: 6px;
            padding: 12px 14px;
        }
        .nav-item strong {
            color: var(--c-text-strong);
            font-size: 0.85rem;
            display: block;
            margin-bottom: 4px;
        }
        .nav-item span {
            color: var(--c-text-muted);
            font-size: 0.78rem;
            line-height: 1.55;
        }
    </style>
    """, unsafe_allow_html=True)

    st.markdown('<div class="section-header">Getting Started</div>', unsafe_allow_html=True)

    st.markdown("""
    <div class="guide-card">
        <h3>How to Navigate the Calculator</h3>
        <div class="step-row">
            <div class="step-num">1</div>
            <div class="step-content">
                <p><strong>Sidebar (left panel)</strong> is where all inputs live. Start with
                <strong>Target Firm</strong> at the top &mdash; enter the AUM, revenue, EBITDA,
                and owner comp of the RIA you&rsquo;re evaluating. Scroll down through
                Deal Terms, Financing, and other sections.</p>
            </div>
        </div>
        <div class="step-row">
            <div class="step-num">2</div>
            <div class="step-content">
                <p><strong>Deal Terms</strong> controls structure. You can either enter
                a purchase price directly or pick a revenue multiple and let the calculator
                derive the price. Then allocate the consideration: upfront cash, seller note,
                earnout, and equity rollover should add up to 100%.</p>
            </div>
        </div>
        <div class="step-row">
            <div class="step-num">3</div>
            <div class="step-content">
                <p><strong>Everything updates live.</strong> As you change any input in the sidebar,
                the analysis tabs on the right recalculate instantly. There&rsquo;s no
                submit button &mdash; just adjust the inputs and watch the outputs change.</p>
            </div>
        </div>
        <div class="step-row">
            <div class="step-num">4</div>
            <div class="step-content">
                <p><strong>Work through the tabs left to right, then open Deal Memo.</strong>
                Start with Deal Summary for the headline numbers, use Financials and
                Returns &amp; Stress to pressure-test them, then open Deal Memo for a
                five-page write-up you can download as a PDF and forward.</p>
            </div>
        </div>
    </div>
    """, unsafe_allow_html=True)

    st.markdown("""
    <div class="guide-card">
        <h3>What Each Tab Shows You</h3>
        <div class="nav-grid">
            <div class="nav-item">
                <strong>Deal Summary</strong>
                <span>Purchase price multiples (revenue, AUM, EBOC), deal structure
                waterfall chart, IRR, cash-on-cash, breakeven year, DSCR</span>
            </div>
            <div class="nav-item">
                <strong>Financials</strong>
                <span>5-year P&amp;L with revenue, expenses, debt service and net cash flow,
                then the loan amortization, principal-vs-interest split, and DSCR by year
                against the 1.25x lender threshold.</span>
            </div>
            <div class="nav-item">
                <strong>Returns &amp; Stress</strong>
                <span>Two heatmaps (IRR by multiple vs. attrition; breakeven by growth vs.
                multiple) to find where the deal breaks, plus earnout payouts under three
                scenarios and the seller-proceeds timeline.</span>
            </div>
            <div class="nav-item">
                <strong>Integration</strong>
                <span>Year-by-year synergy ramp &mdash; cost takeout, revenue uplift and the
                one-time cost of capturing them, scaled by what the buyer already has.</span>
            </div>
            <div class="nav-item">
                <strong>Deal Memo</strong>
                <span>A five-page write-up of everything above: verdict, valuation,
                structure, returns, integration, risks and comps. Download it as a PDF
                and forward it.</span>
            </div>
            <div class="nav-item">
                <strong>Save &amp; share (sidebar and footer)</strong>
                <span>Copy a share link and anyone who opens it lands on this exact deal &mdash;
                no sign-in needed. Sign in to save deals and reload them later.</span>
            </div>
        </div>
    </div>
    """, unsafe_allow_html=True)

    # -- Scenario walkthroughs ---
    st.markdown('<div class="section-header">Example Scenarios</div>', unsafe_allow_html=True)

    st.markdown("""
    <div class="scenario-box scenario-blue">
        <h4>Scenario A &mdash; Large Platform Acquiring a $1B RIA</h4>
        <table>
            <tr><th>Input</th><th>Value</th><th>Rationale</th></tr>
            <tr><td>Target AUM</td><td>$1,000,000,000</td><td>Mid-size RIA with institutional book</td></tr>
            <tr><td>Revenue</td><td>$7,500,000</td><td>~75 bps on AUM (fee-based)</td></tr>
            <tr><td>EBITDA</td><td>$3,000,000</td><td>40% margin, well-run practice</td></tr>
            <tr><td>Owner Comp</td><td>$750,000</td><td>Founder takes above-market salary</td></tr>
            <tr><td>Clients</td><td>350</td><td>HNW-focused, avg $2.9M per household</td></tr>
            <tr><td>Growth Rate</td><td>6%</td><td>Organic + market appreciation</td></tr>
            <tr><td>Attrition</td><td>4%</td><td>Low &mdash; sticky client base</td></tr>
            <tr><td>Purchase Price</td><td>$18,000,000</td><td>~2.4x revenue, in-line for quality book</td></tr>
            <tr><td>Structure</td><td>60 / 20 / 15 / 5</td><td>Cash / Note / Earnout / Rollover</td></tr>
            <tr><td>Financing</td><td>50% self-funded</td><td>$5.4M loan at 6.5% over 7 years</td></tr>
            <tr><td>Integration</td><td>$200K one-time</td><td>Tech migration, compliance transfer</td></tr>
        </table>
        <p class="note">
            <strong>What to look for:</strong> Check Deal Summary for the implied EBOC multiple
            (should be under 5x for a quality deal). Go to Returns &amp; Stress and see how
            IRR holds up if attrition spikes to 8-10% in the first two years &mdash; this is the
            key risk in platform acquisitions where the founder is departing. The same tab
            shows what the seller actually receives under different retention outcomes.
        </p>
    </div>
    """, unsafe_allow_html=True)

    st.markdown("""
    <div class="scenario-box scenario-green">
        <h4>Scenario B &mdash; $10B Wealth Platform Acquiring a $500M RIA</h4>
        <table>
            <tr><th>Input</th><th>Value</th><th>Rationale</th></tr>
            <tr><td>Target AUM</td><td>$500,000,000</td><td>Smaller practice, lifestyle RIA</td></tr>
            <tr><td>Revenue</td><td>$4,000,000</td><td>~80 bps blended fee schedule</td></tr>
            <tr><td>EBITDA</td><td>$1,400,000</td><td>35% margin, lean team</td></tr>
            <tr><td>Owner Comp</td><td>$500,000</td><td>Close to market rate already</td></tr>
            <tr><td>Clients</td><td>150</td><td>Avg $3.3M per client, concentrated book</td></tr>
            <tr><td>Growth Rate</td><td>4%</td><td>Modest &mdash; mature practice</td></tr>
            <tr><td>Attrition</td><td>7%</td><td>Higher risk &mdash; personal relationship-driven</td></tr>
            <tr><td>Purchase Price</td><td>$8,000,000</td><td>2.0x revenue (standard tuck-in)</td></tr>
            <tr><td>Structure</td><td>50 / 25 / 20 / 5</td><td>More deferred &mdash; heavier note + earnout</td></tr>
            <tr><td>Financing</td><td>40% self-funded</td><td>$2.4M loan at 7% over 5 years</td></tr>
            <tr><td>Seller Note</td><td>5% rate, 5-yr term</td><td>1-year standstill with interest-only</td></tr>
            <tr><td>Earnout</td><td>Revenue retention, 0% floor, 125% cap</td><td>3-year earnout, annual vesting</td></tr>
            <tr><td>Consulting</td><td>$150K/yr for 2 years</td><td>Transition advisory</td></tr>
            <tr><td>Non-Compete</td><td>$100K over 3 years</td><td>Standard geographic restriction</td></tr>
        </table>
        <p class="note">
            <strong>What to look for:</strong> This is a riskier deal with higher attrition and
            a concentrated book. In Financials, watch Year 1-2 net cash flow &mdash;
            it may go negative with consulting costs and integration drag &mdash; then check
            further down the same tab whether DSCR stays above 1.25x, and whether the seller
            note standstill helps early-year cash flow. In Returns &amp; Stress, push the 7%
            attrition up to 12% &mdash; with only 150 clients, losing a few large households
            can materially change the outcome. Enable the combined entity view in Buyer
            Profile to see the post-acquisition $10.5B platform picture.
        </p>
    </div>
    """, unsafe_allow_html=True)

    # Key assumptions reference
    st.markdown('<div class="section-header">Key Assumptions</div>', unsafe_allow_html=True)

    st.markdown("""
    <div class="guide-card">
        <h3>How the Model Works</h3>
        <div class="nav-grid">
            <div class="nav-item">
                <strong>EBOC = EBITDA + (Owner Comp &minus; $200K)</strong>
                <span>Normalizes for the seller&rsquo;s excess comp above market replacement.
                Used as the primary earnings metric for pricing.</span>
            </div>
            <div class="nav-item">
                <strong>IRR uses 6x EBITDA terminal value</strong>
                <span>Computed at year 3, 5, and 7 horizons. Assumes a future sale
                at a 6x multiple of that year&rsquo;s EBITDA.</span>
            </div>
            <div class="nav-item">
                <strong>Client attrition in years 1&ndash;2 only</strong>
                <span>Post-acquisition churn typically peaks in the first two years,
                then stabilizes as clients settle with the new team.</span>
            </div>
            <div class="nav-item">
                <strong>DSCR = EBITDA / Total Debt Service</strong>
                <span>Lenders typically require 1.25x minimum. The calculator
                tracks this each year against both loan and note payments.</span>
            </div>
        </div>
    </div>
    """, unsafe_allow_html=True)


def _format_numeric_input(key, kind="currency"):
    """Normalize a numeric text widget when it loses focus or submits."""
    raw = st.session_state.get(key, "")
    previous_key = f"_{key}_previous_valid"
    previous = st.session_state.get(previous_key, "")
    formatted = format_number(raw, kind, default=None)
    if formatted is None:
        st.session_state[key] = previous
        st.session_state[f"_{key}_format_error"] = f"\"{raw}\" isn't a number. Enter digits, like 1,000,000."
    else:
        st.session_state[key] = formatted
        st.session_state[previous_key] = formatted
        st.session_state.pop(f"_{key}_format_error", None)


def _numeric_input(label, default, key, kind, help_text=None, _container=None):
    """Text input that displays and accepts comma-formatted whole numbers.
    Reformats the field in place after the user submits (Enter/blur) so
    "1000" becomes "1,000" without leaving a stale caption hint behind.

    Pass `_container` (e.g. an `st.sidebar.expander(...)` return value) to
    render into a non-default container. Defaults to st.sidebar so existing
    call sites keep working unchanged."""
    target = _container if _container is not None else st.sidebar
    if key not in st.session_state:
        st.session_state[key] = f"{default:,.0f}"
    st.session_state.setdefault(f"_{key}_previous_valid", st.session_state[key])
    target.text_input(label, key=key, help=help_text,
                      on_change=_format_numeric_input, args=(key, kind))
    error = st.session_state.pop(f"_{key}_format_error", None)
    if error:
        target.error(error)
    return parse_number(st.session_state.get(key), default)


def currency_input(label, default, key, help_text=None, _container=None):
    return _numeric_input(label, default, key, "currency", help_text, _container)


def count_input(label, default, key, help_text=None, _container=None):
    """Like currency_input but for plain integer counts (no $ prefix).
    Reformats the field in place after submit so client counts render
    "1,000" not "1000". See currency_input for the _container arg."""
    return _numeric_input(label, default, key, "count", help_text, _container)


# Shared-deal links: decode ?d=... once per session and queue a full input
# restore. Must run (a) AFTER _queue_apply/_apply_pending are defined,
# (b) BEFORE the welcome gate — the function flips show_calculator=True so a
# link recipient lands on the calculator, not the welcome page — and
# (c) BEFORE _apply_pending() flushes queued values into the widgets.
# A theme switch reloads the page with the deal attached (see theme.py). That
# is the viewer's own deal coming back, not a link someone sent them, so the
# "Loaded shared deal" toast would be noise: note the marker, then drop the
# toast on the run after the restore.
try:
    if st.query_params.get("ts"):
        st.session_state["_theme_reload"] = True
        del st.query_params["ts"]
except Exception:
    pass
if st.session_state.get("_theme_reload"):
    st.session_state.pop("_persist_url_toast", None)
persistence.apply_deal_from_url(_queue_apply)
if (st.session_state.get("_persist_url_applied")
        and not st.session_state.get("_advisor_url_reset_done")):
    st.session_state["_advisor_reset_snapshot"] = True
    st.session_state["_advisor_url_reset_done"] = True

# ==============================================================================
# WELCOME PAGE GATE
# ==============================================================================
if not st.session_state.show_calculator:
    render_welcome_page()
    st.stop()

# ==============================================================================
# SIDEBAR -- Inputs
# ==============================================================================
st.sidebar.markdown("## RIA M&A Calculator")
st.sidebar.markdown("---")

# Flush any queued SEC-driven value updates BEFORE the widgets render.
_apply_pending()

# -- Auto-fill from SEC (Form ADV) ---------------------------------------------
st.sidebar.markdown("### Auto-fill from SEC")


def _fmt_aum_short(aum: float) -> str:
    """$X.XB for ≥$1B, $XXXM otherwise — avoids '$0.0B' rounding loss."""
    if aum >= 1e9:
        return f"${aum/1e9:.1f}B"
    return f"${aum/1e6:.0f}M"


search_query = st.sidebar.text_input(
    "Search by firm name",
    key="sec_search",
    placeholder="e.g., Edelman Financial",
    help="Searches the SEC's bulk Form ADV dataset (~16K SEC-registered RIAs).",
)
_query_clean = (search_query or "").strip()
# Tracks whether the matched-firms branch rendered its own merged
# attribution+quota caption; if so we skip the standalone source caption
# below to avoid duplication.
_sec_source_caption_rendered = False
if _query_clean and len(_query_clean) < 3:
    st.sidebar.caption("Type 3+ characters to search.")
elif _query_clean:
    _adv_df = _load_adv_df()
    if _adv_df.empty:
        # Show why so a future operator can act on the actual failure mode.
        # Status codes are PAT-safe (no token, URL, or exception text in them).
        _status_msg = {
            "no_token": "`ADV_DATA_TOKEN` secret not set on Streamlit Cloud.",
            "bad_config": "One of the `ADV_DATA_*` secrets has invalid characters.",
            "http_401": "PAT is invalid or expired.",
            "http_403": "PAT lacks Contents:read on the data repo.",
            "http_404": "Data repo/file/branch not found.",
            "bad_response": "Data source returned a non-parquet body.",
            "network_error": "Couldn't reach api.github.com.",
            "io_error": "Couldn't write the local cache.",
            "unknown_error": "Unexpected error resolving the data source. Check Streamlit logs.",
        }.get(_adv_resolution_status(), "Data source check failed.")
        st.sidebar.caption(f"⚠ SEC data unavailable — {_status_msg}")
    else:
        _matches = sec_lookup.search_firms(_query_clean, _adv_df, limit=5)
        if _matches:
            # Include a hash of the query in the widget key so a fresh search
            # forces a fresh selectbox (Streamlit doesn't reset the closed-state
            # label when `options` changes underneath a stable key).
            _sel_idx = st.sidebar.selectbox(
                "Matching firms",
                options=list(range(len(_matches))),
                format_func=lambda i: f"{_fmt_aum_short(_matches[i].aum)} — {_matches[i].firm_name}",
                key=f"sec_selected_idx_{hash(_query_clean)}",
            )
            _selected_crd = _matches[_sel_idx].crd
            _allowed, _remaining, _wait_sec = _sec_lookup_quota()
            # Auto-trigger reconciliation when the selectbox lands on a CRD
            # we haven't loaded yet. Removes the "Load SEC data" intermediate
            # click — typing a firm name and picking from the dropdown is
            # enough. `last_loaded_crd` is updated after Apply OR Cancel so
            # the dialog doesn't re-open until the user picks a different
            # firm.
            if _allowed and _selected_crd != st.session_state.get("last_loaded_crd"):
                _record_sec_lookup()
                st.session_state.sec_data = sec_lookup.get_firm_data(
                    _selected_crd, _adv_df
                )
                st.session_state.pending_reconcile = True
                st.session_state.last_loaded_crd = _selected_crd
                st.rerun()
            if not _allowed:
                _wait_label = (
                    f"~{_wait_sec // 60}m" if _wait_sec >= 60
                    else f"~{max(_wait_sec, 1)}s"
                )
                st.sidebar.error(
                    f"Limit: {SEC_LOOKUP_LIMIT} lookups per "
                    f"{SEC_LOOKUP_WINDOW_SEC // 60} min (resets in {_wait_label})."
                )
            else:
                # Merged attribution + freshness + quota line — one caption is
                # calmer than three stacked ones and conserves sidebar real
                # estate. The freshness stamp only appears on this branch
                # because the dataframe is already loaded here; putting it on
                # the always-rendered caption below would force every visitor
                # to pay the parquet download on first paint, including the
                # ones who never search.
                _fresh = _fmt_data_as_of(_adv_data_as_of(_adv_df))
                st.sidebar.caption(
                    f"Source: [SEC Form ADV](https://www.sec.gov/data-research/sec-markets-data/"
                    f"information-about-registered-investment-advisers-exempt-reporting-advisers) "
                    f"(public)"
                    + (f" · data as of {_fresh}" if _fresh else "")
                    + f" · {_remaining}/{SEC_LOOKUP_LIMIT} lookups left."
                )
                _sec_source_caption_rendered = True
        else:
            # Styled empty-state explaining our coverage and pointing
            # state-only firms to IAPD instead of dead-ending the user.
            # Escape '$' as '\$' — Streamlit otherwise interprets unescaped
            # dollar signs as MathJax delimiters and renders the surrounded
            # text in italic math font, mangling "$100M+ AUM".
            st.sidebar.info(
                "No match in our dataset. We currently cover ~16K "
                "SEC-registered RIAs (\\$100M+ AUM). State-registered firms "
                "(<\\$100M AUM) may be added soon — for now try the SEC's "
                "[IAPD search](https://adviserinfo.sec.gov)."
            )

if not _sec_source_caption_rendered:
    st.sidebar.caption(
        "_Source: [SEC Form ADV](https://www.sec.gov/data-research/sec-markets-data/"
        "information-about-registered-investment-advisers-exempt-reporting-advisers) (public)._"
    )

# Loaded-firm banner + clear button. Sits at the bottom of the lookup block so
# it's anchored to the lookup widget, not Target Firm.
if st.session_state.sec_data is not None:
    _sec = st.session_state.sec_data
    _as_of = f" · as of {_sec.as_of_date}" if _sec.as_of_date else ""
    if not _sec_is_applied():
        # Nothing has reached the inputs yet. The dialog can also be dismissed
        # by clicking outside it, which runs no callback and leaves this state
        # standing — so the chip must not claim success. It used to render the
        # green "SEC loaded" badge here while every widget still held its old
        # value, and the share link (built from widget state) honestly encoded
        # an empty deal: the user copied a link the UI told them was a firm.
        st.sidebar.markdown(
            f"""
            <div style="background: color-mix(in srgb, var(--c-caution) 6%, transparent);
                        border: 1px solid color-mix(in srgb, var(--c-caution) 30%, transparent);
                        border-radius: 6px;
                        padding: 8px 10px;
                        margin: 4px 0 6px 0;
                        font-size: 0.78rem;
                        color: var(--c-text-soft);
                        line-height: 1.4;">
                <span style="color:var(--c-caution); font-weight:600;">◐ Found — not applied yet</span><br>
                <span style="color:var(--c-text);">{_html.escape(_sec.firm_name)}</span>
                <span style="color:var(--c-text-faint); font-size:0.72rem;">{_as_of}</span>
            </div>
            """,
            unsafe_allow_html=True,
        )
        if st.sidebar.button("Review & apply SEC values", key="sec_review_btn",
                             type="primary", use_container_width=True):
            # Re-arm the dialog. It is already pending after a stray click
            # outside the modal, but not after the user declined every row —
            # and that second case is exactly when someone needs a way back.
            st.session_state.pending_reconcile = True
            st.rerun()
    else:
        # Custom-styled chip so the loaded-firm state reads as a callout (not a
        # caption lost between other captions).
        st.sidebar.markdown(
            f"""
            <div style="background: color-mix(in srgb, var(--c-positive) 6%, transparent);
                        border: 1px solid color-mix(in srgb, var(--c-positive) 30%, transparent);
                        border-radius: 6px;
                        padding: 8px 10px;
                        margin: 4px 0 6px 0;
                        font-size: 0.78rem;
                        color: var(--c-text-soft);
                        line-height: 1.4;">
                <span style="color:var(--c-positive); font-weight:600;">● SEC applied</span><br>
                <span style="color:var(--c-text);">{_html.escape(_sec.firm_name)}</span>
                <span style="color:var(--c-text-faint); font-size:0.72rem;">{_as_of}</span>
            </div>
            """,
            unsafe_allow_html=True,
        )
        # "Report incorrect data" opens a prefilled GitHub issue rather than a
        # mailto: a personal address in public source is spam-harvestable, and
        # an invented one is squattable — whoever registers it would silently
        # receive these reports. The issue tracker is anonymous, functional,
        # and already tied to the public repo. urllib.parse.quote handles
        # ampersands, accents, etc. in firm names so the title stays well-formed.
        _report_title = urllib.parse.quote(
            f"ADV data issue: {_sec.firm_name} (CRD {_sec.crd})"
        )
        st.sidebar.markdown(
            f"<div style='font-size:0.72rem; margin: -2px 0 6px 0;'>"
            f"<a href='https://github.com/Jani7/ria-ma-calculator./issues/new"
            f"?title={_report_title}' target='_blank' "
            f"style='color:var(--c-text-muted);'>Report incorrect data</a></div>",
            unsafe_allow_html=True,
        )
    if st.sidebar.button("Clear SEC data", key="sec_clear_btn", use_container_width=True):
        st.session_state.sec_data = None
        st.session_state.pending_reconcile = False
        _clear_sec_applied()
        # Retire the guard and the query together. Without the guard reset,
        # re-picking the same firm later is a no-op (its CRD still matches) and
        # the user must load some other firm to get back. But resetting the
        # guard ALONE re-fires the auto-lookup on the very next run — the
        # selectbox still holds this CRD — reopening the dialog just dismissed
        # and spending another lookup from the rate-limit budget. Clearing the
        # query retires the selectbox, which is what makes the reset safe.
        st.session_state.last_loaded_crd = None
        _queue_apply("sec_search", "")
        st.rerun()

st.sidebar.markdown("---")


def _current_aum_int() -> int:
    """Parse the current AUM widget value to int, for reconciliation comparison."""
    raw = st.session_state.get("aum", "500,000,000")
    try:
        return int(float(str(raw).replace(",", "").replace("$", "").strip()))
    except (ValueError, TypeError):
        return 500_000_000


# Widget keys backed by currency_input() — text_input wrappers that require
# their session_state value to be a comma-formatted string, not an int.
_CURRENCY_INPUT_KEYS = {"aum", "revenue", "ebitda", "owner_comp", "purchase_price"}
# Plain-integer text inputs (no $ prefix) — queue values as comma strings.
_COUNT_INPUT_KEYS = {"num_clients"}


def _sec_field_badge(field_key: str, sec_value, fmt_fn, label: str):
    """Render a small caption + revert button below an input.
    Clicking the button queues the SEC value for the input on the next rerun.

    Currency inputs need the queued value to be a comma-formatted string;
    number_input and slider inputs need their native types. Mismatching
    these types crashes the widget on the next rerun with a TypeError on
    `text_input_proto.value = widget_state.value`.

    Silent while the dialog is open: a "SEC: $326,285,243,393" caption under an
    input still showing $0 competes with the modal for the same decision. Once
    the dialog is closed these render again even if nothing was applied — they
    are an OFFER ("SEC says X, click ↺ to take it"), not a claim, and the amber
    chip above says plainly that nothing has been applied. They are also the
    per-field way in when someone declined a row and then changed their mind."""
    if st.session_state.sec_data is None or sec_value is None:
        return
    if st.session_state.pending_reconcile:
        return
    col1, col2 = st.sidebar.columns([3, 1])
    col1.caption(f"SEC: {fmt_fn(sec_value)}")
    if col2.button("↺", key=f"revert_{field_key}", help=f"Use SEC value for {label}"):
        if field_key in _CURRENCY_INPUT_KEYS or field_key in _COUNT_INPUT_KEYS:
            _queue_apply(field_key, f"{int(sec_value):,}")
            _applied_value = int(sec_value)
        else:
            _queue_apply(field_key, sec_value)
            _applied_value = sec_value
        _record_sec_applied(getattr(st.session_state.sec_data, "crd", None),
                            {field_key: _applied_value})
        st.rerun()


# -- Target Firm ---------------------------------------------------------------
st.sidebar.markdown("### Target Firm")
_sec = st.session_state.sec_data

# Firm-data inputs default to 0 so the calculator opens as a clean slate.
# Users either search a firm by name (SEC auto-fills) or enter values manually.
# Pre-populating with sample values anchored users on numbers that weren't theirs.
aum = currency_input("AUM ($)", 0, "aum")
if _sec is not None:
    _sec_field_badge("aum", int(_sec.aum), lambda v: f"${v:,.0f}", "AUM")

annual_revenue = currency_input("Annual Revenue ($)", 0, "revenue")
# Above ~$10B AUM the 0.75% blended-fee assumption breaks down (institutional
# share classes, performance fees, family-office economics, etc.), so we
# refuse to offer the estimate rather than risk anchoring the user on a
# wrong number.
if _sec is not None:
    if _sec.aum > _REV_ESTIMATE_AUM_CAP:
        st.sidebar.caption(
            "⚠ Revenue estimate disabled — blended fee rates vary too "
            "much above $10B AUM. Enter manually."
        )
    else:
        _sec_field_badge(
            "revenue", int(_sec.estimated_revenue),
            # Revenue isn't in ADV — this is AUM × 0.75% as a rough proxy. Loud
            # disclaimer so it never lands in an IC memo as "filed revenue."
            lambda v: f"${v:,.0f} · est only (AUM × 0.75%, not filed)", "Revenue",
        )

ebitda = currency_input("EBITDA ($)", 0, "ebitda")
owner_comp = currency_input("Owner's Compensation ($)", 0, "owner_comp")

num_clients = count_input("Number of Clients", 0, "num_clients")
if _sec is not None and _sec.num_clients and _sec.num_clients > 0:
    _sec_field_badge(
        "num_clients", int(_sec.num_clients), lambda v: f"{v:,}", "Clients"
    )

if "rev_growth_pct" not in st.session_state:
    st.session_state["rev_growth_pct"] = 0.0
# Slider tops out at 30%; anything beyond is so anomalous that the user
# should manually enter rather than have the AUM-proxy auto-fill it.
rev_growth_pct = st.sidebar.slider(
    "Revenue Growth Rate (%)", -10.0, _GROWTH_SLIDER_MAX, step=0.5, key="rev_growth_pct",
    help="The pro forma applies this to revenue. SEC auto-fill uses the change in "
         "the firm's reported AUM across one annual Form ADV filing cycle as a "
         "proxy — it is AUM growth (markets included), not filed revenue growth. "
         "It's left blank for firms whose filings don't line up a year apart.",
)
rev_growth = rev_growth_pct / 100
if _sec is not None and _sec.growth_rate is not None:
    _raw_pct = _sec.growth_rate * 100
    _capped_pct = round(max(0.0, min(_GROWTH_SLIDER_MAX, _raw_pct)), 1)
    if _raw_pct > _GROWTH_SLIDER_MAX:
        _badge_fmt = lambda v, raw=_raw_pct: f"{raw:.1f}% YoY AUM (slider caps at {_GROWTH_SLIDER_MAX:.0f}%)"
    elif _raw_pct < 0:
        _badge_fmt = lambda v, raw=_raw_pct: f"{raw:.1f}% YoY AUM (negative — slider clamps to 0)"
    else:
        _badge_fmt = lambda v: f"{v:.1f}% AUM growth, ~1 yr (ADV filings)"
    _sec_field_badge("rev_growth_pct", _capped_pct, _badge_fmt, "Growth")

pct_recurring = st.sidebar.slider("% Recurring Revenue", 0, 100, 0, 5, key="pct_recurring")
attrition_rate = st.sidebar.slider("Client Attrition Rate (%)", 0.0, 20.0, 0.0, 0.5, key="attrition_rate") / 100


# -- Reconciliation dialog (shown once after each successful lookup) -----------
def _render_reconcile_dialog():
    sec = st.session_state.sec_data
    if sec is None:
        return

    # Truncate the title so long firm names ("Edelman Financial Engines, LLC")
    # don't overflow Streamlit's modal title. The full name lives in the
    # subtitle below.
    _short_name = sec.firm_name if len(sec.firm_name) <= 42 else sec.firm_name[:40].rstrip(" ,.") + "…"

    @st.dialog(f"Apply SEC data — {_short_name}")
    def _dlg():
        # Full firm name + as-of date in a single subtitle line.
        st.markdown(
            f"<div style='color:var(--c-text-soft); font-size:0.92rem; font-weight:500; "
            f"margin: -4px 0 4px 0;'>{_html.escape(sec.firm_name)}</div>",
            unsafe_allow_html=True,
        )
        st.caption(
            f"Filing as of {sec.as_of_date or 'unknown'}. "
            f"Each field defaults to the **SEC value** — flip any back to "
            f"Keep mine if you'd rather hold your own number."
        )

        decisions: dict[str, tuple[str, object]] = {}

        def _row(key: str, label: str, current_display: str, sec_value, sec_display: str):
            st.markdown(f"**{label}**")
            choice = st.radio(
                label,
                options=[f"Keep mine: {current_display}", f"SEC: {sec_display}"],
                # Default to SEC: the user just searched for this firm, and with
                # blank-slate defaults "Keep mine: $0" is never what they want.
                # The dialog still shows both values before anything applies.
                index=1,
                horizontal=True,
                key=f"reconcile_radio_{key}",
                label_visibility="collapsed",
            )
            decisions[key] = (choice, sec_value)

        _row("aum", "AUM",
             f"${_current_aum_int():,}",
             int(sec.aum), f"${int(sec.aum):,}")

        if sec.num_clients and sec.num_clients > 0:
            _row("num_clients", "Number of Clients",
                 # num_clients is a count_input: its session value is the
                 # comma-formatted string this dialog's own Apply path writes
                 # ("322,130"). int() on that raises, which killed the dialog
                 # on every lookup after the first.
                 f"{_parse_count(st.session_state.get('num_clients', 200), 200):,}",
                 int(sec.num_clients), f"{int(sec.num_clients):,}")

        if sec.aum > _REV_ESTIMATE_AUM_CAP:
            # Don't queue a revenue apply at all for very large firms — the
            # 0.75% blended-fee assumption is too unreliable above $10B.
            st.warning(
                "Revenue estimate disabled — blended fee rates vary too "
                "much above $10B AUM. Enter manually."
            )
        else:
            est_rev = int(sec.estimated_revenue)
            try:
                cur_rev = int(float(str(st.session_state.get('revenue', '4,000,000'))
                                     .replace(',', '').replace('$', '').strip()))
            except (ValueError, TypeError):
                cur_rev = 4_000_000
            _row("revenue", "Annual Revenue · estimate only (AUM × 0.75%, not filed)",
                 f"${cur_rev:,}", est_rev, f"${est_rev:,}")

        if sec.growth_rate is not None:
            raw_pct = sec.growth_rate * 100
            growth_pct = round(max(0.0, min(_GROWTH_SLIDER_MAX, raw_pct)), 1)
            cur_growth = float(st.session_state.get("rev_growth_pct", 5.0))
            if raw_pct > _GROWTH_SLIDER_MAX:
                sec_disp = f"{raw_pct:.1f}% YoY AUM (slider caps at {_GROWTH_SLIDER_MAX:.0f}%)"
            elif raw_pct < 0:
                sec_disp = f"{raw_pct:.1f}% YoY AUM (negative — applied as 0%)"
            else:
                sec_disp = f"{growth_pct:.1f}% (AUM growth, ~1 yr of ADV filings)"
            _row("rev_growth_pct", "Revenue Growth · AUM proxy (not filed revenue growth)",
                 f"{cur_growth:.1f}%", growth_pct, sec_disp)

        st.markdown("---")
        c1, c2 = st.columns(2)
        if c1.button("Apply selected", type="primary", use_container_width=True):
            applied = 0
            applied_keys: set[str] = set()
            applied_values: dict = {}
            for key, (choice, sec_value) in decisions.items():
                if choice.startswith("SEC:"):
                    if key in ("aum", "revenue", "num_clients"):
                        _queue_apply(key, f"{int(sec_value):,}")
                        applied_values[key] = int(sec_value)
                    else:
                        _queue_apply(key, sec_value)
                        applied_values[key] = sec_value
                    applied += 1
                    applied_keys.add(key)
            # When the user accepts SEC revenue, auto-scale the purchase
            # price to 2× revenue (standard RIA M&A multiple). Without this,
            # a $326B AUM firm would keep the default $8M purchase price
            # and every downstream multiple (Rev Multiple, % of AUM, IRR,
            # EBOC multiple) would render as ~0. We only auto-suggest;
            # the user can still override in the sidebar.
            if "revenue" in applied_keys:
                applied_revenue = next(
                    sv for k, (c, sv) in decisions.items()
                    if k == "revenue" and c.startswith("SEC:")
                )
                _queue_apply("purchase_price", f"{int(2 * applied_revenue):,}")
            st.session_state.pending_reconcile = False
            # Record what actually went in, and for which firm. Answering
            # "Keep mine" to every row records nothing, so the dialog closing
            # cannot by itself make the app claim a firm.
            _record_sec_applied(getattr(sec, "crd", None), applied_values)
            if applied:
                st.toast(
                    f"Applied {applied} SEC value{'s' if applied != 1 else ''}"
                    + (" + auto-scaled purchase price (2× revenue)." if "revenue" in applied_keys else "."),
                    icon="✅",
                )
            st.rerun()
        if c2.button("Cancel", use_container_width=True):
            # Cancel = full bail-out. Previously this only cleared
            # pending_reconcile, leaving the green SEC banner, the per-field
            # revert badges, and the Clear-SEC-data button visible — a
            # half-applied state that confused users. Wiping sec_data
            # restores the sidebar to its pre-lookup shape.
            st.session_state.pending_reconcile = False
            st.session_state.sec_data = None
            _clear_sec_applied()
            # Guard + query retired together, same reasoning as Clear above:
            # releasing the guard while the selectbox still holds this CRD
            # would re-trigger the lookup and reopen the dialog on the next run.
            st.session_state.last_loaded_crd = None
            _queue_apply("sec_search", "")
            st.rerun()

    _dlg()


if st.session_state.pending_reconcile and st.session_state.sec_data is not None:
    _render_reconcile_dialog()

# -- Deal Structure expander (Deal Terms + Seller Note + Earnout) --------------
# Tuning inputs collapse behind expanders so the sidebar reads light on first
# paint. Exec audiences can dig in only when they want to.
_exp_deal = st.sidebar.expander("Deal Structure", expanded=False)
with _exp_deal:
    st.markdown("### Deal Terms")
    price_method = st.radio("Purchase Price Method", ["Enter Price", "Select Multiple"],
                            key="price_method")
    if price_method == "Enter Price":
        purchase_price = currency_input("Purchase Price ($)", 0, "purchase_price", _container=_exp_deal)
    else:
        rev_multiple = st.slider("Revenue Multiple", 1.0, 5.0, 2.0, 0.1, key="rev_multiple")
        purchase_price = int(annual_revenue * rev_multiple)
        st.info(f"Implied Price: {fmt_dollar(purchase_price)}")

    # Explicit keys so the "Apply suggested splits" button on Tab 1 can write
    # values into these sliders via the _queue_apply / _apply_pending pattern.
    for _k, _v in (("pct_upfront_cash", 60), ("pct_seller_note", 20),
                   ("pct_earnout", 15), ("pct_equity_rollover", 5)):
        if _k not in st.session_state:
            st.session_state[_k] = _v
    pct_upfront_cash = st.slider("% Upfront Cash", 0, 100, step=5, key="pct_upfront_cash") / 100
    pct_seller_note = st.slider("% Seller Note", 0, 100, step=5, key="pct_seller_note") / 100
    pct_earnout = st.slider("% Earnout", 0, 100, step=5, key="pct_earnout") / 100
    pct_equity_rollover = st.slider("% Equity Rollover", 0, 100, step=5, key="pct_equity_rollover") / 100

    deal_total = pct_upfront_cash + pct_seller_note + pct_earnout + pct_equity_rollover
    if abs(deal_total - 1.0) > 0.01:
        st.warning(f"Deal structure sums to {deal_total*100:.0f}% (should be 100%)")

    st.markdown("---")
    st.markdown("### Seller Note Terms")
    note_rate = st.slider("Interest Rate (%)", 0.0, 10.0, 5.0, 0.25, key="note_rate") / 100
    note_term = st.number_input("Amortization Term (years)", value=5, min_value=1, max_value=10, key="note_term")
    note_standstill = st.number_input(
        "Standstill Period (years)", value=0, min_value=0, max_value=5, key="note_standstill",
        help="Deferred start -- no principal payments during this period",
    )
    note_io_standstill = False
    if note_standstill > 0:
        note_io_standstill = st.checkbox(
            "Pay interest during standstill",
            value=True, key="note_io",
            help="If unchecked, interest accrues (PIK) and is added to the balance",
        )

    st.markdown("---")
    st.markdown("### Earnout Terms")
    earnout_period = st.number_input("Earnout Period (years)", value=3, min_value=1, max_value=5,
                                     key="earnout_period")
    earnout_metric = st.selectbox(
        "Performance Metric",
        ["Revenue Retention", "AUM Retention", "Client Retention"],
        key="earnout_metric",
        help="The KPI used to measure earnout achievement each year",
    )
    earnout_floor = st.slider(
        "Earnout Floor (%)", 0, 100, 0, 5,
        key="earnout_floor",
        help="Minimum payout % per year regardless of performance",
    )
    earnout_cap = st.slider(
        "Earnout Cap (%)", 100, 150, 125, 5,
        key="earnout_cap",
        help="Maximum payout % per year (allows upside above target)",
    )
    earnout_cliff = st.checkbox(
        "Cliff Vesting",
        value=False,
        key="earnout_cliff",
        help="If checked, entire earnout pays out at end of period based on avg performance (vs. annual payouts)",
    )

# -- Debt & Tax expander (Financing + Tax) -------------------------------------
# Created here; re-entered later for the Tax sub-section so both live in one
# collapsible group on the sidebar.
_exp_debt = st.sidebar.expander("Debt & Tax", expanded=False)
with _exp_debt:
    st.markdown("### Financing")
    pct_self_funded = st.slider("% Self-Funded (of upfront cash)", 0, 100, 50, 5,
                                key="pct_self_funded") / 100
    loan_rate = st.slider("Loan Interest Rate (%)", 0.0, 12.0, 6.5, 0.25, key="loan_rate") / 100
    loan_term = st.number_input("Loan Term (years)", value=7, min_value=1, max_value=15, key="loan_term")

    # Advanced loan options inlined (no nested expander - outer Debt & Tax
    # is already collapsed by default, no need to double-collapse).
    loan_io_years = st.number_input(
        "Interest-Only Period (years)", value=0, min_value=0, max_value=5, key="loan_io",
        help="Pay only interest for this many years before amortization begins",
    )
    loan_balloon = st.checkbox(
        "Balloon Payment at Maturity",
        value=False, key="loan_balloon",
        help="Amortize over a longer schedule with remaining balance due at term end",
    )
    loan_amort_years = loan_term
    if loan_balloon:
        loan_amort_years = st.number_input(
            "Amortization Schedule (years)", value=15, min_value=loan_term + 1, max_value=30, key="loan_amort_yrs",
            help="Payments calculated on this schedule; remaining balance due at loan term",
        )

# -- Advanced expander (Seller Transition + Integration + Buyer Profile) -------
# Created here; re-entered later for Buyer Profile (which sits after the Tax
# re-entry in source order) so all three advanced sub-sections live in a
# single collapsible group on the sidebar.
_exp_advanced = st.sidebar.expander("Advanced", expanded=False)
with _exp_advanced:
    st.markdown("### Seller Transition Terms")
    consulting_annual = currency_input(
        "Annual Consulting Fee ($)", 150_000, "consulting_fee",
        help_text="Post-close consulting/advisory agreement with seller",
        _container=_exp_advanced,
    )
    consulting_years = st.number_input(
        "Consulting Duration (years)", value=2, min_value=0, max_value=5, key="consult_yrs",
    )
    noncompete_total = currency_input(
        "Non-Compete Payment Total ($)", 100_000, "noncompete",
        help_text="Total non-compete consideration paid to seller",
        _container=_exp_advanced,
    )
    noncompete_years = st.number_input(
        "Non-Compete Period (years)", value=3, min_value=0, max_value=7, key="nc_yrs",
    )

    st.markdown("---")
    st.markdown("### Integration Assumptions")
    st.caption(
        "Full framework lives in the Integration tab. "
        "Toggle below to override with flat values."
    )
    use_manual_integration = st.checkbox(
        "Manual override (flat inputs)", value=False, key="manual_integration",
        help="If on, use the flat synergy/cost inputs below. If off, the "
             "ramped Part-E schedule from the Integration tab is used.",
    )
    integration_costs = currency_input(
        "One-Time Integration Costs ($)", 150_000, "integration", _container=_exp_advanced,
    )
    annual_synergies = currency_input(
        "Expected Annual Cost Synergies ($)", 100_000, "synergies", _container=_exp_advanced,
    )
    additional_staff = st.number_input("Additional Staff Needed", value=1, min_value=0, max_value=10,
                                       key="additional_staff")
    integration_months = st.number_input("Integration Timeline (months)", value=12, min_value=3, max_value=36,
                                         key="integration_months")

with _exp_debt:
    # Re-enter the Debt & Tax expander to append Tax content alongside
    # Financing in a single collapsible group.
    st.markdown("---")
    st.markdown("### Tax Impact")
    tax_rate = st.slider(
        "Buyer's Marginal Tax Rate (%)", 0, 50, 0, 1,
        key="tax_rate",
        help="Applied to interest deductions for after-tax cash flow view",
    ) / 100

with _exp_advanced:
    # Re-enter the Advanced expander to append Buyer Profile after the Tax
    # re-entry in source order. Visible order in the rendered sidebar:
    # Seller Transition -> Integration -> Buyer Profile, all inside Advanced.
    st.markdown("---")
    st.markdown("### Buyer Profile (Optional)")
    show_combined = st.checkbox("Show Combined Entity View", value=False, key="show_combined")
    buyer_aum = currency_input("Buyer's AUM ($)", 1_000_000_000, "buyer_aum", _container=_exp_advanced) if show_combined else 0
    buyer_revenue = currency_input("Buyer's Revenue ($)", 8_000_000, "buyer_rev", _container=_exp_advanced) if show_combined else 0
    buyer_margin = st.slider("Buyer's EBITDA Margin (%)", 0, 60, 35, 5,
                             key="buyer_margin") / 100 if show_combined else 0

# -- Account & saved deals ------------------------------------------------------
# Auth renders nothing when Supabase secrets are absent; the header is gated
# the same way so an empty "Account" section never shows. Share links (inside
# render_save_controls) work in every environment, no sign-in needed.
if auth.auth_available():
    st.sidebar.markdown("---")
    st.sidebar.markdown("#### Account")
    auth.render_auth_widget()
st.sidebar.markdown("---")
persistence.render_save_controls(_queue_apply)
persistence.render_my_deals(_queue_apply)


# ==============================================================================
# CALCULATIONS
# ==============================================================================
# Replacement cost auto-scales with AUM: $200K for sub-$200M, $400K for
# $200M-$1B, $600K+ for $1B+. The flat $200K constant was systematically
# inflating EBOC for mid-size and large firms and depressing their EBOC
# multiple.
replacement_cost = auto_replacement_cost(aum)
eboc = compute_eboc(ebitda, owner_comp, replacement_cost=replacement_cost)
multiples = implied_multiples(purchase_price, annual_revenue, aum, eboc)

# Multi-factor valuation band — answers "what is this firm worth?" before
# the user has to pick a price. Mid value is base 7.0× EBITDA × stacked
# multipliers (recurring, size, growth, margin, book/geo/key-person).
valuation = compute_valuation_band(
    revenue=annual_revenue, ebitda=ebitda, owner_comp=owner_comp,
    aum=aum, pct_recurring=pct_recurring, growth_rate=rev_growth,
    replacement_cost=replacement_cost,
)

# Suggested deal structure based on firm profile (banker memo, Part C).
suggested_deal = suggest_deal_structure(
    aum=aum, pct_recurring=pct_recurring, growth_rate=rev_growth,
)

# --- Integration synergy schedule (banker-MD memo Part E) ---------------------
# Defaults live in session_state so the Integration Strategy tab can update
# them and the pro forma re-renders on next run. If manual override is on,
# pass None to build_pro_forma and it falls back to the flat inputs.
_default_expense_base = max(0.0, float(annual_revenue) - float(ebitda))
_int_expense_base = st.session_state.get("int_expense_base", _default_expense_base)
_int_cost_takeout_pct = st.session_state.get("int_cost_takeout_pct", 0.14)
_int_revenue_uplift_pct = st.session_state.get("int_revenue_uplift_pct", 0.07)
_int_capture_multiple = st.session_state.get("int_capture_multiple", 1.25)
# has_compliance_team and has_cco_redundancy were two checkboxes for the same
# capability — a CCO sits inside the compliance function. We surface one
# checkbox in the UI now and feed both keys to keep the synergy weighting
# unchanged downstream.
_int_buyer_profile = {
    "has_compliance_team": st.session_state.get("int_buyer_compliance", True),
    "has_cco_redundancy": st.session_state.get("int_buyer_compliance", True),
    "has_tech_stack": st.session_state.get("int_buyer_tech", True),
    "has_planning_shop": st.session_state.get("int_buyer_planning", False),
    "has_back_office": st.session_state.get("int_buyer_backoffice", True),
}

synergy_schedule = compute_synergy_schedule(
    target_revenue=annual_revenue,
    target_expense_base=_int_expense_base,
    buyer_profile=_int_buyer_profile,
    cost_takeout_pct=_int_cost_takeout_pct,
    revenue_uplift_pct=_int_revenue_uplift_pct,
    capture_cost_multiple=_int_capture_multiple,
    years=7,
)
_active_synergy_schedule = None if use_manual_integration else synergy_schedule

# Kwargs captured as a dict so the insight layer can honestly re-run the
# engine for its synergy-capture and attrition-headroom stress scans.
_pf_kwargs = dict(
    revenue=annual_revenue, ebitda=ebitda, owner_comp=owner_comp,
    growth_rate=rev_growth, attrition_rate=attrition_rate, aum=aum,
    purchase_price=purchase_price, pct_upfront=pct_upfront_cash,
    pct_seller_note=pct_seller_note, note_rate=note_rate, note_term=note_term,
    pct_earnout=pct_earnout, earnout_period=earnout_period,
    pct_equity_rollover=pct_equity_rollover, pct_self_funded=pct_self_funded,
    loan_rate=loan_rate, loan_term=loan_term,
    integration_costs=integration_costs, annual_synergies=annual_synergies,
    additional_staff=additional_staff, years=7,
    loan_io_years=loan_io_years, loan_balloon=loan_balloon,
    loan_amort_years=loan_amort_years,
    note_standstill_years=note_standstill,
    note_io_during_standstill=note_io_standstill,
    consulting_annual=consulting_annual, consulting_years=consulting_years,
    noncompete_total=noncompete_total, noncompete_years=noncompete_years,
    tax_rate=tax_rate,
    replacement_cost=replacement_cost,
    synergy_schedule=_active_synergy_schedule,
)
pro_forma = build_pro_forma(**_pf_kwargs)

# Build schedules separately so they can be passed into compute_irr_and_returns
# for the terminal-value debt subtraction. Without this, a 60%-leverage Y5
# exit shows IRR as if all the debt magically disappeared at closing.
_debt_amount = purchase_price * pct_upfront_cash * (1 - pct_self_funded)
_loan_sched_for_irr = build_loan_amortization(
    _debt_amount, loan_rate, loan_term,
    io_years=loan_io_years, balloon=loan_balloon, amort_years=loan_amort_years,
)
_note_sched_for_irr = build_seller_note_amortization(
    purchase_price * pct_seller_note, note_rate, note_term,
    standstill_years=note_standstill, io_during_standstill=note_io_standstill,
)

returns = compute_irr_and_returns(
    pro_forma, purchase_price, pct_upfront_cash, pct_self_funded, pct_equity_rollover,
    pct_recurring=pct_recurring,
    loan_schedule=_loan_sched_for_irr,
    note_schedule=_note_sched_for_irr,
    pct_seller_note=pct_seller_note,
)

dscr = compute_dscr(pro_forma)
pro_forma["dscr"] = dscr

debt_amount = purchase_price * pct_upfront_cash * (1 - pct_self_funded)
loan_amort = build_loan_amortization(
    debt_amount, loan_rate, loan_term,
    io_years=loan_io_years, balloon=loan_balloon,
    amort_years=loan_amort_years,
)

seller_note_principal = purchase_price * pct_seller_note
note_amort = build_seller_note_amortization(
    seller_note_principal, note_rate, note_term,
    standstill_years=note_standstill,
    io_during_standstill=note_io_standstill,
)

earnout_scenarios = compute_earnout_scenarios(
    purchase_price, pct_earnout, earnout_period, annual_revenue,
    aum, num_clients, rev_growth, attrition_rate,
    earnout_metric=earnout_metric,
    earnout_floor_pct=earnout_floor,
    earnout_cap_pct=earnout_cap,
    earnout_cliff=earnout_cliff,
)

seller_proceeds = compute_seller_total_proceeds(
    purchase_price, pct_upfront_cash, pct_seller_note, note_rate, note_term,
    earnout_scenarios,
    note_standstill_years=note_standstill,
    note_io_during_standstill=note_io_standstill,
    consulting_annual=consulting_annual, consulting_years=consulting_years,
    noncompete_total=noncompete_total, noncompete_years=noncompete_years,
)

# ---- Insight layer (insights.py) ---------------------------------------------
# The comps band is computed once here (confirmed-aware, honoring the editor's
# include-estimated toggle) and shared by Tab 1, the insight ctx, and the memo —
# three consumers, one source of truth.
_comps_df_active = get_active_comps_df()
_include_est = bool(st.session_state.get("_comps_include_estimated", False))
_comps_band = (
    lookup_comps_band(aum, pct_recurring, _comps_df_active,
                      include_estimated=_include_est)
    if len(_comps_df_active) > 0 else None
)
# The memo gets a CONFIRMED-ONLY band, always — never the toggle-honoring one.
# Tab 1 is an exploration surface: you ticked "include estimates", the caption
# says so, and the screen is in front of you. The memo is a document that
# leaves the building and gets forwarded to an investment committee, where a
# band built from modeled guesses would be read as market evidence. Enforcing
# that structurally here is worth one extra lookup; relying on the memo to
# police provenance downstream is how it printed "17 confirmed" against a
# frame holding 4.
_comps_band_confirmed = (
    _comps_band if not _include_est else (
        lookup_comps_band(aum, pct_recurring, _comps_df_active,
                          include_estimated=False)
        if len(_comps_df_active) > 0 else None
    )
)

_insight_ctx = advisor.build_insight_context(
    persistence.capture_deal_state(), comps_df=_comps_df_active,
    include_estimated=_include_est,
)
deal_insights = ins.compute_all_insights(_insight_ctx)

# ==============================================================================
# MAIN PANEL
# ==============================================================================
# Help dialog — wraps render_instructions_tab() in a modal so users can pull
# up the full guide without dedicating a top-level tab to it. The welcome page
# carries a "How it works in 60s" condensed version for first-time visitors;
# this dialog is for the returning user who wants the deeper walkthrough.
@st.dialog("How to use this calculator", width="large")
def _show_help_dialog():
    render_instructions_tab()

_hdr_left, _hdr_right = st.columns([5, 4])
with _hdr_left:
    st.markdown(
        """
        <div style="margin: 0 0 6px 0;">
            <div style="font-size: 1.75rem; font-weight: 700; color: var(--c-text-strong);
                        letter-spacing: -0.02em; line-height: 1.15;">
                RIA M&amp;A Calculator
            </div>
            <div style="font-size: 0.92rem; color: var(--c-text-muted); margin-top: 4px;">
                Buyer-side acquisition economics for Registered Investment Advisors
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
with _hdr_right:
    st.markdown("<div style='height: 14px;'></div>", unsafe_allow_html=True)
    # One right-aligned row of natural-width buttons. Three equal columns
    # squeezed the labels into letter-by-letter wraps on a laptop-width window;
    # this row keeps each label on one line and wraps whole buttons if it must.
    _hdr_actions = st.container(
        horizontal=True, horizontal_alignment="right", gap="small", key="hdr_actions")
    with _hdr_actions:
        if st.button("← Home", key="back_home"):
            st.session_state.show_calculator = False
            st.rerun()
        if st.button("Help", key="show_help_btn"):
            _show_help_dialog()
        # Reload with the current deal attached so the inputs survive the switch;
        # "ts" marks it as a theme switch so the "Loaded shared deal" toast stays quiet.
        theme.render_toggle(
            "theme_toggle_calc",
            query_fn=lambda: "?d=" + persistence.encode_deal_to_param(
                persistence.capture_deal_state()) + "&ts=1",
            stretch=False,
        )

# Out-of-scope warning for mega-RIAs. When AUM > $10B the revenue proxy is
# disabled (fee structures vary too much) so we couldn't auto-scale the
# purchase price either — the analytics below would render as ~0 against
# the default $8M. Custom .mega-banner (vs st.warning's loud yellow block)
# is prominent without being alarmist.
if _sec_is_applied() and st.session_state.sec_data.aum > 10e9:
    _mega = st.session_state.sec_data
    st.markdown(
        f"""
        <div class="mega-banner">
            <strong>Heads up &mdash;</strong> {_html.escape(_mega.firm_name)}
            ({fmt_dollar(_mega.aum)} AUM) is above this calculator&rsquo;s typical
            deal-size range (~\\$100M&ndash;\\$10B AUM). Revenue and purchase price
            weren&rsquo;t auto-scaled. Enter a realistic deal size in the sidebar
            before reading the analytics.
        </div>
        """.replace("\\$", "$"),
        unsafe_allow_html=True,
    )

# Compliance disclaimer — small but always visible above the tabs so a user
# evaluating output never has to hunt for it.
st.caption(
    "Estimates derived from SEC Form ADV public filings. Not investment advice. "
    "Revenue estimated at 0.75% of AUM — actual figures vary by fee structure."
)

# ---- Setup prompts -------------------------------------------------------------
# Guided input card: the analytics need a handful of values, and making users
# hunt for them in the sidebar scroll was a real drop-off point. Surface the
# missing essentials as inline fields in the main panel; SEC auto-fill covers
# AUM / revenue / clients, so post-lookup this card typically shrinks to the
# three values a filing can't tell us (EBITDA, owner comp, your price).
# Arriving from the bottom of the welcome page (where the sample buttons are)
# otherwise leaves the reader part-way down the page. This sits above the
# empty state and its st.stop() so it also runs when the deal is still blank.
if st.session_state.pop("_scroll_top", False):
    st.html(
        "<script>(function(){var m=document.querySelector('[data-testid=\"stMain\"]');"
        "if(m){m.scrollTo(0,0);} window.scrollTo(0,0);})();</script>",
        unsafe_allow_javascript=True,
    )

_ESSENTIAL_INPUTS = [
    # (canonical key, label, is_currency)
    ("aum", "AUM ($)", True),
    ("revenue", "Annual Revenue ($)", True),
    ("num_clients", "Number of Clients", False),
    ("ebitda", "EBITDA ($)", True),
    ("owner_comp", "Owner's Compensation ($)", True),
    ("purchase_price", "Purchase Price ($)", True),
]
# Placeholders are sized to one coherent mid-market deal so the six empty
# fields read as an example, not as six copies of the same number.
_ESSENTIAL_PLACEHOLDERS = {
    "aum": "e.g. 500,000,000", "revenue": "e.g. 4,000,000",
    "num_clients": "e.g. 150", "ebitda": "e.g. 1,400,000",
    "owner_comp": "e.g. 500,000", "purchase_price": "e.g. 8,000,000",
}
_essential_current = {
    "aum": aum, "revenue": annual_revenue, "num_clients": num_clients,
    "ebitda": ebitda, "owner_comp": owner_comp, "purchase_price": purchase_price,
}
_missing_essentials = [
    (k, label, is_cur) for k, label, is_cur in _ESSENTIAL_INPUTS
    if _essential_current[k] == 0
]
# Fully empty: the quick-start form below is the one way in, so this box would
# be a second, near-identical form. It only appears once a deal is partly filled.
_deal_is_blank = aum == 0 and annual_revenue == 0 and ebitda == 0
if _missing_essentials and not _deal_is_blank:
    _n_miss = len(_missing_essentials)
    _has_any = any(v > 0 for v in _essential_current.values())
    with st.container(border=True):
        if _has_any:
            st.markdown(
                f"**Almost there — {_n_miss} more "
                f"input{'s' if _n_miss != 1 else ''} to complete the picture.** "
                "SEC filings don't report these; enter what you know and the "
                "analysis fills in live."
            )
        else:
            st.markdown(
                "**Set up your deal.** Search a firm by name in the sidebar to "
                "auto-fill from SEC records, or enter the essentials here."
            )
        with st.container():
            _cols = st.columns(min(3, _n_miss))
            for _i, (_k, _label, _is_cur) in enumerate(_missing_essentials):
                with _cols[_i % len(_cols)]:
                    _prompt_key = f"_prompt_{_k}"
                    st.session_state.setdefault(_prompt_key, "")
                    st.session_state.setdefault(f"_{_prompt_key}_previous_valid", "")
                    st.text_input(
                        _label, key=_prompt_key,
                        placeholder=_ESSENTIAL_PLACEHOLDERS[_k],
                        on_change=_format_numeric_input,
                        args=(_prompt_key, "currency" if _is_cur else "count"),
                    )
                    _prompt_error = st.session_state.pop(f"_{_prompt_key}_format_error", None)
                    if _prompt_error:
                        st.error(_prompt_error)
            if st.button("Apply", type="primary", key="setup_prompts_apply"):
                _applied_any = False
                for _k, _label, _is_cur in _missing_essentials:
                    _raw = str(st.session_state.get(f"_prompt_{_k}", "")).strip()
                    if not _raw:
                        continue
                    _val = parse_number(_raw, None)
                    if _val is None:
                        st.error(f"Couldn't read {_label}: {_raw}")
                        continue
                    _queue_apply(_k, f"{_val:,}")
                    _applied_any = True
                if _applied_any:
                    st.rerun()

# ---- Empty state ---------------------------------------------------------------
# With no firm data every tile below would read $0 / n/a — a wall of zeros that
# looks broken to a first-time visitor. Until there is a firm to analyze, show
# the ways to start and what the analysis will contain, and stop there.
if aum == 0 and annual_revenue == 0 and ebitda == 0:
    st.markdown('<div class="section-header">Quick start</div>', unsafe_allow_html=True)
    st.caption(
        "Four numbers get you a first-pass deal. We assume a price in the middle of "
        "the valuation range, a typical structure and 90% recurring revenue; change "
        "any of it afterwards."
    )
    with st.container(border=True):
        _qs_cols = st.columns(4)
        with _qs_cols[0]:
            _qs_aum = st.text_input("AUM (\\$)", key="_quick_aum", placeholder="500,000,000",
                                    on_change=_format_numeric_input, args=("_quick_aum", "currency"))
            if (_e := st.session_state.pop("__quick_aum_format_error", None)):
                st.error(_e)
        with _qs_cols[1]:
            _qs_revenue = st.text_input("Annual revenue (\\$)", key="_quick_revenue", placeholder="4,000,000",
                                        on_change=_format_numeric_input,
                                        args=("_quick_revenue", "currency"))
            if (_e := st.session_state.pop("__quick_revenue_format_error", None)):
                st.error(_e)
        with _qs_cols[2]:
            _qs_ebitda = st.text_input("EBITDA (\\$)", key="_quick_ebitda", placeholder="1,400,000",
                                       on_change=_format_numeric_input,
                                       args=("_quick_ebitda", "currency"))
            if (_e := st.session_state.pop("__quick_ebitda_format_error", None)):
                st.error(_e)
        with _qs_cols[3]:
            _qs_owner = st.text_input("Owner's comp (\\$)", key="_quick_owner", placeholder="500,000",
                                      on_change=_format_numeric_input,
                                      args=("_quick_owner", "currency"))
            if (_e := st.session_state.pop("__quick_owner_format_error", None)):
                st.error(_e)
        if st.button("Show me a first answer", type="primary", key="quick_start_submit"):
            _qs_values = {
                "aum": _qs_aum, "revenue": _qs_revenue, "ebitda": _qs_ebitda,
                "owner_comp": _qs_owner,
            }
            _qs_ok = True
            _qs_numbers = {}
            for _qs_key, _qs_raw in _qs_values.items():
                _qs_numbers[_qs_key] = parse_number(_qs_raw, None)
                if _qs_numbers[_qs_key] is None:
                    st.error(f"Enter a number for {_qs_key.replace('_', ' ')}.")
                    _qs_ok = False
            if _qs_ok:
                _qs_band = compute_valuation_band(
                    revenue=_qs_numbers["revenue"], ebitda=_qs_numbers["ebitda"],
                    owner_comp=_qs_numbers["owner_comp"], aum=_qs_numbers["aum"],
                    pct_recurring=st.session_state.get("pct_recurring") or 90,
                    growth_rate=st.session_state.get("rev_growth_pct", 0) / 100,
                    replacement_cost=auto_replacement_cost(_qs_numbers["aum"]),
                )
                for _qs_key, _qs_value in _qs_numbers.items():
                    _queue_apply(_qs_key, f"{_qs_value:,}")
                if purchase_price == 0:
                    _queue_apply("purchase_price", f"{int(round(_qs_band['mid'])):,}")
                if not st.session_state.get("pct_recurring"):
                    _queue_apply("pct_recurring", 90)
                _qs_suggested = suggest_deal_structure(
                    aum=_qs_numbers["aum"],
                    pct_recurring=st.session_state.get("pct_recurring") or 90,
                    growth_rate=st.session_state.get("rev_growth_pct", 0) / 100,
                )
                for _qs_key, _qs_value in {
                    "pct_upfront_cash": _qs_suggested["upfront"],
                    "pct_seller_note": _qs_suggested["note"],
                    "pct_earnout": _qs_suggested["earnout"],
                    "pct_equity_rollover": _qs_suggested["rollover"],
                }.items():
                    _queue_apply(_qs_key, int(round(_qs_value * 100)))
                st.session_state["_advisor_reset_snapshot"] = True
                st.rerun()
    st.markdown(
        '<div class="section-header">Or start from a sample deal</div>',
        unsafe_allow_html=True,
    )
    _render_sample_deal_buttons("empty_sample")
    st.markdown(
        """
        <div class="section-header">What you will get</div>
        <div class="empty-preview">
            <div><h4>Deal Summary</h4><p>What the firm is worth, a suggested structure, and a go / caution / reconsider read on your price.</p></div>
            <div><h4>Financials</h4><p>Seven-year pro forma, debt schedule, and coverage by year.</p></div>
            <div><h4>Returns &amp; Stress</h4><p>IRR, breakeven, and where the deal breaks if clients leave or growth slows.</p></div>
            <div><h4>Integration</h4><p>Cost and revenue synergies, what they cost to capture, and when they arrive.</p></div>
            <div><h4>Deal Memo</h4><p>A committee-ready memo you can download as a PDF or share as a link.</p></div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    render_site_footer()
    st.stop()

# ---- Structure guard -----------------------------------------------------------
# Upfront + note + earnout + rollover is the purchase price. When the four
# sliders do not sum to 100%, buyer equity, debt, and seller proceeds each
# describe a different total, and every return metric below is precise-looking
# nonsense. A sidebar warning was easy to miss, so stop here instead.
if abs(deal_total - 1.0) > 0.01:
    st.error(
        f"**The deal structure adds up to {deal_total*100:.0f}% of the purchase "
        "price, not 100%.** Open *Deal Structure* in the sidebar and adjust the "
        "upfront cash, seller note, earnout, and rollover sliders until they "
        "total 100%. Results are hidden until then, because returns computed "
        "on a mismatched structure would be wrong."
    )
    render_site_footer()
    st.stop()

# ---- Executive read ------------------------------------------------------------
# One line a time-poor reader can take in before any tab: the overall screen
# result and how many of the checks are behind it. Same verdict the memo prints.
_verdict, _verdict_counts = ins.verdict_from_insights(deal_insights)
st.markdown(ins.render_verdict_bar(_verdict, _verdict_counts), unsafe_allow_html=True)
if _verdict != "INCOMPLETE":
    st.caption(
        "A screening read from six model checks (price vs. valuation, returns, "
        "debt coverage, comps, synergies, attrition headroom). The flags behind "
        "it are shown in each tab. It is not a recommendation."
    )

# ---- Guided flow --------------------------------------------------------------
# Keep two settled snapshots, rather than using widget events, so button clicks
# and dialogs do not make the strip flicker. A sample/share restore explicitly
# starts a new baseline.
_advisor_snapshot = persistence.capture_deal_state()
if st.session_state.pop("_advisor_reset_snapshot", False):
    st.session_state["_advisor_last_snapshot"] = _advisor_snapshot
    st.session_state.pop("_advisor_previous_snapshot", None)
elif "_advisor_last_snapshot" not in st.session_state:
    st.session_state["_advisor_last_snapshot"] = _advisor_snapshot
elif _advisor_snapshot != st.session_state["_advisor_last_snapshot"]:
    st.session_state["_advisor_previous_snapshot"] = st.session_state["_advisor_last_snapshot"]
    st.session_state["_advisor_last_snapshot"] = _advisor_snapshot

_advisor_previous = st.session_state.get("_advisor_previous_snapshot")
_advisor_changes = advisor.diff_inputs(_advisor_previous, _advisor_snapshot) if _advisor_previous else []
_advisor_headline = advisor.headline(_advisor_snapshot, comps_df=_comps_df_active,
                                     include_estimated=_include_est)

# The verdict shown in the strip is the real one from the verdict bar above,
# remembered per snapshot, never advisor.py's rough approximation: two verdicts
# on one screen that can disagree would be worse than none.
_advisor_snap_key = repr(sorted(_advisor_snapshot.items()))
if st.session_state.get("_advisor_verdict_key") != _advisor_snap_key:
    st.session_state["_advisor_verdict_prev"] = (
        st.session_state.get("_advisor_verdict_now") if _advisor_previous else None)
    st.session_state["_advisor_verdict_key"] = _advisor_snap_key
st.session_state["_advisor_verdict_now"] = _verdict


def _fmt_headline(kind, value):
    if value is None:
        return "n/a"
    if kind == "irr":
        return f"{float(value) * 100:.1f}%"
    if kind == "dscr":
        return f"{float(value):.2f}x"
    return fmt_dollar(float(value))


def _headline_chip(label, kind, old, new, higher_is_better=True):
    """One 'was -> now' chip, colored by whether the buyer is better off.

    higher_is_better=None means neither direction is "good": cash to the seller
    is a trade between the two sides, so it is shown without a color.
    """
    if old is None or new is None:
        return ""
    if higher_is_better is None and abs(float(new) - float(old)) >= 1e-9:
        return (f'<span class="wc-chip">{label} {_fmt_headline(kind, old)} → '
                f'<b style="color:var(--c-text-strong);">{_fmt_headline(kind, new)}</b></span>')
    delta = (float(new) - float(old)) * (1 if higher_is_better else -1)
    if abs(float(new) - float(old)) < 1e-9:
        return (f'<span class="wc-chip">{label} <b>{_fmt_headline(kind, new)}</b> '
                f'<span class="wc-same">no change</span></span>')
    token = "positive" if delta > 0 else "negative"
    return (f'<span class="wc-chip">{label} {_fmt_headline(kind, old)} → '
            f'<b style="color:var(--c-{token});">{_fmt_headline(kind, new)}</b></span>')


if _advisor_changes:
    _old_headline = advisor.headline(_advisor_previous, comps_df=_comps_df_active,
                                     include_estimated=_include_est)
    _shown_changes = _advisor_changes[:3]
    _more_changes = len(_advisor_changes) - len(_shown_changes)
    _change_text = "; ".join(
        f"{_html.escape(str(c['label']))} {_html.escape(str(c['before']))} → "
        f"<b>{_html.escape(str(c['after']))}</b>" for c in _shown_changes)
    if _more_changes:
        _change_text += f" (+{_more_changes} more)"
    _chips = "".join([
        _headline_chip("5-yr IRR", "irr", _old_headline.get("irr_5y"), _advisor_headline.get("irr_5y")),
        _headline_chip("Debt coverage", "dscr", _old_headline.get("min_dscr"), _advisor_headline.get("min_dscr")),
        _headline_chip("Seller cash at close", "usd",
                       _old_headline.get("cash_to_seller_at_close"),
                       _advisor_headline.get("cash_to_seller_at_close"), higher_is_better=None),
    ])
    _v_prev = st.session_state.get("_advisor_verdict_prev")
    if _v_prev and _v_prev != _verdict:
        _rank = {"RECONSIDER": 0, "CAUTION": 1, "GO": 2}
        _v_token = "positive" if _rank.get(_verdict, 0) > _rank.get(_v_prev, 0) else "negative"
        _chips += (f'<span class="wc-chip">Verdict {_html.escape(_v_prev.title())} → '
                   f'<b style="color:var(--c-{_v_token});">{_html.escape(_verdict.title())}</b></span>')
    _strip_col, _undo_col = st.columns([6, 1], vertical_alignment="center")
    with _strip_col:
        st.markdown(
            '<div class="wc-strip"><div class="wc-head">Your last change</div>'
            f'<div class="wc-what">{_change_text}</div>'
            f'<div class="wc-chips">{_chips}</div></div>'.replace("$", "&#36;"),
            unsafe_allow_html=True,
        )
    with _undo_col:
        # Applying a suggestion is only safe to try if it is as easy to take back.
        if st.button("Undo", key="advisor_undo",
                     help="Put the inputs back the way they were before this change."):
            persistence.restore_deal_state(_advisor_previous, _queue_apply)
            st.rerun()

if st.session_state.get("_advisor_moves_cache_key") != _advisor_snap_key:
    st.session_state["_advisor_moves_cache_key"] = _advisor_snap_key
    st.session_state["_advisor_moves_cache"] = advisor.suggest_moves(
        _advisor_snapshot, comps_df=_comps_df_active, include_estimated=_include_est)
    st.session_state.pop("_advisor_max_price_result", None)
_advisor_moves = st.session_state.get("_advisor_moves_cache", [])

_currency_keys = {"aum", "revenue", "ebitda", "owner_comp", "purchase_price",
                  "consulting_fee", "noncompete", "integration", "synergies"}


def _apply_advisor_changes(changes):
    for _key, _value in changes.items():
        if _key in _currency_keys:
            _queue_apply(_key, f"{int(round(float(_value))):,}")
        else:
            _queue_apply(_key, _value)
    st.rerun()


_n_moves = len(_advisor_moves)
_moves_label = ("What to try next" if not _n_moves else
                f"What to try next: {_n_moves} idea{'s' if _n_moves != 1 else ''} tested on this deal")
# Open while the deal needs work; once it clears, get out of the way of the
# analysis below.
with st.expander(_moves_label, expanded=(_verdict != "GO")):
    if _advisor_moves:
        st.caption("The numbers show what each idea would do. Nothing changes until you apply one.")
        _move_cols = st.columns(len(_advisor_moves))
        for _col, _move in zip(_move_cols, _advisor_moves):
            _before_m, _after_m = _move["before"], _move["after"]
            _effect = "".join([
                _headline_chip("Coverage", "dscr", _before_m.get("min_dscr"), _after_m.get("min_dscr")),
                _headline_chip("IRR", "irr", _before_m.get("irr_5y"), _after_m.get("irr_5y")),
            ])
            if _move["verdict_after"] != _move["verdict_before"]:
                _effect += (f'<span class="wc-chip">Verdict '
                            f'{_html.escape(_move["verdict_before"].title())} → '
                            f'<b style="color:var(--c-positive);">'
                            f'{_html.escape(_move["verdict_after"].title())}</b></span>')
            with _col, st.container(border=True, height="stretch"):
                st.markdown(
                    f'<div class="wc-move-title">{_html.escape(_move["title"])}</div>'
                    f'<div class="wc-move-why">{_html.escape(_move["why"])}</div>'
                    f'<div class="wc-chips wc-chips--stack">{_effect}</div>'.replace("$", "&#36;"),
                    unsafe_allow_html=True,
                )
                if st.button("Apply", key=f"advisor_apply_{_move['key']}"):
                    _apply_advisor_changes(_move["changes"])
    else:
        if _verdict == "GO":
            st.caption("This deal clears the screen as it stands. Use the button "
                       "below to see how much room you have on price.")
        else:
            st.caption("No single adjustment improves this deal without making "
                       "something else worse. Try the price check below.")
    _mp_btn, _mp_out = st.columns([2, 3], vertical_alignment="center")
    with _mp_btn:
        if st.button("Find the highest price that still works", key="advisor_max_price"):
            st.session_state["_advisor_max_price_result"] = advisor.max_price_meeting(
                _advisor_snapshot, comps_df=_comps_df_active, include_estimated=_include_est)
    _max_result = st.session_state.get("_advisor_max_price_result")
    with _mp_out:
        if _max_result is None and "_advisor_max_price_result" in st.session_state:
            _low_h = advisor.headline(dict(_advisor_snapshot, purchase_price=1),
                                       comps_df=_comps_df_active,
                                       include_estimated=_include_est)
            _blocked = []
            if _low_h.get("min_dscr") is not None and _low_h["min_dscr"] < 1.25:
                _blocked.append("debt coverage")
            if _low_h.get("irr_5y") is None or _low_h["irr_5y"] < 0.20:
                _blocked.append("the five-year IRR")
            st.caption("No price works with this structure. What blocks it: " +
                       (" and ".join(_blocked) if _blocked else "the current assumptions") + ".")
        elif _max_result:
            st.markdown(
                f"You could pay up to **\\${_max_result['price']:,.0f}** and still clear "
                "a 20% five-year IRR and 1.25x debt coverage."
            )
            if st.button("Use this price", key="advisor_use_max_price"):
                _apply_advisor_changes({"purchase_price": _max_result["price"]})
        else:
            st.caption("The most you could pay and still clear a 20% five-year "
                       "IRR and 1.25x debt coverage.")

# Recurring revenue drives both the valuation multiple and the exit multiple.
# The slider starts at 0 so the app never invents a number, but an untouched 0
# is read by the engine as "no recurring revenue", which understates the firm.
if pct_recurring == 0:
    st.warning(
        "**Recurring revenue is set to 0%.** Most fee-based RIAs are 80–95% "
        "recurring. Set *% Recurring Revenue* in the sidebar, because valuation and "
        "exit value both depend on it."
    )

tab_summary, tab_financials, tab_returns, tab_integration, tab_memo = st.tabs([
    "Deal Summary", "Financials", "Returns & Stress", "Integration", "Deal Memo",
])

# ==============================================================================
# TAB 1 -- Deal Summary
# ==============================================================================
with tab_summary:
    # ---- Valuation Band (banker-MD memo, Part B) ----
    # The headline answer to "what is this firm worth?" — a defensible
    # range built from a multi-factor model the user can stress-test, NOT
    # a single price the user has to guess at.
    st.markdown('<div class="section-header">Estimated Valuation</div>', unsafe_allow_html=True)
    vb1, vb2, vb3 = st.columns(3)
    with vb1:
        st.markdown(metric_card("Low", fmt_dollar(valuation["low"]), "neutral"), unsafe_allow_html=True)
    with vb2:
        st.markdown(metric_card("Mid", fmt_dollar(valuation["mid"]), "accent"), unsafe_allow_html=True)
    with vb3:
        st.markdown(metric_card("High", fmt_dollar(valuation["high"]), "neutral"), unsafe_allow_html=True)
    _sel = ins.select_insight(deal_insights, "valuation")
    if _sel is not None:
        st.markdown(ins.render_insight(_sel, with_microviz=True), unsafe_allow_html=True)
    _f = valuation["factors"]
    # Two clean lines: methodology + factor breakdown + verdict. Avoiding
    # inline bold mid-sentence keeps the typography consistent with the
    # rest of the Streamlit captions on the page.
    # Escape $ signs so Streamlit's markdown doesn't treat them as MathJax
    # delimiters and render the surrounded text in italic math font.
    _adj = fmt_dollar(valuation['adj_ebitda']).replace("$", r"\$")
    _repl = fmt_dollar(valuation['replacement_cost']).replace("$", r"\$")
    st.caption(
        f"Multiple: {valuation['final_multiple']:.1f}× adjusted EBITDA "
        f"(base 7.0× × stacked multipliers). "
        f"Adjusted EBITDA {_adj} = EBITDA + Owner Comp − {_repl} replacement. "
        f"Band width ±{valuation['band_width']*100:.0f}%."
    )
    st.caption(
        "Factors — "
        f"Recurring {_f['recurring']:.2f}× · "
        f"Size {_f['size']:.2f}× · "
        f"Growth {_f['growth']:.2f}× · "
        f"Margin {_f['margin']:.2f}× · "
        # Book quality, geography and key-person dependence are real drivers of
        # an RIA multiple, but this app doesn't collect them — the engine holds
        # them at a neutral 1.00x. Listing them beside the four factors that DO
        # move implied they were assessed. Name them as not-yet-modeled instead.
        "Book / Geo / Key-person: not yet modeled (held neutral)"
    )
    # (Prose bid-vs-band verdict removed — the insight strip above carries it
    # with severity color and the band micro-viz; duplicating it as a caption
    # was the "numbers AND words to interpret" density problem.)
    if aum > 10e9:
        # The old copy cited Hellman & Friedman/Edelman, Stone Point/Mariner and
        # GTCR/Captrust at "16-22x EBITDA" as precedent. data/SOURCES.md rejects
        # exactly those deals as unverifiable "sources say" pricing — so the app
        # was contradicting its own provenance standard on screen. Directional
        # language only; if we can't source a number, we don't print one.
        st.caption(
            "Mega-RIA caveat: at \\$10B+ AUM, valuations are bespoke and driven by "
            "enterprise dynamics (PE rolls, equity stakes, sum-of-the-parts), and "
            "they typically clear well above the multiples this band models. Terms "
            "at this scale are rarely disclosed, so treat the band above as "
            "directional only and price from advisor-quoted precedent."
        )

    # ---- Suggested Deal Structure (banker memo, Part C) ----
    # Recommended upfront/note/earnout/rollover mix for this firm profile.
    # User can adopt with one click or keep adjusting sliders manually.
    st.markdown('<div class="section-header">Suggested Deal Structure</div>', unsafe_allow_html=True)
    sd = suggested_deal
    sd1, sd2, sd3, sd4 = st.columns(4)
    with sd1:
        st.markdown(metric_card("Upfront Cash", fmt_pct(sd['upfront']), "accent"), unsafe_allow_html=True)
    with sd2:
        st.markdown(metric_card("Seller Note", fmt_pct(sd['note']), "neutral"), unsafe_allow_html=True)
    with sd3:
        st.markdown(metric_card("Earnout", fmt_pct(sd['earnout']), "neutral"), unsafe_allow_html=True)
    with sd4:
        st.markdown(metric_card("Equity Rollover", fmt_pct(sd['rollover']), "neutral"), unsafe_allow_html=True)
    # Escape $ in the rationale strings so $200M / $1B references don't
    # trigger MathJax italics.
    _rationale_safe = sd['rationale'].replace("$", r"\$")
    st.caption(
        f"Profile · {sd['profile'].replace('_', ' ').title()}. {_rationale_safe} "
        f"Recommended note rate {sd['note_rate']*100:.1f}% over {sd['note_term']} years, "
        f"{sd['earnout_period']}-year earnout capped at {sd['earnout_cap_pct']}%, "
        f"{sd['standstill_years']}-year note standstill if bank-financed."
    )
    _apply_col, _ = st.columns([1, 3])
    with _apply_col:
        if st.button("Apply suggested splits", key="apply_suggested_deal", type="primary", use_container_width=True):
            # Queue the slider keys; _apply_pending() picks them up next rerun.
            _queue_apply("pct_upfront_cash", int(round(sd['upfront'] * 100)))
            _queue_apply("pct_seller_note", int(round(sd['note'] * 100)))
            _queue_apply("pct_earnout", int(round(sd['earnout'] * 100)))
            _queue_apply("pct_equity_rollover", int(round(sd['rollover'] * 100)))
            st.toast(f"Applied {sd['profile'].replace('_', ' ')} structure.", icon="✅")
            st.rerun()

    # ---- Comps Overlay (banker memo, Part D) ----
    # Anchor the firm's implied EBITDA multiple against a curated database
    # so a banker can read "where does this deal price vs comps" at a glance.
    # Frame + band are hoisted to the insight-layer block (single source of
    # truth shared with insights and the memo); estimates sit out of the band
    # unless the user opts in via the editor's toggle.
    comps_df = _comps_df_active
    if len(comps_df) > 0:
        st.markdown('<div class="section-header">Comparable Transactions</div>', unsafe_allow_html=True)
        band = _comps_band
        deal_ebitda_mult = (purchase_price / valuation["adj_ebitda"]) if valuation["adj_ebitda"] > 0 else 0

        ev = band.get("ev_ebitda")
        if ev is None:
            _n_conf = band.get("n_confirmed", 0)
            _n_excl = band.get("n_estimated_excluded", 0)
            if _n_excl > 0:
                st.caption(
                    f"Not enough confirmed deals to draw a band — the database "
                    f"holds {_n_conf} deal{'s' if _n_conf != 1 else ''} with "
                    f"publicly disclosed terms ({_n_excl} estimate"
                    f"{'s' if _n_excl != 1 else ''} excluded). Real RIA deal "
                    "terms are rarely public; a thin N here is the honest "
                    "picture. Add your own comps below, or include the "
                    "estimated rows to see a modeled band."
                )
            else:
                st.caption(
                    f"Too few comps in the {band['aum_tier']} x {band['recurring_tier']} slice "
                    "to produce a meaningful band. Showing the full transaction table below."
                )
        else:
            if ev["p25"] <= deal_ebitda_mult <= ev["p75"]:
                deal_class, verdict = "positive", "in band"
            elif abs(deal_ebitda_mult - ev["median"]) < 0.5:
                deal_class, verdict = "neutral", "near band edge"
            elif deal_ebitda_mult > ev["p75"]:
                deal_class, verdict = "negative", "above band"
            else:
                deal_class, verdict = "negative", "below band"

            cb1, cb2, cb3, cb4 = st.columns(4)
            with cb1:
                st.markdown(metric_card("P25 EV/EBITDA", f"{ev['p25']:.1f}x", "neutral"), unsafe_allow_html=True)
            with cb2:
                st.markdown(metric_card("Median EV/EBITDA", f"{ev['median']:.1f}x", "accent"), unsafe_allow_html=True)
            with cb3:
                st.markdown(metric_card("P75 EV/EBITDA", f"{ev['p75']:.1f}x", "neutral"), unsafe_allow_html=True)
            with cb4:
                st.markdown(
                    metric_card(f"Your Deal ({verdict})", f"{deal_ebitda_mult:.1f}x", deal_class),
                    unsafe_allow_html=True,
                )

            _slice_label = f"{band['aum_tier']} AUM x {band['recurring_tier']} recurring"
            _fallback_note = " (widened — primary slice was thin)" if band["fallback"] else ""
            st.caption(
                f"Band drawn from N = {band['n_used']} deals in the {_slice_label} slice"
                f"{_fallback_note}. EV/EBITDA shown; EV/Revenue available in the table below."
            )

        plot_df = comps_df.dropna(subset=["ev_ebitda_multiple", "seller_aum"]).copy()
        # Keep the chart consistent with what the band actually used: when
        # estimates are excluded from the benchmark, hide them here too and
        # say so, instead of plotting 39 dots against a 4-deal band.
        _n_hidden = 0
        if not _include_est and "is_estimated" in plot_df.columns:
            _n_before = len(plot_df)
            plot_df = plot_df[~plot_df["is_estimated"].fillna(True).astype(bool)]
            _n_hidden = _n_before - len(plot_df)
        if len(plot_df) > 0:
            try:
                fig_scatter = px.scatter(
                    plot_df,
                    x="seller_aum",
                    y="ev_ebitda_multiple",
                    color="recurring_tier",
                    symbol="channel",
                    hover_data={
                        "buyer": True, "seller": True,
                        "date": "|%Y-%m-%d", "seller_aum": ":,.0f",
                        "ev_ebitda_multiple": ":.1f",
                        "ev_revenue_multiple": ":.2f",
                    },
                    log_x=True,
                    color_discrete_sequence=COLORS,
                    labels={
                        "seller_aum": "Seller AUM ($, log)",
                        "ev_ebitda_multiple": "EV / EBITDA Multiple",
                        "recurring_tier": "Recurring",
                        "channel": "Channel",
                    },
                )
                fig_scatter.update_traces(marker=dict(size=10, opacity=0.78,
                                                     line=dict(color=theme.CHART_NEUTRAL, width=0.5)))
                if valuation["adj_ebitda"] > 0:
                    fig_scatter.add_trace(go.Scatter(
                        x=[aum], y=[deal_ebitda_mult],
                        mode="markers",
                        name="Your Deal",
                        marker=dict(symbol="star", size=22, color=COLORS[2],
                                    line=dict(color=theme.CHART_NEUTRAL, width=1.5)),
                        hovertemplate=(
                            "Your Deal<br>AUM: $%{x:,.0f}<br>"
                            "EV/EBITDA: %{y:.1f}x<extra></extra>"
                        ),
                    ))
                fig_scatter.update_layout(**plotly_layout(),
                                          title="Peer Transactions — EV/EBITDA by Seller AUM",
                                          height=420)
                st.plotly_chart(fig_scatter, use_container_width=True)
                if _n_hidden:
                    st.caption(
                        f"{_n_hidden} estimated deals hidden from this chart — "
                        "flip the toggle in the browser below to plot them too."
                    )
            except Exception as _e:
                st.caption(f"(Peer scatter unavailable: {type(_e).__name__})")

        with st.expander("Browse transaction database", expanded=False):
            render_comps_editor()

        _est_flags = (
            comps_df["is_estimated"].fillna(True).astype(bool)
            if "is_estimated" in comps_df.columns
            else pd.Series(False, index=comps_df.index)
        )
        _n_est_rows = int(_est_flags.sum())
        _n_conf_rows = len(comps_df) - _n_est_rows
        st.caption(
            f"{_n_conf_rows} of these {len(comps_df)} deals have publicly "
            f"disclosed or derivable terms (sources and arithmetic in "
            f"data/SOURCES.md); the other {_n_est_rows} are flagged estimates "
            "and sit out of the benchmark unless you opt them in above. "
            "Private mid-market deals rarely disclose terms and may trade "
            "0.5-1.0x below these headline transactions."
        )

    st.markdown('<div class="section-header">Purchase Price & Implied Multiples</div>', unsafe_allow_html=True)

    c1, c2, c3, c4, c5 = st.columns(5)
    with c1:
        # Price is the user's anchor — render with accent color so the eye
        # lands there first across the row.
        st.markdown(metric_card("Price", fmt_dollar(purchase_price), "accent"), unsafe_allow_html=True)
    with c2:
        st.markdown(metric_card("Rev Multiple", f"{multiples['revenue_multiple']:.2f}x", "neutral"), unsafe_allow_html=True)
    with c3:
        st.markdown(metric_card("% of AUM", f"{multiples['aum_multiple']:.2f}%", "neutral"), unsafe_allow_html=True)
    with c4:
        st.markdown(metric_card("EBOC Multiple", f"{multiples['eboc_multiple']:.2f}x", "neutral"), unsafe_allow_html=True)
    with c5:
        price_per_client = purchase_price / num_clients if num_clients else 0
        st.markdown(metric_card("Price / Client", fmt_dollar(price_per_client), "neutral"), unsafe_allow_html=True)

    st.markdown('<div class="section-header">Owner-Adjusted Earnings (EBOC)</div>', unsafe_allow_html=True)
    st.caption(
        "EBOC is earnings before owner compensation: EBITDA, plus what the owner "
        "is paid today, minus what a market-rate replacement would cost. It is "
        "the earnings figure a buyer actually acquires."
    )
    ec1, ec2, ec3, ec4 = st.columns(4)
    with ec1:
        st.markdown(metric_card("EBITDA", fmt_dollar(ebitda), "neutral"), unsafe_allow_html=True)
    with ec2:
        # Owner Comp Adj uses the AUM-scaled replacement cost, not the flat
        # $200K constant — otherwise EBOC display disagrees with the engine.
        st.markdown(metric_card("Owner Comp Adj.", fmt_dollar(owner_comp - replacement_cost), "neutral"), unsafe_allow_html=True)
    with ec3:
        st.markdown(metric_card("EBOC", fmt_dollar(eboc), "positive"), unsafe_allow_html=True)
    with ec4:
        margin = ebitda / annual_revenue if annual_revenue else 0
        st.markdown(metric_card("EBITDA Margin", fmt_pct(margin), "positive" if margin > 0.3 else "neutral"), unsafe_allow_html=True)

    st.markdown('<div class="section-header">Deal Structure</div>', unsafe_allow_html=True)

    components = ["Upfront Cash", "Seller Note", "Earnout", "Equity Rollover"]
    values = [
        purchase_price * pct_upfront_cash,
        purchase_price * pct_seller_note,
        purchase_price * pct_earnout,
        purchase_price * pct_equity_rollover,
    ]

    fig_waterfall = go.Figure(go.Waterfall(
        name="Deal Structure",
        orientation="v",
        x=components + ["Total"],
        y=values + [0],
        measure=["relative"] * len(components) + ["total"],
        connector=dict(line=dict(color=theme.CHART_NEUTRAL)),
        increasing=dict(marker=dict(color=COLORS[0])),
        totals=dict(marker=dict(color=COLORS[1])),
        text=[fmt_dollar(v) for v in values] + [fmt_dollar(purchase_price)],
        textposition="outside",
    ))
    fig_waterfall.update_layout(**plotly_layout(), title="Deal Structure Waterfall", height=400,
                                yaxis=dict(tickformat="$,.0f"))
    st.plotly_chart(fig_waterfall, use_container_width=True)

    st.markdown('<div class="section-header">Key Return Metrics</div>', unsafe_allow_html=True)
    k1, k2, k3, k4 = st.columns(4)

    # IRR / CoC come back as None when the buyer has no equity at risk
    # (100% leverage or 0% upfront) — show 'n/a' so a junior analyst can't
    # screenshot a misleading thousands-of-percent figure.
    #
    # None was never the only way to get one. The engine's Newton solver
    # returns finite garbage (~1e15) when the cash flows never change sign,
    # and this card printed it in GREEN — "5-Year IRR = 286746111107328000.0%"
    # — directly beside the red insight strip saying the number is meaningless.
    # irr_is_meaningful() is the shared gate every IRR surface now goes through.
    irr5 = returns.get("irr_yr5")
    if not ins.irr_is_meaningful(irr5):
        irr_display, irr_class = "n/a", "neutral"
    else:
        irr_display = fmt_pct(irr5)
        irr_class = "positive" if irr5 > 0.15 else ("neutral" if irr5 > 0 else "negative")
    with k1:
        st.markdown(metric_card("5-Year IRR", irr_display, irr_class), unsafe_allow_html=True)
    with k2:
        coc5 = returns.get("coc_yr5")
        if coc5 is None:
            coc_display, coc_class = "n/a", "neutral"
        else:
            coc_display, coc_class = f"{coc5:.2f}x", "positive" if coc5 > 1 else "negative"
        # Operating cash only: exit proceeds are in the IRR, not in this tile.
        st.markdown(metric_card("5-Yr Cash Return, pre-exit", coc_display, coc_class), unsafe_allow_html=True)
    with k3:
        st.markdown(metric_card("Breakeven Year", str(returns["breakeven_year"]), "neutral"), unsafe_allow_html=True)
    with k4:
        # DSCR is NaN in years with no debt — show 'n/a' instead of 0.00x
        # which a credit reviewer reads as a covenant breach.
        yr1_dscr = dscr.iloc[0] if len(dscr) > 0 else float("nan")
        import math as _m
        if _m.isnan(yr1_dscr):
            dscr_display, dscr_class = "n/a", "neutral"
        else:
            dscr_display, dscr_class = f"{yr1_dscr:.2f}x", "positive" if yr1_dscr > 1.25 else "negative"
        st.markdown(metric_card("Year 1 DSCR", dscr_display, dscr_class), unsafe_allow_html=True)

    # Transition comp summary if applicable
    if consulting_annual > 0 or noncompete_total > 0:
        st.markdown('<div class="section-header">Seller Transition Costs (Buyer Expense)</div>', unsafe_allow_html=True)
        t1, t2, t3 = st.columns(3)
        total_consulting = consulting_annual * consulting_years
        with t1:
            st.markdown(metric_card("Consulting Total", fmt_dollar(total_consulting), "neutral"), unsafe_allow_html=True)
        with t2:
            st.markdown(metric_card("Non-Compete Total", fmt_dollar(noncompete_total), "neutral"), unsafe_allow_html=True)
        with t3:
            st.markdown(metric_card("Total Transition", fmt_dollar(total_consulting + noncompete_total), "negative"), unsafe_allow_html=True)


# ==============================================================================
# TAB 2 -- Pro Forma Financials
# ==============================================================================
with tab_financials:
    st.markdown('<div class="section-header">5-Year Pro Forma P&L</div>', unsafe_allow_html=True)

    display_pf = pro_forma[pro_forma["year"] <= 5].copy()
    pf_cols = ["year", "revenue", "expenses", "transition_comp", "integration_costs",
               "ebitda", "debt_service", "seller_note_payment"]

    # Conditionally show tax benefit column
    if tax_rate > 0:
        pf_cols += ["tax_benefit", "net_cash_flow"]
        col_names = ["Year", "Revenue", "Expenses", "Transition", "Integration",
                     "EBITDA", "Debt Svc", "Note Pmt", "Tax Benefit", "Net Cash Flow"]
    else:
        pf_cols += ["net_cash_flow"]
        col_names = ["Year", "Revenue", "Expenses", "Transition", "Integration",
                     "EBITDA", "Debt Svc", "Note Pmt", "Net Cash Flow"]

    display_pf_fmt = display_pf[pf_cols].copy()
    for col in display_pf_fmt.columns:
        if col != "year":
            display_pf_fmt[col] = display_pf_fmt[col].apply(fmt_dollar_full)
    display_pf_fmt.columns = col_names
    st.dataframe(display_pf_fmt, use_container_width=True, hide_index=True)
    _sel = ins.select_insight(deal_insights, "financials")
    if _sel is not None:
        st.markdown(ins.render_insight(_sel, with_microviz=True), unsafe_allow_html=True)

    # Combined entity view
    if show_combined and buyer_revenue > 0:
        st.markdown('<div class="section-header">Combined Entity Pro Forma</div>', unsafe_allow_html=True)
        combined = display_pf[["year", "revenue", "ebitda"]].copy()
        combined["buyer_revenue"] = buyer_revenue * ((1 + 0.03) ** combined["year"])
        combined["buyer_ebitda"] = combined["buyer_revenue"] * buyer_margin
        combined["combined_revenue"] = combined["revenue"] + combined["buyer_revenue"]
        combined["combined_ebitda"] = combined["ebitda"] + combined["buyer_ebitda"]
        combined["combined_aum"] = [
            aum * ((1 + rev_growth - (attrition_rate if yr <= 2 else 0)) ** yr)
            + buyer_aum * ((1 + 0.03) ** yr)
            for yr in combined["year"]
        ]

        comb_fmt = combined[["year", "combined_revenue", "combined_ebitda", "combined_aum"]].copy()
        for col in comb_fmt.columns:
            if col != "year":
                comb_fmt[col] = comb_fmt[col].apply(fmt_dollar_full)
        comb_fmt.columns = ["Year", "Combined Revenue", "Combined EBITDA", "Combined AUM"]
        st.dataframe(comb_fmt, use_container_width=True, hide_index=True)

    # Revenue and cash flow chart
    st.markdown('<div class="section-header">Revenue & Cash Flow Trajectory</div>', unsafe_allow_html=True)
    fig_pf = go.Figure()
    pf5 = pro_forma[pro_forma["year"] <= 5]
    fig_pf.add_trace(go.Scatter(
        x=pf5["year"], y=pf5["revenue"], name="Revenue",
        line=dict(color=COLORS[0], width=3), mode="lines+markers",
    ))
    fig_pf.add_trace(go.Scatter(
        x=pf5["year"], y=pf5["net_cash_flow"], name="Net Cash Flow",
        line=dict(color=COLORS[1], width=3), mode="lines+markers",
    ))
    fig_pf.add_trace(go.Scatter(
        x=pf5["year"], y=pf5["ebitda"], name="EBITDA",
        line=dict(color=COLORS[2], width=2, dash="dash"), mode="lines+markers",
    ))
    if tax_rate > 0:
        fig_pf.add_trace(go.Scatter(
            x=pf5["year"], y=pf5["pretax_cash_flow"], name="Pre-Tax Cash Flow",
            line=dict(color=COLORS[4], width=2, dash="dot"), mode="lines+markers",
        ))
    fig_pf.update_layout(
        **plotly_layout(),
        title="5-Year Financial Trajectory",
        yaxis_title="Dollars ($)",
        xaxis_title="Year",
        height=450,
        yaxis=dict(tickformat="$,.0f"),
    )
    fig_pf.update_traces(hovertemplate="%{fullData.name}<br>Year %{x}<br>$%{y:,.0f}<extra></extra>")
    st.plotly_chart(fig_pf, use_container_width=True)


# ==============================================================================
# TAB 3 -- Sensitivity Analysis
# ==============================================================================
with tab_returns:
    base_params = dict(
        revenue=annual_revenue, ebitda=ebitda, owner_comp=owner_comp,
        growth_rate=rev_growth, attrition_rate=attrition_rate, aum=aum,
        # pct_recurring was omitted here, so both heatmaps silently defaulted
        # to 100% recurring — a 6.0x exit multiple regardless of the slider.
        # The returns insight on this same tab uses the real value, so the
        # strip and the grid beneath it could disagree on one screen.
        pct_recurring=pct_recurring,
        purchase_price=purchase_price, pct_upfront=pct_upfront_cash,
        pct_seller_note=pct_seller_note, note_rate=note_rate, note_term=note_term,
        pct_earnout=pct_earnout, earnout_period=earnout_period,
        pct_equity_rollover=pct_equity_rollover, pct_self_funded=pct_self_funded,
        loan_rate=loan_rate, loan_term=loan_term,
        integration_costs=integration_costs, annual_synergies=annual_synergies,
        additional_staff=additional_staff, years=7,
        loan_io_years=loan_io_years, loan_balloon=loan_balloon,
        loan_amort_years=loan_amort_years,
        note_standstill_years=note_standstill,
        note_io_during_standstill=note_io_standstill,
        consulting_annual=consulting_annual, consulting_years=consulting_years,
        noncompete_total=noncompete_total, noncompete_years=noncompete_years,
        tax_rate=tax_rate,
        synergy_schedule=_active_synergy_schedule,
    )

    _sel = ins.select_insight(deal_insights, "returns")
    if _sel is not None:
        st.markdown(ins.render_insight(_sel, with_microviz=True), unsafe_allow_html=True)

    st.markdown('<div class="section-header">IRR Sensitivity: Revenue Multiple vs. Client Attrition</div>', unsafe_allow_html=True)

    multiples_range = [round(x, 1) for x in np.arange(1.0, 4.1, 0.5)]
    attrition_range = [round(x, 2) for x in np.arange(0.0, 0.16, 0.03)]

    irr_table = sensitivity_irr(base_params, multiples_range, attrition_range)

    # Mask cells where the Newton solver diverged (no sign change in the cash
    # flows -> "IRRs" of 1e21). Two reasons this can't just be a text fix:
    #
    #  1. The number is meaningless, and this grid printed it — "7102650231
    #     585600700416.0%" — the same defect the metric card had.
    #  2. Worse, z feeds Plotly's AUTOSCALED colorscale. One garbage cell
    #     stretched the range to -15 .. 7.1e21, collapsing every real cell to
    #     colour position ~1e-20. The grid inverted: the genuine 62% IRR
    #     winner rendered RED while the mathematically impossible cell
    #     rendered GREEN. A reader would pick exactly the wrong deal.
    #
    # NaN keeps the cell out of the autoscale entirely and renders as a gap.
    _irr_ok = np.array([[ins.irr_is_meaningful(v) for v in row]
                        for row in irr_table.values])
    _irr_z = np.where(_irr_ok, irr_table.values.astype(float) * 100, np.nan)
    _irr_txt = [[f"{v*100:.1f}%" if ok else "n/a"
                 for v, ok in zip(row, ok_row)]
                for row, ok_row in zip(irr_table.values, _irr_ok)]
    _n_masked = int((~_irr_ok).sum())

    fig_hm1 = go.Figure(go.Heatmap(
        z=_irr_z,
        x=[f"{a*100:.0f}%" for a in irr_table.columns],
        y=[f"{m:.1f}x" for m in irr_table.index],
        colorscale=[[0, "#fc8181"], [0.5, "#fefcbf"], [1, "#48bb78"]],
        text=_irr_txt,
        texttemplate="%{text}",
        textfont=dict(size=11),
        colorbar=dict(title="IRR %"),
    ))
    fig_hm1.update_layout(
        **plotly_layout(),
        title="5-Year IRR by Multiple & Attrition Rate",
        xaxis_title="Client Attrition Rate",
        yaxis_title="Revenue Multiple",
        height=400,
    )
    st.plotly_chart(fig_hm1, use_container_width=True)
    if _n_masked:
        # Don't leave gaps unexplained — a blank cell reads as a bug otherwise.
        st.caption(
            f"{_n_masked} of {_irr_ok.size} cells show n/a: at those "
            f"assumptions the deal never returns the buyer's equity, so a "
            f"five-year IRR doesn't exist to plot."
        )

    st.markdown('<div class="section-header">Breakeven Sensitivity: Growth Rate vs. Revenue Multiple</div>', unsafe_allow_html=True)

    growth_range = [round(x, 2) for x in np.arange(0.0, 0.11, 0.02)]
    multiples_range2 = [round(x, 1) for x in np.arange(1.0, 4.1, 0.5)]

    be_table = sensitivity_breakeven(base_params, growth_range, multiples_range2)

    fig_hm2 = go.Figure(go.Heatmap(
        z=be_table.values,
        x=[f"{m:.1f}x" for m in be_table.columns],
        y=[f"{g*100:.0f}%" for g in be_table.index],
        colorscale=[[0, "#48bb78"], [0.5, "#fefcbf"], [1, "#fc8181"]],
        text=[[f"Yr {int(v)}" if v < 8 else ">7" for v in row] for row in be_table.values],
        texttemplate="%{text}",
        textfont=dict(size=11),
        colorbar=dict(title="Years"),
    ))
    fig_hm2.update_layout(
        **plotly_layout(),
        title="Breakeven Year by Growth Rate & Multiple",
        xaxis_title="Revenue Multiple",
        yaxis_title="Revenue Growth Rate",
        height=400,
    )
    st.plotly_chart(fig_hm2, use_container_width=True)


# ==============================================================================
# TAB 4 -- Earnout & Seller Economics
# ==============================================================================
with tab_returns:
    # Re-enter the same tab to append Earnout content after Sensitivity.
    st.divider()
    total_earnout_amount = purchase_price * pct_earnout

    st.markdown('<div class="section-header">Earnout Payout Scenarios</div>', unsafe_allow_html=True)

    # Show earnout config
    cfg1, cfg2, cfg3, cfg4 = st.columns(4)
    with cfg1:
        st.markdown(metric_card("Metric", earnout_metric.split()[0], "neutral"), unsafe_allow_html=True)
    with cfg2:
        st.markdown(metric_card("Floor", f"{earnout_floor}%", "neutral"), unsafe_allow_html=True)
    with cfg3:
        st.markdown(metric_card("Cap", f"{earnout_cap}%", "neutral"), unsafe_allow_html=True)
    with cfg4:
        st.markdown(metric_card("Vesting", "Cliff" if earnout_cliff else "Annual", "neutral"), unsafe_allow_html=True)

    e1, e2, e3 = st.columns(3)
    for idx, (col, sc) in enumerate(zip([e1, e2, e3], earnout_scenarios)):
        with col:
            color = ["neutral", "positive", "negative"][idx]
            st.markdown(metric_card(
                sc["scenario"],
                f"{fmt_dollar(sc['total_payout'])} ({sc['pct_of_max']:.0f}%)",
                color,
            ), unsafe_allow_html=True)

    # Earnout bar chart
    fig_earnout = go.Figure()
    for idx, sc in enumerate(earnout_scenarios):
        fig_earnout.add_trace(go.Bar(
            x=list(range(1, len(sc["yearly_payouts"]) + 1)),
            y=sc["yearly_payouts"],
            name=sc["scenario"],
            marker_color=COLORS[idx],
        ))
    fig_earnout.update_layout(
        **plotly_layout(),
        title="Earnout Payouts by Year & Scenario",
        xaxis_title="Year", yaxis_title="Earnout Payment ($)",
        barmode="group", height=400,
        yaxis=dict(tickformat="$,.0f"),
    )
    st.plotly_chart(fig_earnout, use_container_width=True)

    # Seller total proceeds timeline
    st.markdown('<div class="section-header">Total Seller Proceeds Timeline</div>', unsafe_allow_html=True)
    st.caption("Includes: upfront cash + seller note payments + earnout + consulting fees + non-compete payments")

    fig_seller = go.Figure()
    for sc_name in seller_proceeds["scenario"].unique():
        sc_data = seller_proceeds[seller_proceeds["scenario"] == sc_name]
        fig_seller.add_trace(go.Scatter(
            x=sc_data["year"], y=sc_data["cumulative_proceeds"],
            name=sc_name, mode="lines+markers",
        ))
    fig_seller.add_hline(y=purchase_price, line_dash="dash", line_color=COLORS[3],
                         annotation_text="Purchase Price")
    fig_seller.update_layout(
        **plotly_layout(),
        title="Cumulative Seller Proceeds (All Sources)",
        xaxis_title="Year", yaxis_title="Cumulative Proceeds ($)",
        height=400,
        yaxis=dict(tickformat="$,.0f"),
    )
    fig_earnout.update_traces(hovertemplate="%{fullData.name}<br>Year %{x}<br>$%{y:,.0f}<extra></extra>")
    fig_seller.update_traces(hovertemplate="%{fullData.name}<br>Year %{x}<br>$%{y:,.0f}<extra></extra>")
    st.plotly_chart(fig_seller, use_container_width=True)

    # Seller note amortization
    st.markdown('<div class="section-header">Seller Note Amortization Schedule</div>', unsafe_allow_html=True)
    if len(note_amort) > 0:
        if note_standstill > 0:
            st.caption(f"Standstill period: {note_standstill} years ({'interest-only' if note_io_standstill else 'PIK accrual'})")
        note_fmt = note_amort.copy()
        for col in note_fmt.columns:
            if col not in ("year",):
                note_fmt[col] = note_fmt[col].apply(fmt_dollar_full)
        note_fmt.columns = ["Year", "Beginning Balance", "Payment", "Interest", "Principal", "Ending Balance", "Balloon"]
        st.dataframe(note_fmt, use_container_width=True, hide_index=True)
    else:
        st.info("No seller note in deal structure.")


# ==============================================================================
# TAB 5 -- Debt Analysis
# ==============================================================================
with tab_financials:
    # Re-enter the same tab to append Debt content after Pro Forma.
    st.divider()
    st.markdown('<div class="section-header">Loan Amortization Schedule</div>', unsafe_allow_html=True)

    # Show loan config summary
    loan_features = []
    if loan_io_years > 0:
        loan_features.append(f"{loan_io_years}-year IO period")
    if loan_balloon:
        loan_features.append(f"Balloon at maturity (amortized over {loan_amort_years} yrs)")
    if loan_features:
        st.caption("Loan features: " + " | ".join(loan_features))

    if len(loan_amort) > 0:
        loan_fmt = loan_amort.copy()
        has_balloon = "balloon_payment" in loan_fmt.columns and loan_fmt["balloon_payment"].sum() > 0
        fmt_cols = [c for c in loan_fmt.columns if c != "year"]
        for col in fmt_cols:
            loan_fmt[col] = loan_fmt[col].apply(fmt_dollar_full)

        if has_balloon:
            loan_fmt.columns = ["Year", "Beg Balance", "Payment", "Interest", "Principal", "End Balance", "Balloon"]
        else:
            loan_fmt = loan_fmt.drop(columns=["balloon_payment"], errors="ignore")
            loan_fmt.columns = ["Year", "Beg Balance", "Payment", "Interest", "Principal", "End Balance"]
        st.dataframe(loan_fmt, use_container_width=True, hide_index=True)

        # Principal vs Interest chart
        st.markdown('<div class="section-header">Principal vs. Interest Over Time</div>', unsafe_allow_html=True)
        fig_debt = go.Figure()
        fig_debt.add_trace(go.Bar(
            x=loan_amort["year"], y=loan_amort["principal_paid"],
            name="Principal", marker_color=COLORS[0],
        ))
        fig_debt.add_trace(go.Bar(
            x=loan_amort["year"], y=loan_amort["interest"],
            name="Interest", marker_color=COLORS[3],
        ))
        if "balloon_payment" in loan_amort.columns and loan_amort["balloon_payment"].sum() > 0:
            fig_debt.add_trace(go.Bar(
                x=loan_amort["year"], y=loan_amort["balloon_payment"],
                name="Balloon", marker_color=COLORS[2],
            ))
        fig_debt.update_layout(
            **plotly_layout(),
            title="Loan Amortization: Principal vs Interest",
            xaxis_title="Year", yaxis_title="Dollars ($)",
            barmode="stack", height=400,
            yaxis=dict(tickformat="$,.0f"),
        )
        fig_debt.update_traces(hovertemplate="%{fullData.name}<br>Year %{x}<br>$%{y:,.0f}<extra></extra>")
        st.plotly_chart(fig_debt, use_container_width=True)
    else:
        st.info("No debt financing in deal structure (100% self-funded).")

    # DSCR by year
    st.markdown('<div class="section-header">Debt Service Coverage Ratio (DSCR)</div>', unsafe_allow_html=True)

    max_debt_yr = max(loan_term, note_term + note_standstill)
    dscr_data = pro_forma[["year", "dscr"]].copy()
    dscr_data = dscr_data[dscr_data["year"] <= max_debt_yr]

    if len(dscr_data) > 0 and dscr_data["dscr"].sum() > 0:
        fig_dscr = go.Figure()
        fig_dscr.add_trace(go.Bar(
            x=dscr_data["year"], y=dscr_data["dscr"],
            marker_color=[COLORS[1] if d >= 1.25 else COLORS[3] for d in dscr_data["dscr"]],
            text=[f"{d:.2f}x" for d in dscr_data["dscr"]],
            textposition="outside",
        ))
        fig_dscr.add_hline(y=1.25, line_dash="dash", line_color=COLORS[2],
                           annotation_text="1.25x Target")
        fig_dscr.update_layout(
            **plotly_layout(),
            title="DSCR by Year",
            xaxis_title="Year", yaxis_title="DSCR",
            height=400, showlegend=False,
        )
        st.plotly_chart(fig_dscr, use_container_width=True)
    else:
        st.info("No debt service to analyze.")


# ==============================================================================
# TAB 7 -- Integration Strategy (banker-MD memo, Part E)
# ==============================================================================
with tab_integration:
    st.markdown(
        '<div class="section-header">Integration Strategy</div>',
        unsafe_allow_html=True,
    )
    st.caption(
        "What the deal is worth *after* you close it. Two levers create value: "
        "cost takeout (eliminate overlapping seats, systems, and overhead) and "
        "revenue uplift (harmonize fees, sell additional services to the "
        "acquired book). Both ramp over years 1-3; both cost money to capture."
    )

    if use_manual_integration:
        st.warning(
            "Manual override is ON in the sidebar. The pro forma is using your "
            "flat integration cost and annual synergy inputs, not the schedule "
            "below. Turn the override off to see this framework drive the deal."
        )

    # ---- Inputs ----
    # Streamlit forbids passing BOTH value= and a key= that's already in
    # session_state. We use widget-specific keys (_w_*) and write the canonical
    # value back to the shared session_state key after the widget renders.
    st.markdown("#### Inputs")
    in1, in2 = st.columns(2)
    with in1:
        st.markdown("**Target firm**")
        _auto_expense = max(0.0, float(annual_revenue) - float(ebitda))
        _default_exp = int(st.session_state.get("int_expense_base", _auto_expense))
        if not isinstance(st.session_state.get("_w_int_expense_base"), str):
            st.session_state["_w_int_expense_base"] = f"{int(st.session_state.get('_w_int_expense_base', _default_exp)):,}"
        st.session_state.setdefault("_w_int_expense_base", f"{_default_exp:,}")
        st.session_state.setdefault("__w_int_expense_base_previous_valid",
                                    st.session_state["_w_int_expense_base"])
        st.text_input(
            "Target's annual expenses ($)",
            key="_w_int_expense_base",
            help="The target firm's total operating expenses before owner "
                 "comp adjustments. We pre-fill this from Revenue − EBITDA "
                 "as a starting point; override with the actual figure from "
                 "the target's financials if you have it.",
            on_change=_format_numeric_input,
            args=("_w_int_expense_base", "currency"),
        )
        if (_e := st.session_state.pop("__w_int_expense_base_format_error", None)):
            st.error(_e)
        _int_expense_base_w = parse_number(st.session_state.get("_w_int_expense_base"), _default_exp)
        st.session_state["int_expense_base"] = _int_expense_base_w
        st.caption(
            f"Starting value: \\${_auto_expense:,.0f} "
            f"(your inputs: revenue \\${annual_revenue:,.0f} − EBITDA \\${ebitda:,.0f}). "
            "Edit if diligence shows a different number."
        )
    with in2:
        st.markdown("**What the buyer already has** (limits overlap synergies)")
        _bp_compliance = st.checkbox(
            "Compliance & CCO function",
            value=st.session_state.get("int_buyer_compliance", True),
            key="_w_int_buyer_compliance",
            help="If the buyer already has its own Chief Compliance Officer, "
                 "legal team, and ADV registration, the target's redundant "
                 "headcount can be cut.")
        _bp_tech = st.checkbox(
            "Overlapping tech stack (CRM, portfolio accounting)",
            value=st.session_state.get("int_buyer_tech", True),
            key="_w_int_buyer_tech")
        _bp_backoffice = st.checkbox(
            "Back-office operations team",
            value=st.session_state.get("int_buyer_backoffice", True),
            key="_w_int_buyer_backoffice")
        _bp_planning = st.checkbox(
            "Financial planning shop",
            value=st.session_state.get("int_buyer_planning", False),
            key="_w_int_buyer_planning",
            help="A buyer with an in-house planning team can sell additional "
                 "services to the acquired book, expanding wallet share.")
        st.session_state["int_buyer_compliance"] = _bp_compliance
        st.session_state["int_buyer_tech"] = _bp_tech
        st.session_state["int_buyer_backoffice"] = _bp_backoffice
        st.session_state["int_buyer_planning"] = _bp_planning

    sl1, sl2, sl3 = st.columns(3)
    with sl1:
        _cot = st.slider(
            "Cost takeout (% of target expenses)",
            min_value=10.0, max_value=18.0,
            value=float(st.session_state.get("int_cost_takeout_pct", 0.14)) * 100,
            step=0.5, key="_w_int_cost_takeout_pct",
            help="Realistic capture from eliminating overlapping seats, "
                 "tech licenses, office space, and back-office workflows. "
                 "Industry benchmark: 10-18% of the target's expense base.",
        ) / 100
        st.session_state["int_cost_takeout_pct"] = _cot
    with sl2:
        _rev = st.slider(
            "Revenue uplift (% of target revenue)",
            min_value=5.0, max_value=10.0,
            value=float(st.session_state.get("int_revenue_uplift_pct", 0.07)) * 100,
            step=0.5, key="_w_int_revenue_uplift_pct",
            help="Fee harmonization on the acquired book + additional "
                 "services (planning, tax, insurance) + brand-driven referrals. "
                 "Realistic by year 3: 5-10% of target revenue.",
        ) / 100
        st.session_state["int_revenue_uplift_pct"] = _rev
    with sl3:
        _cap = st.slider(
            "One-time capture cost (× annual synergy run-rate)",
            min_value=1.0, max_value=1.5,
            value=float(st.session_state.get("int_capture_multiple", 1.25)),
            step=0.05, key="_w_int_capture_multiple",
            help="Severance, tech migration, advisor retention bonuses, "
                 "and dual-running systems during the transition. Industry "
                 "rule of thumb: \\$1.00-1.50 of one-time spend per \\$1.00 of "
                 "annual run-rate synergy. Spread 60/30/10 across years 1-3.",
        )
        st.session_state["int_capture_multiple"] = _cap

    # Rebuild for this tab's display.
    _live_buyer_profile = {
        "has_compliance_team": _bp_compliance,
        "has_cco_redundancy": _bp_compliance,  # CCO is part of the compliance function
        "has_tech_stack": _bp_tech,
        "has_planning_shop": _bp_planning,
        "has_back_office": _bp_backoffice,
    }
    schedule = compute_synergy_schedule(
        target_revenue=annual_revenue,
        target_expense_base=_int_expense_base_w,
        buyer_profile=_live_buyer_profile,
        cost_takeout_pct=_cot,
        revenue_uplift_pct=_rev,
        capture_cost_multiple=_cap,
        years=7,
    )

    st.markdown("---")

    # ---- Headline tiles ----
    st.markdown(
        '<div class="section-header">Run-Rate Synergies (Y3+)</div>',
        unsafe_allow_html=True,
    )
    h1, h2, h3, h4 = st.columns(4)
    with h1:
        st.markdown(metric_card(
            "Cost Takeout (run-rate)",
            fmt_dollar(schedule.attrs["runrate_cost_takeout"]),
            "accent",
        ), unsafe_allow_html=True)
    with h2:
        st.markdown(metric_card(
            "Revenue Uplift (run-rate)",
            fmt_dollar(schedule.attrs["runrate_revenue_uplift"]),
            "accent",
        ), unsafe_allow_html=True)
    with h3:
        st.markdown(metric_card(
            "Total Capture Cost (one-time)",
            fmt_dollar(schedule.attrs["total_capture_cost"]),
            "neutral",
        ), unsafe_allow_html=True)
    with h4:
        _npv = schedule.attrs["synergy_npv"]
        st.markdown(metric_card(
            "Synergy NPV @ 10%",
            fmt_dollar(_npv),
            "accent" if _npv > 0 else "neutral",
        ), unsafe_allow_html=True)
    _sel = ins.select_insight(deal_insights, "integration")
    if _sel is not None:
        st.markdown(ins.render_insight(_sel, with_microviz=True), unsafe_allow_html=True)

    _cap_factor = schedule.attrs["capability_factor"]
    _total_rr = schedule.attrs["runrate_total_synergy"]
    _pct_rev = (_total_rr / annual_revenue * 100) if annual_revenue else 0
    st.caption(
        f"Buyer-capability factor: {_cap_factor:.0%} of addressable. "
        f"Total Y3+ run-rate synergy: {fmt_dollar(_total_rr)} "
        f"({_pct_rev:.1f}% of target revenue). "
        f"Ramp 20% Y1 / 60% Y2 / 90% Y3 / 100% Y4+. "
        f"Capture cost spread 60/30/10 across Y1-Y3."
    )

    # ---- Ramp chart ----
    st.markdown(
        '<div class="section-header">Year-by-Year Ramp</div>',
        unsafe_allow_html=True,
    )
    fig_int = go.Figure()
    fig_int.add_trace(go.Bar(
        x=schedule["year"], y=schedule["cost_takeout"],
        name="Cost Takeout", marker_color=COLORS[1],
    ))
    fig_int.add_trace(go.Bar(
        x=schedule["year"], y=schedule["revenue_uplift"],
        name="Revenue Uplift", marker_color=COLORS[5],
    ))
    fig_int.add_trace(go.Bar(
        x=schedule["year"], y=-schedule["capture_cost"],
        name="Capture Cost", marker_color=COLORS[3],
    ))
    fig_int.add_trace(go.Scatter(
        x=schedule["year"], y=schedule["net_synergy"],
        name="Net Synergy", mode="lines+markers",
        line=dict(color=COLORS[2], width=3),
    ))
    fig_int.update_layout(
        **plotly_layout(),
        barmode="relative",
        title="Synergy Realization vs. Capture Cost by Year",
        xaxis_title="Year",
        yaxis_title="$ Impact on EBITDA",
        height=420,
        yaxis=dict(tickformat="$,.0f"),
    )
    st.plotly_chart(fig_int, use_container_width=True)

    # ---- Detail table ----
    st.markdown(
        '<div class="section-header">Synergy Schedule</div>',
        unsafe_allow_html=True,
    )
    disp = schedule.copy()
    for col in ["cost_takeout", "revenue_uplift", "capture_cost",
                "net_synergy", "cumulative_synergy"]:
        disp[col] = disp[col].apply(fmt_dollar_full)
    disp.columns = ["Year", "Cost Takeout", "Revenue Uplift",
                    "Capture Cost", "Net Synergy", "Cumulative"]
    st.dataframe(disp, use_container_width=True, hide_index=True)

    # ---- Worked example ----
    st.markdown("---")
    st.markdown("**Worked example**")
    st.caption(
        "A \\$400M-AUM target with \\$3.2M revenue and \\$2M of annual expenses, "
        "acquired by a \\$1B+ buyer with a full compliance/tech/back-office "
        "stack: at default settings (14% cost takeout, 7% revenue uplift, "
        "1.25× capture), expect roughly \\$500K/year of run-rate synergy "
        "by year 3 (≈15% of target revenue) for a one-time integration "
        "spend of ~\\$630K. The schedule above adjusts those numbers for "
        "your specific inputs."
    )


# ==============================================================================
# TAB 5 -- Deal Memo (5-page IC-ready document + PDF)
# ==============================================================================
with tab_memo:
    # Display-only frame for the page-5 table: estimated deals still LIST
    # (flagged Est.) but never feed the band. This lookup is estimate-inclusive
    # AND may tier-widen, so it is a DIFFERENT population from the confirmed-only
    # band above — carry its provenance through so page 5's caption can say so
    # instead of letting a widened "Confirmed" row sit under an "N=0" headline.
    _memo_comps_lookup = (
        lookup_comps_band(aum, pct_recurring, _comps_df_active,
                          include_estimated=True)
        if len(_comps_df_active) > 0 else None
    )
    _memo_comps_table = (
        _memo_comps_lookup.get("slice_df") if _memo_comps_lookup else None
    )
    _memo_comps_meta = {
        "aum_tier": _memo_comps_lookup.get("aum_tier") if _memo_comps_lookup else None,
        "fallback": bool(_memo_comps_lookup.get("fallback")) if _memo_comps_lookup else False,
    }
    _memo_ctx = dict(_insight_ctx)
    # Override the shared (toggle-honoring) band with the confirmed-only one.
    # _insight_ctx carries _comps_band so Tab 1 and the insight strip agree
    # with what the user ticked; the memo must not. Without this line, ticking
    # "include estimated rows" printed a median built from modeled guesses onto
    # a page that a committee reads as market evidence.
    _memo_ctx["comps"] = _comps_band_confirmed
    _memo_ctx["inputs"] = dict(
        _insight_ctx["inputs"],
        owner_comp=owner_comp, num_clients=num_clients,
        integration_costs=integration_costs, annual_synergies=annual_synergies,
        pct_upfront=pct_upfront_cash, pct_seller_note=pct_seller_note,
        pct_earnout=pct_earnout, pct_equity_rollover=pct_equity_rollover,
        pct_self_funded=pct_self_funded,
    )
    _memo_extras = dict(
        # Only stamp the firm on the memo once its numbers are actually in the
        # model. Until then the inputs are still the user's (or zeros), and a
        # memo headed with a firm name it doesn't describe is the one artifact
        # that must never lie.
        firm_name=(st.session_state.sec_data.firm_name
                   if _sec_is_applied() else None),
        suggested_deal=suggested_deal,
        structure_actual=dict(
            upfront=pct_upfront_cash, note=pct_seller_note,
            earnout=pct_earnout, rollover=pct_equity_rollover,
        ),
        comps_table_df=_memo_comps_table,
        comps_table_meta=_memo_comps_meta,
    )
    render_memo_tab(_memo_ctx, _memo_extras)


# ==============================================================================
# FOOTER -- PDF Export
# ==============================================================================
st.markdown("---")
st.markdown("### Export the detailed analysis")
st.caption(
    "Every schedule and table in one PDF, for the working file. For the short "
    "committee-ready version, use the download button in the Deal Memo tab."
)

if st.button("Prepare detailed PDF", type="primary"):
    try:
        from pdf_export import generate_pdf
        pdf_bytes = generate_pdf(
            purchase_price=purchase_price,
            multiples=multiples,
            eboc=eboc,
            pro_forma=pro_forma,
            returns=returns,
            loan_amort=loan_amort,
            note_amort=note_amort,
            earnout_scenarios=earnout_scenarios,
            dscr=dscr,
            inputs=dict(
                aum=aum, revenue=annual_revenue, ebitda=ebitda,
                owner_comp=owner_comp, num_clients=num_clients,
                growth_rate=rev_growth, pct_recurring=pct_recurring,
                attrition_rate=attrition_rate, pct_upfront=pct_upfront_cash,
                pct_seller_note=pct_seller_note, pct_earnout=pct_earnout,
                pct_equity_rollover=pct_equity_rollover,
                pct_self_funded=pct_self_funded, loan_rate=loan_rate,
                loan_term=loan_term, integration_costs=integration_costs,
                consulting_annual=consulting_annual, consulting_years=consulting_years,
                noncompete_total=noncompete_total, noncompete_years=noncompete_years,
                tax_rate=tax_rate,
            ),
            synergy_schedule=_active_synergy_schedule,
        )
        st.download_button(
            label="Download PDF",
            data=pdf_bytes,
            file_name="ria_ma_analysis.pdf",
            mime="application/pdf",
        )
    except ImportError:
        st.warning("PDF export requires the `fpdf2` package. Install with: pip install fpdf2")
    except Exception as e:
        # Don't surface raw exception text — it can leak file paths or
        # other internals into the browser. Log type + message server-side
        # via Streamlit Cloud's container logs; show a generic message.
        import logging
        logging.exception("PDF generation failed (%s)", type(e).__name__)
        st.error("PDF generation failed. Please try again or contact support if the issue persists.")

st.markdown("### Share this deal")
st.caption(
    "Anyone with this link opens this exact deal — no sign-in needed. "
    "The link carries every input you entered, so treat it like the deal "
    "file itself."
)
st.code(persistence.get_share_url(persistence.capture_deal_state()), language=None)

render_site_footer()
