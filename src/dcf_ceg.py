"""
dcf_ceg.py — Unlevered FCF DCF model for CEG (FY2027–FY2031)

Run standalone:  python src/dcf_ceg.py
Imported by:     app.py (calls run() at startup)
"""

import sqlite3
from pathlib import Path

import yfinance as yf

# ── Paths ──────────────────────────────────────────────────────────────────────
DB_PATH = Path(__file__).parent.parent / "data" / "financials.db"

# ── DCF assumptions ────────────────────────────────────────────────────────────
TICKER       = "CEG"
BASE_REVENUE = 40_000.0                               # $M, FY2026 annualized (~$40B post-Calpine)
GROWTH_RATES = [0.10, 0.09, 0.08, 0.06, 0.05]        # FY2027–FY2031
EBIT_MARGINS = [0.12, 0.125, 0.13, 0.135, 0.14]      # linear step-up 12%→14%
TAX_RATE     = 0.26
CAPEX_PCT    = 0.085       # revised: mgmt guidance ~$2B/yr growth + maintenance ≈ 8.5% of rev
DA_PCT       = 0.025
NWC_PCT      = 0.010    # % of ΔRevenue; positive = cash outflow
BASE_WACC    = 0.08
BASE_TGR     = 0.025
# NET_CASH is negative here: equity = EV + NET_CASH = EV − net debt
# Q1 2026 10-Q (Mar 31 2026): LTD $16.99B − cash $0.80B ≈ $16.2B net debt
NET_CASH     = -16_200.0   # $M
SHARES_OUT   = 361.0       # M shares (diluted, post-Calpine)

WACC_AXIS = [0.065, 0.075, 0.08, 0.085, 0.095]
TGR_AXIS  = [0.015, 0.020, 0.025, 0.030, 0.035]

# ── Module-level cache (populated by run(), consumed by app.py callback) ───────
_LIVE_PRICE       = 0.0
_SENSITIVITY_GRID = None

# ── SQL — tables already exist from dcf_nvidia.run(); only insert here ─────────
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
def get_ceg_price() -> float:
    try:
        info  = yf.Ticker("CEG").info
        price = info.get("currentPrice") or info.get("regularMarketPrice")
        if price is None:
            raise ValueError("price fields are None")
        return float(price)
    except Exception as exc:
        print(f"  [WARN] yfinance CEG price fetch failed: {exc} — using 0.0 fallback")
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
    eq_val     = round(ev + NET_CASH, 2)   # NET_CASH < 0 → subtract net debt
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
        row   = []
        projs = build_projections(wacc=wacc)
        for tgr in TGR_AXIS:
            s = compute_summary(projs, wacc, tgr, 0.0)
            row.append(s["intrinsic_value_per_share"])
        grid.append(row)
    return grid


# ── Main entry ─────────────────────────────────────────────────────────────────
def run():
    """Compute CEG DCF, write results to existing DB tables, cache grid."""
    global _LIVE_PRICE, _SENSITIVITY_GRID

    if not DB_PATH.exists():
        print(f"  [WARN] dcf_ceg.run(): DB not found at {DB_PATH} — skipping")
        return

    conn = sqlite3.connect(str(DB_PATH))
    # Tables already created by dcf_nvidia.run() — no CREATE needed

    price = get_ceg_price()
    _LIVE_PRICE = price

    # 1. Assumptions
    assumptions = [
        (TICKER, "base_revenue",       BASE_REVENUE,    "base"),
        (TICKER, "growth_fy2027",      GROWTH_RATES[0], "base"),
        (TICKER, "growth_fy2028",      GROWTH_RATES[1], "base"),
        (TICKER, "growth_fy2029",      GROWTH_RATES[2], "base"),
        (TICKER, "growth_fy2030",      GROWTH_RATES[3], "base"),
        (TICKER, "growth_fy2031",      GROWTH_RATES[4], "base"),
        (TICKER, "ebit_margin_fy2027", EBIT_MARGINS[0], "base"),
        (TICKER, "ebit_margin_fy2028", EBIT_MARGINS[1], "base"),
        (TICKER, "ebit_margin_fy2029", EBIT_MARGINS[2], "base"),
        (TICKER, "ebit_margin_fy2030", EBIT_MARGINS[3], "base"),
        (TICKER, "ebit_margin_fy2031", EBIT_MARGINS[4], "base"),
        (TICKER, "tax_rate",           TAX_RATE,        "base"),
        (TICKER, "capex_pct",          CAPEX_PCT,       "base"),
        (TICKER, "da_pct",             DA_PCT,          "base"),
        (TICKER, "nwc_pct",            NWC_PCT,         "base"),
        (TICKER, "wacc",               BASE_WACC,       "base"),
        (TICKER, "terminal_growth",    BASE_TGR,        "base"),
        (TICKER, "net_cash",           NET_CASH,        "base"),
        (TICKER, "shares_out_m",       SHARES_OUT,      "base"),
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

    # 4. Cache sensitivity grid
    _SENSITIVITY_GRID = build_sensitivity()

    ev_b = summary["enterprise_value"] / 1_000
    print(
        f"  DCF (CEG):  IV/share=${summary['intrinsic_value_per_share']:.2f}  "
        f"EV=${ev_b:.1f}B  price=${price:.2f}"
    )


if __name__ == "__main__":
    run()
