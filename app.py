"""
app.py — AI Economy Market Intelligence Dashboard
Travis Jeong / Summer 2026

Stack : Python 3, Plotly Dash 4.1, SQLite, pandas
DB    : data/financials.db  (ratios + valuations + cash_flow)
Run   : python app.py  →  http://localhost:8050
"""

import sqlite3
import sys as _sys
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from dash import Dash, Input, Output, Patch, State, dash_table, dcc, html

# ── Paths ──────────────────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).parent
DB_PATH  = str(BASE_DIR / "data" / "financials.db")

# ── DCF module (src/dcf_nvidia.py) ────────────────────────────────────────────
if str(BASE_DIR / "src") not in _sys.path:
    _sys.path.insert(0, str(BASE_DIR / "src"))
import dcf_nvidia as _dcf_mod
import dcf_ceg    as _dcf_ceg_mod

# ── Layer constants ────────────────────────────────────────────────────────────
LAYER_MAP = {
    "MSFT":  "Hyperscaler",
    "GOOGL": "Hyperscaler",
    "AMZN":  "Hyperscaler",
    "META":  "Hyperscaler",
    "NVDA":  "Enabler",
    "TSM":   "Enabler",
    "CEG":   "Power Infrastructure",
    "VST":   "Power Infrastructure",
}

LAYER_COLORS = {
    "Hyperscaler":          "#2563EB",   # blue
    "Enabler":              "#DD8452",   # warm orange — original value
    "Power Infrastructure": "#059669",   # green
}

LAYER_ORDER  = ["Hyperscaler", "Enabler", "Power Infrastructure"]
ALL_TICKERS  = ["MSFT", "GOOGL", "AMZN", "META", "NVDA", "TSM", "CEG", "VST"]

# ── Data loading (read-only, called once at startup) ───────────────────────────
def _conn():
    return sqlite3.connect(DB_PATH)


def load_ratios() -> pd.DataFrame:
    conn = _conn()
    df = pd.read_sql_query(
        """SELECT ticker, fiscal_year,
                  gross_margin, net_margin, ebitda_margin, fcf_margin,
                  ebitda, fcf, revenue_growth_yoy
           FROM ratios
           WHERE fiscal_year >= 2021
           ORDER BY ticker, fiscal_year""",
        conn,
    )
    conn.close()
    df["layer"] = df["ticker"].map(LAYER_MAP)
    return df


def load_valuations() -> pd.DataFrame:
    conn = _conn()
    df = pd.read_sql_query(
        """SELECT ticker, market_cap, enterprise_value,
                  ev_to_ebitda, price_to_fcf, price_to_earnings
           FROM valuations""",
        conn,
    )
    conn.close()
    df["layer"] = df["ticker"].map(LAYER_MAP)
    return df


def load_cashflow() -> pd.DataFrame:
    conn = _conn()
    df = pd.read_sql_query(
        """SELECT ticker, fiscal_year, capex, operating_cash_flow
           FROM cash_flow
           WHERE fiscal_year >= 2021
           ORDER BY ticker, fiscal_year""",
        conn,
    )
    conn.close()
    df["layer"] = df["ticker"].map(LAYER_MAP)
    return df


# Load once at process startup — shared across all requests
_ratios     = load_ratios()
_valuations = load_valuations()
_cashflow   = load_cashflow()

# ── DCF startup ────────────────────────────────────────────────────────────────
try:
    _dcf_mod.run()
except Exception as _dcf_err:
    print(f"  [WARN] NVDA DCF startup failed: {_dcf_err}")

try:
    _dcf_ceg_mod.run()
except Exception as _dcf_ceg_err:
    print(f"  [WARN] CEG DCF startup failed: {_dcf_ceg_err}")


def load_dcf_outputs() -> pd.DataFrame:
    conn = _conn()
    df = pd.read_sql_query(
        "SELECT ticker, year, revenue, ebit, nopat, fcf, pv_fcf "
        "FROM dcf_outputs ORDER BY ticker, year",
        conn,
    )
    conn.close()
    return df


def load_dcf_summary() -> pd.DataFrame:
    conn = _conn()
    df = pd.read_sql_query(
        "SELECT ticker, enterprise_value, equity_value, "
        "intrinsic_value_per_share, current_price, upside_downside_pct "
        "FROM dcf_summary",
        conn,
    )
    conn.close()
    return df


_dcf_outputs = load_dcf_outputs()
_dcf_summary = load_dcf_summary()


def load_nvda_historical() -> pd.DataFrame:
    conn = _conn()
    df = pd.read_sql_query(
        """SELECT i.fiscal_year,
                  i.revenue, i.operating_income, i.da,
                  c.capex, c.operating_cash_flow,
                  r.fcf, r.fcf_margin, r.revenue_growth_yoy
           FROM income_statement i
           LEFT JOIN cash_flow c ON c.ticker = i.ticker AND c.fiscal_year = i.fiscal_year
           LEFT JOIN ratios r    ON r.ticker = i.ticker AND r.fiscal_year = i.fiscal_year
           WHERE i.ticker = 'NVDA'
           ORDER BY i.fiscal_year""",
        conn,
    )
    conn.close()
    return df


_nvda_hist = load_nvda_historical()


def load_ceg_historical() -> pd.DataFrame:
    conn = _conn()
    df = pd.read_sql_query(
        """SELECT i.fiscal_year,
                  i.revenue, i.operating_income, i.da,
                  c.capex, c.operating_cash_flow,
                  r.fcf, r.fcf_margin, r.revenue_growth_yoy
           FROM income_statement i
           LEFT JOIN cash_flow c ON c.ticker = i.ticker AND c.fiscal_year = i.fiscal_year
           LEFT JOIN ratios r    ON r.ticker = i.ticker AND r.fiscal_year = i.fiscal_year
           WHERE i.ticker = 'CEG'
           ORDER BY i.fiscal_year""",
        conn,
    )
    conn.close()
    return df


_ceg_hist = load_ceg_historical()

# ── Chart styling ──────────────────────────────────────────────────────────────
_FONT = "system-ui, -apple-system, sans-serif"

# Single shared theme dict — apply via fig.update_layout(**CHART_THEME)
CHART_THEME = dict(
    paper_bgcolor="white",
    plot_bgcolor="white",
    font=dict(family=_FONT, size=12, color="#0A0A0A"),
    legend=dict(bgcolor="rgba(0,0,0,0)", borderwidth=0, font=dict(size=11)),
    margin=dict(t=52, b=44, l=62, r=20),
)


def _style(fig: go.Figure, title: str = "", height: int = 380) -> go.Figure:
    """Apply Goldman-light baseline style to any figure."""
    fig.update_layout(
        title=dict(
            text=title,
            font=dict(family=_FONT, size=13, color="#0A0A0A"),
            x=0,
            xanchor="left",
            pad=dict(l=0, b=8),
        ),
        height=height,
        **CHART_THEME,
    )
    fig.update_xaxes(
        showgrid=False,
        showline=True,
        linecolor="#E5E7EB",
        linewidth=1,
        ticks="outside",
        ticklen=4,
        tickcolor="#E5E7EB",
    )
    fig.update_yaxes(
        gridcolor="#E5E7EB",
        gridwidth=0.5,
        zeroline=False,
        showline=False,
    )
    return fig


# ── Shared UI primitives ───────────────────────────────────────────────────────
def _card(label: str, value: str, color: str = "#0A0A0A") -> html.Div:
    return html.Div(
        [
            html.P(
                label,
                style={
                    "fontSize": "12px",
                    "color": "#6B7280",
                    "margin": "0 0 8px 0",
                    "lineHeight": "1.3",
                },
            ),
            html.P(
                value,
                style={
                    "fontSize": "24px",
                    "fontWeight": "500",
                    "color": color,
                    "margin": "0",
                    "lineHeight": "1",
                },
            ),
        ],
        style={
            "background": "white",
            "border": "1px solid #E5E7EB",
            "borderRadius": "8px",
            "padding": "16px 20px",
            "flex": "1",
            "minWidth": "150px",
        },
    )


def _header(title: str, question: str) -> html.Div:
    return html.Div(
        [
            html.H2(
                title,
                style={
                    "fontSize": "20px",
                    "fontWeight": "500",
                    "margin": "0 0 4px 0",
                    "color": "#0A0A0A",
                },
            ),
            html.P(
                question,
                style={
                    "fontSize": "14px",
                    "color": "#6B7280",
                    "margin": "0 0 28px 0",
                },
            ),
        ]
    )


def _note(text: str) -> html.P:
    return html.P(
        text,
        style={
            "fontSize": "13px",
            "color": "#6B7280",
            "fontStyle": "italic",
            "margin": "6px 0 28px 0",
            "lineHeight": "1.6",
        },
    )


# ══════════════════════════════════════════════════════════════════════════════
# VIEW 1 — Value Chain Overview
# ══════════════════════════════════════════════════════════════════════════════
def _overview() -> html.Div:
    # Most-recent fiscal year per ticker
    latest = (
        _ratios.sort_values("fiscal_year")
        .groupby("ticker", as_index=False)
        .last()
    )
    latest["layer"] = latest["ticker"].map(LAYER_MAP)

    # Gross margin fallback: use ebitda_margin when gross_margin is NaN
    # (GOOGL, META, CEG, VST do not separately report gross profit)
    latest["gross_display"]      = latest["gross_margin"].where(
        latest["gross_margin"].notna(), latest["ebitda_margin"]
    )
    latest["is_ebitda_fallback"] = latest["gross_margin"].isna()

    # ── Metric cards: avg REPORTED gross margin by layer (no fallback for cards)
    def _layer_gross(layer: str) -> str:
        vals = latest.loc[latest["layer"] == layer, "gross_margin"].dropna()
        return f"{vals.mean() * 100:.1f}%" if len(vals) else "—"

    univ_vals = latest["gross_margin"].dropna()
    univ_avg  = f"{univ_vals.mean() * 100:.1f}%" if len(univ_vals) else "—"

    cards = html.Div(
        [
            _card("Hyperscaler — Avg Gross Margin",   _layer_gross("Hyperscaler"),          LAYER_COLORS["Hyperscaler"]),
            _card("Enabler — Avg Gross Margin",        _layer_gross("Enabler"),              LAYER_COLORS["Enabler"]),
            _card("Power Infra — Avg Gross Margin",    _layer_gross("Power Infrastructure"), LAYER_COLORS["Power Infrastructure"]),
            _card("Universe — Avg Gross Margin",       univ_avg,                            "#1A1A2E"),
        ],
        style={
            "display": "flex",
            "gap": "16px",
            "marginBottom": "32px",
            "flexWrap": "wrap",
        },
    )

    # ── Gross margin bar chart: one trace per layer, sorted by layer then margin ──
    # Uses gross_display (fallback to ebitda_margin) so all 8 tickers have a bar.
    gm = latest[["ticker", "layer", "gross_display", "is_ebitda_fallback"]].copy()
    gm["_lo"] = gm["layer"].map({l: i for i, l in enumerate(LAYER_ORDER)})
    gm = gm.sort_values(["_lo", "gross_display"], ascending=[True, False])
    ticker_order_gm = gm["ticker"].tolist()

    gm_fig = go.Figure()
    for layer in LAYER_ORDER:
        sub    = gm[gm["layer"] == layer]
        y_vals = (sub["gross_display"] * 100).round(1)
        # Mark fallback tickers with an asterisk so viewers know it's EBITDA margin
        text_labels = [
            f"{v:.1f}%*" if fb else f"{v:.1f}%"
            for v, fb in zip(y_vals, sub["is_ebitda_fallback"])
        ]
        gm_fig.add_trace(
            go.Bar(
                x=sub["ticker"],
                y=y_vals,
                name=layer,
                marker_color=LAYER_COLORS[layer],
                text=text_labels,
                textposition="outside",
                textfont=dict(size=11),
                cliponaxis=False,
            )
        )

    # Universe reference line using gross_display (all 8 companies)
    univ_display_pct = (gm["gross_display"] * 100).mean()
    gm_fig.add_hline(
        y=univ_display_pct,
        line_dash="dot",
        line_color="#6B7280",
        line_width=1.2,
        annotation_text=f"Universe avg {univ_display_pct:.1f}%",
        annotation_position="top right",
        annotation_font=dict(size=10, color="#6B7280"),
    )

    _style(gm_fig, "Gross margin by company — colored by value chain layer", 380)
    gm_fig.update_layout(
        barmode="group",
        xaxis=dict(categoryorder="array", categoryarray=ticker_order_gm),
        yaxis=dict(ticksuffix="%", range=[0, 90]),
        showlegend=True,
        legend=dict(orientation="h", y=-0.18, x=0),
    )

    # ── Cross-metric heatmap ───────────────────────────────────────────────
    hm = latest.merge(
        _valuations[["ticker", "ev_to_ebitda"]],
        on="ticker",
        how="left",
    )
    hm["_lo"] = hm["layer"].map({l: i for i, l in enumerate(LAYER_ORDER)})
    hm = hm.sort_values(["_lo", "gross_display"], ascending=[True, False]).reset_index(drop=True)
    tickers_hm = hm["ticker"].tolist()

    _HM_COLS = [
        ("gross_display",      "Gross/EBITDA*"),
        ("ebitda_margin",      "EBITDA Margin"),
        ("net_margin",         "Net Margin"),
        ("fcf_margin",         "FCF Margin"),
        ("ev_to_ebitda",       "EV/EBITDA"),
        ("revenue_growth_yoy", "Rev Growth"),
    ]
    col_keys   = [c[0] for c in _HM_COLS]
    col_labels = [c[1] for c in _HM_COLS]

    z_raw  = hm[col_keys].values.astype(float)   # shape (n_tickers, n_metrics)
    z_norm = np.zeros_like(z_raw)
    for j in range(z_raw.shape[1]):
        col_j = z_raw[:, j]
        valid  = col_j[~np.isnan(col_j)]
        if len(valid) > 1:
            mn, mx    = valid.min(), valid.max()
            denom     = mx - mn if mx != mn else 1.0
            z_norm[:, j] = (col_j - mn) / denom
        elif len(valid) == 1:
            z_norm[:, j] = 0.5

    def _hm_fmt(val, key):
        if np.isnan(val):
            return "—"
        if key == "ev_to_ebitda":
            return f"{val:.1f}×"
        return f"{val * 100:.1f}%"

    text_hm = [
        [_hm_fmt(z_raw[i, j], col_keys[j]) for j in range(len(col_keys))]
        for i in range(len(tickers_hm))
    ]

    hm_fig = go.Figure(
        go.Heatmap(
            z=z_norm.tolist(),
            x=col_labels,
            y=tickers_hm,
            text=text_hm,
            texttemplate="%{text}",
            textfont=dict(size=11),
            colorscale="RdYlGn",
            showscale=False,
            xgap=2,
            ygap=2,
        )
    )
    _style(hm_fig, "Cross-metric snapshot — per-column min-max normalized (green = best)", 340)
    hm_fig.update_layout(margin=dict(t=80, b=20, l=80, r=20))
    hm_fig.update_xaxes(side="top", showline=False, ticks="", tickfont=dict(size=11))
    hm_fig.update_yaxes(showline=False, ticks="", autorange="reversed", tickfont=dict(size=11))

    return html.Div(
        [
            _header(
                "Value Chain Overview",
                "Where does margin concentrate across the AI value chain — chip, cloud, or infrastructure?",
            ),
            cards,
            dcc.Graph(figure=gm_fig, config={"displayModeBar": False}),
            _note(
                "Nvidia's gross margin (~71%) is more than double the hyperscaler average and nearly 3× "
                "contracted power suppliers, suggesting disproportionate value concentration at the chip layer."
            ),
            html.P(
                "* EBITDA margin shown for GOOGL, META, CEG, and VST — gross profit not separately reported in SEC filings.",
                style={"fontSize": "11px", "color": "#6B7280", "margin": "4px 0 12px 0"},
            ),
            dcc.Graph(figure=hm_fig, config={"displayModeBar": False}),
            _note(
                "Each cell is min-max normalized within its column so colors reflect relative rank, not "
                "absolute level. * Gross Margin column uses EBITDA margin as proxy for GOOGL, META, CEG, VST."
            ),
        ]
    )


# ══════════════════════════════════════════════════════════════════════════════
# VIEW 2 — Company Drilldown (layout; charts filled by callback)
# ══════════════════════════════════════════════════════════════════════════════
def _drilldown() -> html.Div:
    return html.Div(
        [
            _header(
                "Company Drilldown",
                "How does growth, margins, and free cash flow evolve for a single name?",
            ),
            html.Div(
                [
                    html.Label(
                        "Select Company",
                        style={
                            "fontSize": "12px",
                            "color": "#6B7280",
                            "marginBottom": "6px",
                            "display": "block",
                        },
                    ),
                    dcc.Dropdown(
                        id="drilldown-ticker",
                        options=[{"label": t, "value": t} for t in ALL_TICKERS],
                        value="NVDA",
                        clearable=False,
                        style={"width": "180px", "fontSize": "13px"},
                    ),
                ],
                style={"marginBottom": "24px"},
            ),
            # Stat cards row (populated by callback)
            html.Div(
                id="dd-stat-row",
                style={
                    "display": "flex",
                    "gap": "16px",
                    "marginBottom": "28px",
                    "flexWrap": "wrap",
                },
            ),
            # Three charts side by side
            html.Div(
                [
                    dcc.Graph(
                        id="dd-growth-chart",
                        config={"displayModeBar": False},
                        style={"flex": "1", "minWidth": "0"},
                    ),
                    dcc.Graph(
                        id="dd-margin-chart",
                        config={"displayModeBar": False},
                        style={"flex": "1", "minWidth": "0"},
                    ),
                    dcc.Graph(
                        id="dd-fcf-chart",
                        config={"displayModeBar": False},
                        style={"flex": "1", "minWidth": "0"},
                    ),
                ],
                style={"display": "flex", "gap": "16px"},
            ),
        ]
    )


# ══════════════════════════════════════════════════════════════════════════════
# VIEW 3 — Comp Table (layout; data filled by callback)
# ══════════════════════════════════════════════════════════════════════════════
def _comps() -> html.Div:
    return html.Div(
        [
            _header(
                "Comp Table",
                "How do valuation multiples compare across the value chain — and what is the market pricing in for Nvidia?",
            ),
            html.Div(
                [
                    html.Label(
                        "Filter by Layer:",
                        style={
                            "fontSize": "13px",
                            "color": "#6B7280",
                            "marginRight": "16px",
                        },
                    ),
                    dcc.RadioItems(
                        id="comps-filter",
                        options=[
                            {"label": "All",                  "value": "All"},
                            {"label": "Hyperscaler",          "value": "Hyperscaler"},
                            {"label": "Enabler",              "value": "Enabler"},
                            {"label": "Power Infrastructure", "value": "Power Infrastructure"},
                        ],
                        value="All",
                        inline=True,
                        inputStyle={"marginRight": "5px"},
                        labelStyle={
                            "marginRight": "16px",
                            "fontSize": "14px",
                            "padding": "8px",
                            "cursor": "pointer",
                        },
                    ),
                ],
                style={
                    "display": "flex",
                    "alignItems": "center",
                    "marginBottom": "16px",
                },
            ),
            dash_table.DataTable(
                id="comps-table",
                style_table={"overflowX": "auto"},
                style_header={
                    "backgroundColor": "#F8F9FA",
                    "fontWeight": "500",
                    "fontSize": "12px",
                    "color": "#0A0A0A",
                    "borderBottom": "0.5px solid #E5E7EB",
                    "padding": "10px 12px",
                    "border": "none",
                },
                style_cell={
                    "fontSize": "13px",
                    "padding": "9px 12px",
                    "color": "#0A0A0A",
                    "border": "none",
                    "borderBottom": "0.5px solid #E5E7EB",
                    "fontFamily": _FONT,
                    "whiteSpace": "normal",
                },
                style_data={"backgroundColor": "white"},
                sort_action="custom",     # Fix 5: callback handles numeric sort via raw keys
                sort_mode="single",
                page_action="none",
            ),
            html.P(
                "NVDA trades at 40.9× EV/EBITDA vs. the hyperscaler average of ~18×, a premium that "
                "reflects perceived pricing power at the chip layer — and a bet that AI infrastructure "
                "spend continues compounding through 2027.",
                style={
                    "fontSize": "13px",
                    "color": "#6B7280",
                    "fontStyle": "italic",
                    "marginTop": "14px",
                },
            ),
            dcc.Graph(
                id="comps-scatter",
                config={"displayModeBar": False},
            ),
        ]
    )


# ══════════════════════════════════════════════════════════════════════════════
# VIEW 4 — Capital Allocation
# ══════════════════════════════════════════════════════════════════════════════
def _capex() -> html.Div:
    conn = _conn()

    # ── Chart 1: Capex as % of Revenue — all 8 companies ─────────────────────
    # TSM capex and revenue are both in TWD; the ratio is currency-neutral and valid.
    # NVDA FY2021 excluded: fiscal_year − 1 = 2020, which is outside the display window.
    df_pct = pd.read_sql_query(
        """
        SELECT cf.ticker, cf.fiscal_year, cf.capex, i.revenue
        FROM   cash_flow cf
        JOIN   income_statement i
               ON cf.ticker = i.ticker AND cf.fiscal_year = i.fiscal_year
        WHERE  cf.fiscal_year >= 2021
          AND  NOT (cf.ticker = 'NVDA' AND cf.fiscal_year = 2021)
        ORDER  BY cf.ticker, cf.fiscal_year
        """,
        conn,
    )
    df_pct["layer"]     = df_pct["ticker"].map(LAYER_MAP)
    df_pct["capex_pct"] = (df_pct["capex"] / df_pct["revenue"] * 100).round(1)

    _DASH_MAP = {
        "MSFT": "solid", "GOOGL": "dash",   "AMZN": "dot",    "META": "dashdot",
        "NVDA": "solid", "TSM":   "dash",
        "CEG":  "solid", "VST":   "dash",
    }

    pct_fig = go.Figure()
    for layer in LAYER_ORDER:
        layer_tickers = [t for t in ALL_TICKERS if LAYER_MAP[t] == layer]
        for i, ticker in enumerate(layer_tickers):
            sub    = df_pct[df_pct["ticker"] == ticker].sort_values("fiscal_year")
            x_vals = (sub["fiscal_year"] - 1).astype(str) if ticker == "NVDA" \
                     else sub["fiscal_year"].astype(str)
            pct_fig.add_trace(
                go.Scatter(
                    x=x_vals,
                    y=sub["capex_pct"],
                    mode="lines+markers",
                    name=ticker,
                    line=dict(
                        color=LAYER_COLORS[layer],
                        dash=_DASH_MAP.get(ticker, "solid"),
                        width=2,
                    ),
                    marker=dict(size=5),
                    opacity=0.15,           # hover callback restores to 1.0 on hover
                    legendgroup=layer,
                    legendgrouptitle_text=layer if i == 0 else None,
                    hovertemplate=(
                        "<b>%{fullData.name}</b><br>"
                        "Year: %{x}<br>"
                        "%{y:.1f}% of revenue"
                        "<extra></extra>"
                    ),
                )
            )

    _style(pct_fig, "Capex as % of Revenue — Capital Intensity Across the Value Chain", 440)
    pct_fig.update_layout(
        xaxis_title="Fiscal Year",
        yaxis=dict(ticksuffix="%", title="Capex as % of Revenue"),
        hovermode="closest",
        hoverdistance=30,
        legend=dict(
            orientation="h", y=-0.22, x=0,
            groupclick="toggleitem",
            font=dict(size=11),
        ),
    )

    # ── Chart 2: Cash Deployment Mix — stacked bar, most-recent year ──────────
    # TSM cash_flow is stored in TWD — convert to approximate USD at 30 TWD/USD.
    _TWD_TO_USD = 30.0

    df_cf = pd.read_sql_query(
        """
        SELECT ticker, fiscal_year, capex, buybacks, operating_cash_flow
        FROM   cash_flow
        WHERE  fiscal_year >= 2021
          AND  NOT (ticker = 'NVDA' AND fiscal_year = 2021)
        ORDER  BY ticker, fiscal_year
        """,
        conn,
    )
    conn.close()

    df_cf["layer"]    = df_cf["ticker"].map(LAYER_MAP)
    df_cf["buybacks"] = df_cf["buybacks"].fillna(0)

    # Convert TSM from TWD to approximate USD so bars are currency-comparable
    _tsm = df_cf["ticker"].isin(["TSM"])
    df_cf.loc[_tsm, "capex"]               /= _TWD_TO_USD
    df_cf.loc[_tsm, "buybacks"]            /= _TWD_TO_USD
    df_cf.loc[_tsm, "operating_cash_flow"] /= _TWD_TO_USD

    # Most-recent fiscal year per ticker
    max_yr  = df_cf.groupby("ticker")["fiscal_year"].max().reset_index()
    df_last = (
        df_cf.merge(max_yr.rename(columns={"fiscal_year": "max_fy"}), on="ticker")
             .query("fiscal_year == max_fy")
             .copy()
    )

    # NVDA display year: fiscal_year − 1; all others as-is
    df_last["display_yr"] = df_last.apply(
        lambda row: int(row["fiscal_year"]) - 1 if row["ticker"] == "NVDA"
                    else int(row["fiscal_year"]),
        axis=1,
    )

    # Sort tickers by layer order, then alphabetically within layer
    df_last["_lo"] = df_last["layer"].map({l: i for i, l in enumerate(LAYER_ORDER)})
    df_last = df_last.sort_values(["_lo", "ticker"]).reset_index(drop=True)
    ticker_order = df_last["ticker"].tolist()

    # Retained FCF: clamp to 0 for bar height; keep actual for hover tooltip
    df_last["retained_actual"]  = (
        df_last["operating_cash_flow"] - df_last["capex"] - df_last["buybacks"]
    )
    df_last["retained_display"] = df_last["retained_actual"].clip(lower=0)

    # Per-bar rgba colors: layer color at decreasing opacity per segment
    def _rgba(hex_c: str, alpha: float) -> str:
        h = hex_c.lstrip("#")
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        return f"rgba({r},{g},{b},{alpha})"

    colors_cap = [_rgba(LAYER_COLORS[LAYER_MAP[t]], 1.00) for t in ticker_order]
    colors_bb  = [_rgba(LAYER_COLORS[LAYER_MAP[t]], 0.70) for t in ticker_order]
    colors_fcf = [_rgba(LAYER_COLORS[LAYER_MAP[t]], 0.40) for t in ticker_order]

    dy = df_last["display_yr"].tolist()

    mix_fig = go.Figure()
    mix_fig.add_trace(go.Bar(
        name="Capex",
        x=ticker_order,
        y=df_last["capex"].tolist(),
        marker_color=colors_cap,
        customdata=[[v] for v in dy],
        hovertemplate="<b>%{x} (%{customdata[0]})</b><br>Capex: $%{y:,.0f}M<extra></extra>",
    ))
    mix_fig.add_trace(go.Bar(
        name="Buybacks",
        x=ticker_order,
        y=df_last["buybacks"].tolist(),
        marker_color=colors_bb,
        customdata=[[v] for v in dy],
        hovertemplate="<b>%{x} (%{customdata[0]})</b><br>Buybacks: $%{y:,.0f}M<extra></extra>",
    ))
    mix_fig.add_trace(go.Bar(
        name="Retained FCF",
        x=ticker_order,
        y=df_last["retained_display"].tolist(),
        marker_color=colors_fcf,
        customdata=list(zip(dy, df_last["retained_actual"].tolist())),
        hovertemplate=(
            "<b>%{x} (%{customdata[0]})</b><br>"
            "Retained FCF: $%{customdata[1]:,.0f}M (actual)"
            "<extra></extra>"
        ),
    ))

    _style(mix_fig, "Cash Deployment Mix — Most Recent Fiscal Year", 420)
    mix_fig.update_layout(
        barmode="stack",
        xaxis_title="",
        yaxis=dict(title="USD millions"),
        legend=dict(orientation="h", y=-0.18, x=0, font=dict(size=11)),
    )

    return html.Div(
        [
            _header(
                "Capital Allocation",
                "How are AI investment cycles showing up in capex intensity and cash deployment?",
            ),
            dcc.Graph(
                id="capex-pct-chart",
                figure=pct_fig,
                config={"displayModeBar": False},
                clear_on_unhover=True,
            ),
            html.P(
                "Note: NVDA fiscal year ends late January. Years shown reflect the calendar year covered.",
                style={"fontSize": "11px", "color": "#6B7280", "margin": "4px 0 12px 0"},
            ),
            html.P(
                "Hyperscaler capex as a share of revenue has accelerated sharply since 2022 — "
                "AMZN and GOOGL now reinvest 15–20%+ of revenue into infrastructure annually. "
                "Power infrastructure capex intensity is stable and low, reflecting contracted "
                "asset bases rather than growth buildout.",
                style={
                    "fontSize":   "13px",
                    "color":      "#6B7280",
                    "fontStyle":  "italic",
                    "margin":     "6px 0 28px 0",
                    "lineHeight": "1.6",
                },
            ),
            dcc.Graph(figure=mix_fig, config={"displayModeBar": False}),
            html.P(
                "Hyperscalers are consuming operating cash flow almost entirely through capex and "
                "buybacks — leaving minimal retained FCF. Power infrastructure companies show the "
                "inverse: capital constrained, leverage-funded, with cash flow going to debt service "
                "rather than growth reinvestment.",
                style={
                    "fontSize":   "13px",
                    "color":      "#6B7280",
                    "fontStyle":  "italic",
                    "margin":     "6px 0 28px 0",
                    "lineHeight": "1.6",
                },
            ),
            _note(
                "TSM cash_flow data is reported in TWD — values converted to approximate USD at "
                "30 TWD/USD for comparability with USD peers."
            ),
        ]
    )


# ══════════════════════════════════════════════════════════════════════════════
# VIEW 5 — Value Chain Margins
# ══════════════════════════════════════════════════════════════════════════════
def _margins() -> html.Div:
    # Cap at FY2025 so every layer has equal company representation in every year.
    # (NVDA has FY2026 in the DB; without this cap, Enabler FY2026 = NVDA only,
    #  making TSM visually absent from the Enabler line's last data point.)
    r = _ratios[_ratios["fiscal_year"] <= 2025].copy()
    # Gross display: reported gross_margin where available, else ebitda_margin fallback
    r["gross_display"] = r["gross_margin"].where(r["gross_margin"].notna(), r["ebitda_margin"])

    # ── Layer-average margin line chart ────────────────────────────────────
    layer_avg = (
        r.groupby(["layer", "fiscal_year"])[["gross_display", "ebitda_margin"]]
        .mean(skipna=True)     # Fix 4: explicit skipna so NaN rows never drop a company
        .reset_index()
    )

    line_fig = go.Figure()
    _TRACE_CFG = [
        ("gross_display", "Gross (blended)", "solid", 1.0),
        ("ebitda_margin",  "EBITDA",         "dash",  0.85),
    ]

    for layer in LAYER_ORDER:
        sub   = layer_avg[layer_avg["layer"] == layer].sort_values("fiscal_year")
        years = sub["fiscal_year"].astype(str).tolist()
        color = LAYER_COLORS[layer]
        short = layer.split()[0]   # "Hyperscaler", "Enabler", "Power"

        for idx_cfg, (col, suffix, dash, opacity) in enumerate(_TRACE_CFG):
            if layer == "Power Infrastructure" and col == "gross_display":
                continue
            vals     = (sub[col] * 100).round(1).tolist()
            n        = len(vals)
            text_arr = [""] * n
            if n:
                text_arr[-1] = f"  {short} {suffix}"

            line_fig.add_trace(
                go.Scatter(
                    x=years,
                    y=vals,
                    mode="lines+markers+text",
                    name=f"{layer} — {suffix}",
                    line=dict(color=color, dash=dash, width=2),
                    marker=dict(size=5),
                    opacity=opacity,
                    text=text_arr,
                    textposition="middle right",
                    textfont=dict(size=9, color=color),
                    cliponaxis=False,
                    legendgroup=layer,
                    legendgrouptitle_text=layer if idx_cfg == 0 else None,
                )
            )

    _style(line_fig, "Layer-average margins over time — gross (blended) vs EBITDA", 440)
    line_fig.update_layout(
        yaxis=dict(ticksuffix="%", title="Margin %"),
        xaxis_title="Fiscal Year",
        margin=dict(t=52, b=44, l=62, r=220),
        legend=dict(
            orientation="v",
            x=1.03,
            y=0.95,
            font=dict(size=10),
            groupclick="toggleitem",
        ),
    )

    # ── Margin waterfall grouped bar ───────────────────────────────────────
    # Most-recent available fiscal year per ticker
    max_yr = r.groupby("ticker")["fiscal_year"].max().reset_index()
    r_last = r.merge(max_yr.rename(columns={"fiscal_year": "max_fy"}), on="ticker")
    r_last = r_last[r_last["fiscal_year"] == r_last["max_fy"]]

    layer_last = (
        r_last.groupby("layer")[["gross_display", "ebitda_margin", "net_margin"]]
        .mean(skipna=True)   # Fix 2: consistent with layer_avg above; ensures TSM included
        .reset_index()
    )
    layer_last["_lo"] = layer_last["layer"].map({l: i for i, l in enumerate(LAYER_ORDER)})
    layer_last = layer_last.sort_values("_lo").drop(columns=["_lo"])

    bar_colors = [LAYER_COLORS[lyr] for lyr in layer_last["layer"]]

    wf_fig = go.Figure()
    for col, label, opacity in [
        ("gross_display", "Gross (blended)", 1.0),
        ("ebitda_margin", "EBITDA",          0.7),
        ("net_margin",    "Net",             0.4),
    ]:
        y_vals = (layer_last[col] * 100).round(1)
        wf_fig.add_trace(
            go.Bar(
                x=layer_last["layer"],
                y=y_vals,
                name=label,
                marker_color=bar_colors,
                opacity=opacity,
                text=y_vals.apply(lambda v: f"{v:.1f}%"),
                textposition="auto",
                textfont=dict(size=10),
            )
        )

    wf_fig.update_traces(textfont=dict(color="#0A0A0A"))   # Fix 4: ensure text readable on light bars
    _style(wf_fig, "Margin waterfall by layer — most-recent year averages", 380)
    wf_fig.update_layout(
        barmode="group",
        yaxis=dict(ticksuffix="%", title="Margin %", range=[0, 105]),
        xaxis_title="Layer",
        showlegend=True,
        legend=dict(orientation="h", y=-0.18, x=0),
    )

    return html.Div(
        [
            _header(
                "Value Chain Margins",
                "How do gross, EBITDA, and FCF margins compare across the AI value chain over time?",
            ),
            dcc.Graph(figure=line_fig, config={"displayModeBar": False}),
            html.P(
                "Power Infrastructure gross margin line omitted — CEG and VST do not report gross profit "
                "separately, so gross and EBITDA margin are identical for this layer.",
                style={"fontSize": "11px", "color": "#6B7280", "margin": "4px 0 12px 0"},
            ),
            _note(
                "Gross margins are blended: companies without separate gross profit reporting "
                "(GOOGL, META, CEG, VST) use EBITDA margin as a proxy. "
                "Data capped at FY2025 for full cross-company coverage across all years."
            ),
            dcc.Graph(figure=wf_fig, config={"displayModeBar": False}),
            _note(
                "The Enabler layer (NVDA, TSM) leads on both gross and EBITDA margin, "
                "reflecting fabless pricing power and AI chip demand. Hyperscalers show material "
                "gross-to-net compression from heavy capex reinvestment. Power Infrastructure "
                "trails on all metrics, consistent with regulated utility economics."
            ),
        ]
    )


# ── View 6: DCF Valuation ──────────────────────────────────────────────────────
def _dcf() -> html.Div:
    _lbl = {"fontSize": "12px", "color": "#6B7280", "marginBottom": "6px", "display": "block", "fontFamily": _FONT}
    _hdr_style = {"fontSize": "20px", "fontWeight": "500", "margin": "0 0 4px 0",
                  "color": "#0A0A0A", "fontFamily": _FONT}
    _sub_style = {"fontSize": "14px", "color": "#6B7280", "margin": "0 0 28px 0",
                  "fontFamily": _FONT}
    return html.Div(
        [
            html.Div([
                html.H2("NVDA DCF Valuation", id="dcf-section-title", style=_hdr_style),
                html.P("5-year unlevered FCF model — FY2027–FY2031 projection with terminal value",
                       id="dcf-section-subtitle", style=_sub_style),
            ]),
            # Controls row: company selector + view toggle
            html.Div(
                [
                    html.Div(
                        [
                            html.Label("Company", style=_lbl),
                            dcc.Dropdown(
                                id="dcf-ticker",
                                options=[
                                    {"label": "NVDA — Nvidia", "value": "NVDA"},
                                    {"label": "CEG — Constellation Energy", "value": "CEG"},
                                ],
                                value="NVDA",
                                clearable=False,
                                style={"width": "320px", "fontSize": "13px"},
                            ),
                        ],
                    ),
                    html.Div(
                        [
                            html.Label("View", style=_lbl),
                            dcc.RadioItems(
                                id="dcf-view-toggle",
                                options=[
                                    {"label": "Charts", "value": "charts"},
                                    {"label": "Table", "value": "table"},
                                ],
                                value="charts",
                                inline=True,
                                style={"fontSize": "13px", "fontFamily": _FONT},
                                inputStyle={"marginRight": "5px"},
                                labelStyle={"marginRight": "20px", "cursor": "pointer"},
                            ),
                        ],
                    ),
                ],
                style={"display": "flex", "alignItems": "flex-end", "gap": "40px", "marginBottom": "24px"},
            ),
            # Summary cards (always visible)
            html.Div(
                id="dcf-summary-row",
                style={"display": "flex", "gap": "16px", "marginBottom": "28px", "flexWrap": "wrap"},
            ),
            # Charts view
            html.Div(
                id="dcf-charts-div",
                children=html.Div(
                    [
                        dcc.Graph(id="dcf-build-chart", config={"displayModeBar": False}, style={"flex": "2", "minWidth": "0"}),
                        dcc.Graph(id="dcf-sensitivity",  config={"displayModeBar": False}, style={"flex": "3", "minWidth": "0"}),
                    ],
                    style={"display": "flex", "gap": "16px"},
                ),
            ),
            # Table view (populated by callback, hidden by default)
            html.Div(id="dcf-table-view", style={"display": "none"}),
            # Comparison panel (always visible, populated by callback)
            html.Div(id="dcf-compare-panel", style={"marginTop": "28px"}),
            _note(
                "Assumptions: WACC 13%, terminal growth 3.5%, revenue growth 67%/25%/16%/12%/9% "
                "(FY2027–FY2031), EBIT margin step-down 55%→50%, tax 17%, capex 2.5% of rev, "
                "D&A 1.3% of rev, ΔNWC 1.5% of ΔRev. Net cash bridge: $62.6B. Shares: 24,400M. "
                "Current price pulled live via yfinance."
            ),
        ]
    )


def _build_dcf_table_view(hist_df, proj_rows, s, dcf_module, base_year=None):
    """Return html components for the traditional Excel-style DCF table view."""
    F = _FONT

    # ── Cell style helpers ─────────────────────────────────────────────────────
    def _m(label, bold=False, sub=False):
        return html.Td(label, style={
            "fontSize": "11px" if sub else "12px",
            "fontWeight": "600" if bold else "400",
            "color": "#0A0A0A" if bold else ("#9CA3AF" if sub else "#374151"),
            "padding": "5px 10px 5px " + ("22px" if sub else "12px"),
            "borderBottom": "1px solid #F3F4F6",
            "fontFamily": F, "whiteSpace": "nowrap", "minWidth": "185px",
        })

    def _v(val, is_proj=False, bold=False, na=False):
        return html.Td(val, style={
            "fontSize": "12px",
            "fontWeight": "600" if bold else "400",
            "color": "#C9D0D8" if na else ("#0A0A0A" if bold else "#374151"),
            "padding": "5px 10px",
            "borderBottom": "1px solid #F3F4F6",
            "textAlign": "right",
            "background": "#F0F9FF" if is_proj else "white",
            "fontFamily": F, "whiteSpace": "nowrap",
        })

    def _sep(n_cols):
        return html.Tr([html.Td(
            colSpan=n_cols,
            style={"height": "6px", "background": "#F3F4F6", "padding": "0", "border": "none"},
        )])

    def _shdr(label, n_cols):
        return html.Tr([html.Td(label, colSpan=n_cols, style={
            "fontSize": "10px", "fontWeight": "600", "color": "#6B7280",
            "background": "#F9FAFB", "padding": "4px 12px",
            "borderBottom": "1px solid #E5E7EB", "fontFamily": F,
            "letterSpacing": "0.06em", "textTransform": "uppercase",
        })])

    # ── Data setup ─────────────────────────────────────────────────────────────
    hist_years = sorted(hist_df["fiscal_year"].tolist())
    proj_years = [r["fiscal_year"] for r in proj_rows]
    n_cols = 1 + len(hist_years) + len(proj_years)
    hist_by = {int(row["fiscal_year"]): row for _, row in hist_df.iterrows()}
    proj_by = {r["fiscal_year"]: r for r in proj_rows}

    # ── Format helpers ─────────────────────────────────────────────────────────
    def b(v):
        return f"${v / 1000:.1f}B" if (v is not None and not pd.isna(v)) else "—"

    def pct(v):
        return f"{v * 100:.1f}%" if (v is not None and not pd.isna(v)) else "—"

    def dfact(n):
        return f"{1 / (1 + dcf_module.BASE_WACC) ** n:.3f}×"

    # ── Row builder ────────────────────────────────────────────────────────────
    def _row(label, bold, sub, hist_fn, proj_fn, proj_bold=False):
        cells = [_m(label, bold=bold, sub=sub)]
        for yr in hist_years:
            hd = hist_by.get(int(yr))
            val = hist_fn(hd) if hd is not None else "—"
            na  = (val == "—")
            cells.append(_v(val, is_proj=False, bold=bold and not na, na=na))
        for i, yr in enumerate(proj_years):
            prow = proj_by.get(yr)
            val  = proj_fn(prow, i + 1) if prow is not None else "—"
            na   = (val == "—")
            cells.append(_v(val, is_proj=True, bold=proj_bold and not na, na=na))
        return html.Tr(cells)

    # ── Table rows ─────────────────────────────────────────────────────────────
    rows = []

    rows.append(_shdr("Revenue", n_cols))
    rows.append(_row("Revenue ($B)", True, False,
        lambda h: b(h["revenue"]),
        lambda p, _i: b(p["revenue"]),
        proj_bold=True,
    ))
    rows.append(_row("YoY Growth", False, True,
        lambda h: pct(h["revenue_growth_yoy"]),
        lambda p, i: pct(dcf_module.GROWTH_RATES[i - 1]),
    ))

    rows.append(_sep(n_cols))
    rows.append(_shdr("Profitability (Actuals shown for historical)", n_cols))
    rows.append(_row("EBIT ($B)", True, False,
        lambda h: b(h["operating_income"]),
        lambda p, _i: b(p["ebit"]),
        proj_bold=True,
    ))
    rows.append(_row("EBIT Margin", False, True,
        lambda h: pct(h["operating_income"] / h["revenue"])
            if pd.notna(h["operating_income"]) and h["revenue"] > 0 else "—",
        lambda p, i: pct(dcf_module.EBIT_MARGINS[i - 1]),
    ))
    rows.append(_row("Reported FCF ($B)", False, False,
        lambda h: b(h["fcf"]),
        lambda p, _i: "—",
    ))
    rows.append(_row("Reported FCF Margin", False, True,
        lambda h: pct(h["fcf_margin"]),
        lambda p, _i: "—",
    ))

    rows.append(_sep(n_cols))
    rows.append(_shdr("FCF Model — Projected Period Only", n_cols))
    rows.append(_row("NOPAT ($B)", False, False,
        lambda h: "—",
        lambda p, _i: b(p["nopat"]),
    ))
    rows.append(_row("+ D&A ($B)", False, True,
        lambda h: "—",
        lambda p, _i: b(p["da"]),
    ))
    rows.append(_row("− CapEx ($B)", False, True,
        lambda h: "—",
        lambda p, _i: b(p["capex"]),
    ))
    rows.append(_row("− ΔNWC ($B)", False, True,
        lambda h: "—",
        lambda p, _i: b(p["d_nwc"]),
    ))
    rows.append(_row("= Unlevered FCF ($B)", True, False,
        lambda h: "—",
        lambda p, _i: b(p["fcf"]),
        proj_bold=True,
    ))
    rows.append(_row("Unlevered FCF Margin", False, True,
        lambda h: "—",
        lambda p, _i: pct(p["fcf"] / p["revenue"]) if p["revenue"] > 0 else "—",
    ))

    rows.append(_sep(n_cols))
    rows.append(_shdr("Discounting", n_cols))
    rows.append(_row("Discount Factor", False, False,
        lambda h: "—",
        lambda p, i: dfact(i),
    ))
    rows.append(_row("PV of FCF ($B)", True, False,
        lambda h: "—",
        lambda p, _i: b(p["pv_fcf"]),
        proj_bold=True,
    ))

    # ── Column headers ─────────────────────────────────────────────────────────
    hdr_base = {"fontSize": "11px", "fontWeight": "600", "padding": "8px 10px",
                "borderBottom": "2px solid #E5E7EB", "fontFamily": F,
                "whiteSpace": "nowrap", "textAlign": "right"}
    header_cells = [html.Th("", style={**hdr_base, "background": "#F9FAFB",
                                       "textAlign": "left", "minWidth": "185px"})]
    for yr in hist_years:
        col_label = f"FY{yr}E" if yr == base_year else f"FY{yr}A"
        col_style = {**hdr_base, "background": "#F9FAFB",
                     "color": "#6B7280" if yr == base_year else "#374151"}
        header_cells.append(html.Th(col_label, style=col_style))
    for yr in proj_years:
        header_cells.append(html.Th(f"FY{yr}E", style={
            **hdr_base, "background": "#EFF6FF", "color": "#1D4ED8",
            "borderBottom": "2px solid #BFDBFE",
        }))

    # ── Assumptions card (dynamic — works for any dcf_module) ─────────────────
    _gr = " / ".join(f"{r*100:.0f}%" for r in dcf_module.GROWTH_RATES)
    _em = " → ".join(f"{dcf_module.EBIT_MARGINS[i]*100:.1f}%" for i in [0, 2, 4])
    _net_lbl = "Net Cash (EV → Equity)" if dcf_module.NET_CASH >= 0 else "Net Debt (EV → Equity)"
    _net_val = f"{'+'  if dcf_module.NET_CASH >= 0 else '−'}${abs(dcf_module.NET_CASH)/1000:.1f}B"
    assump_data = [
        ("Base Year Revenue",             f"${dcf_module.BASE_REVENUE/1000:.1f}B"),
        ("Revenue Growth FY2027–FY2031",  _gr),
        ("EBIT Margin (start→mid→end)",   _em),
        ("Tax Rate",                       f"{dcf_module.TAX_RATE*100:.1f}%"),
        ("CapEx % of Revenue",             f"{dcf_module.CAPEX_PCT*100:.1f}%"),
        ("D&A % of Revenue",               f"{dcf_module.DA_PCT*100:.1f}%"),
        ("ΔNWC % of ΔRevenue",            f"{dcf_module.NWC_PCT*100:.1f}%"),
        ("WACC",                           f"{dcf_module.BASE_WACC*100:.1f}%"),
        ("Terminal Growth Rate",           f"{dcf_module.BASE_TGR*100:.1f}%"),
        (_net_lbl,                         _net_val),
        ("Shares Outstanding",             f"{dcf_module.SHARES_OUT:,.0f}M"),
    ]
    td_k = {"fontSize": "12px", "color": "#6B7280", "padding": "3px 20px 3px 0", "fontFamily": F, "whiteSpace": "nowrap"}
    td_v = {"fontSize": "12px", "color": "#0A0A0A", "fontWeight": "500", "padding": "3px 0",
            "fontFamily": F, "whiteSpace": "nowrap"}
    half = len(assump_data) // 2 + len(assump_data) % 2
    left_rows  = [html.Tr([html.Td(k, style=td_k), html.Td(v, style=td_v)]) for k, v in assump_data[:half]]
    right_rows = [html.Tr([html.Td(k, style=td_k), html.Td(v, style=td_v)]) for k, v in assump_data[half:]]
    assump_card = html.Div([
        html.P("Key Assumptions", style={"fontSize": "13px", "fontWeight": "600", "color": "#0A0A0A",
                                          "margin": "0 0 10px 0", "fontFamily": F}),
        html.Div([
            html.Table(left_rows,  style={"borderCollapse": "collapse", "flex": "1"}),
            html.Table(right_rows, style={"borderCollapse": "collapse", "flex": "1"}),
        ], style={"display": "flex", "gap": "40px"}),
    ], style={"background": "white", "border": "1px solid #E5E7EB", "borderRadius": "8px",
              "padding": "16px 20px", "marginBottom": "16px"})

    # ── Model table ────────────────────────────────────────────────────────────
    model_card = html.Div([
        html.P("DCF Model", style={"fontSize": "13px", "fontWeight": "600", "color": "#0A0A0A",
                                    "margin": "0 0 10px 0", "fontFamily": F}),
        html.Div(
            html.Table(
                [html.Thead(html.Tr(header_cells)), html.Tbody(rows)],
                style={"borderCollapse": "collapse", "width": "100%"},
            ),
            style={"overflowX": "auto"},
        ),
    ], style={"background": "white", "border": "1px solid #E5E7EB", "borderRadius": "8px",
              "padding": "16px 20px", "marginBottom": "16px"})

    # ── Equity bridge summary ──────────────────────────────────────────────────
    iv   = s["intrinsic_value_per_share"]
    px   = s["current_price"]
    updn = s["upside_downside_pct"]
    ev_b = s["enterprise_value"] / 1_000
    eq_b = s["equity_value"] / 1_000
    sum_pv = sum(r["pv_fcf"] for r in proj_rows) / 1_000
    pv_tv  = ev_b - sum_pv

    if iv is not None and not pd.isna(iv) and iv < 0:
        updn_str, updn_color = "Model: review assumptions", "#6B7280"
    elif updn is not None and not pd.isna(updn):
        updn_color = "#059669" if updn >= 0 else "#EF4444"
        updn_str   = f"{updn:+.1f}%"
    else:
        updn_str, updn_color = "—", "#6B7280"
    px_str_b   = f"${px:.2f}" if (px and px > 0) else "—"

    bridge_items = [
        ("Sum of PV FCFs",           f"${sum_pv:.1f}B",  "#374151"),
        ("+ PV of Terminal Value",   f"${pv_tv:.1f}B",   "#374151"),
        ("= Enterprise Value",       f"${ev_b:.1f}B",    "#0A0A0A"),
        (_net_lbl,                   _net_val,           "#374151"),
        ("= Equity Value",           f"${eq_b:.1f}B",    "#0A0A0A"),
        ("÷ Shares",                 f"{dcf_module.SHARES_OUT:,.0f}M", "#374151"),
        ("= Intrinsic Value",        f"${iv:.2f} / share",
         LAYER_COLORS.get(LAYER_MAP.get(dcf_module.TICKER, "Enabler"), LAYER_COLORS["Enabler"])),
        ("Current Price",            px_str_b,           "#0A0A0A"),
        ("Upside / (Downside)",      updn_str,           updn_color),
    ]
    bridge_cells = [
        html.Div([
            html.P(lbl, style={"fontSize": "11px", "color": "#6B7280", "margin": "0 0 4px 0", "fontFamily": F}),
            html.P(val, style={"fontSize": "15px", "fontWeight": "500", "color": col, "margin": "0", "fontFamily": F}),
        ], style={"background": "white", "border": "1px solid #E5E7EB", "borderRadius": "6px",
                  "padding": "10px 14px", "flex": "1", "minWidth": "110px"})
        for lbl, val, col in bridge_items
    ]
    bridge_card = html.Div([
        html.P("Equity Value Bridge", style={"fontSize": "13px", "fontWeight": "600", "color": "#0A0A0A",
                                              "margin": "0 0 10px 0", "fontFamily": F}),
        html.Div(bridge_cells, style={"display": "flex", "gap": "10px", "flexWrap": "wrap"}),
    ], style={"background": "white", "border": "1px solid #E5E7EB", "borderRadius": "8px",
              "padding": "16px 20px", "marginBottom": "16px"})

    return [assump_card, model_card, bridge_card]


def _build_comparison_panel():
    """Side-by-side NVDA vs CEG model assumptions and valuation outcomes."""
    F = _FONT

    nvda_s = _dcf_summary[_dcf_summary["ticker"] == "NVDA"]
    ceg_s  = _dcf_summary[_dcf_summary["ticker"] == "CEG"]
    if nvda_s.empty or ceg_s.empty:
        return []

    n = nvda_s.iloc[0]
    c = ceg_s.iloc[0]

    def _up(v, price, iv=None):
        if iv is not None and not pd.isna(iv) and iv < 0:
            return "Model: review assumptions", "#6B7280"
        if v is None or pd.isna(v) or price is None or price <= 0:
            return "—", "#6B7280"
        color = "#059669" if v >= 0 else "#EF4444"
        return f"{v:+.1f}%", color

    nvda_up, nvda_up_color = _up(n["upside_downside_pct"], n["current_price"], n["intrinsic_value_per_share"])
    ceg_up,  ceg_up_color  = _up(c["upside_downside_pct"], c["current_price"], c["intrinsic_value_per_share"])

    nvda_px = f"${n['current_price']:.2f}" if n["current_price"] > 0 else "—"
    ceg_px  = f"${c['current_price']:.2f}" if c["current_price"] > 0 else "—"

    nvda_avg_ebit = sum(_dcf_mod.EBIT_MARGINS)     / len(_dcf_mod.EBIT_MARGINS)
    ceg_avg_ebit  = sum(_dcf_ceg_mod.EBIT_MARGINS) / len(_dcf_ceg_mod.EBIT_MARGINS)

    # Compute projected avg FCF margin from the base projections
    def _avg_fcf_margin(mod):
        rows = mod.build_projections()
        return sum(r["fcf"] / r["revenue"] for r in rows) / len(rows)

    nvda_fcf_m = _avg_fcf_margin(_dcf_mod)
    ceg_fcf_m  = _avg_fcf_margin(_dcf_ceg_mod)

    # Table rows: (label, nvda_val, ceg_val, nvda_color, ceg_color)
    def _row_data(label, nv, cv, nc="#374151", cc="#374151", bold=False):
        return (label, nv, cv, nc, cc, bold)

    rows_data = [
        # ── Model Assumptions ──────────────────────────────────────────────
        _row_data("MODEL ASSUMPTIONS", "", "", "#6B7280", "#6B7280"),
        _row_data("WACC",
                  f"{_dcf_mod.BASE_WACC*100:.1f}%",
                  f"{_dcf_ceg_mod.BASE_WACC*100:.1f}%"),
        _row_data("Terminal Growth Rate",
                  f"{_dcf_mod.BASE_TGR*100:.1f}%",
                  f"{_dcf_ceg_mod.BASE_TGR*100:.1f}%"),
        _row_data("Avg EBIT Margin (proj)",
                  f"{nvda_avg_ebit*100:.1f}%",
                  f"{ceg_avg_ebit*100:.1f}%"),
        _row_data("Avg FCF Margin (proj)",
                  f"{nvda_fcf_m*100:.1f}%",
                  f"{ceg_fcf_m*100:.1f}%"),
        _row_data("Tax Rate",
                  f"{_dcf_mod.TAX_RATE*100:.0f}%",
                  f"{_dcf_ceg_mod.TAX_RATE*100:.0f}%"),
        _row_data("CapEx % of Revenue",
                  f"{_dcf_mod.CAPEX_PCT*100:.1f}%",
                  f"{_dcf_ceg_mod.CAPEX_PCT*100:.1f}%"),
        _row_data("Base Year Revenue",
                  f"${_dcf_mod.BASE_REVENUE/1000:.0f}B",
                  f"${_dcf_ceg_mod.BASE_REVENUE/1000:.0f}B"),
        _row_data("Shares Outstanding",
                  f"{_dcf_mod.SHARES_OUT:,.0f}M",
                  f"{_dcf_ceg_mod.SHARES_OUT:,.0f}M"),
        _row_data("Net Cash / (Net Debt)",
                  f"+${_dcf_mod.NET_CASH/1000:.0f}B",
                  f"−${abs(_dcf_ceg_mod.NET_CASH)/1000:.0f}B"),
        # ── Valuation Outcome ──────────────────────────────────────────────
        _row_data("VALUATION OUTCOME", "", "", "#6B7280", "#6B7280"),
        _row_data("Enterprise Value",
                  f"${n['enterprise_value']/1000:.0f}B",
                  f"${c['enterprise_value']/1000:.0f}B"),
        _row_data("Intrinsic Value / Share",
                  f"${n['intrinsic_value_per_share']:.2f}",
                  f"${c['intrinsic_value_per_share']:.2f}",
                  nc=LAYER_COLORS["Enabler"],
                  cc=LAYER_COLORS["Power Infrastructure"],
                  bold=True),
        _row_data("Current Market Price", nvda_px, ceg_px, bold=True),
        _row_data("Upside / (Downside)",  nvda_up, ceg_up,
                  nc=nvda_up_color, cc=ceg_up_color, bold=True),
    ]

    th = {"fontSize": "11px", "fontWeight": "600", "padding": "8px 16px",
          "borderBottom": "2px solid #E5E7EB", "fontFamily": F,
          "textAlign": "right", "whiteSpace": "nowrap"}
    header = html.Tr([
        html.Th("",    style={**th, "textAlign": "left", "minWidth": "200px", "background": "#F9FAFB"}),
        html.Th("NVDA — AI Semiconductor", style={**th, "background": "#FFF7ED",
                "color": LAYER_COLORS["Enabler"], "borderBottom": f"2px solid {LAYER_COLORS['Enabler']}"}),
        html.Th("CEG — Nuclear Utility",   style={**th, "background": "#F0FDF4",
                "color": LAYER_COLORS["Power Infrastructure"],
                "borderBottom": f"2px solid {LAYER_COLORS['Power Infrastructure']}"}),
    ])

    trs = []
    for label, nv, cv, nc, cc, bold in rows_data:
        is_section = (nv == "" and cv == "")
        if is_section:
            trs.append(html.Tr([html.Td(label, colSpan=3, style={
                "fontSize": "10px", "fontWeight": "600", "color": "#6B7280",
                "background": "#F9FAFB", "padding": "4px 16px",
                "borderBottom": "1px solid #E5E7EB", "fontFamily": F,
                "letterSpacing": "0.06em", "textTransform": "uppercase",
            })]))
        else:
            fw = "600" if bold else "400"
            td_lbl = {"fontSize": "12px", "color": "#374151", "padding": "6px 16px",
                      "borderBottom": "1px solid #F3F4F6", "fontFamily": F,
                      "whiteSpace": "nowrap", "fontWeight": fw}
            td_n = {**td_lbl, "textAlign": "right", "color": nc,
                    "background": "#FFFBF5", "fontWeight": fw}
            td_c = {**td_lbl, "textAlign": "right", "color": cc,
                    "background": "#F0FFF4", "fontWeight": fw}
            trs.append(html.Tr([
                html.Td(label, style=td_lbl),
                html.Td(nv,    style=td_n),
                html.Td(cv,    style=td_c),
            ]))

    return [html.Div([
        html.P("NVDA vs CEG — Investment Comparison",
               style={"fontSize": "13px", "fontWeight": "600", "color": "#0A0A0A",
                      "margin": "0 0 10px 0", "fontFamily": F}),
        html.Div(
            html.Table(
                [html.Thead(header), html.Tbody(trs)],
                style={"borderCollapse": "collapse", "width": "100%"},
            ),
            style={"overflowX": "auto"},
        ),
    ], style={"background": "white", "border": "1px solid #E5E7EB", "borderRadius": "8px",
              "padding": "16px 20px"})]


# ══════════════════════════════════════════════════════════════════════════════
# App layout — tab-based navigation
# ══════════════════════════════════════════════════════════════════════════════
app    = Dash(__name__, assets_folder="assets", suppress_callback_exceptions=True)
server = app.server   # gunicorn / Render entry point

# ── Tab style constants ────────────────────────────────────────────────────────
_TAB_STYLE = {
    "color":           "#6B7280",
    "fontSize":        "13px",
    "fontFamily":      _FONT,
    "fontWeight":      "400",
    "padding":         "12px 20px",
    "backgroundColor": "white",
    "border":          "none",
    "borderBottom":    "2px solid transparent",
    "borderRadius":    "0",
}
_TAB_SELECTED = {
    "color":           "#0A0A0A",
    "fontSize":        "13px",
    "fontFamily":      _FONT,
    "fontWeight":      "500",
    "padding":         "12px 20px",
    "backgroundColor": "white",
    "border":          "none",
    "borderBottom":    "2px solid #1A1A2E",
    "borderTop":       "none",
    "borderLeft":      "none",
    "borderRight":     "none",
    "borderRadius":    "0",
}
_CONTENT = {
    "padding":         "2rem",
    "backgroundColor": "#F8F9FA",
    "minHeight":       "80vh",
    "fontFamily":      _FONT,
}

app.layout = html.Div(
    [
        # ── App header ────────────────────────────────────────────────────
        html.Div(
            [
                html.H1(
                    "AI Economy Investment Dashboard",
                    style={
                        "fontSize":   "22px",
                        "fontWeight": "600",
                        "color":      "#0A0A0A",
                        "margin":     "0 0 6px 0",
                        "fontFamily": _FONT,
                    },
                ),
                html.P(
                    "8 companies · 3 layers: Hyperscaler | Enabler | Power Infrastructure",
                    style={
                        "fontSize":   "13px",
                        "color":      "#6B7280",
                        "margin":     "0",
                        "fontFamily": _FONT,
                    },
                ),
            ],
            style={
                "textAlign":     "center",
                "padding":       "24px 0 16px 0",
                "backgroundColor": "white",
                "borderBottom":  "0.5px solid #E5E7EB",
            },
        ),

        # ── Tab navigation ────────────────────────────────────────────────
        dcc.Tabs(
            id="main-tabs",
            value="tab-overview",
            style={"backgroundColor": "white"},
            children=[
                dcc.Tab(
                    label="AI Economy Overview",
                    value="tab-overview",
                    style=_TAB_STYLE,
                    selected_style=_TAB_SELECTED,
                    children=html.Div(_overview(), style=_CONTENT),
                ),
                dcc.Tab(
                    label="Company Drilldown",
                    value="tab-drilldown",
                    style=_TAB_STYLE,
                    selected_style=_TAB_SELECTED,
                    children=html.Div(_drilldown(), style=_CONTENT),
                ),
                dcc.Tab(
                    label="Comp Table",
                    value="tab-comps",
                    style=_TAB_STYLE,
                    selected_style=_TAB_SELECTED,
                    children=html.Div(_comps(), style=_CONTENT),
                ),
                dcc.Tab(
                    label="Capital Allocation",
                    value="tab-capex",
                    style=_TAB_STYLE,
                    selected_style=_TAB_SELECTED,
                    children=html.Div(_capex(), style=_CONTENT),
                ),
                dcc.Tab(
                    label="Value Chain Margins",
                    value="tab-margins",
                    style=_TAB_STYLE,
                    selected_style=_TAB_SELECTED,
                    children=html.Div(_margins(), style=_CONTENT),
                ),
                dcc.Tab(
                    label="DCF Valuation",
                    value="tab-dcf",
                    style=_TAB_STYLE,
                    selected_style=_TAB_SELECTED,
                    children=html.Div(_dcf(), style=_CONTENT),
                ),
            ],
        ),
    ],
    style={"backgroundColor": "#F8F9FA", "fontFamily": _FONT, "minHeight": "100vh"},
)


# ══════════════════════════════════════════════════════════════════════════════
# Callbacks
# ══════════════════════════════════════════════════════════════════════════════

# ── View 2: Company Drilldown ─────────────────────────────────────────────────
@app.callback(
    Output("dd-stat-row",     "children"),
    Output("dd-growth-chart", "figure"),
    Output("dd-margin-chart", "figure"),
    Output("dd-fcf-chart",    "figure"),
    Input("drilldown-ticker", "value"),
)
def _update_drilldown(ticker):
    df    = _ratios[_ratios["ticker"] == ticker].sort_values("fiscal_year").copy()
    last  = df.iloc[-1]
    color = LAYER_COLORS[LAYER_MAP.get(ticker, "Hyperscaler")]

    def _pct(v):
        return f"{v * 100:.1f}%" if pd.notna(v) else "—"

    stat_row = [
        _card("Gross Margin",       _pct(last.get("gross_margin")),       color),
        _card("EBITDA Margin",       _pct(last.get("ebitda_margin")),      color),
        _card("FCF Margin",          _pct(last.get("fcf_margin")),         color),
        _card("Revenue Growth YoY",  _pct(last.get("revenue_growth_yoy")), color),
    ]

    years = df["fiscal_year"].astype(str).tolist()

    # Chart 1 — Revenue growth YoY
    g_fig = go.Figure(
        go.Scatter(
            x=years,
            y=(df["revenue_growth_yoy"] * 100).round(1),
            mode="lines+markers",
            line=dict(color=color, width=2),
            marker=dict(size=7),
        )
    )
    _style(g_fig, f"{ticker} — Revenue Growth YoY", 300)
    g_fig.update_layout(yaxis_ticksuffix="%", showlegend=False)
    g_fig.add_hline(y=0, line_color="#E5E7EB", line_width=1)

    # Chart 2 — Margin stack
    m_fig = go.Figure()
    for col, label, dash, opacity in [
        ("gross_margin",  "Gross",  "solid",   1.0),
        ("ebitda_margin", "EBITDA", "dash",    0.85),
        ("net_margin",    "Net",    "dot",     0.70),
        ("fcf_margin",    "FCF",    "dashdot", 0.60),
    ]:
        m_fig.add_trace(
            go.Scatter(
                x=years,
                y=(df[col] * 100).round(1),
                mode="lines+markers",
                name=label,
                line=dict(color=color, dash=dash, width=1.8),
                marker=dict(size=5),
                opacity=opacity,
            )
        )
    _style(m_fig, f"{ticker} — Margin Stack", 300)
    m_fig.update_layout(
        yaxis_ticksuffix="%",
        legend=dict(orientation="h", y=-0.30, x=0, font=dict(size=10)),
        margin=dict(t=52, b=60, l=62, r=20),
    )

    # Chart 3 — FCF absolute bar
    f_fig = go.Figure(
        go.Bar(
            x=years,
            y=(df["fcf"] / 1_000).round(1),
            marker_color=color,
        )
    )
    _style(f_fig, f"{ticker} — Free Cash Flow ($B)", 300)
    f_fig.update_layout(showlegend=False, yaxis_title="$B")
    f_fig.add_hline(y=0, line_color="#9CA3AF", line_width=1)

    return stat_row, g_fig, m_fig, f_fig


# ── View 3: Comp Table ────────────────────────────────────────────────────────
@app.callback(
    Output("comps-table",   "data"),
    Output("comps-table",   "columns"),
    Output("comps-table",   "style_data_conditional"),
    Output("comps-scatter", "figure"),
    Input("comps-filter",   "value"),
    Input("comps-table",    "sort_by"),   # Fix 5: triggers on column-header click
)
def _update_comps(layer_filter, sort_by):
    latest_r = (
        _ratios.sort_values("fiscal_year")
        .groupby("ticker", as_index=False)
        .last()
    )
    merged = latest_r.merge(
        _valuations[["ticker", "ev_to_ebitda", "price_to_fcf", "price_to_earnings"]],
        on="ticker",
    )
    merged["layer"] = merged["ticker"].map(LAYER_MAP)

    if layer_filter and layer_filter != "All":
        merged = merged[merged["layer"] == layer_filter]

    merged["_lo"] = merged["layer"].map({l: i for i, l in enumerate(LAYER_ORDER)})
    merged = merged.sort_values(["_lo", "ticker"]).drop(columns=["_lo"]).reset_index(drop=True)

    def _p(v):
        return f"{v * 100:.1f}%" if pd.notna(v) else "—"

    def _x(v):
        return f"{v:.1f}×" if pd.notna(v) else "—"

    display = pd.DataFrame(
        {
            "Ticker":        merged["ticker"],
            "Layer":         merged["layer"],
            "Gross Margin":  merged["gross_margin"].apply(_p),
            "Net Margin":    merged["net_margin"].apply(_p),
            "EBITDA Margin": merged["ebitda_margin"].apply(_p),
            "FCF Margin":    merged["fcf_margin"].apply(_p),
            "EV/EBITDA":     merged["ev_to_ebitda"].apply(_x),
            "P/FCF":         merged["price_to_fcf"].apply(_x),
            "P/E":           merged["price_to_earnings"].apply(_x),
        }
    )

    # Fix 5: explicit visible-column list (excludes hidden raw keys below)
    _DISPLAY_COLS = ["Ticker", "Layer", "Gross Margin", "Net Margin",
                     "EBITDA Margin", "FCF Margin", "EV/EBITDA", "P/FCF", "P/E"]
    columns = [{"name": c, "id": c} for c in _DISPLAY_COLS]

    # Fix 5: add hidden raw numeric columns for server-side sort dispatch
    display["gross_margin_raw"]  = merged["gross_margin"]  * 100
    display["net_margin_raw"]    = merged["net_margin"]    * 100
    display["ebitda_margin_raw"] = merged["ebitda_margin"] * 100
    display["fcf_margin_raw"]    = merged["fcf_margin"]    * 100
    display["ev_ebitda_raw"]     = merged["ev_to_ebitda"]
    display["p_fcf_raw"]         = merged["price_to_fcf"]
    display["p_e_raw"]           = merged["price_to_earnings"]

    def _rgba(hex_c: str, a: float) -> str:
        h = hex_c.lstrip("#")
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        return f"rgba({r},{g},{b},{a})"

    style_cond = []

    for layer, color in LAYER_COLORS.items():
        style_cond.append(
            {
                "if": {
                    "filter_query": f'{{Layer}} = "{layer}"',
                    "column_id": "Layer",
                },
                "backgroundColor": _rgba(color, 0.08),
                "color": color,
                "fontWeight": "500",
            }
        )

    style_cond.append(
        {"if": {"filter_query": '{Ticker} = "NVDA"'},
         "borderLeft": f"3px solid {LAYER_COLORS['Enabler']}"}
    )

    style_cond.append(
        {"if": {"row_index": "odd"}, "backgroundColor": "#FAFAFA"}
    )

    # Fix 5: sort dispatch — route display column names to raw numeric keys
    _SORT_KEY = {
        "Gross Margin":  "gross_margin_raw",
        "Net Margin":    "net_margin_raw",
        "EBITDA Margin": "ebitda_margin_raw",
        "FCF Margin":    "fcf_margin_raw",
        "EV/EBITDA":     "ev_ebitda_raw",
        "P/FCF":         "p_fcf_raw",
        "P/E":           "p_e_raw",
    }
    records = display.to_dict("records")
    if sort_by:
        col_id  = sort_by[0]["column_id"]
        asc     = sort_by[0]["direction"] == "asc"
        raw_key = _SORT_KEY.get(col_id, col_id)
        if asc:
            records.sort(
                key=lambda row: (
                    row.get(raw_key) is None,
                    row.get(raw_key) if row.get(raw_key) is not None else 0,
                )
            )
        else:
            records.sort(
                key=lambda row: (
                    row.get(raw_key) is None,
                    -(row.get(raw_key) if row.get(raw_key) is not None else 0),
                )
            )

    # ── Scatter: EV/EBITDA vs EBITDA Margin ──────────────────────────────
    x_arr = (merged["ebitda_margin"] * 100).values.astype(float)
    y_arr = merged["ev_to_ebitda"].values.astype(float)
    mask  = ~(np.isnan(x_arr) | np.isnan(y_arr))
    x_clean, y_clean = x_arr[mask], y_arr[mask]

    sc_fig = go.Figure()

    # OLS trend line
    if len(x_clean) >= 2:
        m_coef, b_coef = np.polyfit(x_clean, y_clean, 1)
        x_line = np.linspace(x_clean.min(), x_clean.max(), 80)
        sc_fig.add_trace(
            go.Scatter(
                x=x_line,
                y=(m_coef * x_line + b_coef),
                mode="lines",
                line=dict(color="#9CA3AF", width=1.5, dash="dash"),
                showlegend=False,
                hoverinfo="skip",
            )
        )

    # One marker trace per layer
    for layer in LAYER_ORDER:
        sub = merged[merged["layer"] == layer]
        sc_fig.add_trace(
            go.Scatter(
                x=(sub["ebitda_margin"] * 100).round(1),
                y=sub["ev_to_ebitda"].round(1),
                mode="markers+text",
                name=layer,
                marker=dict(
                    color=LAYER_COLORS[layer],
                    size=10,
                    line=dict(width=1, color="white"),
                ),
                text=sub["ticker"],
                textposition="top center",
                textfont=dict(size=10),
            )
        )

    _style(sc_fig, "EV/EBITDA vs EBITDA Margin — valuation vs profitability", 380)
    sc_fig.update_layout(
        xaxis=dict(title="EBITDA Margin (%)", ticksuffix="%"),
        yaxis=dict(title="EV/EBITDA", ticksuffix="×"),
        legend=dict(orientation="h", y=-0.18, x=0),
    )

    return records, columns, style_cond, sc_fig


# ── View 4: Capex-%-Revenue hover highlight ───────────────────────────────────
# All 8 traces default to opacity=0.15. On hover the nearest trace goes to 1.0;
# all others stay faded. clear_on_unhover=True resets to 0.15 on mouse-leave.
@app.callback(
    Output("capex-pct-chart", "figure"),
    Input("capex-pct-chart", "hoverData"),
    prevent_initial_call=True,
)
def _capex_pct_hover(hoverData):
    patched  = Patch()
    n_traces = len(ALL_TICKERS)   # 8 companies → 8 traces in the capex-% chart
    if hoverData and hoverData.get("points"):
        curve_num = hoverData["points"][0].get("curveNumber", None)
        for i in range(n_traces):
            patched["data"][i]["opacity"] = 1.0 if i == curve_num else 0.15
    else:
        for i in range(n_traces):
            patched["data"][i]["opacity"] = 0.15
    return patched


# ── View 6: DCF Valuation ─────────────────────────────────────────────────────
@app.callback(
    Output("dcf-summary-row",    "children"),
    Output("dcf-build-chart",    "figure"),
    Output("dcf-sensitivity",    "figure"),
    Output("dcf-charts-div",     "style"),
    Output("dcf-table-view",     "children"),
    Output("dcf-table-view",     "style"),
    Output("dcf-compare-panel",  "children"),
    Input("dcf-ticker",          "value"),
    Input("dcf-view-toggle",     "value"),
)
def _update_dcf(ticker, view):
    _show = {"display": "block"}
    _hide = {"display": "none"}
    charts_style = _show if view == "charts" else _hide
    table_style  = _show if view == "table"  else _hide

    # pick the right module + historical data frame for this ticker
    mod  = _dcf_mod if ticker == "NVDA" else _dcf_ceg_mod
    hist = _nvda_hist if ticker == "NVDA" else _ceg_hist
    iv_color = LAYER_COLORS.get(LAYER_MAP.get(ticker, "Enabler"), LAYER_COLORS["Enabler"])

    compare = _build_comparison_panel()

    def _placeholder(msg):
        fig = go.Figure()
        _style(fig, "", 380)
        fig.add_annotation(text=msg, xref="paper", yref="paper",
                           x=0.5, y=0.5, showarrow=False,
                           font=dict(size=13, color="#6B7280"))
        return fig

    outputs     = _dcf_outputs[_dcf_outputs["ticker"] == ticker].sort_values("year").copy()
    summary_row = _dcf_summary[_dcf_summary["ticker"] == ticker]

    if outputs.empty or summary_row.empty:
        err = _placeholder("DCF data unavailable — check console for startup errors.")
        return [], err, err, _show, [], _hide, compare

    s    = summary_row.iloc[0]
    iv   = s["intrinsic_value_per_share"]
    px   = s["current_price"]
    updn = s["upside_downside_pct"]
    ev_b = s["enterprise_value"] / 1_000

    if iv is not None and not pd.isna(iv) and iv < 0:
        updn_str, updn_color = "Model: review assumptions", "#6B7280"
    elif updn is not None and not pd.isna(updn):
        updn_color = "#059669" if updn >= 0 else "#EF4444"
        updn_str   = f"{updn:+.1f}%"
    else:
        updn_str, updn_color = "—", "#6B7280"
    px_str     = f"${px:.2f}" if (px and px > 0) else "—"

    cards = [
        _card("Intrinsic Value / Share", f"${iv:.2f}",   iv_color),
        _card("Current Price (Live)",     px_str,          "#0A0A0A"),
        _card("Upside / Downside",        updn_str,        updn_color),
        _card("Enterprise Value",         f"${ev_b:.1f}B", "#0A0A0A"),
    ]

    # ── DCF build chart ────────────────────────────────────────────────────────
    years   = outputs["year"].astype(str).tolist()
    pv_fcfs = (outputs["pv_fcf"] / 1_000).round(2).tolist()
    pv_tv_b = round(ev_b - sum(pv_fcfs), 2)

    build_fig = go.Figure()
    build_fig.add_trace(go.Bar(
        x=years, y=pv_fcfs, name="PV of FCF",
        marker_color=LAYER_COLORS["Hyperscaler"],
        text=[f"${v:.1f}B" for v in pv_fcfs],
        textposition="outside", textfont=dict(size=10), cliponaxis=False,
    ))
    build_fig.add_trace(go.Bar(
        x=["TV"], y=[pv_tv_b], name="PV of Terminal Value",
        marker_color=iv_color,
        text=[f"${pv_tv_b:.1f}B"],
        textposition="outside", textfont=dict(size=10), cliponaxis=False,
    ))
    build_fig.add_hline(
        y=ev_b, line_dash="dot", line_color="#6B7280", line_width=1.2,
        annotation_text=f"EV ${ev_b:.1f}B", annotation_position="top right",
        annotation_font=dict(size=10, color="#6B7280"),
    )
    _style(build_fig, "DCF Value Bridge — PV of FCFs + Terminal Value", 380)
    build_fig.update_layout(
        barmode="group", yaxis_title="$B", showlegend=True,
        legend=dict(orientation="h", y=-0.18, x=0),
    )

    # ── Sensitivity heatmap ────────────────────────────────────────────────────
    grid = mod._SENSITIVITY_GRID or mod.build_sensitivity()
    wacc_labels = [f"{w*100:g}%" for w in mod.WACC_AXIS]
    tgr_labels  = [f"{t*100:g}%" for t in mod.TGR_AXIS]
    text_grid   = [[f"${v:.0f}" for v in row] for row in grid]
    z_mid       = px if (px and px > 0) else iv

    sens_fig = go.Figure(go.Heatmap(
        z=grid, x=tgr_labels, y=wacc_labels,
        text=text_grid, texttemplate="%{text}", textfont=dict(size=11),
        colorscale=[[0.0, "#EF4444"], [0.5, "#FFFFFF"], [1.0, "#22C55E"]],
        zmid=z_mid, showscale=False, xgap=3, ygap=3,
    ))
    _style(sens_fig,
           f"Sensitivity: IV/Share — WACC vs Terminal Growth Rate  (current {px_str})",
           380)
    has_negatives = any(v < 0 for row in grid for v in row if v is not None and not pd.isna(v))
    sens_annotations = []
    if has_negatives:
        sens_annotations.append(dict(
            text="Negative cells: net debt exceeds model EV under these assumptions",
            xref="paper", yref="paper", x=0.0, y=-0.12,
            xanchor="left", showarrow=False,
            font=dict(size=9, color="#9CA3AF", family=_FONT),
        ))
    sens_fig.update_layout(
        xaxis=dict(title="Terminal Growth Rate", showline=False, ticks=""),
        yaxis=dict(title="WACC", showline=False, ticks="", autorange="reversed"),
        margin=dict(t=72, b=56, l=80, r=20),
        annotations=sens_annotations,
    )

    # ── Table view ─────────────────────────────────────────────────────────────
    proj_rows = mod.build_projections()
    if view == "table":
        hist_for_table = hist.copy()
        table_base_year = None
        if ticker == "CEG":
            base_row = {
                "fiscal_year": 2026,
                "revenue":     _dcf_ceg_mod.BASE_REVENUE,
                "operating_income": float("nan"),
                "fcf":         float("nan"),
                "fcf_margin":  float("nan"),
                "revenue_growth_yoy": float("nan"),
            }
            hist_for_table = (
                pd.concat([hist_for_table, pd.DataFrame([base_row])])
                .sort_values("fiscal_year")
                .reset_index(drop=True)
            )
            table_base_year = 2026
        table_content = _build_dcf_table_view(hist_for_table, proj_rows, s, mod,
                                               base_year=table_base_year)
        if ticker == "CEG":
            table_content.append(html.P(
                "Note: Historical FCF is negative due to nuclear maintenance capex cycles "
                "and mark-to-market hedge losses on power contracts — not an operating deterioration.",
                style={"fontSize": "11px", "color": "#6B7280", "margin": "12px 0 0 0",
                       "fontFamily": _FONT, "fontStyle": "italic"},
            ))
    else:
        table_content = []

    return cards, build_fig, sens_fig, charts_style, table_content, table_style, compare


@app.callback(
    Output("dcf-section-title",    "children"),
    Output("dcf-section-subtitle", "children"),
    Input("dcf-ticker", "value"),
)
def _update_dcf_title(ticker):
    _titles = {
        "NVDA": ("NVDA DCF Valuation",
                 "5-year unlevered FCF model — FY2027–FY2031 projection with terminal value"),
        "CEG":  ("CEG DCF Valuation",
                 "5-year unlevered FCF model — FY2027–FY2031 projection with terminal value"),
    }
    title, subtitle = _titles.get(ticker, _titles["NVDA"])
    return title, subtitle


# ══════════════════════════════════════════════════════════════════════════════
# Entry point
# ══════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    app.run(debug=True, port=8050)
