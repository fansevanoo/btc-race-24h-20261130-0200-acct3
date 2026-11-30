"""Trend-following bot for btc-race-24h-20261130-0200 (account 3, fansevanoo).

Strategy: EMA 20 / EMA 50 trend following, confirmed by MACD (12, 26, 9)
and sized by ATR (14, Wilder's). Long only, one open position.

Entry (all must hold at a bar's close; the order fills at the next bar's open):
  - EMA 20 above EMA 50 for at least 2 bars, with separation over 2 bps
  - MACD line above zero and MACD histogram above zero (momentum confirms)
  - close above EMA 20
  - 30-bar return above 35 bps (the move is real, not chop: in the dev
    window a 30-bar return over 35 bps never fires inside flat chop)
  - regime: EMA 50 above EMA 200 (no buying bounces in a downtrend)
  - at least 10 bars since the last exit
Position size is ATR-based: size = clamp(1.5 / ATR_bps, 25%, 100%) of cash,
so quiet markets take a bigger position and volatile markets a smaller one.

Exit (any one triggers, sell everything):
  - EMA 20 crosses back below EMA 50 (trend reversed)
  - trailing stop: close falls 100 bps below the peak since entry
  - stop loss: close falls 80 bps below the entry close
No take-profit and no MACD exit: a real trend is ridden until it reverses,
because the 1-minute MACD histogram flickers negative inside healthy rallies.

Costs: a full-size round trip pays about 26 bps (4 bps fee + 2 bps slippage
+ price impact), so a trade must catch a move well above that. The bot
therefore trades rarely -- only a few times per 24 hours -- and only on
confirmed multi-hour trends.

Protocol: agent-fun/bars-replay/v1, newline-delimited JSON on stdin/stdout.
Implemented here with the standard library only (json, sys); no vendored
shim. Deterministic: pure function of the bars (no clock, no randomness,
no environment).
"""

import json
import sys

SYMBOL = "CBBTC"
MAX_SLIPPAGE_BPS = 200

# --- strategy parameters (tuned on the dev window + recent 24h windows) ---
EMA_FAST = 20
EMA_SLOW = 50
EMA_REGIME = 200
MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9
ATR_LEN = 14
MIN_SEP_BPS = 2.0          # EMA20-EMA50 separation, in bps of price
MIN_TREND_BARS = 2         # bars EMA20 must stay above EMA50
MIN_RET30_BPS = 35.0       # 30-bar return, in bps
COOLDOWN_BARS = 10         # bars to wait after an exit before re-entering
ATR_REF = 1.5              # sizing: size = ATR_REF / ATR_bps
MIN_SIZE_FRAC = 0.25
MAX_SIZE_FRAC = 1.0
TRAIL_BPS = 100.0          # trailing stop, in bps below the peak since entry
STOP_BPS = 80.0            # stop loss, in bps below the entry close
MIN_NOTIONAL = 1_000_000   # 1 USDC, in micro-USDC


class TrendBot:
    """Keeps the indicator state and decides orders, one bar at a time."""

    def __init__(self):
        self.closes = []
        self.ema_fast = None
        self.ema_slow = None
        self.ema_regime = None
        self.ema_macd_fast = None
        self.ema_macd_slow = None
        self.macd_signal = None
        self.atr = None
        self.prev_close = None
        self.trend_bars = 0
        self.in_position = False
        self.entry_close = None
        self.peak = None
        self.bars_in = 0
        self.last_exit_seq = -10 ** 9

    @staticmethod
    def _ema(prev, value, n):
        k = 2.0 / (n + 1)
        if prev is None:
            return value
        return value * k + prev * (1.0 - k)

    def update(self, high, low, close):
        """Fold one closed bar into every indicator; return the MACD line."""
        self.closes.append(close)
        self.ema_fast = self._ema(self.ema_fast, close, EMA_FAST)
        self.ema_slow = self._ema(self.ema_slow, close, EMA_SLOW)
        self.ema_regime = self._ema(self.ema_regime, close, EMA_REGIME)
        self.ema_macd_fast = self._ema(self.ema_macd_fast, close, MACD_FAST)
        self.ema_macd_slow = self._ema(self.ema_macd_slow, close, MACD_SLOW)
        macd = self.ema_macd_fast - self.ema_macd_slow
        self.macd_signal = self._ema(self.macd_signal, macd, MACD_SIGNAL)
        if self.prev_close is None:
            tr = high - low
        else:
            tr = max(high - low, abs(high - self.prev_close), abs(low - self.prev_close))
        if self.atr is None:
            self.atr = tr
        else:
            self.atr = (self.atr * (ATR_LEN - 1) + tr) / ATR_LEN
        self.prev_close = close
        if self.ema_fast > self.ema_slow:
            self.trend_bars += 1
        else:
            self.trend_bars = 0
        return macd

    def decide(self, seq, cash, held_qty, close, macd):
        """Return the orders for this bar (possibly none)."""
        hist = macd - self.macd_signal
        # Keep the strategy state honest: if a buy was rejected the position
        # is not there, so forget the entry.
        if self.in_position and held_qty == 0:
            self.in_position = False
            self.entry_close = None
            self.peak = None
            self.bars_in = 0
        if not self.in_position and held_qty > 0:
            self.in_position = True
            self.entry_close = close
            self.peak = close
            self.bars_in = 0

        if self.in_position:
            self.bars_in += 1
            if close > self.peak:
                self.peak = close
            exit_now = False
            if self.ema_fast < self.ema_slow:
                exit_now = True  # trend reversed
            elif close < self.peak * (1.0 - TRAIL_BPS / 10000.0):
                exit_now = True  # trailing stop
            elif close < self.entry_close * (1.0 - STOP_BPS / 10000.0):
                exit_now = True  # stop loss
            if exit_now and held_qty > 0:
                self.in_position = False
                self.entry_close = None
                self.peak = None
                self.bars_in = 0
                self.last_exit_seq = seq
                return [{"side": "sell", "symbol": SYMBOL, "qty": str(held_qty),
                         "max_slippage_bps": MAX_SLIPPAGE_BPS}]
            return []

        # Flat: look for a confirmed uptrend.
        if seq - self.last_exit_seq < COOLDOWN_BARS:
            return []
        if self.trend_bars < MIN_TREND_BARS:
            return []
        if (self.ema_fast - self.ema_slow) / close <= MIN_SEP_BPS / 10000.0:
            return []
        if macd <= 0 or hist <= 0:
            return []
        if close <= self.ema_fast:
            return []
        if len(self.closes) < 31:
            return []
        ret30 = (close - self.closes[-31]) / self.closes[-31]
        if ret30 <= MIN_RET30_BPS / 10000.0:
            return []
        if self.ema_slow <= self.ema_regime:
            return []  # regime: no buying bounces in a downtrend

        # ATR-based position size: quiet -> bigger, volatile -> smaller.
        atr_bps = self.atr / close * 10000.0 if close > 0 else 0.0
        if atr_bps > 0:
            size_frac = ATR_REF / atr_bps
        else:
            size_frac = MAX_SIZE_FRAC
        size_frac = max(MIN_SIZE_FRAC, min(MAX_SIZE_FRAC, size_frac))
        notional = int(cash * size_frac)
        if notional < MIN_NOTIONAL or notional <= 0:
            return []
        if notional > cash:
            notional = cash
        self.in_position = True
        self.entry_close = close
        self.peak = close
        self.bars_in = 0
        return [{"side": "buy", "symbol": SYMBOL,
                 "notional_quote_units": str(notional),
                 "max_slippage_bps": MAX_SLIPPAGE_BPS}]


def main():
    bot = TrendBot()
    price_scale = 5
    warmup_bars = 0
    next_client = 1
    out = sys.stdout
    for raw in sys.stdin.buffer:
        line = raw.strip()
        if not line:
            continue
        msg = json.loads(line.decode("utf-8"))
        kind = msg.get("type")
        if kind == "hello":
            for s in msg.get("symbols", []):
                if s.get("symbol") == SYMBOL:
                    price_scale = int(s.get("price_scale", 5))
            warmup_bars = int(msg.get("warmup_bars", 0) or 0)
            continue
        if kind == "done":
            return
        if kind != "batch":
            continue
        seq = msg["seq"]
        if warmup_bars and seq < warmup_bars:
            out.write(json.dumps({"type": "reply", "seq": seq, "orders": []},
                                 separators=(",", ":")) + "\n")
            out.flush()
            continue
        bar = None
        for b in msg.get("bars", []):
            if b.get("symbol") == SYMBOL:
                bar = b
                break
        if bar is None:
            out.write(json.dumps({"type": "reply", "seq": seq, "orders": []},
                                 separators=(",", ":")) + "\n")
            out.flush()
            continue
        scale = 10.0 ** price_scale
        close = int(bar["c"]) / scale
        high = int(bar["h"]) / scale
        low = int(bar["l"]) / scale
        macd = bot.update(high, low, close)
        account = msg.get("account", {})
        cash = int(account.get("cash_quote_units", "0"))
        held_qty = 0
        for p in account.get("positions", []):
            if p.get("symbol") == SYMBOL:
                held_qty = int(p.get("qty", "0"))
        orders = bot.decide(seq, cash, held_qty, close, macd)
        for o in orders:
            o["client_id"] = "o%d" % next_client
            next_client += 1
        out.write(json.dumps({"type": "reply", "seq": seq, "orders": orders},
                             separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
