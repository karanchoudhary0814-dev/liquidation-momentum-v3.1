"""
Delta Exchange India REST API v2 Client
Production-grade HMAC-SHA256 authenticated client for BTCUSD perpetuals.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

import requests

logger = logging.getLogger("liq_mom_v31.delta")


class DeltaAPIError(RuntimeError):
    """Raised when Delta Exchange India returns a non-success response."""


class DeltaIndiaClient:
    def __init__(
        self,
        api_key: str,
        api_secret: str,
        base_url: str = "https://api.india.delta.exchange",
        timeout: int = 15,
    ) -> None:
        self.api_key = api_key.strip()
        self.api_secret = api_secret.strip()
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "liq-mom-v31-bot/1.0",
            }
        )

    def _sign(
        self, method: str, path: str, query_string: str = "", payload: str = ""
    ) -> tuple[str, str]:
        timestamp = str(int(time.time()))
        signature_data = f"{method.upper()}{timestamp}{path}{query_string}{payload}"
        sig = hmac.new(
            self.api_secret.encode("utf-8"),
            signature_data.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        return sig, timestamp

    def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        body: Optional[Dict[str, Any]] = None,
        auth: bool = False,
        retries: int = 3,
    ) -> Any:
        method = method.upper()
        query_string = f"?{urlencode(params)}" if params else ""
        payload = json.dumps(body, separators=(",", ":")) if body is not None else ""
        url = f"{self.base_url}{path}{query_string}"

        last_err: Optional[Exception] = None
        for attempt in range(1, retries + 1):
            headers: Dict[str, str] = {}
            if auth:
                if not self.api_key or not self.api_secret:
                    raise DeltaAPIError("DELTA_API_KEY and DELTA_API_SECRET are required.")
                sig, ts = self._sign(method, path, query_string, payload)
                headers["api-key"] = self.api_key
                headers["timestamp"] = ts
                headers["signature"] = sig

            try:
                resp = self.session.request(
                    method=method,
                    url=url,
                    data=payload if payload else None,
                    headers=headers,
                    timeout=self.timeout,
                )
                data = resp.json()
                if resp.status_code == 429:
                    wait_s = min(2 ** attempt, 10)
                    logger.warning("Delta 429 rate limit on %s; retrying in %ss", path, wait_s)
                    time.sleep(wait_s)
                    continue
                if not resp.ok or not data.get("success", False):
                    err = data.get("error", data)
                    raise DeltaAPIError(f"{method} {path} failed ({resp.status_code}): {err}")
                return data.get("result")
            except (requests.RequestException, ValueError) as exc:
                last_err = exc
                if attempt < retries:
                    wait_s = min(2 ** attempt, 8)
                    logger.warning("Network error on %s (%s); retry %d/%d", path, exc, attempt, retries)
                    time.sleep(wait_s)
                else:
                    raise DeltaAPIError(f"{method} {path} network error: {exc}") from exc

        raise DeltaAPIError(f"{method} {path} failed after {retries} retries: {last_err}")

    # --- Public Market Data ---
    def get_product(self, symbol: str = "BTCUSD") -> Dict[str, Any]:
        return self._request("GET", f"/v2/products/{symbol}", auth=False)

    def get_ticker(self, symbol: str = "BTCUSD") -> Dict[str, Any]:
        return self._request("GET", f"/v2/tickers/{symbol}", auth=False)

    def get_candles(
        self, symbol: str, resolution: str, start_ts: int, end_ts: int
    ) -> List[Dict[str, Any]]:
        """Fetch historical OHLCV candles. Resolution supports '4h', '6h', '1h', etc."""
        params = {
            "resolution": resolution,
            "symbol": symbol,
            "start": int(start_ts),
            "end": int(end_ts),
        }
        return self._request("GET", "/v2/history/candles", params=params, auth=False) or []

    # --- Authenticated Account & Execution ---
    def get_wallet_balances(self) -> List[Dict[str, Any]]:
        return self._request("GET", "/v2/wallet/balances", auth=True) or []

    def get_equity_usd(self) -> float:
        """Return total available/wallet equity in USD (Delta India settles in USD/USDT)."""
        balances = self.get_wallet_balances()
        for preferred in ("USD", "USDT"):
            for b in balances:
                if str(b.get("asset_symbol", "")).upper() == preferred:
                    # Use balance (equity incl. margin) if present, else available_balance
                    val = b.get("balance") or b.get("available_balance") or 0
                    return float(val)
        raise DeltaAPIError(f"No USD/USDT wallet found in balances: {[b.get('asset_symbol') for b in balances]}")

    def set_leverage(self, product_id: int, leverage: int) -> Dict[str, Any]:
        return self._request(
            "POST",
            f"/v2/products/{product_id}/orders/leverage",
            body={"leverage": str(int(leverage))},
            auth=True,
        )

    def get_position(self, product_id: int) -> Optional[Dict[str, Any]]:
        res = self._request("GET", "/v2/positions", params={"product_id": product_id}, auth=True)
        if isinstance(res, dict) and int(res.get("size", 0)) != 0:
            return res
        return None

    def get_open_orders(self, product_id: int) -> List[Dict[str, Any]]:
        return (
            self._request(
                "GET",
                "/v2/orders",
                params={"product_id": product_id, "state": "open"},
                auth=True,
            )
            or []
        )

    def get_order(self, order_id: int) -> Dict[str, Any]:
        return self._request("GET", f"/v2/orders/{order_id}", auth=True)

    def place_post_only_entry(
        self,
        product_id: int,
        side: str,
        size: int,
        limit_price: str,
        hard_sl_price: str,
        client_order_id: str,
    ) -> Dict[str, Any]:
        """Place a Post-Only Limit entry with a native exchange-side bracket hard stop."""
        body = {
            "product_id": int(product_id),
            "size": int(size),
            "side": side.lower(),
            "order_type": "limit_order",
            "limit_price": str(limit_price),
            "post_only": True,
            "reduce_only": False,
            "time_in_force": "gtc",
            "bracket_stop_loss_price": str(hard_sl_price),
            "bracket_stop_trigger_method": "mark_price",
            "client_order_id": client_order_id[:32],
        }
        return self._request("POST", "/v2/orders", body=body, auth=True)

    def place_reduce_only_market(
        self,
        product_id: int,
        side: str,
        size: int,
        client_order_id: str,
    ) -> Dict[str, Any]:
        """Close a specific sleeve's lot count with a reduce-only market order."""
        body = {
            "product_id": int(product_id),
            "size": int(size),
            "side": side.lower(),
            "order_type": "market_order",
            "reduce_only": True,
            "client_order_id": client_order_id[:32],
        }
        return self._request("POST", "/v2/orders", body=body, auth=True)

    def cancel_order(self, order_id: int, product_id: int) -> Dict[str, Any]:
        body = {"id": int(order_id), "product_id": int(product_id)}
        return self._request("DELETE", "/v2/orders", body=body, auth=True)
