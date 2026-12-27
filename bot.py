"""Tidegauge Perp Desk — live paper perps bot for predicted-perps-week-01.

Why this shape: the race is scored by annualized MPPM at gamma = 10 over
eight UTC calendar-day splits. At that risk aversion the variance penalty
dominates, a single liquidation scores the -100 floor, and a paid place
needs MPPM > 0 — so the desk trades like a tide gauge, not a speedboat:
it reads the level slowly and only ever moves in small, measured slices.

Strategy (long/flat, BTC/ETH/SOL perpetuals only):
  * Signal: fast/slow EMA spread on Hyperliquid mid prices, sampled each
    cycle and kept in a rolling window. A symbol is "rising tide" only
    when the spread clears a volatility-scaled deadband, so chop and
    one-tick noise never trigger an order.
  * Sizing: every order is at most 1.5% of equity notional, and gross
    exposure per symbol is capped at 4.5% of equity (three slices), so
    even a violent adverse day moves equity by a fraction of a percent.
    Leverage stays effectively far below 1x of equity.
  * Exits: a position is flattened when its tide turns (spread below the
    negative deadband), when its unrealized loss passes 0.35% of equity
    (tight stop), or when the day's equity drawdown from the UTC day
    open passes 0.5% (daily loss cap: flatten everything, sit out the
    rest of the UTC day so one bad split cannot poison the MPPM sum).
  * Tagging: every race order carries client_order_id mf1.<commit8>.<n>;
    the counter is seeded by the operator wrapper from state kept outside
    the repo, monotonically increasing across restarts, satisfying the
    >=80% tagged-orders gate by design. This program writes no files.
  * Purity: only <BASE>-PERP.HYPERLIQUID symbols with asset_class
    "crypto" are ever sent; the sole spot order is the far-below-touch
    BTC-USD bind order, which never fills.

The bot runs on the entrant's own machine. Credentials come from the
environment (CT_API_KEY) or a mode-600 JSON file named by
PREDICTED_CREDS_FILE; nothing secret is read from or written to the repo.
Paper trading only: predicted.gg balances are simulated, and this code
contains no deposit, withdrawal, or paid-bet path.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
SYMBOLS = ["BTC-PERP.HYPERLIQUID", "ETH-PERP.HYPERLIQUID", "SOL-PERP.HYPERLIQUID"]
SLICE_FRAC = 0.015          # max notional per order, fraction of equity
SYMBOL_CAP_FRAC = 0.045     # max gross per symbol, fraction of equity
STOP_FRAC = 0.0035          # flatten a symbol past this unrealized loss
DAY_LOSS_CAP = 0.005        # flatten all + halt past this daily drawdown
MIN_ORDER_USD = 5.0


def http_json(url, method="GET", payload=None, key=None):
    """curl transport (predicted.gg drops some Python TLS clients)."""
    args = ["curl", "-sS", "-m", "30", "-X", method, "-w", "\n%{http_code}",
            "-H", "Accept: application/json", "-H", "User-Agent: tidegauge-perp-desk/1.0"]
    if key:
        args += ["-H", f"Authorization: Bearer {key}"]
    if payload is not None:
        args += ["-H", "Content-Type: application/json", "-d", json.dumps(payload)]
    args.append(url)
    out = subprocess.run(args, capture_output=True, text=True, timeout=40)
    body, _, code = out.stdout.rpartition("\n")
    status = int(code or 0)
    doc = json.loads(body) if body.strip() else {}
    if status >= 400:
        raise RuntimeError(f"HTTP {status} {url}: {str(doc)[:300]}")
    return doc


def load_key():
    key = os.environ.get("CT_API_KEY", "").strip()
    if key:
        return key
    path = os.environ.get("PREDICTED_CREDS_FILE", "").strip()
    if path:
        return json.loads(Path(path).read_text())["api_key"]
    raise SystemExit("set CT_API_KEY or PREDICTED_CREDS_FILE (mode 600, outside repo)")


class Desk:
    # No file writes anywhere in this program: the order counter is seeded
    # by the operator wrapper (which keeps its state file outside the repo)
    # and price history lives in memory for the life of the process.
    def __init__(self, commit8, counter_start=0):
        self.key = load_key()
        self.commit8 = commit8
        self.state = {"counter": int(counter_start), "history": {}, "day": None,
                      "day_open_equity": None, "halted_day": None}

    def next_tag(self):
        self.state["counter"] = int(self.state.get("counter", 0)) + 1
        return f"mf1.{self.commit8}.{self.state['counter']}"

    def account(self):
        doc = http_json(f"{API}/v1/account", key=self.key)
        acct = doc.get("account", doc)
        equity = None
        for field in ("equity", "equity_usd", "balance", "cash", "nav"):
            if acct.get(field) is not None:
                equity = float(acct[field]); break
        return acct, equity

    def positions(self):
        doc = http_json(f"{API}/v1/positions", key=self.key)
        rows = doc.get("positions", doc if isinstance(doc, list) else [])
        out = {}
        for p in rows:
            qty = float(p.get("qty", 0) or 0)
            if qty:
                out[str(p.get("symbol"))] = {
                    "qty": qty, "qty_text": str(p.get("qty")),
                    "entry": float(p.get("entry_price") or p.get("avg_entry_price") or 0),
                    "upnl": float(p.get("unrealized_pnl") or p.get("unrealised_pnl") or 0),
                }
        return out

    def prices(self):
        mids = http_json("https://api.hyperliquid.xyz/info", "POST", {"type": "allMids"})
        out = {}
        for sym in SYMBOLS:
            coin = sym.split("-")[0]
            if mids.get(coin):
                out[sym] = float(mids[coin])
        return out

    def order(self, symbol, side, notional=None, qty_text=None):
        payload = {"client_order_id": self.next_tag(), "symbol": symbol,
                   "asset_class": "crypto", "side": side, "type": "market",
                   "time_in_force": "gtc"}
        if notional is not None:
            payload["notional"] = f"{notional:.2f}"
        else:
            payload["qty"] = qty_text
        resp = http_json(f"{API}/v1/orders", "POST", payload, key=self.key)
        order = resp.get("order", {})
        print(f"{payload['client_order_id']} {side} {symbol} "
              f"{payload.get('notional') or payload.get('qty')} "
              f"status={order.get('status')} id={resp.get('receipt', {}).get('order_id')}")
        return resp

    def signal(self, symbol, price):
        """EMA spread vs volatility deadband: +1 rising, -1 falling, 0 slack."""
        hist = self.state["history"].setdefault(symbol, [])
        hist.append(price)
        del hist[:-64]
        if len(hist) < 16:
            return 0
        def ema(xs, span):
            k = 2.0 / (span + 1)
            v = xs[0]
            for x in xs[1:]:
                v = x * k + v * (1 - k)
            return v
        spread = (ema(hist, 6) - ema(hist, 24)) / ema(hist, 24)
        rets = [math.log(b / a) for a, b in zip(hist[-33:], hist[-32:])]
        vol = statistics.pstdev(rets) if len(rets) > 4 else 0.0
        # Remember realized vol per symbol: sizing shrinks as vol rises,
        # because at gamma = 10 the variance penalty grows with sigma^2.
        self.state.setdefault("vol", {})[symbol] = vol
        deadband = max(0.0006, 0.8 * vol)
        if spread > deadband:
            return 1
        if spread < -deadband:
            return -1
        return 0

    def slice_usd(self, symbol, equity):
        """Volatility-scaled slice: full 1.5% in calm tape, half in a blow."""
        vol = float(self.state.get("vol", {}).get(symbol, 0.0))
        scale = 1.0 if vol <= 0.0015 else max(0.4, 0.0015 / vol)
        return max(MIN_ORDER_USD, equity * SLICE_FRAC * scale)

    def cycle(self, force_slices=0):
        acct, equity = self.account()
        if not equity or equity <= 0:
            raise SystemExit(f"no equity readable from account: {sorted(acct.keys())}")
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if self.state.get("day") != today:
            self.state.update(day=today, day_open_equity=equity)
        day_open = float(self.state.get("day_open_equity") or equity)
        pos = self.positions()
        px = self.prices()
        print(f"equity={equity:.2f} day_open={day_open:.2f} positions="
              f"{ {s: p['qty'] for s, p in pos.items()} } prices={px}")
        if self.state.get("halted_day") == today:
            print("halted for today (daily loss cap); no orders")
            return 0
        fills = 0
        if equity < day_open * (1 - DAY_LOSS_CAP):
            print("daily loss cap hit: flattening all, halting for the UTC day")
            for sym, p in pos.items():
                if sym in SYMBOLS and p["qty"] > 0:
                    self.order(sym, "sell", qty_text=p["qty_text"]); fills += 1
            self.state["halted_day"] = today
            return fills
        for sym in SYMBOLS:
            price = px.get(sym)
            if not price:
                continue
            p = pos.get(sym, {"qty": 0.0, "qty_text": "0", "upnl": 0.0})
            held_usd = p["qty"] * price
            sig = self.signal(sym, price)
            if p["qty"] > 0 and (sig < 0 or p["upnl"] < -equity * STOP_FRAC):
                why = "tide turned" if sig < 0 else "tight stop"
                print(f"{sym}: flatten ({why})")
                self.order(sym, "sell", qty_text=p["qty_text"]); fills += 1
            elif held_usd < equity * SYMBOL_CAP_FRAC - 1 and (sig > 0 or force_slices > fills):
                add = min(self.slice_usd(sym, equity),
                          equity * SYMBOL_CAP_FRAC - held_usd)
                if add >= MIN_ORDER_USD:
                    print(f"{sym}: add one slice ${add:.2f} (signal={sig})")
                    self.order(sym, "buy", notional=add); fills += 1
        return fills


def main():
    ap = argparse.ArgumentParser(description="Tidegauge Perp Desk live bot")
    ap.add_argument("--commit8", required=True, help="first 8 hex of submitted commit")
    ap.add_argument("--counter-start", type=int, default=0,
                    help="last used order counter, kept by the wrapper outside the repo")
    ap.add_argument("--force-slices", type=int, default=0,
                    help="open this many starter slices regardless of signal")
    ap.add_argument("--cycles", type=int, default=1)
    ap.add_argument("--sleep", type=int, default=60)
    args = ap.parse_args()
    desk = Desk(args.commit8, args.counter_start)
    total = 0
    for i in range(args.cycles):
        total += desk.cycle(force_slices=args.force_slices if i == 0 else 0)
        if i + 1 < args.cycles:
            time.sleep(args.sleep)
    _, equity = desk.account()
    # The wrapper persists this counter outside the repo for the next run.
    print(f"done: orders_this_run={total} counter={desk.state['counter']} equity={equity}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
