"""Stock Analyzer — Warren Buffett Criteria (web dashboard)

Read-only Streamlit view over the shared data/stocks.db, kept up to date by a
GitHub Actions cron job (update_data.py) — no user's PC needs to be on for the
data to refresh. Filter logic is byte-identical to the desktop app's Filters tab
(reuses data.filters_config directly), so behaviour never drifts between the two.
"""
import json
import logging

import pandas as pd
import streamlit as st

from data import database, filters_config
import display_format as fmt

log = logging.getLogger(__name__)

st.set_page_config(page_title="Stock Analyzer — Warren Buffett Criteria", layout="wide")

# Pandas Styler refuses to style a table above this many cells (default
# 262,144) — the stock universe grew past that (rows × displayed columns)
# once US markets were added, which crashed every page load. Raised well
# above today's size so continued growth doesn't hit this again.
pd.set_option("styler.render.max_elements", 2_000_000)


@st.cache_data(ttl=300)
def load_rows() -> list[dict]:
    return database.fetch_all_stocks()


@st.cache_data(ttl=300)
def load_dynamic_options() -> dict[str, list[str]]:
    return {
        "industry": database.fetch_distinct_industries(),
        "exchange": database.fetch_distinct_exchanges(),
        "sector":   database.fetch_distinct_sectors(),
    }


def _load_filters_from_url() -> dict:
    """Each visitor's own filter choices live in their URL's query string (?f=...),
    not a shared file — a shared file (like the desktop app's filters.json) would
    mean one visitor's filters silently change what every other visitor sees.
    URL-based state survives a page reload/revisit and is naturally per-browser;
    it also makes a filtered view bookmarkable/shareable, which the desktop
    app's local file can't do either."""
    defaults = filters_config._build_defaults()
    raw = st.query_params.get("f")
    if not raw:
        return defaults
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("expected dict")
        for k, v in defaults.items():
            if k not in data:
                data[k] = v
        filters_config._migrate_categorical(data)  # tolerate an older ?f= shape
        return data
    except Exception:
        return defaults


def build_settings_from_sidebar(
    rows: list[dict], dyn_options: dict[str, list[str]], initial: dict
) -> dict:
    settings = filters_config._build_defaults()

    st.sidebar.header("Numeric Thresholds")
    for key, label, db_field, direction, default, mn, mx, scale in filters_config.NUMERIC_SPEC:
        init = initial.get(key, {"enabled": False, "value": default})
        enabled = st.sidebar.checkbox(label, key=f"cb_{key}", value=init.get("enabled", False))
        val = st.sidebar.number_input(
            label, min_value=float(mn), max_value=float(mx),
            value=float(init.get("value", default)),
            step=(1.0 if scale == 1 else 0.5), key=f"num_{key}", label_visibility="collapsed",
        )
        settings[key] = {"enabled": enabled, "value": val}

    st.sidebar.header("Categorical Filters")
    for key, label, db_field, all_values in filters_config.CATEGORICAL_SPEC:
        init = initial.get(key, {"enabled": False, "values": []})
        enabled = st.sidebar.checkbox(f"Enable: {label}", key=f"cb_{key}", value=init.get("enabled", False))
        picked = st.sidebar.multiselect(
            label, options=all_values, default=init.get("values", []), key=f"cat_{key}",
        )
        settings[key] = {"enabled": enabled, "values": picked}

    st.sidebar.header("Data Filters")
    for key, label, db_field, supports_hide in filters_config.DYNAMIC_CATEGORICAL_SPEC:
        init = initial.get(key, {"enabled": False, "values": [], "hide_blank": False})
        enabled = st.sidebar.checkbox(f"Enable: {label}", key=f"cb_dyn_{key}", value=init.get("enabled", False))
        options = dyn_options.get(key, [])
        default_picked = [v for v in init.get("values", []) if v in options]
        picked = st.sidebar.multiselect(
            label, options=options, default=default_picked, key=f"dyn_{key}",
        )
        hide_blank = False
        if supports_hide:
            hide_blank = st.sidebar.checkbox(
                f"{label}: hide blank/Unknown", key=f"hide_{key}", value=init.get("hide_blank", False),
            )
        settings[key] = {"enabled": enabled, "values": picked, "hide_blank": hide_blank}

    return settings


def to_dataframe(rows: list[dict]) -> pd.DataFrame:
    cols = filters_config  # noop, just for clarity
    data = []
    for row in rows:
        out = {}
        for key, label in fmt.COLUMNS:
            out[label] = fmt.fmt_value(key, row.get(key))
        data.append(out)
    return pd.DataFrame(data)


def style_table(df: pd.DataFrame):
    """Vectorized cell coloring — np.select evaluates each column's condition in
    one C-level pass instead of calling a Python function per cell. A naive
    Styler.map() here took over a minute on the full ~5,000-row table (tested
    live and killed it); this renders instantly at the same row counts."""
    import numpy as np

    def label_colors(col: pd.Series) -> "np.ndarray":
        conditions = [col == label for label in fmt._LABEL_COLORS]
        choices = [f"background-color: {color}" for color in fmt._LABEL_COLORS.values()]
        return np.select(conditions, choices, default="")

    def trend_colors(col: pd.Series) -> "np.ndarray":
        conditions = [col == trend for trend in fmt._TREND_COLORS]
        choices = [f"background-color: {color}" for color in fmt._TREND_COLORS.values()]
        return np.select(conditions, choices, default="")

    def rating_colors(col: pd.Series) -> "np.ndarray":
        r = pd.to_numeric(col, errors="coerce")
        conditions = [r >= 7, r >= 4]
        choices = ["background-color: #c6efce", "background-color: #ffeb9c"]
        return np.select(conditions, choices, default="background-color: #ffc7ce")

    styler = df.style
    for col_name in ("PE Val", "PE Val 1"):
        if col_name in df.columns:
            styler = styler.apply(label_colors, subset=[col_name])
    for col_name in ("Margin Trend", "Buyback Trend", "Debt Trend"):
        if col_name in df.columns:
            styler = styler.apply(trend_colors, subset=[col_name])
    if "Rating" in df.columns:
        styler = styler.apply(rating_colors, subset=["Rating"])
    return styler


def main() -> None:
    st.title("Stock Analyzer — Warren Buffett Criteria")

    rows = load_rows()
    # Every discovered ticker is shown, even ones whose last fetch was
    # blocked/incomplete (blank exchange, name=ticker) — so they can still be
    # found and checked on. Such a row just keeps its old data until a future
    # run's fetch succeeds, which overwrites it automatically; nothing here
    # needs to "mark" that, it already happens on the next good fetch.
    dyn_options = load_dynamic_options()

    if not rows:
        st.warning("No data yet — the scheduled update hasn't run, or hasn't finished, yet.")
        return

    initial_filters = _load_filters_from_url()
    settings = build_settings_from_sidebar(rows, dyn_options, initial_filters)
    if settings != initial_filters:
        try:
            st.query_params["f"] = json.dumps(settings, separators=(",", ":"))
        except Exception:
            pass  # URL sync is a convenience, never worth failing the page over
    visible = filters_config.apply(rows, settings)

    search = st.text_input("Search ticker, name, industry…", "")
    if search:
        s = search.lower()
        visible = [
            r for r in visible
            if s in str(r.get("ticker", "")).lower()
            or s in str(r.get("name", "")).lower()
            or s in str(r.get("industry", "")).lower()
        ]

    total = len(rows)
    shown = len(visible)
    last_updated = max((r.get("last_updated") or "" for r in rows), default="")
    if shown < total:
        st.caption(f"Showing {shown} of {total} stocks ({total - shown} hidden by filters) — last updated: {last_updated}")
    else:
        st.caption(f"Showing all {total} stocks — last updated: {last_updated}")

    df = to_dataframe(visible)
    df = df.drop(columns=["Ticker"], errors="ignore")  # hidden in the desktop app too

    # Explicit 2-decimal format per column — same column set already verified
    # against the desktop app earlier (display_format._ROUND2_COLS | _PCT_COLS,
    # translated key -> label).
    _key_to_label = dict(fmt.COLUMNS)
    _two_decimal_labels = {
        _key_to_label[k] for k in (fmt._ROUND2_COLS | fmt._PCT_COLS) if k in _key_to_label
    }
    fmt_map = {col: "{:.2f}" for col in df.columns if col in _two_decimal_labels}
    styled = style_table(df).format(fmt_map, na_rep="")

    # Same exact pixel widths as the previous static HTML table — every genuine
    # number field gets the same width; Name/Industry are wider (hold text);
    # trend/valuation-label columns get their own slightly wider group; user
    # explicitly asked to keep these widths unchanged when switching widgets.
    _W48 = {
        "PE", "PE0", "PE1", "Rating", "Currency", "Exchange", "Div %", "Div",
        "FCF %", "D/E", "FCF", "ROE 5yr %", "EPS Growth 5yr %", "Rev Growth 5yr %",
        "Gross Margin %", "Moat Score", "Mgmt Score", "Financial Score", "Valuation Score",
        "PS", "PB", "EPS", "ROE Consistency", "Insider Own. %", "Market Cap",
    }
    _W150 = {"Name", "Industry"}
    _W57 = {"Margin Trend", "PE Val", "PE Val 1", "Buyback Trend", "Debt Trend"}
    _DEFAULT_W = 48  # fall back to the same number-field width, not a guess
    _W_UPDATED = 170  # timestamp needs more room than the default

    def _col_width(label: str) -> int:
        if label in _W48: return 48
        if label in _W150: return 150
        if label in _W57: return 57
        if label == "Updated": return _W_UPDATED
        return _DEFAULT_W

    column_config = {
        col: st.column_config.Column(width=_col_width(col)) for col in df.columns
    }

    # width="content" (not the default "stretch") keeps every column at its
    # configured pixel width instead of the grid stretching them to fill the
    # page — same visual width as before, just in the sortable grid widget.
    # All rows at once (not paginated): glide-data-grid virtualizes rendering,
    # so it doesn't freeze the browser the way the old raw-HTML table did at
    # full row count — and it means a column sort applies to the whole table,
    # not just one page of it.
    # Never let a styling/rendering problem take the whole page down — the
    # underlying data is still good even if the colored-cell Styler chokes on
    # it (e.g. a pandas size limit, or a value the color rules don't expect).
    # Worst case the user sees the table without the colored cells, not a
    # crash screen with no data at all.
    try:
        st.dataframe(
            styled,
            width="content",
            height=700,
            hide_index=True,
            column_config=column_config,
        )
    except Exception:
        log.exception("Styled table failed to render — falling back to plain table.")
        st.dataframe(
            df,
            width="content",
            height=700,
            hide_index=True,
            column_config=column_config,
        )

    st.download_button(
        "Export to Excel (CSV)",
        data=df.to_csv(index=False).encode("utf-8"),
        file_name="stock_analysis.csv",
        mime="text/csv",
    )


if __name__ == "__main__":
    main()
