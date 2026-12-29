"""Cakra Perp Compass - live crypto perps bot for predicted.gg.

Strategy, derived from the resolved predicted.gg editions and a
58-day hourly backtest over the seven listed USD perpetuals
(BTC/ETH/SOL/XRP/NEAR/HYPE/ZEC) before this race started:

  * Cross-sectional 7-day reversal pair, rotated once per UTC day
    (the scoring splits are UTC calendar days): long the weakest
    coin of the trailing 7 days, short the strongest.  Momentum
    variants of the same shape had negative expectancy in the
    backtest window; the reversal pair was the only family with a
    positive median weekly MPPM(gamma=10) in both halves of the
    window (median ~1.09 at the chosen size, P(MPPM > 0.6) ~0.62
    over rolling 7-day weeks, hourly bars, 6 bps/gross costs).
  * Size: 180% gross (90% long / 90% short), cut from 300% on
    29 Dec after three straight daily stops live: at 300% gross
    fees ran ~$265/day (~27 bps of equity) and the volume-cap
    entry pacing left the book unbalanced into the stop.  One
    order may open at most 25% of equity, so entries are sliced
    to 24%.
  * Daily truncation versus the UTC day-start equity, because
    gamma=10 punishes one negative split far more than it rewards
    a big one: flatten and stay flat for the rest of the day at
    -0.90% (stop, widened from -0.50% 29 Dec), or once the day
    move has reached +0.80% and
    then falls 0.35 points from its peak (trailing lock), or at
    once at +2.20% (hard lock).  No re-entry the same day.
  * Flatten for good shortly before the deadline
    (2027-01-02T23:48Z) so the final partial split is banked.

Every race order is tagged mf1.<commit8>.<n>.  The API key comes
from the CT_API_KEY environment variable and is never printed.
Prices for ranking/sizing come from Yahoo daily closes (the same
coins, spot); execution and equity are predicted.gg's own.
"""
import json
import os
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API = os.environ.get("CT_API_URL", "https://api.predicted.gg").rstrip("/")
KEY = os.environ.get("CT_API_KEY", "")
COMMIT8 = os.environ.get("RACE_COMMIT8", "00000000")
COINS = {  # base -> (perp symbol, Yahoo ticker, qty increment)
    "BTC": ("BTC-PERP.HYPERLIQUID", "BTC-USD", 0.00001),
    "ETH": ("ETH-PERP.HYPERLIQUID", "ETH-USD", 0.0001),
    "SOL": ("SOL-PERP.HYPERLIQUID", "SOL-USD", 0.01),
    "XRP": ("XRP-PERP.HYPERLIQUID", "XRP-USD", 1.0),
    "NEAR": ("NEAR-PERP.HYPERLIQUID", "NEAR-USD", 0.1),
    "HYPE": ("HYPE-PERP.HYPERLIQUID", "HYPE32196-USD", 0.01),
    "ZEC": ("ZEC-PERP.HYPERLIQUID", "ZEC-USD", 0.01),
}
QTY_INC = {symbol: inc for symbol, _t, inc in COINS.values()}
LOOKBACK = 7
GROSS = 1.80        # 90% long + 90% short (cut from 300% 29 Dec:
                    # three straight daily stops, fees ~$265/day at
                    # 300% gross ate the truncation edge)
STOP = -0.0090      # daily stop (widened from -0.50% 29 Dec)
ARM = 0.0080        # trailing lock arms at +0.80% day move
TRAIL = 0.0035      # flatten 0.35 points below the day peak move
HARD_LOCK = 0.022   # flatten immediately at +2.20% day move
SLICE_CAP = 0.24    # max open/add slice, fraction of equity
DEADLINE = datetime(2027, 1, 2, 23, 48, tzinfo=timezone.utc)
FLATTEN_BEFORE_SEC = 20 * 60
STATE_PATH = Path(os.environ.get(
    "BOT_STATE",
    str(Path(__file__).resolve().parent.parent / "work" / "state.json")))
CLOSES_CACHE = Path(os.environ.get(
    "CLOSES_CACHE",
    str(Path(__file__).resolve().parent.parent / "work" / "closes-cache.json")))


def api(path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        API + path, data=data, method="POST" if data else "GET",
        headers={"Authorization": "Bearer " + KEY,
                 "Content-Type": "application/json",
                 "User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def equity():
    return float(api("/v1/account")["equity"])


def positions():
    out = {}
    for item in api("/v1/positions").get("items", []):
        qty = float(item["qty"])
        if abs(qty) > 1e-12:
            out[item["symbol"]] = qty
    return out


def daily_closes(ticker):
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           f"{ticker}?range=1mo&interval=1d")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            result = json.loads(resp.read().decode())["chart"]["result"][0]
        closes = [c for c in result["indicators"]["quote"][0]["close"] if c]
        if closes:
            return closes
        raise ValueError("empty closes")
    except Exception:
        cache = json.loads(CLOSES_CACHE.read_text())
        return cache["closes"][ticker]


def choose_pair():
    """Weakest trailing-7d coin to long, strongest to short."""
    scored = []
    for base, (_symbol, ticker, _inc) in COINS.items():
        try:
            closes = daily_closes(ticker)
        except Exception as exc:
            print(f"feed {base} error {exc}", flush=True)
            continue
        if len(closes) > LOOKBACK:
            # closes[-1] is today's partial bar; rank on completed
            # days only, latest price for sizing.
            ret = closes[-2] / closes[-2 - LOOKBACK] - 1.0
            scored.append((ret, base, closes[-1]))
    scored.sort()
    if len(scored) < 2:
        return None
    long_leg = scored[0]
    short_leg = scored[-1]
    print(f"pair long {long_leg[1]} ({long_leg[0]*100:.2f}%) "
          f"short {short_leg[1]} ({short_leg[0]*100:.2f}%)", flush=True)
    return long_leg, short_leg


class Bot:
    def __init__(self):
        self.state = {"counter": 0, "day": None, "ref_equity": None,
                      "entered_day": None, "flat_day": None,
                      "peak_move": None, "pair": [], "last_topup": 0}
        if STATE_PATH.exists():
            try:
                self.state.update(json.loads(STATE_PATH.read_text()))
            except Exception:
                pass

    def save(self):
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(self.state))

    def order(self, symbol, side, qty):
        self.state["counter"] += 1
        tag = f"mf1.{COMMIT8}.{self.state['counter']}"
        inc = QTY_INC.get(symbol, 0.000000001)
        qty = round(abs(qty) / inc) * inc
        if qty <= 0:
            return 0.0
        payload = {"client_order_id": tag, "symbol": symbol,
                   "asset_class": "crypto", "side": side,
                   "type": "market", "qty": f"{qty:.9f}".rstrip("0").rstrip("."),
                   "time_in_force": "gtc"}
        filled = None
        try:
            reply = api("/v1/orders", payload)
            order = reply.get("order", {})
            if order.get("filled_qty") is not None:
                filled = float(order["filled_qty"])
            print(f"order {tag} {side} {symbol} qty={abs(qty):.6f} "
                  f"status={order.get('status')} "
                  f"filled={order.get('filled_qty')}", flush=True)
            oid = order.get("id") or order.get("order_id")
            status = str(order.get("status") or "").lower()
            deadline = time.time() + 20
            while (oid and filled is not None
                   and filled < qty * 0.999
                   and status not in ("filled", "cancelled", "canceled",
                                      "rejected", "expired")
                   and time.time() < deadline):
                time.sleep(2)
                try:
                    got = api(f"/v1/orders/{oid}")
                    order = got.get("order", got)
                    status = str(order.get("status") or "").lower()
                    if order.get("filled_qty") is not None:
                        filled = float(order["filled_qty"])
                except Exception:
                    break
            if (filled is not None and filled < qty * 0.999
                    and status not in ("cancelled", "canceled",
                                       "rejected", "expired",
                                       "partially_filled")):
                print(f"order {tag} still {status or 'open'} "
                      f"filled={filled}, counting slice as pending",
                      flush=True)
                filled = qty
        except Exception as exc:
            detail = ""
            try:
                detail = exc.read().decode()[:400]
            except Exception:
                pass
            print(f"order {tag} {side} {symbol} FAILED {exc} {detail}",
                  flush=True)
        self.save()
        return filled

    def order_usd(self, symbol, side, usd, price, eq):
        """Open/add `usd` of `symbol`, sliced under the venue cap."""
        if price <= 0 or usd <= 0 or eq <= 0:
            return 0.0
        remaining = float(usd)
        filled_usd = 0.0
        retries = 0
        while remaining > 1.0:
            slice_usd = min(remaining, SLICE_CAP * eq)
            filled_qty = self.order(symbol, side, slice_usd / price)
            if filled_qty is None:
                print(f"order_usd {symbol} unknown fill, stopping",
                      flush=True)
                break
            got = filled_qty * price
            filled_usd += got
            remaining -= got
            if got >= 0.999 * slice_usd:
                continue
            if retries >= 3:
                print(f"order_usd {symbol} partial, retries exhausted, "
                      f"remaining=${remaining:.2f}", flush=True)
                break
            retries += 1
            time.sleep(3)
        return filled_usd

    def flatten(self, reason):
        held = positions()
        for symbol, qty in sorted(held.items()):
            self.order(symbol, "sell" if qty > 0 else "buy", qty)
        print(f"flattened ({reason}) names={len(held)}", flush=True)

    def enter_pair(self, today):
        pair = choose_pair()
        if not pair:
            print("no pair chosen, retry next tick", flush=True)
            return
        eq = equity()
        half = GROSS / 2.0 * eq
        (_r1, long_base, long_price), (_r2, short_base, short_price) = pair
        got_long = self.order_usd(COINS[long_base][0], "buy", half,
                                  long_price, eq)
        got_short = self.order_usd(COINS[short_base][0], "sell", half,
                                   short_price, eq)
        if got_long <= 0 and got_short <= 0:
            print("entry filled nothing, retry next tick", flush=True)
            return
        self.state["entered_day"] = today
        self.state["pair"] = [long_base, short_base]
        self.save()
        print(f"entered {today} long {long_base} short {short_base} "
              f"gross={GROSS:.0%} equity={eq:.2f}", flush=True)

    def topup(self, today, eq, held):
        """Complete an entry the venue volume cap throttled.

        Orders in one name count together for a minute against
        10% of its traded volume, so a 90% leg in a thin coin
        fills over several minutes.  Add at most one 24% slice
        per leg per minute until both legs reach target.
        """
        if len(self.state.get("pair") or []) != 2:
            return
        if time.time() - (self.state.get("last_topup") or 0) < 65:
            return
        self.state["last_topup"] = time.time()
        self.save()
        long_base, short_base = self.state["pair"]
        target = GROSS / 2.0 * eq
        for base, side, sign in ((long_base, "buy", 1),
                                 (short_base, "sell", -1)):
            symbol, ticker, _inc = COINS[base]
            try:
                price = daily_closes(ticker)[-1]
            except Exception:
                continue
            current = sign * held.get(symbol, 0.0) * price
            missing = target - current
            if missing > 0.02 * eq:
                print(f"topup {base} current=${current:.0f} "
                      f"target=${target:.0f}", flush=True)
                self.order_usd(symbol, side, min(missing, SLICE_CAP * eq),
                               price, eq)

    def tick(self):
        now = datetime.now(timezone.utc)
        today = now.date().isoformat()
        if self.state["day"] != today:
            # New UTC split: bank the old book, reset the day anchor.
            if positions():
                self.flatten("utc-day-rotate")
            self.state.update({"day": today, "ref_equity": equity(),
                               "peak_move": None, "entered_day": None,
                               "flat_day": None})
            self.save()
            print(f"new UTC day {today} ref_equity="
                  f"{self.state['ref_equity']:.2f}", flush=True)
        if now >= DEADLINE:
            if positions():
                self.flatten("deadline")
            return
        eq = equity()
        ref = self.state["ref_equity"] or eq
        move = eq / ref - 1.0
        peak = self.state["peak_move"]
        peak = move if peak is None else max(peak, move)
        self.state["peak_move"] = peak
        held = positions()
        seconds_left = (DEADLINE - now).total_seconds()
        if held and seconds_left <= FLATTEN_BEFORE_SEC:
            self.flatten("pre-deadline")
            self.state["flat_day"] = today
            self.save()
            return
        if held and self.state["flat_day"] == today:
            self.flatten("flat-day-retry")
            return
        if held:
            reason = None
            if move <= STOP:
                reason = f"stop {move*100:.3f}%"
            elif move >= HARD_LOCK:
                reason = f"hard-lock {move*100:.3f}%"
            elif peak >= ARM and move <= peak - TRAIL:
                reason = (f"trail-lock peak {peak*100:.3f}% "
                          f"now {move*100:.3f}%")
            if reason:
                self.flatten(reason)
                self.state["flat_day"] = today
                self.save()
                return
            if self.state["entered_day"] == today:
                self.topup(today, eq, held)
            return
        if (self.state["entered_day"] != today
                and self.state["flat_day"] != today
                and seconds_left > FLATTEN_BEFORE_SEC):
            self.enter_pair(today)

    def run(self):
        print(f"bot start commit8={COMMIT8} gross={GROSS} "
              f"stop={STOP} arm={ARM} trail={TRAIL} hard={HARD_LOCK}",
              flush=True)
        while True:
            try:
                self.tick()
            except Exception as exc:
                print(f"tick error {exc}", flush=True)
            time.sleep(20)


if __name__ == "__main__":
    Bot().run()
