"""
Liquidation Momentum v3.1 — Standalone 24x7 Bot for Delta Exchange India
Runs Pure BTC 4H + 6H sleeves independently with SQLite persistence,
0.15xATR Post-Only Limit entries, 1-bar auto-cancel, 2.0xATR exchange hard stop,
close-confirmed 3.0xATR Chandelier trail (+1R), 48H time-stop, drawdown kill-switch,
Telegram alerts, and Healthchecks.io dead-man's switch.
"""
from __future__ import annotations

import argparse
import logging
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import requests
from dotenv import load_dotenv

from delta_client import DeltaAPIError, DeltaIndiaClient
from strategy import (
    RISK_PROFILES,
    SLEEVES,
    SleeveConfig,
    candles_to_df,
    compute_lot_size,
    evaluate_latest_closed_bar,
    round_to_tick,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("liq_mom_v31")


class Notifier:
    def __init__(self, token: str = "", chat_id: str = "", healthcheck_url: str = "") -> None:
        self.token = token.strip()
        self.chat_id = chat_id.strip()
        self.healthcheck_url = healthcheck_url.strip()

    def send(self, text: str) -> None:
        logger.info("[ALERT] %s", text.replace("\n", " | "))
        if not self.token or not self.chat_id:
            return
        try:
            requests.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage",
                json={"chat_id": self.chat_id, "text": text, "parse_mode": "HTML"},
                timeout=10,
            )
        except Exception as exc:
            logger.warning("Telegram send failed: %s", exc)

    def ping_healthcheck(self) -> None:
        if not self.healthcheck_url:
            return
        try:
            requests.get(self.healthcheck_url, timeout=8)
        except Exception as exc:
            logger.warning("Healthcheck ping failed: %s", exc)


class StateStore:
    def __init__(self, db_path: str = "state.db") -> None:
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        cur = self.conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS sleeves (
                tf TEXT PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'FLAT',
                side TEXT,
                size_lots INTEGER DEFAULT 0,
                entry_price REAL DEFAULT 0,
                atr_entry REAL DEFAULT 0,
                hard_sl REAL DEFAULT 0,
                peak_fav REAL DEFAULT 0,
                trail_active INTEGER DEFAULT 0,
                trail_sl REAL DEFAULT 0,
                bars_held INTEGER DEFAULT 0,
                entry_bar_time INTEGER DEFAULT 0,
                pending_order_id INTEGER,
                pending_bar_time INTEGER DEFAULT 0,
                last_processed_bar INTEGER DEFAULT 0
            )
            """
        )
        # Safe online migration for existing state.db files
        existing_cols = {
            row["name"] for row in cur.execute("PRAGMA table_info(sleeves)").fetchall()
        }
        if "trail_sl" not in existing_cols:
            cur.execute("ALTER TABLE sleeves ADD COLUMN trail_sl REAL DEFAULT 0")
        if "entry_bar_time" not in existing_cols:
            cur.execute("ALTER TABLE sleeves ADD COLUMN entry_bar_time INTEGER DEFAULT 0")

        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        for tf in SLEEVES:
            cur.execute("INSERT OR IGNORE INTO sleeves (tf) VALUES (?)", (tf,))
        self.conn.commit()

    def get_sleeve(self, tf: str) -> Dict[str, Any]:
        row = self.conn.execute("SELECT * FROM sleeves WHERE tf = ?", (tf,)).fetchone()
        return dict(row)

    def update_sleeve(self, tf: str, **fields: Any) -> None:
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [tf]
        self.conn.execute(f"UPDATE sleeves SET {cols} WHERE tf = ?", vals)
        self.conn.commit()

    def reset_sleeve_flat(self, tf: str, last_bar: Optional[int] = None) -> None:
        fields: Dict[str, Any] = {
            "status": "FLAT",
            "side": None,
            "size_lots": 0,
            "entry_price": 0.0,
            "atr_entry": 0.0,
            "hard_sl": 0.0,
            "peak_fav": 0.0,
            "trail_active": 0,
            "trail_sl": 0.0,
            "bars_held": 0,
            "entry_bar_time": 0,
            "pending_order_id": None,
            "pending_bar_time": 0,
        }
        if last_bar is not None:
            fields["last_processed_bar"] = last_bar
        self.update_sleeve(tf, **fields)

    def get_meta(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )
        self.conn.commit()


class LiqMomBot:
    def __init__(self) -> None:
        load_dotenv()
        self.symbol = os.getenv("SYMBOL", "BTCUSD").strip()
        self.base_url = os.getenv("DELTA_BASE_URL", "https://api.india.delta.exchange").strip()
        self.api_key = os.getenv("DELTA_API_KEY", "").strip()
        self.api_secret = os.getenv("DELTA_API_SECRET", "").strip()
        self.risk_mode = os.getenv("RISK_MODE", "micro_live").strip().lower()
        self.dry_run = os.getenv("DRY_RUN", "true").strip().lower() in ("1", "true", "yes")
        self.max_leverage = float(os.getenv("MAX_LEVERAGE", "3"))
        self.db_path = os.getenv("STATE_DB_PATH", "state.db").strip()
        raw_sleeves = os.getenv("ACTIVE_SLEEVES", "4h,6h").strip().lower()
        self.active_sleeves = tuple(
            s.strip() for s in raw_sleeves.split(",") if s.strip()
        )
        for tf in self.active_sleeves:
            if tf not in SLEEVES:
                raise ValueError(f"Unknown sleeve '{tf}' in ACTIVE_SLEEVES. Use: {list(SLEEVES)}")

        if self.risk_mode not in RISK_PROFILES:
            raise ValueError(f"Unknown RISK_MODE '{self.risk_mode}'. Use: {list(RISK_PROFILES)}")

        self.risk_cfg = RISK_PROFILES[self.risk_mode]
        self.client = DeltaIndiaClient(self.api_key, self.api_secret, self.base_url)
        self.store = StateStore(self.db_path)
        self.notifier = Notifier(
            token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
            chat_id=os.getenv("TELEGRAM_CHAT_ID", ""),
            healthcheck_url=os.getenv("HEALTHCHECK_URL", ""),
        )

        # Fetch live contract specs from Delta India (no blind hardcoding)
        prod = self.client.get_product(self.symbol)
        self.product_id = int(prod["id"])
        self.contract_value = float(prod.get("contract_value", 0.001))
        self.tick_size = float(prod.get("tick_size", 0.5))
        logger.info(
            "Initialized %s | product_id=%d | contract_value=%s BTC | tick=%s | mode=%s | dry_run=%s",
            self.symbol,
            self.product_id,
            self.contract_value,
            self.tick_size,
            self.risk_mode,
            self.dry_run,
        )

        if not self.dry_run:
            try:
                self.client.set_leverage(self.product_id, int(self.max_leverage))
                logger.info("Set exchange leverage cap to %dx on %s", int(self.max_leverage), self.symbol)
            except DeltaAPIError as exc:
                logger.warning("Could not set leverage via API (verify manually <= %dx): %s", int(self.max_leverage), exc)

    def _get_equity_and_check_kill_switch(self) -> tuple[float, bool]:
        if self.dry_run and (not self.api_key or not self.api_secret):
            equity = float(os.getenv("DRY_RUN_EQUITY_USD", "1000"))
        else:
            equity = self.client.get_equity_usd()

        hwm = float(self.store.get_meta("equity_hwm", str(equity)))
        if equity > hwm:
            hwm = equity
            self.store.set_meta("equity_hwm", f"{hwm:.4f}")

        dd = (equity - hwm) / hwm if hwm > 0 else 0.0
        killed = self.store.get_meta("kill_switch", "0") == "1"
        if not killed and dd <= -self.risk_cfg["kill_dd_pct"]:
            self.store.set_meta("kill_switch", "1")
            killed = True
            self.notifier.send(
                f"🛑 <b>KILL-SWITCH TRIGGERED</b>\n"
                f"Equity: ${equity:,.2f} (HWM: ${hwm:,.2f}, DD: {dd*100:.2f}%)\n"
                f"New entries paused. Audit fills before resetting."
            )
        return equity, killed

    def _reconcile_pending_order(self, tf: str, state: Dict[str, Any], latest_bar_time: int) -> Dict[str, Any]:
        """Check if a PENDING limit order filled, or cancel it after 1 bar."""
        if state["status"] != "PENDING":
            return state

        order_id = state["pending_order_id"]
        if self.dry_run or not order_id:
            # In dry run, expire pending after 1 bar cleanly
            if latest_bar_time > state["pending_bar_time"]:
                logger.info("[%s] DRY_RUN 1-bar pending limit expired -> FLAT", tf)
                self.store.reset_sleeve_flat(tf)
                return self.store.get_sleeve(tf)
            return state

        order = self.client.get_order(int(order_id))
        ord_state = str(order.get("state", "")).lower()
        unfilled = int(order.get("unfilled_size", 0))
        total_size = int(order.get("size", 0))
        filled_size = total_size - unfilled

        if ord_state == "closed" and filled_size > 0:
            avg_px = float(order.get("average_fill_price") or state["entry_price"])
            self.store.update_sleeve(
                tf,
                status="OPEN",
                size_lots=filled_size,
                entry_price=avg_px,
                peak_fav=avg_px,
                trail_active=0,
                trail_sl=0.0,
                bars_held=0,
                entry_bar_time=latest_bar_time,
                pending_order_id=None,
            )
            self.notifier.send(
                f"✅ <b>[{tf.upper()}] MAKER LIMIT FILLED</b>\n"
                f"Side: {state['side'].upper()} | Lots: {filled_size} | Fill: ${avg_px:,.1f}\n"
                f"Exchange Hard SL: ${state['hard_sl']:,.1f}"
            )
            return self.store.get_sleeve(tf)

        if ord_state in ("cancelled", "rejected"):
            self.notifier.send(f"ℹ️ <b>[{tf.upper()}] Pending limit {ord_state}</b> -> FLAT")
            self.store.reset_sleeve_flat(tf)
            return self.store.get_sleeve(tf)

        # Still open after 1 bar -> 1-bar auto-cancel rule
        if latest_bar_time > state["pending_bar_time"]:
            try:
                self.client.cancel_order(int(order_id), self.product_id)
            except DeltaAPIError as exc:
                logger.warning("[%s] Cancel order %s warning: %s", tf, order_id, exc)
            if filled_size > 0:
                avg_px = float(order.get("average_fill_price") or state["entry_price"])
                self.store.update_sleeve(
                    tf,
                    status="OPEN",
                    size_lots=filled_size,
                    entry_price=avg_px,
                    peak_fav=avg_px,
                    trail_active=0,
                    trail_sl=0.0,
                    bars_held=0,
                    entry_bar_time=latest_bar_time,
                    pending_order_id=None,
                )
                self.notifier.send(
                    f"⚠️ <b>[{tf.upper()}] Partial fill ({filled_size}/{total_size} lots) @ ${avg_px:,.1f}</b>; remainder cancelled."
                )
            else:
                self.notifier.send(f"⏱️ <b>[{tf.upper()}] 1-Bar Unfilled Cancel</b> (order {order_id}) -> FLAT")
                self.store.reset_sleeve_flat(tf)
            return self.store.get_sleeve(tf)

        return state

    def _has_open_stop_near(self, hard_sl: float, close_side: str) -> bool:
        """Return True if Delta still has an open stop-loss order matching this sleeve's hard_sl."""
        tol = max(self.tick_size * 2.0, 1.0)
        for o in self.client.get_open_orders(self.product_id):
            if str(o.get("side", "")).lower() != close_side:
                continue
            stop_px_raw = o.get("stop_price")
            if stop_px_raw is None:
                continue
            try:
                stop_px = float(stop_px_raw)
            except (TypeError, ValueError):
                continue
            if abs(stop_px - hard_sl) <= tol:
                return True
        return False

    def _check_exchange_stop_out(self, tf: str, state: Dict[str, Any]) -> Dict[str, Any]:
        """If the exchange-side 2xATR hard stop already closed our position, sync back to FLAT."""
        if state["status"] != "OPEN" or self.dry_run:
            return state
        pos = self.client.get_position(self.product_id)
        net_size = int(pos.get("size", 0)) if pos else 0
        side = state["side"]
        wrong_sign = (side == "buy" and net_size <= 0) or (side == "sell" and net_size >= 0)
        if net_size == 0 or wrong_sign:
            self.notifier.send(
                f"🛡️ <b>[{tf.upper()}] Exchange Hard Stop Hit</b> (position flat/flipped on Delta) -> syncing FLAT"
            )
            self.store.reset_sleeve_flat(tf)
            return self.store.get_sleeve(tf)

        # Multi-sleeve check: if total expected same-side lots > live net_size, verify our bracket stop
        expected_same_side = sum(
            int(self.store.get_sleeve(s)["size_lots"])
            for s in self.active_sleeves
            if self.store.get_sleeve(s)["status"] == "OPEN"
            and self.store.get_sleeve(s)["side"] == side
        )
        if abs(net_size) < expected_same_side:
            close_side = "sell" if side == "buy" else "buy"
            if not self._has_open_stop_near(float(state["hard_sl"]), close_side):
                self.notifier.send(
                    f"🛡️ <b>[{tf.upper()}] Exchange Hard Stop Hit</b> "
                    f"(live net={net_size}, expected={expected_same_side}, bracket SL gone) -> syncing FLAT"
                )
                self.store.reset_sleeve_flat(tf)
                return self.store.get_sleeve(tf)
        return state

    def process_sleeve(self, tf: str, force: bool = False) -> None:
        cfg: SleeveConfig = SLEEVES[tf]
        now_ts = int(time.time())
        lookback_sec = cfg.tf_hours * 3600 * 260
        raw_candles = self.client.get_candles(self.symbol, tf, now_ts - lookback_sec, now_ts)
        df = candles_to_df(raw_candles, cfg.tf_hours, now_ts)
        sig = evaluate_latest_closed_bar(df, cfg)

        state = self.store.get_sleeve(tf)
        if not force and sig.bar_time <= state["last_processed_bar"]:
            logger.info("[%s] Bar %d already processed; skipping.", tf, sig.bar_time)
            return

        equity, killed = self._get_equity_and_check_kill_switch()
        bar_dt = datetime.fromtimestamp(sig.bar_time, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        logger.info(
            "[%s] Closed %s | Close=%.1f | ATR=%.1f (%.2f%%) | Z=%.2f | Vol=%.2fx | Rho1=%.2f | Signal=%s",
            tf, bar_dt, sig.close, sig.atr, sig.atr_pct * 100, sig.z_score, sig.vol_ratio, sig.rho1, sig.signal_side,
        )

        # 1. Reconcile any PENDING maker limit order or exchange stop-out
        state = self._reconcile_pending_order(tf, state, sig.bar_time)
        state = self._check_exchange_stop_out(tf, state)

        # 2. Manage OPEN sleeve: +1R Close-Confirmed Monotonic 3xATR Trail & 48H Stagnant Time-Stop
        if state["status"] == "OPEN":
            bars_held = int(state["bars_held"]) + 1
            entry_px = float(state["entry_price"])
            atr_e = float(state["atr_entry"])
            hard_sl = float(state["hard_sl"])
            r_dist = cfg.hard_sl_atr * atr_e
            side = state["side"]
            peak_fav = float(state["peak_fav"])
            trail_active = bool(state["trail_active"])
            prev_trail_sl = float(state.get("trail_sl") or 0.0)
            just_filled = int(state.get("entry_bar_time") or 0) == sig.bar_time

            # Exclude unverified pre-fill intrabar high/low on the fill bar (use post-fill close only)
            if side == "buy":
                bar_fav = sig.close if just_filled else sig.high
                peak_fav = max(peak_fav, bar_fav)
                mfe_r = (peak_fav - entry_px) / r_dist if r_dist > 0 else 0.0
                if not trail_active and mfe_r >= 1.0:
                    trail_active = True
                if trail_active:
                    cand_trail = peak_fav - cfg.trail_atr * sig.atr
                    trail_sl = max(prev_trail_sl, cand_trail) if prev_trail_sl > 0 else max(hard_sl, cand_trail)
                else:
                    trail_sl = prev_trail_sl
                hit_trail = trail_active and (trail_sl > 0) and (sig.close <= trail_sl)
            else:
                bar_fav = sig.close if just_filled else sig.low
                peak_fav = min(peak_fav, bar_fav)
                mfe_r = (entry_px - peak_fav) / r_dist if r_dist > 0 else 0.0
                if not trail_active and mfe_r >= 1.0:
                    trail_active = True
                if trail_active:
                    cand_trail = peak_fav + cfg.trail_atr * sig.atr
                    trail_sl = min(prev_trail_sl, cand_trail) if prev_trail_sl > 0 else min(hard_sl, cand_trail)
                else:
                    trail_sl = prev_trail_sl
                hit_trail = trail_active and (trail_sl > 0) and (sig.close >= trail_sl)

            # 48H time-stop ONLY exits stagnant trades (MFE < +0.5R); winning runners keep riding
            hit_time_stop = (bars_held >= cfg.time_stop_bars) and (mfe_r < 0.5)

            if hit_trail or hit_time_stop:
                reason = (
                    f"Close-Trail (3xATR @ ${trail_sl:,.1f})"
                    if hit_trail
                    else f"48H Stagnant Time-Stop ({bars_held} bars, MFE={mfe_r:.2f}R)"
                )
                close_side = "sell" if side == "buy" else "buy"
                lots = int(state["size_lots"])
                cid = f"lm31_{tf}_x_{sig.bar_time}"
                if not self.dry_run:
                    pos = self.client.get_position(self.product_id)
                    net_size = int(pos.get("size", 0)) if pos else 0
                    same_dir = (side == "buy" and net_size > 0) or (side == "sell" and net_size < 0)
                    close_lots = min(lots, abs(net_size)) if same_dir else 0
                    if close_lots > 0:
                        self.client.place_reduce_only_market(self.product_id, close_side, close_lots, cid)
                    else:
                        logger.warning("[%s] Live position already flat/mismatched (net=%d); skipping exit order.", tf, net_size)
                    lots = close_lots
                self.notifier.send(
                    f"🏁 <b>[{tf.upper()}] EXIT ({reason})</b>\n"
                    f"Closed {side.upper()} {lots} lots @ ~${sig.close:,.1f} (Entry ${entry_px:,.1f})\n"
                    f"Mode: {'DRY_RUN' if self.dry_run else self.risk_mode.upper()}"
                )
                self.store.reset_sleeve_flat(tf, last_bar=sig.bar_time)
                return
            else:
                self.store.update_sleeve(
                    tf,
                    peak_fav=peak_fav,
                    trail_active=1 if trail_active else 0,
                    trail_sl=trail_sl,
                    bars_held=bars_held,
                    last_processed_bar=sig.bar_time,
                )
                logger.info(
                    "[%s] Holding %s %d lots | bar %d/%d | peak=%.1f | MFE=%.2fR | trail_active=%s (trail=%.1f)",
                    tf, side, state["size_lots"], bars_held, cfg.time_stop_bars, peak_fav, mfe_r, trail_active, trail_sl,
                )
                return

        # 3. If FLAT and signal fired -> place 0.15xATR Post-Only Limit + 2.0xATR Bracket Hard Stop
        if state["status"] == "FLAT" and sig.signal_side is not None:
            if killed:
                logger.warning("[%s] Signal %s suppressed by drawdown kill-switch.", tf, sig.signal_side)
                self.store.update_sleeve(tf, last_processed_bar=sig.bar_time)
                return

            # Prevent Delta single-account position netting if another active sleeve is open/pending on opposite side
            if len(self.active_sleeves) > 1:
                for other_tf in self.active_sleeves:
                    if other_tf == tf:
                        continue
                    other = self.store.get_sleeve(other_tf)
                    if other["status"] in ("OPEN", "PENDING") and other["side"] and other["side"] != sig.signal_side:
                        self.notifier.send(
                            f"⚠️ <b>[{tf.upper()}] Opposing {sig.signal_side.upper()} signal skipped</b>\n"
                            f"[{other_tf.upper()}] is {other['status']} {other['side'].upper()} — skipped to prevent Delta position netting."
                        )
                        self.store.update_sleeve(tf, last_processed_bar=sig.bar_time)
                        return

            risk_pct = self.risk_cfg["long_risk"] if sig.signal_side == "buy" else self.risk_cfg["short_risk"]
            lots = compute_lot_size(
                equity_usd=equity,
                risk_pct=risk_pct,
                entry_price=sig.limit_price,
                atr=sig.atr,
                hard_sl_atr=cfg.hard_sl_atr,
                contract_value_btc=self.contract_value,
                max_leverage=self.max_leverage,
            )
            if lots < 1:
                self.notifier.send(
                    f"⚠️ <b>[{tf.upper()}] Signal skipped (lots < 1)</b> | Equity=${equity:,.2f}, Risk={risk_pct*100:.3f}%"
                )
                self.store.update_sleeve(tf, last_processed_bar=sig.bar_time)
                return

            lim_str = round_to_tick(sig.limit_price, self.tick_size)
            sl_str = round_to_tick(sig.hard_sl, self.tick_size)
            cid = f"lm31_{tf}_e_{sig.bar_time}"

            order_id: Optional[int] = None
            if not self.dry_run:
                try:
                    order = self.client.place_post_only_entry(
                        product_id=self.product_id,
                        side=sig.signal_side,
                        size=lots,
                        limit_price=lim_str,
                        hard_sl_price=sl_str,
                        client_order_id=cid,
                    )
                    order_id = int(order["id"])
                except DeltaAPIError as exc:
                    err_l = str(exc).lower()
                    if any(k in err_l for k in ("post_only", "post only", "immediate", "would match", "cross")):
                        self.notifier.send(
                            f"ℹ️ <b>[{tf.upper()}] Post-Only Limit Rejected</b> @ ${lim_str} "
                            f"(price already crossed limit; signal skipped cleanly)."
                        )
                        self.store.update_sleeve(tf, last_processed_bar=sig.bar_time)
                        return
                    raise

            self.store.update_sleeve(
                tf,
                status="PENDING",
                side=sig.signal_side,
                size_lots=lots,
                entry_price=float(lim_str),
                atr_entry=sig.atr,
                hard_sl=float(sl_str),
                peak_fav=float(lim_str),
                trail_active=0,
                trail_sl=0.0,
                bars_held=0,
                entry_bar_time=0,
                pending_order_id=order_id,
                pending_bar_time=sig.bar_time,
                last_processed_bar=sig.bar_time,
            )
            self.notifier.send(
                f"🚀 <b>[{tf.upper()}] POST-ONLY LIMIT PLACED</b>\n"
                f"Side: {sig.signal_side.upper()} | Lots: {lots} | Limit: ${lim_str} | Hard SL: ${sl_str}\n"
                f"Z={sig.z_score:+.2f} | Vol={sig.vol_ratio:.2f}x | Equity=${equity:,.2f}\n"
                f"Mode: {'DRY_RUN' if self.dry_run else self.risk_mode.upper()}"
            )
            return

        self.store.update_sleeve(tf, last_processed_bar=sig.bar_time)

    def run_once(self, force: bool = False) -> None:
        for tf in self.active_sleeves:
            try:
                self.process_sleeve(tf, force=force)
            except Exception as exc:
                logger.exception("[%s] Error processing sleeve: %s", tf, exc)
                self.notifier.send(f"🚨 <b>[{tf.upper()}] Bot Error</b>\n<code>{exc}</code>")
        self.notifier.ping_healthcheck()

    def run_forever(self) -> None:
        self.notifier.send(
            f"🟢 <b>Liquidation Momentum v3.1 Started</b>\n"
            f"Symbol: {self.symbol} (4H + 6H) | Mode: {self.risk_mode.upper()} | DRY_RUN={self.dry_run}"
        )
        # Immediate startup check
        self.run_once(force=False)

        while True:
            now = datetime.now(timezone.utc)
            # Next 4H or 6H UTC boundary: hours divisible by 4 or 6 -> 0, 4, 6, 8, 12, 16, 18, 20
            valid_hours = [0, 4, 6, 8, 12, 16, 18, 20, 24]
            next_h = next(h for h in valid_hours if h > now.hour)
            if next_h == 24:
                target = now.replace(hour=0, minute=0, second=12, microsecond=0).timestamp() + 86400
            else:
                target = now.replace(hour=next_h, minute=0, second=12, microsecond=0).timestamp()

            sleep_s = max(5.0, target - time.time())
            wake_utc = datetime.fromtimestamp(target, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
            logger.info("Sleeping %.0fs until next bar close check (%s)", sleep_s, wake_utc)
            time.sleep(sleep_s)
            self.run_once(force=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="Liquidation Momentum v3.1 Delta India Bot")
    parser.add_argument("--once", action="store_true", help="Run one immediate check on 4H+6H and exit")
    parser.add_argument("--force", action="store_true", help="Force re-evaluation of latest closed bar")
    args = parser.parse_args()

    bot = LiqMomBot()
    if args.once:
        bot.run_once(force=args.force)
    else:
        bot.run_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        logger.info("Bot stopped by user.")
        sys.exit(0)
