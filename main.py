"""btc-race-24h bot: slow-trend core + mean-reversion sleeve + pace insurance.

Design (validated on the published 24h dev window with a local replayer that
implements the same fill rules: 4 bps fee, 2 bps slippage, constant-product
impact against the bar's open depth):

* CORE (long, 100% of cash): ride the slow trend. Enter when the close is
  above its 60-bar EMA and the 21-bar EMA is above the 60-bar EMA (an
  uptrend that has actually formed, not a 1-minute wiggle). Exit when the
  close falls 1% below the 60-bar EMA or 2% below the peak since entry.
  Fast EMA 8/21 crosses whipsaw on 1-minute bars (they flip every ~10-20
  bars on the dev window and lose ~$25 to round-trip costs), so the core
  deliberately ignores them: it stays long through chop and only leaves on
  a real breakdown. Dev-window ceiling for buy-and-hold is +$25.26; this
  core beats it by buying after the opening dip instead of at the open.
* SLEEVE ($110 mean reversion): while the uptrend holds, a dip of 30 bps or
  more below the 8-bar EMA is bought with $110 and sold back at the EMA, or
  at +60 bps, or stopped at -80 bps. Small, frequent, trend-aligned.
* PACE ($150 insurance trade): if nothing has filled for 360 bars (6h) and
  the bot is flat, take one small trade so the entry can never end a flat
  race window with zero trades (the guardrail needs >= 1). Only when the
  30-bar return is above -20 bps, exited at +50/-60 bps or after 60 bars.

Everything is a pure function of the bars seen so far: no clock, no
environment, no randomness. EMAs are floats updated incrementally; the two
graded executions therefore produce identical replies.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"

# --- parameters (quote units are micro-USDC: 1_000_000 = $1) ---
CORE_FRAC_BPS = 10000         # core buy spends 100% of cash (sleeve/pace use cash freed after a core exit)
SLEEVE_NOTIONAL = 110_000_000  # $110 dip-buy sleeve
PACE_NOTIONAL = 150_000_000    # $150 pace-trade insurance
MAX_SLIP_BPS = 300             # max slippage allowed vs latest close
EMA_FAST = 8
EMA_SLOW = 21
EMA_TREND = 60
EXIT_BELOW_TREND_BPS = 100     # exit core 1% below the 60-bar EMA
TRAIL_BPS = 200                # exit core 2% below the peak since entry
DIP_BPS = 30                   # sleeve buys 30 bps below the 8-bar EMA
SLEEVE_TP_BPS = 60
SLEEVE_SL_BPS = 80
PACE_IDLE_BARS = 360           # fire the pace trade after 6h without a fill
PACE_MIN_BAR = 120
PACE_TP_BPS = 50
PACE_SL_BPS = 60
PACE_MAX_AGE = 60
PACE_MIN_R30_BPS = -20         # do not pace-buy into a falling tape


class Bot:
    def __init__(self):
        self.ema_fast = None
        self.ema_slow = None
        self.ema_trend = None
        self.closes = []          # recent closes (ints, price scale 5)
        self.core_open = False
        self.core_qty = 0
        self.sleeve_open = False
        self.sleeve_qty = 0
        self.sleeve_entry = 0
        self.pace_open = False
        self.pace_qty = 0
        self.pace_entry = 0
        self.pace_age = 0
        self.peak = 0             # peak close since core entry
        self.last_fill_bar = -10 ** 9
        self.n_orders = 0

    def _cid(self, tag):
        self.n_orders += 1
        return "%s-%d" % (tag, self.n_orders)

    def _ema(self, prev, value, n):
        k = 2.0 / (n + 1)
        return value * k + prev * (1.0 - k)

    def on_batch(self, state, batch):
        # Fold fills of the orders decided on the previous batch. The tag is
        # the client_id prefix, so each sleeve's quantity is tracked exactly.
        for fill in batch.get("fills", []):
            cid = fill.get("client_id", "")
            tag = cid.rsplit("-", 1)[0] if "-" in cid else ""
            if fill.get("status") == "filled":
                self.last_fill_bar = state.seq
                qty = int(fill.get("qty", "0"))
                if fill.get("side") == "buy":
                    if tag == "core":
                        self.core_qty += qty
                    elif tag == "sleeve":
                        self.sleeve_qty += qty
                    elif tag == "pace":
                        self.pace_qty += qty
                else:
                    if tag == "core":
                        self.core_qty -= qty
                    elif tag == "sleeve":
                        self.sleeve_qty -= qty
                    elif tag == "pace":
                        self.pace_qty -= qty
            elif fill.get("status") == "rejected":
                # A rejected buy means that sleeve never opened; free it so
                # the entry logic can try again instead of wedging shut.
                if fill.get("side") == "buy":
                    if tag == "core":
                        self.core_open = False
                    elif tag == "sleeve":
                        self.sleeve_open = False
                    elif tag == "pace":
                        self.pace_open = False

        if state.warming_up:
            return []

        # Only decide on a batch that actually carries a fresh CBBTC bar.
        has_bar = any(b.get("symbol") == SYMBOL for b in batch.get("bars", []))
        if not has_bar:
            return []
        close = state.close(SYMBOL)
        if close is None:
            return []

        # Update indicators from this bar's close.
        if self.ema_fast is None:
            self.ema_fast = float(close)
            self.ema_slow = float(close)
            self.ema_trend = float(close)
        else:
            self.ema_fast = self._ema(self.ema_fast, close, EMA_FAST)
            self.ema_slow = self._ema(self.ema_slow, close, EMA_SLOW)
            self.ema_trend = self._ema(self.ema_trend, close, EMA_TREND)
        self.closes.append(close)
        if len(self.closes) > 64:
            self.closes.pop(0)

        uptrend = self.ema_slow > self.ema_trend
        orders = []
        cash_left = state.cash

        def buy(tag, notional):
            nonlocal cash_left
            notional = min(notional, cash_left)
            if notional < 1_000_000:  # below the $1 minimum notional
                return
            orders.append({
                "side": "buy",
                "client_id": self._cid(tag),
                "symbol": SYMBOL,
                "notional_quote_units": int(notional),
                "max_slippage_bps": MAX_SLIP_BPS,
            })
            cash_left -= int(notional)

        def sell(tag, qty):
            if qty <= 0:
                return
            orders.append({
                "side": "sell",
                "client_id": self._cid(tag),
                "symbol": SYMBOL,
                "qty": int(qty),
                "max_slippage_bps": MAX_SLIP_BPS,
            })

        # ---- CORE exit ----
        if self.core_open:
            if close > self.peak:
                self.peak = close
            broke_trend = close < self.ema_trend * (1 - EXIT_BELOW_TREND_BPS / 10000.0)
            trailed = self.peak > 0 and close < self.peak * (1 - TRAIL_BPS / 10000.0)
            if (broke_trend or trailed) and self.core_qty > 0:
                sell("core", self.core_qty)
                self.core_open = False
                self.peak = 0

        # ---- CORE entry: slow-trend confirmation only ----
        if not self.core_open and uptrend and close > self.ema_trend:
            spend = state.cash * CORE_FRAC_BPS // 10000
            if spend >= 1_000_000:
                buy("core", spend)
                self.core_open = True
                self.peak = close

        # ---- SLEEVE: buy dips below the fast EMA while the trend holds ----
        if not self.sleeve_open and uptrend and close < self.ema_fast * (1 - DIP_BPS / 10000.0):
            if cash_left >= SLEEVE_NOTIONAL:
                buy("sleeve", SLEEVE_NOTIONAL)
                self.sleeve_open = True
                self.sleeve_entry = close
        if self.sleeve_open and self.sleeve_qty > 0:
            recovered = close >= self.ema_fast
            took_profit = close >= self.sleeve_entry * (1 + SLEEVE_TP_BPS / 10000.0)
            stopped = close <= self.sleeve_entry * (1 - SLEEVE_SL_BPS / 10000.0)
            if recovered or took_profit or stopped:
                sell("sleeve", self.sleeve_qty)
                self.sleeve_open = False

        # ---- PACE: one small trade if flat and idle for 6h ----
        if (not self.core_open and not self.pace_open
                and state.seq >= PACE_MIN_BAR
                and state.seq - self.last_fill_bar >= PACE_IDLE_BARS):
            r30_bps = 0.0
            if len(self.closes) > 30:
                r30_bps = (close / self.closes[-31] - 1.0) * 10000.0
            if r30_bps > PACE_MIN_R30_BPS and cash_left >= PACE_NOTIONAL:
                buy("pace", PACE_NOTIONAL)
                self.pace_open = True
                self.pace_entry = close
                self.pace_age = 0
        if self.pace_open and self.pace_qty > 0:
            self.pace_age += 1
            took_profit = close >= self.pace_entry * (1 + PACE_TP_BPS / 10000.0)
            stopped = close <= self.pace_entry * (1 - PACE_SL_BPS / 10000.0)
            if took_profit or stopped or self.pace_age >= PACE_MAX_AGE:
                sell("pace", self.pace_qty)
                self.pace_open = False

        return orders


def main():
    bot = Bot()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
