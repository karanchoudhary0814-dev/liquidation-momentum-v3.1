# Liquidation Momentum v3.1 — Pure BTC (4H + 6H) Strategy, Bot & Backtest

Open-source **Liquidation Momentum v3.1** strategy for `BTCUSD` perpetual futures—including the standalone 24×7 **Delta Exchange India Python bot**, **TradingView Pine Script v6**, **reproducible Colab backtest notebook**, and the full **quantitative research & friction-ablation audit**.

## Repository Structure

| Path | Description |
| :--- | :--- |
| [`RESEARCH.md`](RESEARCH.md) | Full research trail: Khandani–Lo thesis, v2 → v3 → v3.1 evolution, 10,000-path Monte Carlo, Realistic Live & Brutal Torture tests, and friction ablation waterfall. |
| [`notebooks/Liquidation_Momentum_v3_1_Realistic_Backtest.ipynb`](notebooks/Liquidation_Momentum_v3_1_Realistic_Backtest.ipynb) | Single-cell Google Colab / Jupyter backtest pulling real Binance USD-M `BTCUSDT` 1H klines + exact 8H funding (`2020–2026`) with Realistic Live & Brutal Torture models. |
| [`tradingview/liquidation_momentum_v3_1.pine`](tradingview/liquidation_momentum_v3_1.pine) | TradingView Pine Script v6 strategy (`Liq-Mom v3.1`) with auto-scaled `4H`/`6H` math, `0.15×ATR` limit pullback, close-confirmed Chandelier trail, HUD, and `LIQ_MOM_V31` JSON webhooks. |
| `bot.py`, `strategy.py`, `delta_client.py` | Standalone Python 24×7 execution engine for Delta Exchange India (`BTCUSD` perpetual) with SQLite state persistence (`state.db`). |
| `start_windows.ps1`, `deploy_vps.sh`, `liq-mom-v31.service` | One-command smoke test for Windows PowerShell and `systemd` installer for Ubuntu 24.04 VPS hosting. |

## Strategy Summary (100% Parity Across Bot, Pine Script & Notebook)
- **Market:** Pure `BTCUSD` Perpetual (`1 lot = 0.001 BTC` on Delta Exchange India).
- **Sleeves:** Independent `4H` (`L=6`, `TS=12`) and `6H` (`L=4`, `TS=8`) sleeves tracked separately.
- **Entry:** `0.15 × ATR` Post-Only Maker Limit pullback on `|Z| >= 2.0`, `Vol >= 1.5×SMA(20)`, `Rho(1) >= -0.05`, `EMA(200)` trend alignment (`<= 15%` distance), and `ATR% <= 3.0%`; auto-cancelled after 1 bar if unfilled.
- **Risk & Exits:** Native exchange-side `2.0 × ATR` bracket hard stop (intrabar), close-confirmed `3.0 × ATR` Chandelier trail after `+1R`, `48H` time-stop, `≤ 3×` combined leverage cap, and drawdown kill-switch (`-2.5%` in `micro_live`, `-10%` in `half_risk`).
- **Audited 2020–2026 Results (Half Risk, Exact 8H Funding):** **`+171.7%`** (`15.56%` CAGR, **`1.31` Sharpe / `1.46` OOS**, `-8.69%` Max DD) under Realistic Live friction; **`+134.1%`** (**`1.13` Sharpe / `1.25` OOS**) under Brutal Torture. See [`RESEARCH.md`](RESEARCH.md) for the full breakdown.

## Using the TradingView Pine Script v3.1
1. Open [`tradingview/liquidation_momentum_v3_1.pine`](tradingview/liquidation_momentum_v3_1.pine) and paste it into TradingView's **Pine Editor**.
2. Add the script to **BTC 4H** and **BTC 6H** charts—both timeframes auto-scale (`L=6, TS=12` on `4H`; `L=4, TS=8` on `6H`).
3. Choose `v3.1 Pure BTC Half Risk` or `Micro-Live (20% Size)` in inputs. For alerts, select **Order fills only** with message `{{strategy.order.alert_message}}`.

## Running the Backtest Notebook
Open [`notebooks/Liquidation_Momentum_v3_1_Realistic_Backtest.ipynb`](notebooks/Liquidation_Momentum_v3_1_Realistic_Backtest.ipynb) in Google Colab or Jupyter and click **Run All** to reproduce the 4-way head-to-head comparison, annual returns, 10,000-path 14-day block-bootstrap Monte Carlo, and equity/drawdown charts.

## Quick Start — Standalone Python Bot (Windows PC)

1. Clone this repository:
   ```powershell
   git clone https://github.com/karanchoudhary0814-dev/liquidation-momentum-v3.1.git
   cd liquidation-momentum-v3.1
   ```
2. In **Delta Exchange India**, create a **dedicated sub-account** (or start on `demo.delta.exchange`), set `BTCUSD` leverage to **`≤ 3×`**, and create an API key with **`Read Data` + `Trading`** permissions (never enable Withdrawals).
   - Whitelist your IPv4 address (check via `curl ifconfig.me`).
3. Copy `.env.example` to `.env`, add your `DELTA_API_KEY` and `DELTA_API_SECRET`, and keep `DRY_RUN=true` for your first smoke test.
4. Run the quick-start script in PowerShell:
   ```powershell
   .\start_windows.ps1
   ```
5. Verify the log prints live `BTCUSD` 4H & 6H closed candles, ATR, Z-score, and wallet equity with zero errors.
6. When ready for Micro-Live (`20%` size), set `DRY_RUN=false` in `.env` and re-run `.\start_windows.ps1`.

## 24×7 Hosting on Linux VPS (Ubuntu 24.04)

1. Provision an **Ubuntu 24.04** VPS (e.g., AWS Lightsail Mumbai `ap-south-1`) with a **Static IPv4** and add that IP to your Delta API key whitelist.
2. Copy the repo to your server (or `git clone` directly on the VPS):
   ```powershell
   scp -r . ubuntu@<YOUR_VPS_IP>:~/liq-mom-v31
   ```
3. SSH in, create `.env` from `.env.example`, and run the installer:
   ```bash
   ssh ubuntu@<YOUR_VPS_IP>
   cd ~/liq-mom-v31 && chmod +x deploy_vps.sh && ./deploy_vps.sh
   ```
4. Monitor live logs anytime:
   ```bash
   journalctl -u liq-mom-v31 -f
   ```

## Important Sizing Check (Minimum 1 Lot Rule)
On Delta Exchange India, `1 lot = 0.001 BTC` (~$90–$100 notional). At `micro_live` (`0.15%` Long / `0.105%` Short risk per sleeve) and a typical `2×ATR` stop of ~2.5% (~$2.50 risk per lot), you need roughly **$2,000–$2,500** in the sub-account for `micro_live` to size ≥ 1 whole lot on shorts, or ~$400–$600 at `half_risk`. The bot logs a warning and skips signals when `lots < 1` instead of over-risking.

## Disclaimer
This software is provided for educational and research purposes only and is not financial advice. Cryptocurrency perpetual futures trading involves substantial risk of loss. Always test thoroughly in `DRY_RUN=true` and on a demo account before risking real capital.

## License
[MIT](LICENSE)
