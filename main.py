#!/usr/bin/env python3
"""Hourly Solana paper-trading bot: breakwater rotation v2.

Seven assets, hourly bars, three forward days, and a hard
guardrail: at least 8 trades, drawdown under 25%, and the
prize only counts above buy-and-hold. So the bot rotates
into the two names with the best risk-adjusted drift
(18h and 48h log returns, penalised by the worst drawdown
of the last day and by realised hourly chop), holds them
at 42% each, rebalances every 4 bars, and halves size when
every score is negative instead of riding the market down.
A trailing stop per position cuts a name that falls 10%
from its entry mark: wide enough to survive one noisy
hourly wick, tight enough to protect the drawdown budget.
Deterministic throughout; ties broken by symbol name.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "vendor"))
import makefun_bars

HISTORY = {}
ENTRY_MARK = {}
REBALANCE_EVERY = 4
HOLD = 2
TARGET_BPS = 4200
STEADY = ("JITOSOL", "SOL", "WETH")
STOP = 0.90


def grade(closes):
    """Drift minus drawdown pain, per unit of chop."""
    if len(closes) < 19:
        return None

    def logret(back):
        return math.log(closes[-1] / closes[-1 - back])

    drift = 0.6 * logret(18) + 0.4 * (logret(48) if len(closes) > 48
                                      else logret(18))
    window = closes[-25:]
    peak, worst = window[0], 0.0
    for c in window:
        peak = max(peak, c)
        worst = min(worst, c / peak - 1.0)
    moves = [abs(math.log(closes[i] / closes[i - 1]))
             for i in range(max(1, len(closes) - 24), len(closes))]
    chop = sum(moves) / len(moves) if moves else 0.0
    return (drift + 0.9 * worst) / (chop + 0.0012)


def choose(state):
    scored = []
    for symbol in sorted(state.symbols):
        value = grade(HISTORY.get(symbol, []))
        if value is not None:
            scored.append((value, symbol))
    if not scored:
        return [s for s in STEADY if s in state.symbols][:HOLD], 0.5
    scored.sort(reverse=True)
    if scored[0][0] < 0:
        return [s for s in STEADY if s in state.symbols][:HOLD], 0.5
    return [symbol for _v, symbol in scored[:HOLD]], 1.0


def on_batch(state, batch):
    for bar in batch.get("bars", []):
        HISTORY.setdefault(bar["symbol"], []).append(int(bar["c"]))
    if state.warming_up:
        return []
    orders = []
    # trailing stop first: cut anything 9% under its entry mark
    stopped = set()
    for symbol, holding in sorted(state.positions.items()):
        if holding.qty <= 0:
            continue
        mark = ENTRY_MARK.get(symbol)
        closes = HISTORY.get(symbol, [])
        if mark and closes and closes[-1] < mark * STOP:
            orders.append({"side": "sell", "symbol": symbol,
                           "qty": holding.qty, "max_slippage_bps": 300})
            stopped.add(symbol)
            ENTRY_MARK.pop(symbol, None)
    seq = state.seq - state.warmup_bars
    if seq % REBALANCE_EVERY != 0:
        return orders
    wanted, scale = choose(state)
    wanted = [s for s in wanted if s not in stopped]
    for symbol, holding in sorted(state.positions.items()):
        if symbol not in wanted and holding.qty > 0 and symbol not in stopped:
            orders.append({"side": "sell", "symbol": symbol,
                           "qty": holding.qty, "max_slippage_bps": 300})
            ENTRY_MARK.pop(symbol, None)
    target = int(state.equity * TARGET_BPS * scale) // 10000
    for symbol in wanted:
        price = HISTORY[symbol][-1] if HISTORY.get(symbol) else 0
        if price <= 0:
            continue
        holding = state.positions.get(symbol)
        have = holding.qty * price // 10**6 if holding else 0
        spend = target - have
        if spend > state.equity // 100:
            qty = spend * 10**6 // price
            if qty > 0:
                orders.append({"side": "buy", "symbol": symbol,
                               "qty": qty, "max_slippage_bps": 300})
                ENTRY_MARK[symbol] = price
    return orders


if __name__ == "__main__":
    makefun_bars.run(on_batch)

# Revision pass: stop widened from 9% to 10% after re-reading the
# guardrails; rotation, sizing and rebalance cadence unchanged.
