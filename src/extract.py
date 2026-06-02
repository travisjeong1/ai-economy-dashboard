"""
extract.py — Pulls 4 most recent 10-K filings per company from SEC EDGAR
using EdgarTools and stores income statement, balance sheet, and cash flow
data in financials.db.

API path (confirmed against installed edgartools version):
  filing.xbrl()                  → XBRL object
  xbrl.get_all_statements()      → list of statement metadata dicts
  xbrl.get_statement(role)       → list of row dicts, each with
                                   'concept', 'values', 'has_values', 'is_abstract'
  row['values'] keys:
    Income/CF statements: 'duration_YYYY-MM-DD_YYYY-MM-DD'
    Balance sheet:        'instant_YYYY-MM-DD'

Prints detected fiscal years for each company BEFORE inserting any data.
"""

import sqlite3
from pathlib import Path
from edgar import Company, set_identity

# SEC requires a valid identity header on every EDGAR request
set_identity("Travis Jeong travisjeong1@gmail.com")

BASE_DIR = Path(__file__).parent.parent
DB_PATH  = BASE_DIR / "data" / "financials.db"

# 10-K filers (domestic US GAAP)
TICKERS_10K = ["MSFT", "NVDA", "CEG", "VST", "GOOGL", "AMZN", "META"]
# 20-F filers (foreign private issuers — may use IFRS concepts)
# TSM = TSMC; files annually on Form 20-F; financial statements are in NT$
# (New Taiwan Dollars) so absolute dollar figures will be NT$-denominated.
# Ratios (margins, D/E) are still valid cross-company; absolute $M values
# are NT$M and must NOT be mixed directly with USD figures in EV calculations.
TICKERS_20F = ["TSM"]

NUM_YEARS = 6  # most recently completed fiscal years

# ── Schema ────────────────────────────────────────────────────────────────────

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS income_statement (
    ticker              TEXT    NOT NULL,
    fiscal_year         INTEGER NOT NULL,
    revenue             REAL,
    gross_profit        REAL,
    operating_income    REAL,
    net_income          REAL,
    interest_expense    REAL,
    income_tax_expense  REAL,
    da                  REAL,
    PRIMARY KEY (ticker, fiscal_year)
);

CREATE TABLE IF NOT EXISTS balance_sheet (
    ticker               TEXT    NOT NULL,
    fiscal_year          INTEGER NOT NULL,
    total_assets         REAL,
    total_debt           REAL,
    cash_and_equivalents REAL,
    total_equity         REAL,
    PRIMARY KEY (ticker, fiscal_year)
);

CREATE TABLE IF NOT EXISTS cash_flow (
    ticker               TEXT    NOT NULL,
    fiscal_year          INTEGER NOT NULL,
    operating_cash_flow  REAL,
    capex                REAL,
    buybacks             REAL,
    PRIMARY KEY (ticker, fiscal_year)
);

CREATE TABLE IF NOT EXISTS ratios (
    ticker          TEXT    NOT NULL,
    fiscal_year     INTEGER NOT NULL,
    gross_margin    REAL,
    net_margin      REAL,
    ebitda          REAL,
    ebitda_margin   REAL,
    fcf             REAL,
    fcf_margin      REAL,
    debt_to_equity  REAL,
    PRIMARY KEY (ticker, fiscal_year)
);
"""

# ── XBRL helpers ──────────────────────────────────────────────────────────────

def find_stmt_rows(xbrl, *type_keywords):
    """
    Return statement rows for the first statement whose 'type' field
    contains any of the given keywords (case-insensitive).
    Tries multiple keyword variants so different filers are handled.
    """
    try:
        all_stmts = xbrl.get_all_statements()
    except Exception as e:
        print(f"    [WARN] get_all_statements() failed: {e}")
        return []
    for meta in all_stmts:
        stmt_type = meta.get("type", "")
        if any(kw.lower() in stmt_type.lower() for kw in type_keywords):
            try:
                rows = xbrl.get_statement(meta["role"])
                if rows:
                    return rows
            except Exception:
                continue
    return []


def find_all_disclosure_rows(xbrl):
    """
    Return rows from ALL Disclosures-type roles concatenated.
    Used as a last resort to find concepts that some companies (e.g. MSFT)
    report only in supplemental notes rather than the primary statement face.
    """
    try:
        all_stmts = xbrl.get_all_statements()
    except Exception:
        return []
    rows = []
    for meta in all_stmts:
        if meta.get("type") in ("Disclosures", "NoteTable", "Notes"):
            try:
                r = xbrl.get_statement(meta["role"])
                if r:
                    rows.extend(r)
            except Exception:
                continue
    return rows


def fuzzy_capex_from_cf(cf_rows, period_end):
    """
    Fallback CapEx: scan CF rows for any concept whose name contains
    'property' AND ('equipment' OR 'capital').  Handles company-specific
    concepts like nvda_PurchasesOfPropertyAndEquipmentAndIntangibleAssets.
    Returns the value as a positive number (outflow magnitude).
    """
    end_str = str(period_end)
    for row in cf_rows:
        if (row.get("has_values")
                and not row.get("is_abstract")):
            conc = row.get("concept", "").lower()
            if "property" in conc and ("equipment" in conc or "capital" in conc):
                for period_key, value in row.get("values", {}).items():
                    if period_key.startswith("duration_") and period_key.endswith(end_str):
                        if value is not None and float(value) != 0:
                            return abs(float(value))
    return None


def fuzzy_da_from_cf(cf_rows, period_end):
    """
    Fallback D&A: scan CF rows for ANY concept whose name (lowercased)
    contains 'depreciation'. Takes the first non-abstract, non-dimensional
    match, which is the consolidated total in XBRL presentation order.
    Handles company-specific concepts like msft_DepreciationAmortizationAndOther.
    """
    end_str = str(period_end)
    for row in cf_rows:
        if (row.get("has_values")
                and not row.get("is_abstract")
                and "depreciation" in row.get("concept", "").lower()):
            for period_key, value in row.get("values", {}).items():
                if period_key.startswith("duration_") and period_key.endswith(end_str):
                    if value is not None and float(value) > 0:
                        return float(value)
    return None


def _normalize(concept):
    """Convert 'us-gaap:Foo' → 'us-gaap_Foo' (edgartools uses underscore prefix)."""
    return concept.replace("us-gaap:", "us-gaap_")


def _duration_days(period_key):
    """
    Return the length in days of a 'duration_START_END' period key, or 0 if unparseable.
    Used to prefer annual (365-day) periods over quarterly (90-day) ones when multiple
    duration keys share the same end date — e.g. NVDA FY2024 filing has both
    duration_2023-10-30_2024-01-28 (Q4, ~91 days) and duration_2023-01-30_2024-01-28
    (FY, ~364 days) for us-gaap_OperatingIncomeLoss.
    """
    try:
        from datetime import date
        parts = period_key.split("_")   # ['duration', 'YYYY-MM-DD', 'YYYY-MM-DD']
        start = date.fromisoformat(parts[1])
        end   = date.fromisoformat(parts[2])
        return (end - start).days
    except Exception:
        return 0


def get_fact(rows, concept, period_end, *, instant=False):
    """
    Find the FIRST non-abstract, value-bearing row matching `concept` and
    return the value for the period ending on `period_end`.

    period_end:  string, e.g. '2025-06-30'
    instant:     True  → balance sheet  (key: 'instant_YYYY-MM-DD')
                 False → flow statement (key: 'duration_START_END', matches by END date)

    For flow statements, when a concept has multiple period keys that all end on
    period_end (e.g. a quarterly row and an annual row in the same filing), the
    LONGEST duration is preferred — annual periods beat quarterly ones.  This
    prevents short-period segment or note rows from shadowing the full-year total.

    Taking the FIRST occurrence among same-duration rows avoids picking up
    dimensional segment breakdowns, which follow the consolidated total in XBRL
    presentation order.
    """
    concept = _normalize(concept)
    prefix  = "instant_" if instant else "duration_"
    end_str = str(period_end)

    best_value    = None
    best_duration = -1

    for row in rows:
        if (row.get("concept") == concept
                and row.get("has_values")
                and not row.get("is_abstract")):
            for period_key, value in row.get("values", {}).items():
                if period_key.startswith(prefix) and period_key.endswith(end_str):
                    if value is None:
                        continue
                    if instant:
                        # Balance sheet: single point in time, no duration to compare.
                        return float(value)
                    dur = _duration_days(period_key)
                    if dur > best_duration:
                        best_duration = dur
                        best_value    = float(value)

    return best_value


def gf(rows, *concepts, period_end, instant=False):
    """Try concept names in order; return first non-None value."""
    for c in concepts:
        val = get_fact(rows, c, period_end, instant=instant)
        if val is not None:
            return val
    return None


def to_m(value):
    """Raw whole-dollar EDGAR value → $millions, rounded to 2dp."""
    if value is None:
        return None
    return round(value / 1_000_000, 2)


# ── Per-statement extractors ──────────────────────────────────────────────────

def extract_income_statement(xbrl, ticker, fiscal_year, period_end):
    """
    Extracts income statement line items via XBRL presentation rows.

    Concept → column mapping (edgartools format: namespace_ConceptName):
      us-gaap_RevenueFromContractWithCustomerExcludingAssessedTax
        or us-gaap_Revenues
        → revenue  (consolidated top-line revenue)

      us-gaap_GrossProfit
        → gross_profit

      us-gaap_OperatingIncomeLoss
        → operating_income

      us-gaap_NetIncomeLoss
        → net_income

      us-gaap_InterestExpense | us-gaap_InterestExpenseDebt
        → interest_expense  (positive = expense to the company)

      us-gaap_IncomeTaxExpenseBenefit
        → income_tax_expense  (positive = tax charge)

      us-gaap_DepreciationDepletionAndAmortization  (from CF or IS)
        → da

    Note: interest expense may not appear on the income statement face for
    some companies that net it into "Other income/expense". If None is printed,
    it will need to be sourced from the notes or supplemental disclosures.
    """
    # Income statement rows
    # "ComprehensiveIncome" covers TSM's older 20-F filings (FY2024 and earlier)
    # which use type=ComprehensiveIncome instead of type=IncomeStatement.
    inc = find_stmt_rows(xbrl, "IncomeStatement",
                         "StatementsOfOperations", "OperationsAndComprehensive",
                         "ComprehensiveIncome")
    # Cash flow rows (D&A add-back lives here for most filers)
    cf  = find_stmt_rows(xbrl, "CashFlow", "CashFlows")

    pe = period_end  # shorthand

    # Revenue: ASC 606 preferred; IFRS fallback for 20-F filers (e.g. TSM)
    # ifrs-full_RevenueFromContractsWithCustomers is TSM's primary concept;
    # ifrs-full_Revenue is tried second (in older filings it shows comparative
    # years only, not the current-year total).
    revenue = gf(inc,
        "us-gaap_RevenueFromContractWithCustomerExcludingAssessedTax",
        "us-gaap_Revenues",
        "us-gaap_SalesRevenueNet",
        "us-gaap_RevenueFromContractWithCustomerIncludingAssessedTax",
        "ifrs-full_RevenueFromContractsWithCustomers",
        "ifrs-full_Revenue",
        period_end=pe)

    # Gross profit — IFRS uses same label concept
    gross_profit = gf(inc,
        "us-gaap_GrossProfit",
        "ifrs-full_GrossProfit",
        period_end=pe)

    # Operating income — IFRS equivalent is ProfitLossFromOperatingActivities
    operating_income = gf(inc,
        "us-gaap_OperatingIncomeLoss",
        "ifrs-full_ProfitLossFromOperatingActivities",
        period_end=pe)

    # Net income attributable to the company
    net_income = gf(inc,
        "us-gaap_NetIncomeLoss",
        "us-gaap_NetIncomeLossAvailableToCommonStockholdersBasic",
        "ifrs-full_ProfitAttributableToOwnersOfParent",
        "ifrs-full_ProfitLoss",
        period_end=pe)

    # Interest expense.
    # Most companies now report this as InterestExpenseNonoperating (below-the-line)
    # rather than the legacy InterestExpense (operating) concept.
    # MSFT further places it only in a supplemental note, not on the IS face.
    # IFRS: FinanceCosts is the equivalent of interest expense
    interest_expense = gf(inc,
        "us-gaap_InterestExpenseNonoperating",  # modern below-the-line concept
        "us-gaap_InterestExpense",
        "us-gaap_InterestExpenseDebt",
        "us-gaap_InterestAndDebtExpense",
        "us-gaap_FinanceLeaseInterestExpense",
        "ifrs-full_FinanceCosts",
        "ifrs-full_InterestExpense",
        period_end=pe)
    # Fallback 1: CF supplemental interest paid
    if interest_expense is None:
        interest_expense = gf(cf, "us-gaap_InterestPaidNet", period_end=pe)
    # Fallback 2: search ALL disclosure notes (handles MSFT which puts
    # InterestExpenseNonoperating only in the Other Income/Expense note)
    if interest_expense is None:
        disc_rows = find_all_disclosure_rows(xbrl)
        interest_expense = gf(disc_rows,
            "us-gaap_InterestExpenseNonoperating",
            "us-gaap_InterestExpense",
            period_end=pe)

    # Income tax expense (positive = expense, negative = benefit)
    # IFRS: IncomeTaxExpenseContinuingOperations
    income_tax = gf(inc,
        "us-gaap_IncomeTaxExpenseBenefit",
        "us-gaap_IncomeTaxesPaid",
        "ifrs-full_IncomeTaxExpenseContinuingOperations",
        period_end=pe)

    # D&A: try income statement first; most filers only show it as a CF add-back.
    # Fuzzy fallback handles company-specific concepts like
    # msft_DepreciationAmortizationAndOther that don't match standard names.
    # IFRS: DepreciationAndAmortisationExpense (note British spelling)
    da = gf(inc,
        "us-gaap_DepreciationDepletionAndAmortization",
        "us-gaap_DepreciationAndAmortization",
        "us-gaap_Depreciation",
        "ifrs-full_DepreciationAndAmortisationExpense",
        period_end=pe)
    if da is None:
        da = gf(cf,
            "us-gaap_DepreciationDepletionAndAmortization",
            "us-gaap_DepreciationAndAmortization",
            "us-gaap_DepreciationAmortizationAndAccretionNet",
            "ifrs-full_DepreciationAndAmortisationExpense",
            period_end=pe)
    # Fuzzy fallback: any CF concept whose name contains "depreciation"
    if da is None:
        da = fuzzy_da_from_cf(cf, pe)

    return {
        "ticker":             ticker,
        "fiscal_year":        fiscal_year,
        "revenue":            to_m(revenue),
        "gross_profit":       to_m(gross_profit),
        "operating_income":   to_m(operating_income),
        "net_income":         to_m(net_income),
        "interest_expense":   to_m(interest_expense),
        "income_tax_expense": to_m(income_tax),
        "da":                 to_m(da),
    }


def extract_balance_sheet(xbrl, ticker, fiscal_year, period_end):
    """
    Extracts balance sheet line items via XBRL presentation rows.

    Concept → column mapping:
      us-gaap_Assets
        → total_assets  (total assets as of fiscal year end)

      us-gaap_LongTermDebt + us-gaap_DebtCurrent
        → total_debt  (long-term debt noncurrent + current portion; stored positive)

      us-gaap_CashAndCashEquivalentsAtCarryingValue
        or us-gaap_CashCashEquivalentsAndShortTermInvestments
        → cash_and_equivalents

      us-gaap_StockholdersEquity | us-gaap_StockholdersEquityAttributableToParent
        → total_equity

    Balance sheet uses 'instant_YYYY-MM-DD' period keys (point-in-time, not duration).
    """
    bs = find_stmt_rows(xbrl, "BalanceSheet", "BalanceSheets",
                        "FinancialPosition", "StatementsOfFinancialCondition")

    pe = period_end

    # IFRS: Assets concept is the same label
    total_assets = gf(bs,
        "us-gaap_Assets",
        "ifrs-full_Assets",
        period_end=pe, instant=True)

    # Total debt: prefer separate long-term + current components for accuracy.
    # IFRS general: BorrowingsNoncurrent + BorrowingsCurrent
    # TSM-specific: CurrentPortionOfLongtermBorrowings (current) and
    #   NoncurrentPortionOfNoncurrentBondsIssued + LongtermBorrowings (noncurrent)
    long_term_raw = gf(bs,
        "us-gaap_LongTermDebt",
        "us-gaap_LongTermDebtNoncurrent",
        "us-gaap_LongTermDebtAndCapitalLeaseObligations",
        "us-gaap_LongTermNotesPayable",
        "ifrs-full_BorrowingsNoncurrent",
        "ifrs-full_NoncurrentBorrowings",
        period_end=pe, instant=True)
    tsm_bonds = gf(bs,
        "ifrs-full_NoncurrentPortionOfNoncurrentBondsIssued",
        period_end=pe, instant=True)
    tsm_lt_other = gf(bs,
        "ifrs-full_LongtermBorrowings",
        period_end=pe, instant=True)
    # TSM-specific: use NoncurrentBondsIssued + LongtermBorrowings if present;
    # otherwise fall back to the generic BorrowingsNoncurrent concept.
    if tsm_bonds is not None or tsm_lt_other is not None:
        long_term = (tsm_bonds or 0.0) + (tsm_lt_other or 0.0)
    else:
        long_term = long_term_raw

    current = gf(bs,
        "us-gaap_DebtCurrent",
        "us-gaap_LongTermDebtCurrent",
        "us-gaap_ShortTermBorrowings",
        "us-gaap_NotesPayableCurrent",
        "us-gaap_CommercialPaper",
        "ifrs-full_CurrentBorrowings",
        "ifrs-full_ShorttermBorrowings",
        "ifrs-full_CurrentPortionOfLongtermBorrowings",
        period_end=pe, instant=True)

    if long_term is not None or current is not None:
        total_debt = (long_term or 0.0) + (current or 0.0)
    else:
        total_debt = gf(bs,
            "us-gaap_DebtAndCapitalLeaseObligations",
            "us-gaap_LongTermDebtAndCapitalLeaseObligations",
            "ifrs-full_Borrowings",
            period_end=pe, instant=True)

    # IFRS: CashAndCashEquivalents
    cash = gf(bs,
        "us-gaap_CashAndCashEquivalentsAtCarryingValue",
        "us-gaap_CashCashEquivalentsAndShortTermInvestments",
        "us-gaap_CashAndCashEquivalents",
        "us-gaap_Cash",
        "ifrs-full_CashAndCashEquivalents",
        period_end=pe, instant=True)

    # IFRS: Equity
    equity = gf(bs,
        "us-gaap_StockholdersEquity",
        "us-gaap_StockholdersEquityAttributableToParent",
        "us-gaap_MembersEquity",
        "ifrs-full_EquityAttributableToOwnersOfParent",
        "ifrs-full_Equity",
        period_end=pe, instant=True)

    return {
        "ticker":              ticker,
        "fiscal_year":         fiscal_year,
        "total_assets":        to_m(total_assets),
        "total_debt":          to_m(total_debt),
        "cash_and_equivalents": to_m(cash),
        "total_equity":        to_m(equity),
    }


def extract_cash_flow(xbrl, ticker, fiscal_year, period_end):
    """
    Extracts cash flow statement line items via XBRL presentation rows.

    Concept → column mapping:
      us-gaap_NetCashProvidedByUsedInOperatingActivities
        → operating_cash_flow  (positive = net inflow from operations)

      us-gaap_PaymentsToAcquirePropertyPlantAndEquipment
        → capex  (EDGAR reports as negative outflow; stored POSITIVE here)

      us-gaap_PaymentsForRepurchaseOfCommonStock
        → buybacks  (EDGAR reports as negative outflow; stored POSITIVE here)
    """
    cf = find_stmt_rows(xbrl, "CashFlow", "CashFlows")

    pe = period_end

    # Operating cash flow — IFRS equivalent: CashFlowsFromUsedInOperatingActivities
    op_cf = gf(cf,
        "us-gaap_NetCashProvidedByUsedInOperatingActivities",
        "ifrs-full_CashFlowsFromUsedInOperatingActivities",
        period_end=pe)

    # CapEx: EDGAR stores outflows as negative; negate to positive.
    # IFRS: PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities
    # Fuzzy fallback handles nvda_PurchasesOfPropertyAndEquipmentAndIntangibleAssets.
    capex_raw = gf(cf,
        "us-gaap_PaymentsToAcquirePropertyPlantAndEquipment",
        "us-gaap_PaymentsForCapitalImprovements",
        "us-gaap_PaymentsToAcquireProductiveAssets",
        "us-gaap_CapitalExpenditureDiscontinuedOperations",
        "ifrs-full_PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
        "ifrs-full_AcquisitionOfPropertyPlantAndEquipment",
        period_end=pe)
    if capex_raw is not None:
        capex = abs(capex_raw)
    else:
        capex = fuzzy_capex_from_cf(cf, pe)

    # Buybacks — IFRS: PaymentsForRepurchaseOfShares
    buybacks_raw = gf(cf,
        "us-gaap_PaymentsForRepurchaseOfCommonStock",
        "us-gaap_PaymentsForRepurchaseOfEquity",
        "ifrs-full_PaymentsForRepurchaseOfShares",
        "ifrs-full_PaymentsToAcquireTreasuryShares",
        period_end=pe)
    buybacks = abs(buybacks_raw) if buybacks_raw is not None else None

    return {
        "ticker":              ticker,
        "fiscal_year":         fiscal_year,
        "operating_cash_flow": to_m(op_cf),
        "capex":               to_m(capex),
        "buybacks":            to_m(buybacks),
    }


# ── DB inserts ────────────────────────────────────────────────────────────────

INSERT_INC = """
    INSERT OR REPLACE INTO income_statement
    (ticker, fiscal_year, revenue, gross_profit, operating_income,
     net_income, interest_expense, income_tax_expense, da)
    VALUES (:ticker, :fiscal_year, :revenue, :gross_profit, :operating_income,
            :net_income, :interest_expense, :income_tax_expense, :da)
"""
INSERT_BS = """
    INSERT OR REPLACE INTO balance_sheet
    (ticker, fiscal_year, total_assets, total_debt, cash_and_equivalents, total_equity)
    VALUES (:ticker, :fiscal_year, :total_assets, :total_debt,
            :cash_and_equivalents, :total_equity)
"""
INSERT_CF = """
    INSERT OR REPLACE INTO cash_flow
    (ticker, fiscal_year, operating_cash_flow, capex, buybacks)
    VALUES (:ticker, :fiscal_year, :operating_cash_flow, :capex, :buybacks)
"""


# ── Filing collection ─────────────────────────────────────────────────────────

def collect_filings(ticker, form="10-K"):
    """
    Return up to NUM_YEARS most-recent annual filings (newest first).
    form: '10-K' for domestic US filers; '20-F' for foreign private issuers.
    """
    company   = Company(ticker)
    filingset = company.get_filings(form=form)
    result    = []
    for i, f in enumerate(filingset):
        if i >= NUM_YEARS:
            break
        result.append(f)
    if not result:
        raise RuntimeError(f"No {form} filings found for {ticker}")
    if len(result) < NUM_YEARS:
        print(f"  NOTE: Only {len(result)} {form} filing(s) found for {ticker} "
              f"(expected {NUM_YEARS}). Normal for recently-public companies.")
    return result


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    (BASE_DIR / "data").mkdir(parents=True, exist_ok=True)

    conn = sqlite3.connect(DB_PATH)
    conn.executescript(SCHEMA_SQL)
    conn.commit()
    print(f"Database ready at {DB_PATH}\n")

    # Build a combined list: (ticker, form_type)
    all_tickers = (
        [(t, "10-K") for t in TICKERS_10K] +
        [(t, "20-F") for t in TICKERS_20F]
    )

    for ticker, form in all_tickers:
        print("=" * 60)
        print(f"  {ticker}  [{form}]")
        print("=" * 60)

        try:
            filings = collect_filings(ticker, form=form)
        except RuntimeError as e:
            print(f"  STOP — {e}\n  Manual review required.")
            continue

        # ── Print fiscal years BEFORE any DB insert (user checkpoint) ──
        pairs = []
        print(f"\n  Fiscal years detected for {ticker} — confirm before insert:")
        for f in filings:
            period = str(f.period_of_report)   # e.g. "2025-06-30"
            fy     = int(period.split("-")[0])  # year of fiscal year-end date
            pairs.append((f, fy, period))
            print(f"    FY{fy}  (period end: {period} | filed: {f.filing_date})")

        # ── Extract + insert ────────────────────────────────────────────
        print(f"\n  Inserting data for {ticker}...")

        for filing, fy, period_end in pairs:
            print(f"\n    FY{fy}  [{period_end}]")

            try:
                xbrl = filing.xbrl()
            except Exception as e:
                print(f"      ERROR loading XBRL: {e} — skipping FY{fy}")
                continue

            inc = extract_income_statement(xbrl, ticker, fy, period_end)
            conn.execute(INSERT_INC, inc)
            print(f"      IS  → revenue: ${inc['revenue']}M | "
                  f"net_income: ${inc['net_income']}M | "
                  f"interest_exp: ${inc['interest_expense']}M | "
                  f"da: ${inc['da']}M")
            if any(inc[k] is None for k in
                   ("revenue", "net_income", "income_tax_expense", "da")):
                print("      [WARN] Some IS fields are None — EBITDA will be partial")

            bs = extract_balance_sheet(xbrl, ticker, fy, period_end)
            conn.execute(INSERT_BS, bs)
            print(f"      BS  → assets: ${bs['total_assets']}M | "
                  f"debt: ${bs['total_debt']}M | "
                  f"equity: ${bs['total_equity']}M")

            cf = extract_cash_flow(xbrl, ticker, fy, period_end)
            conn.execute(INSERT_CF, cf)
            print(f"      CF  → op_cf: ${cf['operating_cash_flow']}M | "
                  f"capex: ${cf['capex']}M | "
                  f"buybacks: ${cf['buybacks']}M")

        conn.commit()
        print(f"\n  {ticker} committed.\n")

    conn.close()
    print("\n✅ extract.py — Pulls 4 most recent 10-K filings per company from SEC EDGAR "
          "via EdgarTools XBRL API and stores income statement, balance sheet, and cash "
          "flow data in ~/ai-dashboard/data/financials.db")


if __name__ == "__main__":
    main()
