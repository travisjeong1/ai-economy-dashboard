"""
export.py — Exports all tables from financials.db to CSV for manual verification.

Per-table raw exports (output/):
  income_statement.csv, balance_sheet.csv, cash_flow.csv, ratios.csv,
  valuations.csv

Named analysis exports (output/):
  ratios_export.csv    — all 8 companies × 4 years, ratios table, formatted
  valuations_export.csv — all 8 companies, current valuation multiples
"""

import sqlite3
import pandas as pd
from pathlib import Path

BASE_DIR   = Path(__file__).parent.parent
DB_PATH    = BASE_DIR / "data" / "financials.db"
OUTPUT_DIR = BASE_DIR / "output"

# Raw per-table exports (one file each)
RAW_TABLES = [
    "income_statement",
    "balance_sheet",
    "cash_flow",
    "ratios",
    "valuations",
]


def export_raw_tables(conn):
    for table in RAW_TABLES:
        try:
            df = pd.read_sql_query(
                f"SELECT * FROM {table} ORDER BY ticker, fiscal_year",
                conn,
            )
        except Exception as e:
            # valuations has no fiscal_year ordering column quirk — try without it
            try:
                df = pd.read_sql_query(f"SELECT * FROM {table}", conn)
            except Exception:
                print(f"  [SKIP] {table}: {e}")
                continue

        out_path = OUTPUT_DIR / f"{table}.csv"
        df.to_csv(out_path, index=False)
        print(f"  {table:<22} → {out_path.name}  "
              f"({len(df)} rows × {len(df.columns)} cols)")


def export_ratios(conn):
    """
    ratios_export.csv — all 8 companies, 4 fiscal years, with percentage columns
    formatted as human-readable percentages (multiplied by 100).
    """
    df = pd.read_sql_query("""
        SELECT
            ticker,
            fiscal_year,
            ROUND(gross_margin    * 100, 1) AS gross_margin_pct,
            ROUND(net_margin      * 100, 1) AS net_margin_pct,
            ROUND(ebitda, 1)               AS ebitda_m,
            ROUND(ebitda_margin   * 100, 1) AS ebitda_margin_pct,
            ROUND(fcf, 1)                  AS fcf_m,
            ROUND(fcf_margin      * 100, 1) AS fcf_margin_pct,
            ROUND(debt_to_equity, 2)       AS debt_to_equity,
            ROUND(revenue_growth_yoy * 100, 1) AS revenue_growth_yoy_pct
        FROM ratios
        ORDER BY ticker, fiscal_year
    """, conn)

    out_path = OUTPUT_DIR / "ratios_export.csv"
    df.to_csv(out_path, index=False)
    print(f"\n  ratios_export.csv  ({len(df)} rows × {len(df.columns)} cols)")
    print(df.to_string(index=False))
    return df


def export_valuations(conn):
    """
    valuations_export.csv — current multiples for all 8 tickers.
    """
    df = pd.read_sql_query("""
        SELECT
            ticker,
            fiscal_year     AS latest_fy,
            current_price,
            ROUND(shares_outstanding, 1)    AS shares_m,
            ROUND(market_cap, 1)            AS market_cap_m,
            ROUND(enterprise_value, 1)      AS enterprise_value_m,
            ROUND(ev_to_ebitda, 1)          AS ev_ebitda,
            ROUND(price_to_fcf, 1)          AS p_fcf,
            ROUND(price_to_earnings, 1)     AS p_e,
            as_of_date
        FROM valuations
        ORDER BY ticker
    """, conn)

    out_path = OUTPUT_DIR / "valuations_export.csv"
    df.to_csv(out_path, index=False)
    print(f"\n  valuations_export.csv  ({len(df)} rows × {len(df.columns)} cols)")
    print(df.to_string(index=False))
    return df


def main():
    if not DB_PATH.exists():
        print(f"ERROR: Database not found at {DB_PATH}")
        print("Run extract.py → calculate.py → valuations.py first.")
        return

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)

    print("── Raw table exports ────────────────────────────────────────")
    export_raw_tables(conn)

    print("\n── ratios_export.csv ────────────────────────────────────────")
    export_ratios(conn)

    print("\n── valuations_export.csv ────────────────────────────────────")
    export_valuations(conn)

    conn.close()

    print(f"\n\n✅ export.py — Exports all tables to {OUTPUT_DIR}; "
          "ratios_export.csv and valuations_export.csv are the primary analysis files.")


if __name__ == "__main__":
    main()
