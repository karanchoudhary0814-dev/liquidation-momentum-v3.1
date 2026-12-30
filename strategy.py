"""
Liquidation Momentum v3.1 — Pure BTC (4H + 6H) Signal Engine
Exact parity with audited Colab v3.1 & VectorBT IS/OOS sweep.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd


@dataclass(frozen=True)
class SleeveConfig:
    tf: str              # "4h" or "6h"
    tf_hours: int        # 4 or 6
    ret_len: int         # 24 // tf_hours -> 6 (4H), 4 (6H)
    time_stop_bars: int  # 48 // tf_hours -> 12 (4H), 8 (6H)
    z_thresh: float = 2.0
    vol_mult: float = 1.5
    rho_min: float = -0.05
    ema_len: int = 200
    max_ema_dist: float = 0.15
    max_atr_pct: float = 0.030
    limit_pullback_atr: float = 0.15
    hard_sl_atr: float = 2.0
    trail_atr: float = 3.0


SLEEVES: Dict[str, SleeveConfig] = {
    "4h": SleeveConfig(tf="4h", tf_hours=4, ret_len=6, time_stop_bars=12),
    "6h": SleeveConfig(tf="6h", tf_hours=6, ret_len=4, time_stop_bars=8),
}

RISK_PROFILES: Dict[str, Dict[str, float]] = {
    # 20% Micro-Live: validate maker fills & exchange behavior first
    "micro_live": {
        "long_risk": 0.0015,     # 0.15% per sleeve
        "short_risk": 0.00105,   # 0.105% per sleeve
        "kill_dd_pct": 0.025,    # -2.5% hard kill-switch
    },
    # Full Half-Risk (~8.7% DD target, 1.31 Sharpe realistic)
    "half_risk": {
        "long_risk": 0.0075,     # 0.75% per sleeve
        "short_risk": 0.00525,   # 0.525% per sleeve
        "kill_dd_pct": 0.10,     # -10.0% hard kill-switch
    },
}


@dataclass
class BarSignal:
    bar_time: int            # Unix seconds of the CLOSED bar open_time
    close: float
    high: float
    low: float
    atr: float
    atr_pct: float
    z_score: float
    rho1: float
    vol_ratio: float
    ema200: float
    signal_side: Optional[str]  # "buy", "sell", or None
    limit_price: Optional[float]
    hard_sl: Optional[float]


def round_to_tick(price: float, tick_size: float) -> str:
    d_price = Decimal(str(price))
    d_tick = Decimal(str(tick_size))
    rounded = (d_price / d_tick).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * d_tick
    # Strip trailing zeros cleanly while keeping decimal precision of tick_size
    return format(rounded.normalize(), "f")


def candles_to_df(candles: List[Dict[str, Any]], tf_hours: int, now_ts: int) -> pd.DataFrame:
    """
    Convert Delta /v2/history/candles response to sorted DataFrame of CLOSED bars only.
    Drops any currently forming bar where (bar_time + tf_hours*3600) > now_ts.
    """
    if not candles:
        return pd.DataFrame()
    df = pd.DataFrame(candles)
    for col in ("time", "open", "high", "low", "close", "volume"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["time", "open", "high", "low", "close", "volume"])
    df = df.drop_duplicates(subset=["time"]).sort_values("time").reset_index(drop=True)
    # Keep strictly closed candles (allow 5-second clock skew tolerance)
    bar_sec = tf_hours * 3600
    df = df[df["time"] + bar_sec <= now_ts + 5].reset_index(drop=True)
    return df


def evaluate_latest_closed_bar(df: pd.DataFrame, cfg: SleeveConfig) -> BarSignal:
    """Compute exact Liquidation Momentum v3.1 indicators on the latest CLOSED bar."""
    if len(df) < 220:
        raise ValueError(f"Need >= 220 closed {cfg.tf} bars for EMA200 warmup; got {len(df)}")

    close = df["close"].astype(np.float64)
    high = df["high"].astype(np.float64)
    low = df["low"].astype(np.float64)
    vol = df["volume"].astype(np.float64)

    prev_c = close.shift(1)
    tr = pd.concat(
        [high - low, (high - prev_c).abs(), (low - prev_c).abs()], axis=1
    ).max(axis=1)
    atr14 = tr.ewm(alpha=1.0 / 14.0, adjust=False).mean()
    atr_pct = atr14 / close

    vol_sma = vol.rolling(20).mean()
    ema200 = close.ewm(span=cfg.ema_len, adjust=False).mean()

    ret1 = close.pct_change().fillna(0.0)
    rho1 = ret1.rolling(60).apply(lambda x: x.autocorr(lag=1), raw=False)

    ret_l = close.pct_change(cfg.ret_len)
    z_score = (ret_l - ret_l.rolling(60).mean()) / ret_l.rolling(60).std(ddof=0).replace(0, np.nan)

    last = len(df) - 1
    c = float(close.iloc[last])
    h = float(high.iloc[last])
    lo = float(low.iloc[last])
    a = float(atr14.iloc[last])
    ap = float(atr_pct.iloc[last])
    z = float(z_score.iloc[last]) if pd.notna(z_score.iloc[last]) else 0.0
    r1 = float(rho1.iloc[last]) if pd.notna(rho1.iloc[last]) else -1.0
    vsma = float(vol_sma.iloc[last]) if pd.notna(vol_sma.iloc[last]) and vol_sma.iloc[last] > 0 else np.nan
    vratio = float(vol.iloc[last] / vsma) if pd.notna(vsma) else 0.0
    e200 = float(ema200.iloc[last])
    ema_dist = abs(c - e200) / e200 if e200 > 0 else 1.0

    base_ok = (
        (vratio >= cfg.vol_mult)
        and (r1 >= cfg.rho_min)
        and (ema_dist <= cfg.max_ema_dist)
        and (ap <= cfg.max_atr_pct)
    )

    side: Optional[str] = None
    limit_px: Optional[float] = None
    hard_sl: Optional[float] = None

    if base_ok and z >= cfg.z_thresh and c > e200:
        side = "buy"
        limit_px = c - cfg.limit_pullback_atr * a
        hard_sl = limit_px - cfg.hard_sl_atr * a
    elif base_ok and z <= -cfg.z_thresh and c < e200:
        side = "sell"
        limit_px = c + cfg.limit_pullback_atr * a
        hard_sl = limit_px + cfg.hard_sl_atr * a

    return BarSignal(
        bar_time=int(df["time"].iloc[last]),
        close=c,
        high=h,
        low=lo,
        atr=a,
        atr_pct=ap,
        z_score=z,
        rho1=r1,
        vol_ratio=vratio,
        ema200=e200,
        signal_side=side,
        limit_price=limit_px,
        hard_sl=hard_sl,
    )


def compute_lot_size(
    equity_usd: float,
    risk_pct: float,
    entry_price: float,
    atr: float,
    hard_sl_atr: float,
    contract_value_btc: float,
    max_leverage: float,
    max_sleeve_notional_share: float = 0.5,
) -> int:
    """
    Size whole-number Delta BTCUSD contracts (1 lot = 0.001 BTC).
    Caps each sleeve's notional at (equity * max_leverage * max_sleeve_notional_share)
    so combined 4H + 6H exposure never exceeds max_leverage.
    """
    stop_dist = hard_sl_atr * atr
    if equity_usd <= 0 or entry_price <= 0 or stop_dist <= 0 or contract_value_btc <= 0:
        return 0
    risk_usd = equity_usd * risk_pct
    risk_per_lot = stop_dist * contract_value_btc
    lots_by_risk = int(risk_usd // risk_per_lot)

    max_notional = equity_usd * max_leverage * max_sleeve_notional_share
    lot_notional = entry_price * contract_value_btc
    lots_by_lev = int(max_notional // lot_notional)

    return max(0, min(lots_by_risk, lots_by_lev))
