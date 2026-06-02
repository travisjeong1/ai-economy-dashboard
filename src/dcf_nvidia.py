"""
dcf_nvidia.py — Unlevered FCF DCF model for NVDA (FY2027–FY2031)

Run standalone:  python src/dcf_nvidia.py
Imported by:     app.py (calls run() at startup)
"""

import math
import sqlite3
from pathlib import Path

import yfinance as yf

# ── Paths ──────────────────────────────────────────────────────────────────────
DB_PATH = Path(__file__).parent.parent / "data" / "financials.db"

# ── DCF assumptions ────────────────────────────────────────────────────────────
TICKER       = "NVDA"
BASE_REVENUE = 215_900.0                              # $M, FY2026 actual
GROWTH_RATES = [0.67, 0.25, 0.16, 0.12, 0.09]        # FY2027–FY2031
EBIT_MARGINS = [0.55, 0.5375, 0.525, 0.5125, 0.50]   # linear step-down 55%→50%
TAX_RATE     = 0.17
CAPEX_PCT    = 0.025
DA_PCT       = 0.013
NWC_PCT      = 0.015    # % of ΔRevenue; positive = cash outflow (receivables growth)
BASE_WACC    = 0.13
BASE_TGR     = 0.035
NET_CASH     = 62_600.0   # $M bridge from EV → equity value
SHARES_OUT   = 24_400.0   # M shares (NOT $M — iv_share = eq_val_$M / shares_M = $/share)

WACC_AXIS = [0.11, 0.12, 0.13, 0.14, 0.15]
TGR_AXIS  = [0.020, 0.025, 0.035, 0.045, 0.050]

# ── Module-level cache (populated by run(), consumed by app.py callback) ───────
_LIVE_PRICE      = 0.0   # float: current NVDA price from yfinance
_SENSITIVITY_GRID = None  # list[list[float]]: 5×5 IV/share grid (WACC × TGR)

# ── SQL ────────────────────────────────────────────────────────────────────────
_CREATE = """
CREATE TABLE IF NOT EXISTS dcf_assumptions (
    ticker          TEXT NOT NULL,
    assumption_name TEXT NOT NULL,
    value           REAL,
    scenario        TEXT NOT NULL DEFAULT 'base',
    PRIMARY KEY (ticker, assumption_name, scenario)
);

CREATE TABLE IF NOT EXISTS dcf_outputs (
    ticker  TEXT    NOT NULL,
    year    INTEGER NOT NULL,
    revenue REAL,
    ebit    REAL,
    nopat   REAL,
    fcf     REAL,
    pv_fcf  REAL,
    PRIMARY KEY (ticker, year)
);

CREATE TABLE IF NOT EXISTS dcf_summary (
    ticker                    TEXT PRIMARY KEY,
    enterprise_value          REAL,
    equity_value              REAL,
    intrinsic_value_per_share REAL,
    current_price             REAL,
    upside_downside_pct       REAL
);
"""

_INS_ASSUMPTION = """
    INSERT OR REPLACE INTO dcf_assumptions (ticker, assumption_name, value, scenario)
    VALUES (?, ?, ?, ?)
"""

_INS_OUTPUT = """
    INSERT OR REPLACE INTO dcf_outputs (ticker, year, revenue, ebit, nopat, fcf, pv_fcf)
    VALUES (?, ?, ?, ?, ?, ?, ?)
"""

_INS_SUMMARY = """
    INSERT OR REPLACE INTO dcf_summary
    (ticker, enterprise_value, equity_value, intrinsic_value_per_share,
     current_price, upside_downside_pct)
    VALUES (?, ?, ?, ?, ?, ?)
"""


# ── Helpers ────────────────────────────────────────────────────────────────────
def get_nvda_price() -> float:
    try:
        info  = yf.Ticker("NVDA").info
        price = info.get("currentPrice") or info.get("regularMarketPrice")
        if price is None:
            raise ValueError("price fields are None")
        return float(price)
    except Exception as exc:
        print(f"  [WARN] yfinance NVDA price fetch failed: {exc} — using 0.0 fallback")
        return 0.0


def build_projections(wacc: float = BASE_WACC) -> list:
    """Return 5-year FCF projection rows, discounted at wacc."""
    rows = []
    prior_rev = BASE_REVENUE
    for i, (g, em) in enumerate(zip(GROWTH_RATES, EBIT_MARGINS)):
        year_num = i + 1
        rev   = prior_rev * (1 + g)
        ebit  = rev * em
        nopat = ebit * (1 - TAX_RATE)
        da    = rev * DA_PCT
        capex = rev * CAPEX_PCT
        d_nwc = (rev - prior_rev) * NWC_PCT
        fcf   = nopat + da - capex - d_nwc
        pv    = fcf / (1 + wacc) ** year_num
        rows.append({
            "year_num":    year_num,
            "fiscal_year": 2026 + year_num,
            "revenue":     round(rev,   2),
            "ebit":        round(ebit,  2),
            "nopat":       round(nopat, 2),
            "da":          round(da,    2),
            "capex":       round(capex, 2),
            "d_nwc":       round(d_nwc, 2),
            "fcf":         round(fcf,   2),
            "pv_fcf":      round(pv,    2),
        })
        prior_rev = rev
    return rows


def compute_summary(projections: list, wacc: float, tgr: float, price: float) -> dict:
    """Compute EV, equity value, IV/share and upside for a given (wacc, tgr, price)."""
    if wacc <= tgr:
        nan = float("nan")
        return {
            "enterprise_value": nan, "equity_value": nan,
            "intrinsic_value_per_share": nan, "current_price": price,
            "upside_downside_pct": nan, "pv_tv": nan, "sum_pv_fcf": nan,
        }
    sum_pv_fcf = sum(r["pv_fcf"] for r in projections)
    fcf5       = projections[-1]["fcf"]
    tv         = fcf5 * (1 + tgr) / (wacc - tgr)
    pv_tv      = tv / (1 + wacc) ** 5
    ev         = round(sum_pv_fcf + pv_tv, 2)
    eq_val     = round(ev + NET_CASH, 2)
    iv_share   = round(eq_val / SHARES_OUT, 2)  # ($M) / (M shares) = $ per share
    upside     = round((iv_share / price - 1) * 100, 2) if price > 0 else None
    return {
        "enterprise_value":          ev,
        "equity_value":              eq_val,
        "intrinsic_value_per_share": iv_share,
        "current_price":             price,
        "upside_downside_pct":       upside,
        "pv_tv":                     round(pv_tv,      2),
        "sum_pv_fcf":                round(sum_pv_fcf, 2),
    }


def build_sensitivity() -> list:
    """Return 5×5 grid of IV/share (rows=WACC, cols=TGR)."""
    grid = []
    for wacc in WACC_AXIS:
        row  = []
        projs = build_projections(wacc=wacc)
        for tgr in TGR_AXIS:
            s = compute_summary(projs, wacc, tgr, 0.0)
            row.append(s["intrinsic_value_per_share"])
        grid.append(row)
    return grid


# ── Main entry ─────────────────────────────────────────────────────────────────
def run():
    """Create DCF tables, compute NVDA DCF, write results to DB, cache grid."""
    global _LIVE_PRICE, _SENSITIVITY_GRID

    if not DB_PATH.exists():
        print(f"  [WARN] dcf_nvidia.run(): DB not found at {DB_PATH} — skipping")
        return

    conn = sqlite3.connect(str(DB_PATH))
    conn.executescript(_CREATE)
    conn.commit()

    price = get_nvda_price()
    _LIVE_PRICE = price

    # 1. Assumptions
    assumptions = [
        (TICKER, "base_revenue",    BASE_REVENUE,    "base"),
        (TICKER, "growth_fy2027",   GROWTH_RATES[0], "base"),
        (TICKER, "growth_fy2028",   GROWTH_RATES[1], "base"),
        (TICKER, "growth_fy2029",   GROWTH_RATES[2], "base"),
        (TICKER, "growth_fy2030",   GROWTH_RATES[3], "base"),
        (TICKER, "growth_fy2031",   GROWTH_RATES[4], "base"),
        (TICKER, "ebit_margin_fy2027", EBIT_MARGINS[0], "base"),
        (TICKER, "ebit_margin_fy2028", EBIT_MARGINS[1], "base"),
        (TICKER, "ebit_margin_fy2029", EBIT_MARGINS[2], "base"),
        (TICKER, "ebit_margin_fy2030", EBIT_MARGINS[3], "base"),
        (TICKER, "ebit_margin_fy2031", EBIT_MARGINS[4], "base"),
        (TICKER, "tax_rate",        TAX_RATE,        "base"),
        (TICKER, "capex_pct",       CAPEX_PCT,       "base"),
        (TICKER, "da_pct",          DA_PCT,          "base"),
        (TICKER, "nwc_pct",         NWC_PCT,         "base"),
        (TICKER, "wacc",            BASE_WACC,       "base"),
        (TICKER, "terminal_growth", BASE_TGR,        "base"),
        (TICKER, "net_cash",        NET_CASH,        "base"),
        (TICKER, "shares_out_m",    SHARES_OUT,      "base"),
    ]
    conn.executemany(_INS_ASSUMPTION, assumptions)

    # 2. Year-by-year outputs
    projections = build_projections()
    for r in projections:
        conn.execute(_INS_OUTPUT, (
            TICKER, r["fiscal_year"],
            r["revenue"], r["ebit"], r["nopat"], r["fcf"], r["pv_fcf"],
        ))

    # 3. Summary
    summary = compute_summary(projections, BASE_WACC, BASE_TGR, price)
    conn.execute(_INS_SUMMARY, (
        TICKER,
        summary["enterprise_value"],
        summary["equity_value"],
        summary["intrinsic_value_per_share"],
        summary["current_price"],
        summary["upside_downside_pct"],
    ))

    conn.commit()
    conn.close()

    # 4. Build and cache sensitivity grid (pure math, no I/O)
    _SENSITIVITY_GRID = build_sensitivity()

    ev_b = summary["enterprise_value"] / 1_000
    print(
        f"  DCF (NVDA): IV/share=${summary['intrinsic_value_per_share']:.2f}  "
        f"EV=${ev_b:.1f}B  price=${price:.2f}"
    )


if __name__ == "__main__":
    run()
