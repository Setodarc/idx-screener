"""Chooses a variation of the TSI plan on 2022-2024, then checks only that one on 2025 onwards.

Every variation keeps: daily TSI golden cross, JKSE weekly MACD above signal, buy at the next open, stop one
tick below the previous week's low, at least Rp1 billion traded a day, one open trade per stock and setting.
Prints summary tables only; it reads no user data.
"""
from concurrent.futures import ProcessPoolExecutor
from functools import partial

import numpy as np
import pandas as pd

from analysis import levels
from backtest_tsi import BUY_FEE, MIN_TRADED, SELL_FEE, ride, tick, weekly_macd_up
from indicators import candles, rsi, tsi
from sources import Yahoo

CUT = pd.Timestamp("2025-01-01")
FILTERS = ["no extra filter", "price above SMA50", "SMA20 above SMA50", "volume over 1.5x average",
           "cross below zero", "cross above zero", "weekly TSI above signal", "traded over Rp10 billion"]
EXITS = ["sell at R1", "sell at R1, only if reward >= risk", "sell at R2", "sell on dead cross"]


def reach(o, h, l, v, target, stop, e):
    """(result, price, bar) for a target and stop with no time limit; a day touching both counts as the stop."""
    for j in range(e, len(o)):
        if v[j] <= 0:
            continue
        if l[j] <= stop:
            return "stop", min(o[j], stop) if j > e else stop, j
        if h[j] >= target:
            return "target", max(o[j], target) if j > e else target, j
    return None, None, len(o) - 1


def trades(item, market_up):
    symbol, df = item
    if len(df) < 130:
        return []
    o, h, l, c, v = (df[k].to_numpy(float) for k in ("open", "high", "low", "close", "volume"))
    line, signal = tsi(df["close"])
    above, line = (line > signal).to_numpy(), line.to_numpy()
    close = df["close"]
    s20, s50 = close.rolling(20).mean().to_numpy(), close.rolling(50).mean().to_numpy()
    volume20 = df["volume"].shift().rolling(20).mean().to_numpy()
    traded = pd.Series(c * v).rolling(20).mean().to_numpy()
    up = market_up.reindex(df.index, method="ffill").fillna(False).to_numpy(bool)
    week = df.index.to_period("W-FRI")
    previous_low = df["low"].groupby(week).min().shift().reindex(week).to_numpy(float)
    out, busy = [], {}
    for i in range(120, len(df) - 1):
        e = i + 1
        if not (above[i] and not above[i - 1] and up[i] and traded[i] >= MIN_TRADED and v[e] > 0):
            continue
        stop = previous_low[e] - tick(previous_low[e] - 0.01)
        if not o[e] > stop:
            continue
        resistance = levels(df.iloc[max(0, i - 299):i + 1])[1]
        w_line, w_signal = tsi(candles(df.iloc[:e], "W")["close"])
        passes = [True, c[i] > s50[i], s20[i] > s50[i], v[i] > 1.5 * volume20[i], line[i] < 0, line[i] > 0,
                  len(w_line) >= 45 and w_line.iloc[-1] > w_signal.iloc[-1], traded[i] >= 1e10]
        results = {}
        for x, name in enumerate(EXITS):
            if x == 3:
                results[name] = ride(o, l, v, above, stop, e)
                continue
            n = 1 if x == 2 else 0
            if len(resistance) <= n or not o[e] < resistance[n]:
                continue
            if x == 1 and resistance[n] - o[e] < o[e] - stop:
                continue
            results[name] = reach(o, h, l, v, resistance[n], stop, e)
        for f, ok in zip(FILTERS, passes):
            for name, (result, price, j) in results.items():
                if not ok or i < busy.get((f, name), -1):
                    continue
                busy[f, name] = j if result else len(df)
                ret = (price if result else c[-1]) * (1 - SELL_FEE) / (o[e] * (1 + BUY_FEE)) - 1
                out.append((f, name, df.index[e], df.index[j] if result else pd.NaT, ret))
    return out


def stats(d):
    if not len(d):
        return "no trades"
    return (f"{len(d):>6,} trades | win {(d.ret > 0).mean():>5.1%} | average {d.ret.mean():+.2%} | median {d.ret.median():+.2%} "
            f"| without best 1% {d.ret[d.ret <= d.ret.quantile(.99)].mean():+.2%}")


def month_range(d, rounds=4000):
    """90% range of the average, resampling whole months because trades in one month move together."""
    g = d.groupby(d.bought.dt.to_period("M")).ret.agg(["sum", "count"]).to_numpy()
    pick = np.random.default_rng(1).integers(0, len(g), (rounds, len(g)))
    means = g[pick, 0].sum(1) / g[pick, 1].sum(1)
    return np.percentile(means, [5, 95])


def choose(t):
    """The variation with the best average among trades both bought and sold before CUT."""
    past = t[t.sold < CUT]
    table = past.groupby(["filter", "exit"]).ret.agg(["count", "mean"])
    return past, table[table["count"] >= 200].sort_values("mean", ascending=False)


def main():
    yahoo = Yahoo()
    universe = yahoo.universe()
    frames = yahoo.history(universe, 5)
    jkse = yahoo.history(["^JKSE"], 5).get("^JKSE")
    print(f"price history for {len(frames) - ('^JKSE' in frames)} of {len(universe)} IDX stocks")
    if len(frames) < len(universe) / 2 or jkse is None:
        raise SystemExit("too little data downloaded; results would be misleading")
    frames.pop("^JKSE", None)
    with ProcessPoolExecutor() as pool:
        rows = [r for part in pool.map(partial(trades, market_up=weekly_macd_up(jkse["close"])),
                                       frames.items(), chunksize=5) for r in part]
    t = pd.DataFrame(rows, columns=["filter", "exit", "bought", "sold", "ret"])
    past, ranked = choose(t)
    print(f"\nCHOOSING ON 2022-2024: {len(ranked)} variations with 200+ trades, "
          f"{(ranked['mean'] > 0).sum()} with a positive average. Best eight:")
    for f, x in ranked.index[:8]:
        print(f"  {f + ' | ' + x:<62}{stats(past[(past['filter'] == f) & (past['exit'] == x)])}")
    f, x = ranked.index[0]
    chosen = t[(t['filter'] == f) & (t['exit'] == x)]
    later = chosen[chosen.bought >= CUT]
    print(f"\nCHOSEN: {f} | {x}")
    print(f"  2022-2024 (used to choose)  {stats(past[(past['filter'] == f) & (past['exit'] == x)])}")
    print(f"  2025 onwards (the check)    {stats(later)} | still open {later.sold.isna().sum()}")
    low, high = month_range(later)
    print(f"  2025 onwards, likely range of the average (90%): {low:+.2%} to {high:+.2%}")
    for year, y in later.groupby(later.bought.dt.year):
        print(f"    {year}  {stats(y)}")


if __name__ == "__main__":
    main()
