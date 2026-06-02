"""
calculate.py — Reads income_statement, balance_sheet, and cash_flow from
financials.db, computes all financial ratios, and writes them to the ratios table.

Schema migration: adds revenue_growth_yoy column if not present.
Recalculates all rows (all 8 companies) using a single consistent formula set.

Formulas:
  Gross Margin       = Gross Profit / Revenue
  Net Margin         = Net Income / Revenue
  EBITDA             = Operating Income + D&A
  EBITDA Margin      = EBITDA / Revenue
  FCF                = Operating Cash Flow - CapEx
  FCF Margin         = FCF / Revenue
  Debt-to-Equity     = Total Debt / Total Equity
  Revenue Growth YoY = (Revenue_t - Revenue_{t-1}) / abs(Revenue_{t-1})
                       (NULL for the oldest year of each company)

Post-calculation fixups (run after all rows are inserted):

  TSM absolute values: EBITDA and FCF are initially computed in NT$M (revenue and
    costs from EDGAR 20-F are in NT$). Margins are correct as computed (currency
    cancels). The absolute EBITDA/FCF columns are converted to USD$M by dividing
    by the live USDTWD spot rate (yf.Ticker("TWD=X")). Margin columns are NOT
    touched — they remain NT$-based ratios, which are identical in any currency.

  AMZN gross margin: Amazon's 10-K does not report a GrossProfit line item;
    instead it reports CostOfGoodsAndServicesSold (us-gaap_CostOfGoodsAndServicesSold,
    labelled "Cost of sales"). Gross margin = (Revenue - Cost of sales) / Revenue.
    This is re-fetched from EDGAR each run and applied as a post-insert UPDATE.

  CEG gross margin: Constellation Energy is a utility. Utilities report operating
    revenues net of fuel and purchased power costs; there is no standard gross
    profit line in their 10-K. gross_margin is left NULL intentionally.
"""

import sqlite3
import yfinance as yf
from pathlib import Path

BASE_DIR = Path(__file__).parent.parent
DB_PATH  = BASE_DIR / "data" / "financials.db"

INSERT_RATIO = """
    INSERT OR REPLACE INTO ratios
    (ticker, fiscal_year, gross_margin, net_margin, ebitda, ebitda_margin,
     fcf, fcf_margin, debt_to_equity, revenue_growth_yoy)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

# ── Helpers ───────────────────────────────────────────────────────────────────

def safe_div(numerator, denominator):
    """Return numerator / denominator rounded to 4dp, or None if either is None/zero."""
    if numerator is None or denominator is None:
        return None
    try:
        d = float(denominator)
        if d == 0.0:
            return None
        return round(float(numerator) / d, 4)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def safe_sum(*values):
    """Sum values treating None as 0; return None only if ALL inputs are None."""
    if all(v is None for v in values):
        return None
    return round(sum(float(v) for v in values if v is not None), 2)


# ── Schema migration ──────────────────────────────────────────────────────────

def migrate_schema(conn):
    """Add revenue_growth_yoy column to ratios if it doesn't already exist."""
    cols = [r[1] for r in conn.execute("PRAGMA table_info(ratios)").fetchall()]
    if "revenue_growth_yoy" not in cols:
        conn.execute("ALTER TABLE ratios ADD COLUMN revenue_growth_yoy REAL")
        conn.commit()
        print("  Schema migrated: added revenue_growth_yoy to ratios table")


# ── Ratio calculation ─────────────────────────────────────────────────────────

def calculate_ratios(row, prior_revenue):
    """
    Compute all ratios for one (ticker, fiscal_year) row.

    EBITDA formula used: Operating Income + D&A
      This differs from the Week 3 formula (Net Income + Interest + Tax + D&A)
      by the amount of non-operating income/expense. Operating Income + D&A
      is the more standard definition used in investment analysis.

    prior_revenue: the prior fiscal year's revenue for this ticker (or None
                   if unavailable — e.g., the oldest year in the dataset).
    """
    ticker      = row["ticker"]
    fiscal_year = row["fiscal_year"]

    revenue          = row["revenue"]
    gross_profit     = row["gross_profit"]
    operating_income = row["operating_income"]
    net_income       = row["net_income"]
    da               = row["da"]
    op_cf            = row["operating_cash_flow"]
    capex            = row["capex"]
    total_debt       = row["total_debt"]
    total_equity     = row["total_equity"]

    # Gross Margin = Gross Profit / Revenue
    gross_margin = safe_div(gross_profit, revenue)

    # Net Margin = Net Income / Revenue
    net_margin = safe_div(net_income, revenue)

    # EBITDA = Operating Income + D&A
    # Using operating_income as the base rather than net_income because it
    # excludes non-operating items (interest income, FX gains, equity income)
    # that do NOT belong in an operating performance metric.
    ebitda = safe_sum(operating_income, da)

    # EBITDA Margin = EBITDA / Revenue
    ebitda_margin = safe_div(ebitda, revenue)

    # FCF = Operating Cash Flow - CapEx
    # CapEx is stored as positive (outflow magnitude); subtract from op CF.
    if op_cf is not None and capex is not None:
        fcf = round(op_cf - capex, 2)
    elif op_cf is not None:
        fcf = op_cf  # capex unavailable; flag but keep partial value
    else:
        fcf = None

    # FCF Margin = FCF / Revenue
    fcf_margin = safe_div(fcf, revenue)

    # Debt-to-Equity = Total Debt / Total Equity
    debt_to_equity = safe_div(total_debt, total_equity)

    # Revenue Growth YoY = (Revenue_t - Revenue_{t-1}) / abs(Revenue_{t-1})
    # None if prior year revenue is unavailable (oldest data point per company).
    if prior_revenue is not None and prior_revenue != 0.0:
        revenue_growth_yoy = round(
            (float(revenue) - float(prior_revenue)) / abs(float(prior_revenue)), 4
        ) if revenue is not None else None
    else:
        revenue_growth_yoy = None

    return (
        ticker, fiscal_year,
        gross_margin, net_margin,
        ebitda, ebitda_margin,
        fcf, fcf_margin,
        debt_to_equity,
        revenue_growth_yoy,
    )


# ── Post-calculation fixups ───────────────────────────────────────────────────

def fix_tsm_fx(conn):
    """
    Convert TSM absolute EBITDA and FCF from NT$M → USD$M using the live
    USDTWD spot rate (yf.Ticker("TWD=X"), rate ≈ 31-32 meaning 1 USD = ~31-32 TWD).

    Margin columns (ebitda_margin, fcf_margin) are NOT touched — they were computed
    as NT$ / NT$ ratios, which equal the USD / USD ratios, so they are already correct.

    Run after every INSERT so the absolute columns stay in USD across re-runs.
    """
    info = yf.Ticker("TWD=X").info
    rate = info.get("regularMarketPrice") or info.get("bid")
    if rate is None or float(rate) == 0.0:
        print("  [WARN] TWD=X rate unavailable; TSM EBITDA/FCF remain in NT$M")
        return
    rate = float(rate)

    conn.execute("""
        UPDATE ratios
        SET ebitda = ROUND(ebitda / ?, 2),
            fcf    = ROUND(fcf    / ?, 2)
        WHERE ticker = 'TSM'
    """, (rate, rate))
    conn.commit()

    rows = conn.execute("""
        SELECT fiscal_year, ebitda, fcf
        FROM ratios WHERE ticker = 'TSM' ORDER BY fiscal_year
    """).fetchall()
    print(f"\n  TSM EBITDA/FCF converted to USD (÷ {rate:.4f} USDTWD):")
    for r in rows:
        print(f"    FY{r[0]}  EBITDA=${r[1]:>8,.0f}M  FCF=${r[2]:>8,.0f}M")


def fix_amzn_gross_margin(conn):
    """
    Amazon's 10-K does not report a GrossProfit line item. Instead it reports
    us-gaap_CostOfGoodsAndServicesSold ("Cost of sales"), which covers cost of
    products and cost of services (fulfillment is a separate operating expense).

    gross_margin = (Revenue - CostOfGoodsAndServicesSold) / Revenue

    Re-fetched from EDGAR each run so the value stays current with re-extractions.
    Only the gross_margin column is updated; no other ratio is touched.
    """
    import sys, os
    sys.path.insert(0, os.path.dirname(__file__))
    from extract import collect_filings, find_stmt_rows, get_fact, to_m

    filings = collect_filings("AMZN", form="10-K")
    updated = 0

    for filing in filings:
        period_end = str(filing.period_of_report)
        fy = int(period_end.split("-")[0])

        xbrl = filing.xbrl()
        inc  = find_stmt_rows(xbrl, "IncomeStatement",
                              "StatementsOfOperations", "OperationsAndComprehensive")

        cogs_raw = get_fact(inc, "us-gaap_CostOfGoodsAndServicesSold", period_end)
        if cogs_raw is None:
            print(f"  [WARN] AMZN FY{fy}: CostOfGoodsAndServicesSold not found — gross_margin left NULL")
            continue

        cogs_m = to_m(cogs_raw)

        row = conn.execute(
            "SELECT revenue FROM income_statement WHERE ticker = 'AMZN' AND fiscal_year = ?",
            (fy,)
        ).fetchone()
        if row is None or row[0] is None:
            print(f"  [WARN] AMZN FY{fy}: revenue not in DB — gross_margin left NULL")
            continue

        revenue_m     = row[0]
        gross_profit_m = round(revenue_m - cogs_m, 2)
        gross_margin   = round(gross_profit_m / revenue_m, 4)

        conn.execute("""
            UPDATE ratios SET gross_margin = ?
            WHERE ticker = 'AMZN' AND fiscal_year = ?
        """, (gross_margin, fy))
        updated += 1
        print(f"  AMZN FY{fy}  rev=${revenue_m:>10,.0f}M  "
              f"cogs=${cogs_m:>10,.0f}M  gp=${gross_profit_m:>10,.0f}M  "
              f"gross_margin={gross_margin*100:.1f}%")

    conn.commit()
    print(f"  {updated} AMZN gross_margin row(s) updated")


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    if not DB_PATH.exists():
        print(f"ERROR: Database not found at {DB_PATH}")
        print("Run extract.py first.")
        return

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    migrate_schema(conn)

    # Join all three source tables; bring revenue_growth via self-join on prior year.
    # The LEFT JOIN on prior year means the oldest year gets prior_revenue = NULL.
    query = """
        SELECT
            i.ticker,
            i.fiscal_year,
            i.revenue,
            i.gross_profit,
            i.operating_income,
            i.net_income,
            i.interest_expense,
            i.income_tax_expense,
            i.da,
            b.total_assets,
            b.total_debt,
            b.cash_and_equivalents,
            b.total_equity,
            c.operating_cash_flow,
            c.capex,
            c.buybacks,
            prev.revenue AS prior_revenue
        FROM income_statement   i
        JOIN balance_sheet      b USING (ticker, fiscal_year)
        JOIN cash_flow          c USING (ticker, fiscal_year)
        LEFT JOIN income_statement prev
            ON prev.ticker = i.ticker
           AND prev.fiscal_year = i.fiscal_year - 1
        ORDER BY i.ticker, i.fiscal_year
    """

    rows = conn.execute(query).fetchall()
    if not rows:
        print("No joined rows found. Ensure extract.py completed successfully.")
        conn.close()
        return

    print(f"{'Ticker':<6} {'FY':<6} {'GrsMgn':>8} {'NetMgn':>8} "
          f"{'EBITDA$M':>10} {'EBITDAMgn':>10} {'FCF$M':>10} "
          f"{'FCFMgn':>8} {'D/E':>7} {'RevGrowth':>10}")
    print("-" * 95)

    inserted = 0
    for row in rows:
        prior_revenue = row["prior_revenue"]
        ratio_tuple   = calculate_ratios(row, prior_revenue)
        conn.execute(INSERT_RATIO, ratio_tuple)
        inserted += 1

        t, fy, gm, nm, ebitda, em, fcf, fm, de, rg = ratio_tuple

        def pct(v):
            return f"{v*100:>7.1f}%" if v is not None else "     N/A"
        def dollar(v):
            return f"{v:>10,.1f}" if v is not None else "       N/A"
        def ratio(v):
            return f"{v:>6.2f}x" if v is not None else "    N/A"

        print(f"{t:<6} {fy:<6} {pct(gm)} {pct(nm)} "
              f"{dollar(ebitda)} {pct(em)} {dollar(fcf)} "
              f"{pct(fm)} {ratio(de)} {pct(rg)}")

    conn.commit()

    print(f"\n  {inserted} ratio row(s) written (EBITDA = Operating Income + D&A).")

    # ── Post-insert fixups ────────────────────────────────────────────────────
    print("\n── TSM FX fixup (NT$M → USD$M for EBITDA and FCF) ──────────────────")
    fix_tsm_fx(conn)

    print("\n── AMZN gross margin fixup (Revenue - CostOfGoodsAndServicesSold) ──")
    fix_amzn_gross_margin(conn)

    conn.close()

    print("\n✅ calculate.py — Reads source tables from financials.db, computes 8 ratios "
          "per (ticker, fiscal_year) using EBITDA = Operating Income + D&A, and writes "
          "to the ratios table (all 8 companies, consistent formula).\n"
          "  Post-fixups: TSM EBITDA/FCF converted NT$M→USD$M; "
          "AMZN gross_margin sourced from CostOfGoodsAndServicesSold.")


if __name__ == "__main__":
    main()
