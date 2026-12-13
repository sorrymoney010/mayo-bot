"""Binance Spot gateway — implements the shared ``BrokerGateway`` protocol.

Drop-in peer of ``kraken_gateway``: the engine, risk manager, dashboard and
audit log are broker-agnostic, so adding Binance is purely this module plus a
``build_gateway`` branch.  Market data uses Binance public REST (no key).  Order
submission is gated behind the same dry_run / paper_trading / allow_live_trading
flags and an explicit ``allow_order_submission`` constructor flag, exactly like
Kraken.

Symbol convention: our canonical ``"BTC/USD"`` maps to Binance ``"BTCUSDT"``
(Binance lists USD pairs as USDT).  ``resolve_symbol`` performs that mapping and
returns the same ``SymbolMeta`` shape the rest of the code expects.
"""

from __future__ import annotations

import hashlib
import hmac
import time
import urllib.parse
from pathlib import Path
from typing import Any

import pandas as pd
import requests

from .audit import AuditEvent, AuditLog
from .config import Settings
from .errors import BrokerError, SafetyLockError, StaleDataError
from .notify import notify
from .freshness import FreshnessVerdict
from .kraken_gateway import SymbolMeta
from .precision import SizedOrder as _SizedOrder
from decimal import Decimal

_BINANCE_DEFAULT_HOST = "https://api.binance.us"  # US-compliant; set BINANCE_HOST for .com
_KNOWN_HOSTS = {
    "binance.us": "https://api.binance.us",
    "binance.com": "https://api.binance.com",
    "binance": "https://api.binance.us",
}


def _host_for(settings: Settings) -> str:
    env_host = getattr(settings, "binance_host", "") or ""
    if env_host:
        return _KNOWN_HOSTS.get(env_host.lower(), env_host.rstrip("/"))
    return _BINANCE_DEFAULT_HOST


# Binance kline interval names. NOTE: 60m/240m are NOT valid ('1h'/'4h' are), which silently blocked
# every 1h/4h cycle until a live run caught it.
_INTERVALS = {1: "1m", 3: "3m", 5: "5m", 15: "15m", 30: "30m", 60: "1h", 120: "2h", 240: "4h",
              360: "6h", 480: "8h", 720: "12h", 1440: "1d"}


def binance_interval(minutes: int) -> str:
    try:
        return _INTERVALS[int(minutes)]
    except KeyError:
        raise BrokerError(f"unsupported Binance timeframe: {minutes} minutes "
                          f"(valid: {sorted(_INTERVALS)})") from None


def _decimals(q: Decimal) -> int:
    """Decimal places of a Binance step/tick size ('0.00100000' -> 3, '1.00000000' -> 0)."""
    exp = q.normalize().as_tuple().exponent
    return max(0, -int(exp))


class BinanceGateway:
    """Binance Spot adapter implementing the broker-agnostic protocol."""

    def __init__(
        self,
        settings: Settings,
        *,
        audit: AuditLog | None = None,
        session: Any | None = None,
        allow_order_submission: bool = False,
        sleep_fn: Any | None = None,
    ) -> None:
        self.settings = settings
        self.audit = audit or AuditLog(Path(settings.audit_log_path))
        self._session = session or requests.Session()
        self._host = _host_for(settings)
        self._key = settings.binance_api_key or ""
        self._secret = settings.binance_api_secret or ""
        self._allow_order_submission = bool(allow_order_submission)
        self._sleep_fn = sleep_fn or (lambda _s: None)
        self._ticker_cache: dict[str, dict] = {}
        self.last_binance_fill: dict | None = None   # real fill of the latest market order (qty, quote spent, fees)
        self._step: dict[str, Decimal] = {}
        self._tick: dict[str, Decimal] = {}

    # ── helpers ────────────────────────────────────────────
    def _public(self, path: str, params: dict | None = None) -> dict:
        url = f"{self._host}{path}"
        try:
            r = self._session.get(url, params=params or {}, timeout=self.settings.http_timeout_seconds)
            r.raise_for_status()
            return r.json()
        except requests.RequestException as exc:
            raise BrokerError(f"Binance public GET {path} failed: {exc}") from exc

    def _signed(self, path: str, params: dict | None = None, *, method: str = "GET") -> dict:
        if not (self._key and self._secret):
            raise SafetyLockError("Binance credentials not configured")
        params = dict(params or {})
        params["timestamp"] = int(time.time() * 1000)
        params["recvWindow"] = 5000
        q = urllib.parse.urlencode(params)
        sig = hmac.new(self._secret.encode(), q.encode(), hashlib.sha256).hexdigest()
        q += f"&signature={sig}"
        url = f"{self._host}{path}"
        headers = {"X-MBX-APIKEY": self._key}
        try:
            if method == "GET":
                r = self._session.get(url + "?" + q, headers=headers, timeout=self.settings.http_timeout_seconds)
            elif method == "DELETE":
                r = self._session.delete(url + "?" + q, headers=headers, timeout=self.settings.http_timeout_seconds)
            else:
                r = self._session.post(url, data=q, headers=headers, timeout=self.settings.http_timeout_seconds)
            data = r.json()
            if isinstance(data, dict) and data.get("code") is not None and data.get("code") != 0:
                raise BrokerError(f"Binance error {data.get('code')}: {data.get('msg')}")
            return data
        except requests.RequestException as exc:
            raise BrokerError(f"Binance signed {method} {path} failed: {exc}") from exc

    @property
    def _quote(self) -> str:
        q = (getattr(self.settings, "binance_quote", "USDT") or "USDT").upper()
        return q if q in ("USDT", "USD", "USDC") else "USDT"

    def _to_binance(self, symbol: str) -> str:
        """'BTC/USD' -> 'BTC' + the configured quote (BINANCE_QUOTE: USDT default, or USD / USDC)."""
        base, _, quote = symbol.partition("/")
        quote = self._quote if quote.upper() in ("USD", "USDT", "USDC") else quote.upper()
        return f"{base.upper()}{quote}"

    @staticmethod
    def _from_binance(symbol: str) -> str:
        if symbol.endswith("USDT") or symbol.endswith("USDC"):
            return f"{symbol[:-4]}/USD"
        if symbol.endswith("USD"):
            return f"{symbol[:-3]}/USD"
        return symbol

    # ── market data ────────────────────────────────────────
    def resolve_symbol(self, symbol: str | None = None) -> SymbolMeta:
        sym = symbol or self.settings.symbol
        pair = self._to_binance(sym)
        info = self._public("/api/v3/exchangeInfo", {"symbol": pair})
        if not info.get("symbols"):
            raise BrokerError(f"Binance has no symbol {pair}")
        s = info["symbols"][0]
        filt = {f["filterType"]: f for f in s.get("filters", [])}
        lot = filt.get("LOT_SIZE", {})
        price_f = filt.get("PRICE_FILTER", {})
        notional_f = filt.get("NOTIONAL", filt.get("MIN_NOTIONAL", {}))
        base = s["baseAsset"]
        quote = s["quoteAsset"]
        step = Decimal(str(lot.get("stepSize", "1")))
        tick = Decimal(str(price_f.get("tickSize", "0.01")))
        self._step[pair] = step
        self._tick[pair] = tick
        return SymbolMeta(
            key=pair,
            altname=pair,
            wsname=pair,
            base=base,
            quote=quote,
            lot_decimals=_decimals(step),
            pair_decimals=_decimals(tick),
            order_min=Decimal(str(lot.get("minQty", 0))),
            cost_min=Decimal(str(notional_f.get("minNotional", 0) or 0)),
            status="online",
        )

    def get_bars(self, *, validate: bool = True) -> pd.DataFrame:
        pair = self._to_binance(self.settings.symbol)
        interval = binance_interval(self.settings.timeframe_minutes)
        # Binance caps a single klines call; request enough lookback bars.
        limit = min(self.settings.lookback_bars, 1000)
        raw = self._public("/api/v3/klines", {"symbol": pair, "interval": interval, "limit": limit})
        rows = [
            {
                "time": int(r[0]) / 1000.0,
                "open": float(r[1]), "high": float(r[2]), "low": float(r[3]),
                "close": float(r[4]), "volume": float(r[5]),
            }
            for r in raw
        ]
        df = pd.DataFrame(rows)
        if df.empty:
            return df
        df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
        df = df.set_index("time").sort_index()
        if validate and hasattr(self, "check_freshness"):
            verdict = self.check_freshness(df)
            if not verdict.fresh:
                raise StaleDataError(verdict.reason)
        return df

    def get_ticker(self) -> dict:
        return self.get_ticker_for(self.settings.symbol)

    def get_ticker_for(self, symbol: str) -> dict:
        pair = self._to_binance(symbol)
        t = self._public("/api/v3/ticker/24hr", {"symbol": pair})
        return {
            "symbol": symbol,
            "last": float(t["lastPrice"]),
            "bid": float(t["bidPrice"]),
            "ask": float(t["askPrice"]),
            "volume": float(t.get("quoteVolume", 0)),
        }

    def check_freshness(self, bars: pd.DataFrame | None = None) -> FreshnessVerdict:
        if bars is None or len(bars) == 0:
            return FreshnessVerdict(fresh=False, reason="no bars",
                                    bar_age_minutes=1e9,
                                    max_age_minutes=self.settings.timeframe_minutes * 3)
        last = bars.index[-1]
        if hasattr(last, "tzinfo") and last.tzinfo is None:
            last = last.tz_localize("UTC")
        age = (pd.Timestamp.now("UTC") - last).total_seconds() / 60.0
        max_age = self.settings.timeframe_minutes * self.settings.max_bar_age_multiple
        return FreshnessVerdict(fresh=age <= max_age, reason=f"bar age {age:.1f}m",
                                bar_age_minutes=age, max_age_minutes=max_age)

    def market_quality(self) -> dict:
        t = self.get_ticker_for(self.settings.symbol)
        return {
            "bid": t["bid"], "ask": t["ask"],
            "recent_dollar_volume": t["volume"],
        }

    # ── account / positions ────────────────────────────────
    def account_equity(self) -> float:
        if not (self._key and self._secret):
            # No key → report the configured paper budget so sizing still works.
            return float(self.settings.strategy_equity_usd)
        bal = self._signed("/api/v3/account")
        usdt = 0.0
        for b in bal.get("balances", []):
            if b["asset"] in ("USDT", "USDC", "USD"):
                usdt += float(b["free"]) + float(b["locked"])
        # Add market value of held spot assets.
        prices = self._public("/api/v3/ticker/price")
        price_map = {p["symbol"]: float(p["price"]) for p in prices}
        for b in bal.get("balances", []):
            asset, free, locked = b["asset"], float(b["free"]), float(b["locked"])
            qty = free + locked
            if qty <= 0 or asset in ("USDT", "USDC", "USD"):
                continue
            pair = f"{asset}{self._quote}"
            if pair in price_map:
                usdt += qty * price_map[pair]
        return round(usdt, 2)

    _FEE_ASSETS = {"BNB"}
    _DUST_USD = 1.0

    def _average_entry(self, pair: str, qty: float) -> float:
        """Weighted average cost of the most recent buys that make up ``qty``."""
        try:
            trades = self._signed("/api/v3/myTrades", {"symbol": pair, "limit": 500})
        except BrokerError:
            return 0.0
        need, cost = qty, 0.0
        for t in sorted(trades, key=lambda x: x["time"], reverse=True):
            q = float(t["qty"])
            if t.get("isBuyer"):
                take = min(q, need)
                cost += take * float(t["price"])
                need -= take
            else:
                need += q  # a later sell means older buys are not part of the open position
            if need <= 1e-12:
                break
        filled = qty - max(need, 0.0)
        return round(cost / filled, 8) if filled > 0 else 0.0

    def positions(self) -> list[dict]:
        if not (self._key and self._secret):
            return []
        bal = self._signed("/api/v3/account")
        prices = self._public("/api/v3/ticker/price")
        price_map = {p["symbol"]: float(p["price"]) for p in prices}
        out = []
        for b in bal.get("balances", []):
            asset, free, locked = b["asset"], float(b["free"]), float(b["locked"])
            qty = free + locked
            if qty <= 0 or asset in ("USDT", "USDC", "USD") or asset in self._FEE_ASSETS:
                continue
            pair = f"{asset}{self._quote}"
            price = price_map.get(pair, 0.0)
            value = qty * price
            if value < self._DUST_USD:
                continue  # dust never counts as an open position
            out.append({
                "symbol": self._from_binance(pair),
                "quantity": qty,
                "market_value": round(value, 2),
                "average_entry": self._average_entry(pair, qty),
            })
        return out

    def has_position(self) -> bool:
        return len(self.positions()) > 0

    def orders(self) -> list[dict]:
        if not (self._key and self._secret):
            return []
        pair = self._to_binance(self.settings.symbol)
        o = self._signed("/api/v3/openOrders", {"symbol": pair})
        return [{
            "order_id": str(x["orderId"]),
            "symbol": self._from_binance(x["symbol"]),
            "side": x["side"].lower(),
            "status": x["status"].lower(),
            "client_order_id": x.get("clientOrderId", ""),
        } for x in o]

    def find_order_by_userref(self, userref: int) -> dict | None:
        """Match our ``dublin-<userref>`` newClientOrderId among open orders."""
        cid = f"dublin-{userref}"
        for o in self.orders():
            if o.get("client_order_id") == cid:
                return o
        return None

    # ── sizing / execution ─────────────────────────────────
    def size_buy(self, notional_usd: float, price: float | None = None) -> _SizedOrder:
        meta = self.resolve_symbol()
        last = Decimal(str(price or self.get_ticker_for(self.settings.symbol)["last"]))
        if last <= 0:
            raise BrokerError("invalid price for sizing")
        raw_vol = Decimal(str(notional_usd)) / last
        step = self._step.get(meta.key) or meta.order_min or Decimal("1e-8")
        vol = (raw_vol // step) * step
        if vol < meta.order_min:
            raise BrokerError("notional too small for minimum lot")
        if vol <= Decimal("0"):
            raise BrokerError("notional too small for minimum lot")
        return _SizedOrder(
            pair=meta.key,
            volume=vol,
            price=last,
            notional=Decimal(str(notional_usd)),
        )

    def buy_notional(self, notional_usd: float, *, userref: int | None = None,
                     leverage: float | None = None, signal_price: float | None = None) -> str:
        if not self.order_submission_enabled:
            self.audit.record(AuditEvent.ORDER_INTENT, {
                "broker": "binance", "side": "buy", "notional_usd": notional_usd,
                "userref": userref,
            })
            return f"binance-dry-buy-{userref}"
        # Validate the notional is sizeable on this pair (raises on below-min).
        self.size_buy(notional_usd)
        pair = self._to_binance(self.settings.symbol)
        params = {
            "symbol": pair, "side": "BUY", "type": "MARKET",
            "quoteOrderQty": f"{notional_usd:.2f}",
            "newClientOrderId": f"dublin-{userref}" if userref else None,
        }
        params = {k: v for k, v in params.items() if v is not None}
        try:
            resp = self._signed("/api/v3/order", params, method="POST")
            self.audit.record(AuditEvent.ORDER_SUBMITTED, {"broker": "binance", "order_id": resp.get("orderId"), "side": "buy"})
        except BrokerError as exc:
            self.audit.record(AuditEvent.ORDER_REJECTED, {"broker": "binance", "error": str(exc)}, severity="error")
            raise
        executed = Decimal(str(resp.get("executedQty", "0") or "0"))
        quote = Decimal(str(resp.get("cummulativeQuoteQty", "0") or "0"))
        self.last_binance_fill = self._summarize_fill(pair, "BUY", resp)
        notify(self.settings, "Bot BUY", f"Bought {pair}: ~${float(quote):.2f} ({float(executed):.6f}). Placing stop/take-profit.")
        if getattr(self.settings, "binance_exchange_stop", True) and executed > 0 and quote > 0:
            self._protect_or_flatten(pair, executed, quote / executed)
        return str(resp.get("orderId"))

    def _summarize_fill(self, pair: str, side: str, resp: dict) -> dict:
        """Real executed quantity / quote amount / fees of a market order response."""
        base = self.resolve_symbol().base
        fee_base = fee_quote = 0.0
        for f in (resp.get("fills") or []):
            c = float(f.get("commission", 0) or 0)
            if f.get("commissionAsset") == base:
                fee_base += c
            elif f.get("commissionAsset") in ("USDT", "USD", "USDC"):
                fee_quote += c
        return {"order_id": str(resp.get("orderId")), "pair": pair, "side": side,
                "qty": float(resp.get("executedQty", 0) or 0), "quote": float(resp.get("cummulativeQuoteQty", 0) or 0),
                "fee_base": fee_base, "fee_quote": fee_quote}

    # ── exchange-resident protection (OCO: take-profit + stop-loss) ──────────
    _OCO_PREFIX = "dublin-oco-"

    def _filters(self, pair: str) -> tuple[Decimal, Decimal, Decimal]:
        if pair not in self._step or pair not in self._tick:
            self.resolve_symbol()
        meta_min = Decimal("0")
        try:
            meta_min = self.resolve_symbol().order_min
        except BrokerError:
            pass
        return self._step[pair], self._tick[pair], meta_min

    @staticmethod
    def _floor_to(value: Decimal, step: Decimal) -> Decimal:
        return (value // step) * step

    @staticmethod
    def _fmt(value: Decimal, step: Decimal) -> str:
        return format(value.quantize(Decimal(1).scaleb(-_decimals(step))), "f")

    def _free(self, asset: str) -> Decimal:
        acct = self._signed("/api/v3/account")
        for b in acct.get("balances", []):
            if b["asset"] == asset:
                return Decimal(str(b["free"]))
        return Decimal("0")

    def _protect_or_flatten(self, pair: str, executed: Decimal, avg_price: Decimal) -> None:
        """Place a take-profit/stop-loss OCO for the position just bought.

        Invariant: after a live entry the bot either holds a position WITH a resting stop, or is
        flat. If the stop cannot be placed the entry is sold straight back.
        """
        step, tick, min_qty = self._filters(pair)
        base = self.resolve_symbol().base
        qty = min(self._floor_to(executed, step), self._floor_to(self._free(base), step))
        if qty <= 0 or qty < min_qty:
            self.audit.record(AuditEvent.ORDER_REJECTED, {"broker": "binance", "stage": "protect",
                              "error": f"filled quantity {qty} below minimum {min_qty}; nothing to protect"},
                              severity="warning")
            return
        sl = Decimal(str(self.settings.stop_loss_pct))
        tp = Decimal(str(self.settings.take_profit_pct))
        stop = self._floor_to(avg_price * (1 - sl), tick)
        stop_limit = self._floor_to(stop * Decimal("0.998"), tick)
        take = self._floor_to(avg_price * (1 + tp), tick)
        params = {
            "symbol": pair, "side": "SELL", "quantity": self._fmt(qty, step),
            "price": self._fmt(take, tick), "stopPrice": self._fmt(stop, tick),
            "stopLimitPrice": self._fmt(stop_limit, tick), "stopLimitTimeInForce": "GTC",
            "listClientOrderId": f"{self._OCO_PREFIX}{int(time.time())}",
        }
        try:
            resp = self._signed("/api/v3/order/oco", params, method="POST")
            self.audit.record(AuditEvent.ORDER_SUBMITTED, {
                "broker": "binance", "side": "sell", "kind": "oco_protection",
                "order_list_id": resp.get("orderListId") if isinstance(resp, dict) else None, **params})
            notify(self.settings, "Bot protected", f"{pair}: stop {params['stopPrice']} / take-profit {params['price']} resting for {params['quantity']}.")
            return
        except BrokerError as exc:
            self.audit.record(AuditEvent.ORDER_REJECTED, {"broker": "binance", "stage": "protect",
                              "error": str(exc)}, severity="error")
            protect_err = exc
        # Could not protect: flatten rather than hold an unprotected position.
        try:
            self._signed("/api/v3/order", {"symbol": pair, "side": "SELL", "type": "MARKET",
                                           "quantity": self._fmt(qty, step)}, method="POST")
        except BrokerError as exc2:
            self.audit.record(AuditEvent.ORDER_REJECTED, {"broker": "binance", "stage": "flatten",
                              "error": str(exc2)}, severity="critical")
            notify(self.settings, "BOT CRITICAL", f"{pair} is UNPROTECTED and could not be sold. Open Binance.US and sell it now.", urgent=True)
            raise BrokerError(
                f"CRITICAL: position is UNPROTECTED and could not be flattened ({protect_err}; {exc2}). "
                "Sell it manually on Binance.us now.") from exc2
        notify(self.settings, "Bot alert", f"{pair}: stop could not be placed; the entry was sold straight back.", urgent=True)
        raise BrokerError(f"protective stop could not be placed ({protect_err}); entry flattened")

    def _cancel_protection(self, pair: str) -> int:
        """Cancel our resting OCO lists for ``pair`` (lets the position be sold)."""
        lists = self._signed("/api/v3/openOrderList")
        n = 0
        for lst in lists if isinstance(lists, list) else []:
            if lst.get("symbol") == pair and str(lst.get("listClientOrderId", "")).startswith(self._OCO_PREFIX):
                self._signed("/api/v3/orderList", {"symbol": pair, "orderListId": lst["orderListId"]},
                             method="DELETE")
                self.audit.record(AuditEvent.ORDER_CANCELLED, {"broker": "binance",
                                  "order_list_id": lst["orderListId"]})
                n += 1
        return n

    def close_position(self, *, userref: int | None = None, quantity: float | None = None,
                       signal_price: float | None = None) -> str:
        pair = self._to_binance(self.settings.symbol)
        if not self.order_submission_enabled:
            self.audit.record(AuditEvent.ORDER_INTENT, {"broker": "binance", "side": "sell", "userref": userref})
            return f"binance-dry-sell-{userref}"
        step, _tick, min_qty = self._filters(pair)
        base = self.resolve_symbol().base
        self._cancel_protection(pair)          # frees the locked quantity; errors propagate (stay protected)
        free = self._floor_to(self._free(base), step)
        qty = free if quantity is None else min(self._floor_to(Decimal(str(quantity)), step), free)
        if qty <= 0 or qty < min_qty:
            return "binance-no-position"       # already closed (e.g. the stop/take-profit filled)
        params = {"symbol": pair, "side": "SELL", "type": "MARKET", "quantity": self._fmt(qty, step)}
        try:
            resp = self._signed("/api/v3/order", params, method="POST")
            self.audit.record(AuditEvent.ORDER_SUBMITTED, {"broker": "binance", "order_id": resp.get("orderId"), "side": "sell"})
            self.last_binance_fill = self._summarize_fill(pair, "SELL", resp)
            notify(self.settings, "Bot SELL", f"Sold {params['quantity']} {pair} at market.")
            return str(resp.get("orderId"))
        except BrokerError as exc:
            self.audit.record(AuditEvent.ORDER_REJECTED, {"broker": "binance", "error": str(exc)}, severity="error")
            raise

    def add_order(self, params: dict, *, signal_price: float | None = None) -> str:
        """Raw advanced order (limit / bracket). Mirrors KrakenGateway.add_order.

        The engine builds Kraken-format AddOrder params (``pair``/``ordertype``/``volume``).
        Binance has no equivalent bracket block, so live submission of those is refused
        loudly instead of sending a malformed order. Use USE_BRACKET=false + ORDER_TYPE=market.
        """
        if not self.order_submission_enabled:
            self.audit.record(AuditEvent.ORDER_INTENT, {"broker": "binance", **params})
            return "binance-dry-" + str(params.get("type", "order"))
        if "ordertype" in params or "pair" in params:
            raise BrokerError(
                "Kraken-format bracket/limit order is not supported on Binance; "
                "set USE_BRACKET=false and ORDER_TYPE=market")
        payload = {"symbol": self._to_binance(self.settings.symbol)}
        payload.update(params)
        try:
            resp = self._signed("/api/v3/order", payload, method="POST")
            self.audit.record(AuditEvent.ORDER_SUBMITTED, {"broker": "binance", "order_id": resp.get("orderId")})
            return str(resp.get("orderId"))
        except BrokerError as exc:
            self.audit.record(AuditEvent.ORDER_REJECTED, {"broker": "binance", "error": str(exc)}, severity="error")
            raise

    def cancel_order(self, txid: str) -> bool:
        if not self.order_submission_enabled:
            return True
        pair = self._to_binance(self.settings.symbol)
        try:
            self._signed("/api/v3/order", {"symbol": pair, "orderId": txid}, method="DELETE")
            self.audit.record(AuditEvent.ORDER_CANCELLED, {"broker": "binance", "order_id": txid})
            return True
        except BrokerError:
            return False

    def cancel_attached(self, userref: int) -> int:
        """Cancel any open order tagged with our client id ``dublin-<userref>``.

        Binance has no bracket/OCA; attached SL/TP are independent orders keyed
        by ``newClientOrderId``.  We cancel by client-order-id mapping.
        """
        if not self.order_submission_enabled:
            return 0
        pair = self._to_binance(self.settings.symbol)
        client_id = f"dublin-{userref}"
        try:
            orders = self._signed("/api/v3/openOrders", {"symbol": pair})
            cancelled = self._cancel_protection(pair)
            for o in orders:
                if o.get("clientOrderId") == client_id:
                    self.cancel_order(str(o["orderId"]))
                    cancelled += 1
            return cancelled
        except BrokerError:
            return 0

    def cancel_orders(self, order_ids: list[str]) -> bool:
        """Cancel exactly the given orders; True only if none of them still rest on the book."""
        expected = {str(o) for o in order_ids if str(o)}
        if not expected:
            return False
        if not self.order_submission_enabled:
            return True
        for oid in expected:
            self.cancel_order(oid)
        try:
            still = {str(o["order_id"]) for o in self.orders()}
        except BrokerError:
            return False
        return not (expected & still)

    def balances(self) -> dict[str, float]:
        """Asset -> free+locked quantity (empty without credentials)."""
        if not (self._key and self._secret):
            return {}
        acct = self._signed("/api/v3/account")
        return {b["asset"]: float(b["free"]) + float(b["locked"]) for b in acct.get("balances", [])
                if float(b["free"]) + float(b["locked"]) > 0}

    def margin_positions(self) -> list[dict]:
        """Spot adapter: no margin positions. Returns empty (feature-detected)."""
        return []

    # ── health ─────────────────────────────────────────────
    def health(self, *, include_freshness: bool = True) -> dict:
        try:
            t0 = time.time()
            self._public("/api/v3/ping")
            latency = (time.time() - t0) * 1000
            return {"broker": "binance", "reachable": True, "error": None,
                    "latency_ms": round(latency, 1)}
        except BrokerError as exc:
            return {"broker": "binance", "reachable": False, "error": str(exc)}

    @property
    def order_submission_enabled(self) -> bool:
        s = self.settings
        return self._allow_order_submission and s.allow_live_trading and not s.paper_trading and not s.dry_run
