"""
valuations.py — Computes current market valuation multiples for all 8 tickers.

Data sources:
  yfinance  → shares_outstanding, current_price (market data only)
  SQLite    → EBITDA, FCF, net_income, total_debt, cash_and_equivalents
              (from the most recently completed fiscal year per company)

Formulas:
  Market Cap        = shares_outstanding × current_price   ($M USD)
  EV                = Market Cap + total_debt - cash_and_equivalents
  EV / EBITDA       = EV / EBITDA   (EBITDA from ratios table)
  P / FCF           = Market Cap / FCF   (FCF from ratios table)
  P / E             = Market Cap / net_income   (net_income from income_statement)

Share-count methodology:
  Most tickers: impliedSharesOutstanding (sums all share classes, e.g. GOOGL A+B+C).
    yfinance sharesOutstanding returns only the primary class (GOOGL Class A = ~5.8B),
    understating market cap by ~2x. impliedSharesOutstanding = ~12.1B is correct.

  TSM (TSMC): primary listing is TWSE (2330.TW), not NYSE ADR.
    The NYSE ADR represents 5 ordinary shares each. Using ADR shares (5.19B) ×
    ADR price produces the correct ADR market cap, but Yahoo Finance's displayed
    "$9T" figure erroneously multiplies ordinary share float (23.6B) by ADR price —
    a 5× mismatch. Option B (TWSE ordinary × TWSE price ÷ FX) is internally
    consistent: same share class, same exchange, correct FX conversion.
    TSMC fundamentals (EBITDA, FCF, NI, debt, cash) are stored as NT$M and
    converted to USD$M by dividing by the live USDTWD spot rate (TWD=X).
"""

import sqlite3
import yfinance as yf
from datetime import date, datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).parent.parent
DB_PATH  = BASE_DIR / "data" / "financials.db"

ALL_TICKERS = ["MSFT", "NVDA", "CEG", "VST", "GOOGL", "AMZN", "META", "TSM"]

CREATE_VALUATIONS = """
CREATE TABLE IF NOT EXISTS valuations (
    ticker              TEXT    PRIMARY KEY,
    fiscal_year         INTEGER,
    shares_outstanding  REAL,
    current_price       REAL,
    market_cap          REAL,
    enterprise_value    REAL,
    ev_to_ebitda        REAL,
    price_to_fcf        REAL,
    price_to_earnings   REAL,
    as_of_date          TEXT
);
"""

INSERT_VALUATION = """
    INSERT OR REPLACE INTO valuations
    (ticker, fiscal_year, shares_outstanding, current_price, market_cap,
     enterprise_value, ev_to_ebitda, price_to_fcf, price_to_earnings, as_of_date)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

# Tickers whose financials are stored in a non-USD currency and need FX conversion.
# TWD=X is yfinance's USDTWD cross: NT$ per 1 USD (~31-32). Dividing NT$M by
# this rate yields USD$M.
FX_CONVERSIONS = {
    "TSM": "TWD=X",   # NT$M → USD$M
}

# Tickers whose market cap should be computed from their primary (non-US) exchange
# rather than the NYSE ADR to avoid ADR-ratio/share-count mismatch.
# Value = yfinance ticker for the primary listing.
TWSE_TICKERS = {
    "TSM": "2330.TW",   # TSMC primary listing; 1 ADR = 5 ordinary shares
}


def get_fx_rate(yf_symbol):
    """
    Fetch the current spot rate for a yfinance FX cross symbol (e.g. 'TWD=X').
    Returns (rate, timestamp_utc_str) or raises RuntimeError if unavailable.

    TWD=X → NT$ per 1 USD (USDTWD).  To convert NT$M to USD$M: divide by rate.
    """
    info = yf.Ticker(yf_symbol).info
    rate = info.get("regularMarketPrice") or info.get("bid")
    if rate is None or float(rate) == 0.0:
        raise RuntimeError(f"FX rate unavailable for {yf_symbol}")
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return float(rate), ts


# ── Helpers ───────────────────────────────────────────────────────────────────

def safe_div(n, d, decimals=2):
    if n is None or d is None:
        return None
    try:
        dv = float(d)
        if dv == 0.0:
            return None
        return round(float(n) / dv, decimals)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def get_market_data(ticker):
    """
    Fetch shares outstanding and current price from yfinance for NYSE/NASDAQ tickers.

    Uses impliedSharesOutstanding when available: yfinance computes this field by
    summing all share classes (e.g. GOOGL Class A + Class B + Class C ≈ 12.1B),
    whereas sharesOutstanding returns only the primary class (GOOGL Class A ≈ 5.8B),
    understating market cap ~2x for dual/triple-class structures.

    Returns (shares_millions, price_usd) or (None, None).
    """
    try:
        info = yf.Ticker(ticker).info
        # impliedSharesOutstanding sums all share classes; fall back to sharesOutstanding.
        shares_raw = info.get("impliedSharesOutstanding") or info.get("sharesOutstanding")
        price      = info.get("currentPrice") or info.get("regularMarketPrice")

        if shares_raw is None or price is None:
            print(f"  [WARN] yfinance returned None for {ticker} "
                  f"(shares={shares_raw}, price={price})")
            return None, None

        shares_m = round(float(shares_raw) / 1_000_000, 2)
        price    = round(float(price), 4)
        return shares_m, price

    except Exception as e:
        print(f"  [ERROR] yfinance fetch failed for {ticker}: {e}")
        return None, None


def get_twse_market_data(twse_ticker, usdtwd_rate):
    """
    Compute market cap from the TWSE primary listing for companies like TSMC.

    Uses ordinary shares × TWD price ÷ USDTWD rate → USD$M.  This is internally
    consistent (same share class, same exchange, proper FX conversion) and avoids
    the 5× mismatch that arises when ordinary share count is multiplied by the ADR
    price (1 ADR = 5 TSMC ordinary shares).

    Returns (ordinary_shares_millions, price_usd_per_ordinary, market_cap_usd_millions)
    or (None, None, None).
    """
    try:
        info       = yf.Ticker(twse_ticker).info
        shares_raw = info.get("sharesOutstanding") or info.get("impliedSharesOutstanding")
        price_twd  = info.get("currentPrice") or info.get("regularMarketPrice")

        if shares_raw is None or price_twd is None:
            print(f"  [WARN] TWSE data incomplete for {twse_ticker} "
                  f"(shares={shares_raw}, price_twd={price_twd})")
            return None, None, None

        shares_m   = round(float(shares_raw) / 1_000_000, 2)
        price_usd  = round(float(price_twd) / usdtwd_rate, 4)   # TWD → USD per ordinary
        market_cap = round(shares_m * price_usd, 2)              # USD$M
        return shares_m, price_usd, market_cap

    except Exception as e:
        print(f"  [ERROR] TWSE fetch failed for {twse_ticker}: {e}")
        return None, None, None


def get_most_recent_financials(conn, ticker):
    """
    Return the most recently completed fiscal year's fundamentals for ticker.
    Pulls EBITDA and FCF from the ratios table, net_income from income_statement,
    and debt/cash from balance_sheet — all for the same fiscal year.
    """
    row = conn.execute("""
        SELECT
            r.fiscal_year,
            r.ebitda,
            r.fcf,
            i.net_income,
            b.total_debt,
            b.cash_and_equivalents
        FROM ratios r
        JOIN income_statement i USING (ticker, fiscal_year)
        JOIN balance_sheet    b USING (ticker, fiscal_year)
        WHERE r.ticker = ?
        ORDER BY r.fiscal_year DESC
        LIMIT 1
    """, (ticker,)).fetchone()
    return row  # None if ticker not in DB


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    if not DB_PATH.exists():
        print(f"ERROR: Database not found at {DB_PATH}")
        print("Run extract.py and calculate.py first.")
        return

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(CREATE_VALUATIONS)
    conn.commit()

    today = date.today().isoformat()

    # Pre-fetch FX rates for non-USD reporters (point-in-time snapshot).
    fx_rates = {}   # ticker → (usdtwd_rate, timestamp)
    for ticker, yf_sym in FX_CONVERSIONS.items():
        try:
            rate, ts = get_fx_rate(yf_sym)
            fx_rates[ticker] = (rate, ts)
            print(f"  FX  {yf_sym}: 1 USD = {rate:.4f} TWD  (as of {ts})")
        except RuntimeError as e:
            print(f"  [WARN] {e} — {ticker} multiples will be cross-currency")

    print(f"\n{'Ticker':<6} {'FY':<6} {'Price':>8} {'Shares(M)':>10} "
          f"{'Mkt Cap$M':>12} {'EV$M':>12} {'EV/EBITDA':>10} "
          f"{'P/FCF':>8} {'P/E':>8}")
    print("-" * 90)

    inserted = 0
    for ticker in ALL_TICKERS:
        try:
            fin = get_most_recent_financials(conn, ticker)
            if fin is None:
                print(f"  [SKIP] {ticker}: no financials in DB — run extract.py first")
                continue

            fy            = fin["fiscal_year"]
            ebitda        = fin["ebitda"]
            fcf           = fin["fcf"]
            net_income    = fin["net_income"]
            total_debt    = fin["total_debt"]
            cash          = fin["cash_and_equivalents"]

            # Convert non-USD fundamentals to USD so EV/multiples are comparable.
            # TSM stores NT$M; divide by USDTWD spot to get USD$M.
            if ticker in fx_rates:
                usdtwd, fx_ts = fx_rates[ticker]
                def _to_usd(v):
                    return round(v / usdtwd, 2) if v is not None else None
                ebitda     = _to_usd(ebitda)
                fcf        = _to_usd(fcf)
                net_income = _to_usd(net_income)
                total_debt = _to_usd(total_debt)
                cash       = _to_usd(cash)

            # Market cap: TWSE-primary tickers use ordinary shares × TWSE price ÷ FX.
            # All others use NYSE/NASDAQ impliedSharesOutstanding × USD price.
            if ticker in TWSE_TICKERS and ticker in fx_rates:
                usdtwd_rate = fx_rates[ticker][0]
                shares_m, price, market_cap = get_twse_market_data(
                    TWSE_TICKERS[ticker], usdtwd_rate
                )
                if shares_m is None:
                    print(f"  [SKIP] {ticker}: TWSE market data unavailable")
                    continue
            else:
                shares_m, price = get_market_data(ticker)
                if shares_m is None:
                    print(f"  [SKIP] {ticker}: market data unavailable")
                    continue
                market_cap = round(shares_m * price, 2)

            # EV = Market Cap + Total Debt - Cash  (all values in USD$M)
            if total_debt is not None and cash is not None:
                enterprise_value = round(market_cap + total_debt - cash, 2)
            elif total_debt is not None:
                enterprise_value = round(market_cap + total_debt, 2)
            else:
                enterprise_value = market_cap  # fallback: EV ≈ market cap

            # Multiples (None propagates if denominator is zero or missing)
            ev_ebitda = safe_div(enterprise_value, ebitda)
            p_fcf     = safe_div(market_cap,       fcf)
            p_e       = safe_div(market_cap,       net_income)

            row_tuple = (
                ticker, fy,
                shares_m, price, market_cap,
                enterprise_value,
                ev_ebitda, p_fcf, p_e,
                today,
            )
            conn.execute(INSERT_VALUATION, row_tuple)
            inserted += 1

            def fmt(v, suffix=""):
                return f"{v:>10,.1f}{suffix}" if v is not None else "       N/A"
            def fmtx(v):
                return f"{v:>9.1f}x" if v is not None else "      N/A"

            print(f"{ticker:<6} {fy:<6} ${price:>7.2f} {shares_m:>10,.1f} "
                  f"{fmt(market_cap)} {fmt(enterprise_value)} "
                  f"{fmtx(ev_ebitda)} {fmtx(p_fcf)} {fmtx(p_e)}")

        except Exception as e:
            print(f"  [ERROR] {ticker}: {e} — skipping, continuing with remaining tickers")

    conn.commit()
    conn.close()

    print(f"\n  {inserted} valuation row(s) written to valuations table.")
    print("\n✅ valuations.py — Pulls current price and shares from yfinance; uses "
          "SQLite EBITDA/FCF/NI/debt/cash from the most recent fiscal year to compute "
          "Market Cap, EV, EV/EBITDA, P/FCF, and P/E for all 8 tickers.")


if __name__ == "__main__":
    main()
