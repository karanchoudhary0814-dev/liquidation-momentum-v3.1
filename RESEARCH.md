# Research Methodology & Audit Trail — Liquidation Momentum v3.1

This document summarizes how **Liquidation Momentum v3.1** was researched, stress-tested, broken under realistic live-execution frictions, diagnosed via ablation, and engineered into its final `Pure BTC (4H + 6H)` form.

Every backtest below uses **Binance USD-M Futures 1H klines resampled cleanly to 4H and 6H** (`2020–2026`), **exact 8-hour funding settlements**, and **strict next-bar-open / closed-bar fills** with zero lookahead. You can reproduce the full v3.1 audit directly in [`notebooks/Liquidation_Momentum_v3_1_Realistic_Backtest.ipynb`](notebooks/Liquidation_Momentum_v3_1_Realistic_Backtest.ipynb).

---

## 1. Core Thesis (Khandani–Lo Unwind Cascades in Crypto Perps)

The strategy originates from the market-microstructure mechanism documented by **Amir E. Khandani & Andrew W. Lo** (*What Happened To The Quants In August 2007?*): when crowded leveraged positions are forced to liquidate simultaneously, price impact does not immediately mean-revert—it triggers secondary margin calls and continuation flows.

In crypto perpetual futures, we isolate genuine liquidation cascades while filtering out choppy noise using four orthogonal conditions on closed `4H` and `6H` bars:
1. **24-Hour Shock (`|Z| >= 2.0`):** Rolling 60-bar population Z-score of the 24-hour return (`L=6` bars on `4H`, `L=4` bars on `6H`).
2. **Volume Confirmation (`Vol >= 1.5 × SMA(20)`):** Confirms forced-flow participation rather than thin-book drift.
3. **Persistence Regime (`Rho(1) >= -0.05`):** 60-bar lag-1 return autocorrelation filter to avoid mean-reverting chop.
4. **Macro Trend & Exhaustion Guardrails:** Price aligned with `EMA(200)`, within `<= 15%` of `EMA(200)` (avoids chasing blown-off blow-offs), and `ATR(14) / Close <= 3.0%` on BTC.

---

## 2. Evolution: v2 Baseline → v3 Multi-Sleeve Portfolio

The v2 baseline traded `BTC 4H` alone. Adding a second independent `6H` sleeve (`v3-A`) and testing multi-asset expansion (`v3-B`: `BTC + ETH + SOL` across `4H + 6H`) produced a major jump in risk-adjusted performance in ideal (`16 bps` round-trip) backtests:

### Full-Risk & Half-Risk Comparison (2020–2026, Exact 8H Funding, Ideal `16 bps` RT)

| Metric | Old v2 (`BTC 4H`) | v3-A Half Risk (`BTC 4H+6H`) | v3-B Half Risk (`6-Sleeve`) |
| :--- | :---: | :---: | :---: |
| **Total Net Return / CAGR** | `+61.2%` / `7.2%` | **`+80.7%`** / **`8.9%`** | `+77.0%` / `8.6%` |
| **Max Drawdown** | `-5.44%` | `-5.76%` | `-5.67%` |
| **Full Sharpe / Calmar** | `1.15` / `1.31` | `1.20` / **`1.55`** | **`1.28`** / `1.52` |
| **OOS (`2024–2026`) CAGR** | `7.4%` | **`11.1%`** | `10.8%` |
| **OOS Sharpe / Calmar** | `1.08` / `1.36` | `1.29` / **`1.94`** | **`1.38`** / `1.93` |
| **Green Years** | `6 / 7` (`2021: -1.2%`) | `6 / 7` (`2021: -1.0%`) | **`7 / 7`** (`2021: +0.9%`) |
| **2024 Return** | `+1.4%` | **`+6.7%`** | `+6.6%` |

At **Half Risk** (matching v2's `~5.6%` max drawdown), **v3** delivered ~25–30% more total profit and ~46–50% higher out-of-sample CAGR (`2024–2026`), proving genuine diversification alpha rather than hidden leverage.

---

## 3. 10,000-Path Block-Bootstrap Monte Carlo (`v3-B` Baseline)

To preserve volatility clustering and simultaneous cross-asset crash correlation, we ran a **10,000-path 14-day moving block bootstrap** on actual 2020–2026 daily returns:

| Scenario | Median Return | Worst 5% (P5) | Best 5% (P95) | Median / P95 Max DD | P(Profit) | P(DD > 10%) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Half Risk — 1 Year (`16 bps` RT)** | `+8.03%` | `-2.88%` | `+25.32%` | `-3.63%` / `-7.14%` | **87.4%** | **0.3%** |
| **Half Risk — 3 Years (`16 bps` RT)** | `+27.98%` | **`+4.25%`** | `+62.60%` | `-5.50%` / `-9.90%` | **98.0%** | **4.6%** |
| **Half Risk — 1Y Stress (`36 bps` RT)** | `+6.62%` | `-4.01%` | `+22.80%` | `-4.03%` / `-7.80%` | **82.4%** | **0.9%** |
| **Full Risk — 1 Year (`16 bps` RT)** | `+16.00%` | `-5.89%` | `+54.85%` | `-7.20%` / `-13.81%` | `86.4%` | `20.4%` |

---

## 4. The Reality Check: Realistic Live & Brutal Torture Friction Tests

Flat `16 bps` assumptions hide what actually happens during `|Z| >= 2.0` liquidation cascades. We built two non-flat execution models:
- **Realistic Live:** `5 bps` taker fee/side + asset-tiered spread (`BTC 4bps` / `ETH 6bps` / `SOL 12bps`) + volatility-scaled cascade slippage (`0.08×ATR%` entry, `0.12×ATR%` stop) + `0.05×ATR` webhook entry delay + `15%` stop-wick overshoot + `3%` missed fills.
- **Brutal Torture:** `1.5×` base spread + `0.15/0.22×ATR%` cascade slip + `0.12×ATR` entry delay + `30%` stop-wick overshoot + `10%` missed fills + `15%` probability of ADL clipping big runners (`>3R`) by `30%`.

### Historical Torture Results (`v3.0` Market Entry + Intrabar Trail, Half Risk)

| Portfolio & Friction Tier | Full Net% | CAGR% | Sharpe | Max DD% | OOS CAGR% | OOS Sharpe |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **v3-B (`BTC+ETH+SOL`) — Ideal (`16 bps`)** | `+77.0%` | `8.6%` | `1.29` | `-5.66%` | `10.8%` | `1.38` |
| **v3-B (`BTC+ETH+SOL`) — Realistic Live** | `+27.5%` | `3.6%` | `0.59` | `-8.19%` | `4.6%` | `0.65` |
| **v3-B (`BTC+ETH+SOL`) — Brutal Torture** | `-3.7%` | `-0.5%` | `-0.06` | `-16.84%` | `0.2%` | `0.06` |
| **v3-A (`Pure BTC 4H+6H`) — Realistic Live** | **`+34.4%`** | **`4.4%`** | **`0.65`** | `-8.62%` | **`6.5%`** | **`0.80`** |
| **v3-A (`Pure BTC 4H+6H`) — Brutal Torture** | **`+4.3%`** | **`0.6%`** | **`0.12`** | `-14.77%` | **`2.0%`** | **`0.29`** |

**Critical finding:** Under realistic live fills, **more than half of the gross edge vanished**, and `v3-B` (`BTC+ETH+SOL`) underperformed `Pure BTC` because ETH and SOL suffered far worse book thinness and wick overshoot.

---

## 5. Cumulative Friction Ablation Waterfall

To find out *exactly* where the Sharpe was bleeding, we added each friction layer one by one on `v3-B Half Risk` (2020–2026):

| Friction Layer Added | Net% | CAGR% | Full Sharpe | OOS Sharpe | Max DD% | Sharpe Lost | Share of Drain |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **0. Gross (`0` cost + Exact 8H Funding)** | `+90.6%` | `9.78%` | `1.446` | `1.551` | `-5.20%` | — | — |
| **1. + Taker Fees (`5 bps`/side)** | `+82.0%` | `9.05%` | `1.346` | `1.445` | `-5.44%` | `-0.100` | `12%` |
| **2. + Base Spread (`BTC 4 / ETH 6 / SOL 12 bps`)** | `+72.9%` | `8.25%` | `1.236` | `1.324` | `-5.91%` | `-0.110` | `13%` |
| **3. + Vol-Scaled Cascade Slip** | `+47.5%` | `5.78%` | `0.885` | `0.954` | `-7.30%` | **`-0.351`** | **`41%`** |
| **4. + Entry Latency (`0.05×ATR`)** | `+42.2%` | `5.22%` | `0.817` | `0.873` | `-7.45%` | `-0.068` | `8%` |
| **5. + Stop-Wick Overshoot (`15%`)** | `+29.9%` | `3.85%` | `0.621` | `0.701` | `-8.42%` | **`-0.196`** | **`23%`** |
| **6. + Missed Fills (`3%`) [Full Realistic]** | `+27.5%` | `3.58%` | `0.591` | `0.648` | `-8.19%` | `-0.030` | `4%` |

### Per-Asset Reality Check (`4H + 6H`, Gross vs. Realistic Live)

| Asset Allocation | Gross Sharpe | Realistic Live Sharpe | Sharpe Lost | Realistic OOS (`24–26`) Sharpe | Realistic DD% |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **BTC Only (`4H + 6H`)** | `1.355` | **`0.653`** | `-0.702` | **`0.803`** | `-5.82%` |
| **ETH Only (`4H + 6H`)** | `0.911` | `0.290` | `-0.621` | `0.173` | `-6.65%` |
| **SOL Only (`4H + 6H`)** | `0.818` | `0.224` | `-0.594` | `0.247` | `-4.27%` |
| **BTC + ETH (No SOL)** | `1.390` | `0.607` | `-0.783` | `0.688` | `-10.28%` |

**64% of the total Sharpe drain** came from just two execution flaws: crossing thin order books with market orders during cascade bars (`41%`) and getting hunted by stop-wicks on intrabar trailing stops (`23%`). Meanwhile, ETH (`0.17` OOS Sharpe) and SOL (`0.25` OOS Sharpe) collapsed to near-noise under realistic fills.

---

## 6. The v3.1 Execution Fixes (Final Production Architecture)

Instead of curve-fitting indicator parameters, we kept the exact signal math untouched and fixed the three execution leaks directly:

1. **Trade Pure BTC (`4H + 6H`) only:** Drop ETH and SOL to stay in the deepest perpetual order book.
2. **Enter with a `0.15 × ATR` Post-Only Maker Limit Pullback (1-Bar Expiry):** Place a resting limit order `0.15 × ATR` better than the signal close and auto-cancel after 1 bar if unfilled (~79% of signals still fill). Eliminates entry cascade slippage and lowers fees to maker rates.
3. **Two-Layer Exit (Intrabar Hard Stop + Close-Confirmed Trail):** Keep the initial **`2.0 × ATR` hard stop** sitting live on the exchange intrabar to protect against flash crashes, but switch the **`3.0 × ATR` Chandelier trail** (activated at `+1R`) to **bar-close confirmation** so liquidation wicks stop hunting winning runners.

### Head-to-Head Execution Results (Pure BTC `4H + 6H`, Half Risk, 2020–2026)

| Execution Setup (Strictly Audited, Exact 8H Funding) | Full Net% | CAGR% | Full Sharpe | Max DD% | OOS CAGR% | OOS Sharpe |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Before (`v3.0`): Market Entry + Intrabar Trail (Realistic)** | `+34.4%` | `4.37%` | `0.65` | `-8.62%` | `6.47%` | `0.80` |
| **Fix 1: `0.15×ATR` Maker Limit Entry Only (Realistic)** | `+49.0%` | `5.94%` | `0.86` | `-9.92%` | `8.78%` | `1.05` |
| **Fix 2: Close-Confirmed Trail Only (Realistic)** | `+144.4%` | `13.80%` | `1.17` | `-8.22%` | `14.58%` | `1.25` |
| **v3.1 FINAL: `0.15×ATR` Limit + Close-Trail (Realistic)** | **`+171.7%`** | **`15.56%`** | **`1.31`** | **`-8.69%`** | **`17.27%`** | **`1.46`** |
| **v3.1 FINAL: `0.15×ATR` Limit + Close-Trail (Brutal Torture)** | **`+134.1%`** | **`13.09%`** | **`1.13`** | `-11.90%` | **`14.10%`** | **`1.25`** |

Even under **Brutal Torture** frictions, v3.1 jumps from `0.12` Sharpe (`0.29` OOS) to **`1.13` Sharpe (`1.25` OOS)**, proving that execution engineering—not indicator complexity—is what separates a paper backtest from a live-tradable crypto strategy.

---

## 7. Live Validation Protocol

Before scaling to full `half_risk` (`0.75%` Long / `0.525%` Short per BTC sleeve), the bot ships with `micro_live` (`20%` size: `0.15%` Long / `0.105%` Short, `-2.5%` drawdown kill-switch) so traders can verify real-world `0.15 × ATR` post-only limit fill rates (~70–80% expected) across 10–15 live fills first.
