# AI Economy Market Intelligence Dashboard

An interactive financial research dashboard tracking the three-layer AI infrastructure value chain — semiconductor enablers, hyperscale cloud platforms, and power infrastructure — through fundamental analysis, DCF valuation models, and a live market data pipeline.

Built with Python, Plotly Dash, and SQLite. Data sourced directly from SEC EDGAR 10-K/20-F filings via automated extraction.

---

## Overview

The AI infrastructure buildout has created a legible value chain: chip manufacturers capture rent through hardware pricing power, hyperscalers convert that compute into cloud revenue, and power infrastructure absorbs the energy demand behind it all. This dashboard treats each layer as an investable thesis and applies a consistent analytical framework across all eight companies.

**Coverage universe**

| Layer | Tickers |
|---|---|
| Semiconductor Enablers | NVDA, TSM |
| Hyperscale Cloud | MSFT, GOOGL, AMZN, META |
| Power Infrastructure | CEG, VST |

---

## Features

- **Comparative metrics panel** — revenue growth, gross/EBIT/FCF margins, EV/EBITDA, P/E, and EV/Revenue across all 8 companies, color-coded by layer with inline trend visualization
- **Capital allocation heatmap** — CapEx intensity, buyback yield, and FCF yield plotted as a matrix to surface capital deployment patterns by company and year
- **DCF valuation models** for NVDA and CEG with full projection tables, assumption panels, and 5×5 WACC/TGR sensitivity heatmaps
- **Comparison panel** — intrinsic value per share vs. live market price for both DCF models, with upside/downside calculations pulled at runtime from yfinance
- **Historical financials table** — 4–6 years of income statement, balance sheet, and cash flow data per company
- **Live price integration** — yfinance fetches current prices at startup; DCF upside/downside updates in real time

---

## Architecture

```
SEC EDGAR (10-K / 20-F)
        │
        ▼
  src/extract.py          ← EdgarTools XBRL parser; pulls 6 years per ticker
  src/calculate.py        ← Derived ratios (FCF margin, EV/EBITDA, etc.)
  src/valuations.py       ← Market multiples from yfinance
        │
        ▼
  data/financials.db      ← SQLite (income_statement, balance_sheet,
                             cash_flow, ratios, valuations, dcf_*)
        │
        ▼
  src/dcf_nvidia.py       ← NVDA unlevered FCF DCF (FY2027–FY2031)
  src/dcf_ceg.py          ← CEG unlevered FCF DCF (FY2027–FY2031)
        │
        ▼
  app.py                  ← Plotly Dash 4.1 dashboard
```

The database ships pre-populated so the dashboard runs immediately without an EDGAR API call. Re-running `src/extract.py` refreshes the underlying data.

---

## Quick Start

**Requirements:** Python 3.10+

```bash
# 1. Clone
git clone https://github.com/<your-username>/ai-dashboard.git
cd ai-dashboard

# 2. Create and activate a virtual environment
python -m venv venv
source venv/bin/activate        # macOS / Linux
# venv\Scripts\activate         # Windows

# 3. Install dependencies
pip install -r requirements.txt

# 4. Run
python app.py
```

Open [http://localhost:8050](http://localhost:8050) in your browser.

---

## Data Pipeline

The raw financial data is extracted directly from SEC EDGAR using [EdgarTools](https://github.com/dgunning/edgartools), which parses XBRL-tagged filings. Running the pipeline requires a valid SEC identity header (free — EDGAR just asks for a name and email):

```bash
# In src/extract.py, line 19 — update with your own details:
set_identity("Your Name your@email.com")

# Then run (takes ~5–10 minutes due to EDGAR rate limits):
python src/extract.py
python src/calculate.py
python src/valuations.py
```

**Note on TSMC (TSM):** TSMC files a 20-F and reports in New Taiwan Dollars (NT$). Absolute revenue and cash flow figures in the database are NT$ millions. Margins, growth rates, and ratios remain valid for cross-company comparison; do not mix NT$ absolute values with USD figures in EV calculations.

---

## DCF Models

Both models use unlevered free cash flow discounted at WACC with a Gordon Growth terminal value.

**NVDA** — Base revenue $215.9B (FY2026A). WACC 13% reflects GPU concentration risk and execution risk on a 67% revenue growth assumption in FY2027. Terminal growth 3.5%.

**CEG** — Base revenue $40.0B (FY2026E, post-Calpine acquisition). WACC 8% reflects contracted infrastructure profile (long-duration fixed-price PPAs). Terminal growth 2.5%. Net debt $16.2B per Q1 2026 10-Q.

The sensitivity heatmap tests each model across a 5×5 grid of WACC and terminal growth rate combinations.

---

## Tech Stack

| Component | Technology |
|---|---|
| Dashboard framework | Plotly Dash 4.1 |
| Visualization | Plotly 6.7 |
| Data manipulation | pandas 3.0, NumPy 2.4 |
| Database | SQLite (via Python stdlib) |
| Financial data extraction | EdgarTools 5.31 |
| Live market prices | yfinance 1.3 |
| Production server | Gunicorn |

---

## Project Structure

```
ai-dashboard/
├── app.py              # Dashboard layout, callbacks, and visualization logic
├── src/
│   ├── extract.py      # SEC EDGAR data pipeline
│   ├── calculate.py    # Financial ratio calculations
│   ├── valuations.py   # Market multiple calculations
│   ├── export.py       # CSV export utilities
│   ├── dcf_nvidia.py   # NVDA DCF model
│   └── dcf_ceg.py      # CEG DCF model
├── assets/
│   └── custom.css      # Dashboard styling
├── data/
│   └── financials.db   # Pre-populated SQLite database
└── requirements.txt
```

---

## Author

Travis Jeong · [travisjeong1@gmail.com](mailto:travisjeong1@gmail.com)
