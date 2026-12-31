"""Win rate of one trading plan on past IDX data.

Signal: daily TSI crosses above its signal line, and the JKSE weekly MACD line is above its signal line
(the week in progress counts with that day's close). Buy at the next open. Sell at the nearest resistance
known on the signal day (exit="resistance"), or at the open after TSI
crosses back below its signal (exit="cross"); exit="r2", which main() runs, sells at the second resistance up. Stop one tick below the lowest price of the week before the buy. No time limit.
One open trade per stock. Prints summary tables only; it reads no user data.
"""
from concurrent.futures import ProcessPoolExecutor
from functools import partial

import numpy as np
import pandas as pd

from analysis import levels
from indicators import tsi
from sources import Yahoo

BUY_FEE, SELL_FEE = 0.0015, 0.0025
MIN_TRADED = 1e9  # Rp a day, 20-day average before the buy


def tick(price):
    return 1 if price < 200 else 2 if price < 500 else 5 if price < 2000 else 10 if price < 5000 else 25


def weekly_macd_up(close):
    """For each day: is weekly MACD above its signal, using only closes up to that day?"""
    week = close.index.to_period("W-FRI")
    a12, a26, a9 = 2 / 13, 2 / 27, 2 / 10
    fast = slow = signal = None
    out, last_week, state = [], None, None
    for w, x in zip(week, close.to_numpy(float)):
        if w != last_week and state:
            fast, slow, signal = state  # the finished week is now fixed
        f = x if fast is None else fast + a12 * (x - fast)
        s = x if slow is None else slow + a26 * (x - slow)
        line = f - s
        g = line if signal is None else signal + a9 * (line - signal)
        state, last_week = (f, s, g), w
        out.append(line > g)
    weeks = pd.Series(week).ne(pd.Series(week).shift()).cumsum()
    return pd.Series(np.array(out) & (weeks.to_numpy() > 35), index=close.index)  # 35 weeks of warm-up


def ride(o, l, v, above, stop, e):
    """Hold from the open of bar e until the stop, or the open after TSI crosses below its signal.
    Returns (result, price, bar); result is None if the trade is still open."""
    sell = False
    for j in range(e, len(o)):
        if v[j] <= 0:  # suspended: a pending sale waits
            sell = sell or (above[j - 1] and not above[j])
            continue
        if sell:
            return "cross", o[j], j
        if l[j] <= stop:
            return "stop", min(o[j], stop) if j > e else stop, j
        sell = above[j - 1] and not above[j]
    return None, None, len(o) - 1


def trades(item, market_up, filtered, exit="resistance"):
    symbol, df = item
    if len(df) < 130:
        return []
    o, h, l, c, v = (df[k].to_numpy(float) for k in ("open", "high", "low", "close", "volume"))
    line, signal = tsi(df["close"])
    above = (line > signal).to_numpy()
    traded = pd.Series(c * v).rolling(20).mean().to_numpy()
    up = market_up.reindex(df.index, method="ffill").fillna(False).to_numpy(bool)
    week = df.index.to_period("W-FRI")
    lows = df["low"].groupby(week).min()
    previous_low = lows.shift().reindex(week).to_numpy(float)
    out, busy_until = [], -1
    for i in range(120, len(df) - 1):
        if not (above[i] and not above[i - 1]) or i < busy_until or (filtered and not up[i]):
            continue
        e = i + 1
        if not traded[i] >= MIN_TRADED or v[e] <= 0:
            continue
        row = {"symbol": symbol, "year": df.index[e].year, "market_up": bool(up[i])}
        if exit == "cross":
            stop = previous_low[e] - tick(previous_low[e] - 0.01)
            if not o[e] > stop:
                out.append(dict(row, skipped="opened at or below the stop"))
                continue
            result, price, j = ride(o, l, v, above, stop, e)
            busy_until = j if result else len(df)
            out.append(dict(row, skipped="", result=result or "open", days=j - e + 1, downside=1 - stop / o[e],
                            ret=(price if result else c[-1]) * (1 - SELL_FEE) / (o[e] * (1 + BUY_FEE)) - 1))
            continue
        resistance = levels(df.iloc[max(0, i - 299):i + 1])[1]
        if exit == "r2":
            resistance = resistance[1:]  # aim for the second level up
        if not resistance:
            out.append(dict(row, skipped="no resistance above the price"))
            continue
        target, stop = resistance[0], previous_low[e] - tick(previous_low[e] - 0.01)
        if not stop < o[e] < target:
            out.append(dict(row, skipped="opened at or above the target" if o[e] >= target else "opened at or below the stop"))
            continue
        result = None
        for j in range(e, len(df)):
            if v[j] <= 0:  # suspended or no trades
                continue
            if l[j] <= stop:
                result, price, both = "stop", min(o[j], stop) if j > e else stop, h[j] >= target
            elif h[j] >= target:
                result, price, both = "target", max(o[j], target) if j > e else target, False
            if result:
                break
        busy_until = j if result else len(df)
        cost = o[e] * (1 + BUY_FEE)
        out.append(dict(row, skipped="", result=result or "open", both=bool(result and both), days=j - e + 1,
                        ret=(price if result else c[-1]) * (1 - SELL_FEE) / cost - 1,
                        upside=target / o[e] - 1, downside=1 - stop / o[e]))
    return out


def summary(name, t):
    done = t[(t.skipped == "") & (t.result != "open")] if len(t) else t
    if not len(done):
        print(f"{name}: no finished trades")
        return
    win, loss = done.ret[done.ret > 0], done.ret[done.ret <= 0]
    print(f"{name}\n  finished trades {len(done):,} | WIN RATE (made money after fees) {len(win) / len(done):.1%} "
          f"| target hit {(done.result == 'target').mean():.1%} | stopped {(done.result == 'stop').mean():.1%}\n"
          f"  average win {win.mean() if len(win) else 0:+.2%} | average loss {loss.mean() if len(loss) else 0:+.2%} "
          f"| average per trade {done.ret.mean():+.2%} | median {done.ret.median():+.2%}\n"
          f"  median distance to target {done.upside.median():.1%}, to stop {done.downside.median():.1%} "
          f"| median days held {done.days.median():.0f} | both levels on one day {done.both.mean():.1%} "
          f"| still open {(t.result == 'open').sum():,}\n"
          f"  average without the best 1% {done.ret[done.ret <= done.ret.quantile(.99)].mean():+.2%}")


def cross_summary(name, t):
    done = t[(t.skipped == "") & (t.result != "open")] if len(t) else t
    if not len(done):
        print(f"{name}: no finished trades")
        return
    win, loss = done.ret[done.ret > 0], done.ret[done.ret <= 0]
    print(f"{name}\n  finished trades {len(done):,} | WIN RATE (made money after fees) {len(win) / len(done):.1%} "
          f"| sold on dead cross {(done.result == 'cross').mean():.1%} | stopped {(done.result == 'stop').mean():.1%}\n"
          f"  average win {win.mean() if len(win) else 0:+.2%} | average loss {loss.mean() if len(loss) else 0:+.2%} "
          f"| average per trade {done.ret.mean():+.2%} | median {done.ret.median():+.2%}\n"
          f"  best 5% of trades made more than {done.ret.quantile(.95):+.1%} | average without the best 1% "
          f"{done.ret[done.ret <= done.ret.quantile(.99)].mean():+.2%}\n"
          f"  median distance to stop {done.downside.median():.1%} | median days held {done.days.median():.0f} "
          f"| still open {(t.result == 'open').sum():,}")


def main():
    yahoo = Yahoo()
    universe = yahoo.universe()
    frames = yahoo.history(universe, 5)
    jkse = yahoo.history(["^JKSE"], 5).get("^JKSE")
    print(f"price history for {len(frames) - ('^JKSE' in frames)} of {len(universe)} IDX stocks")
    if len(frames) < len(universe) / 2 or jkse is None:
        raise SystemExit("too little data downloaded; results would be misleading")
    frames.pop("^JKSE", None)
    market_up = weekly_macd_up(jkse["close"])
    print(f"JKSE weekly MACD was above its signal on {market_up.iloc[200:].mean():.0%} of days; "
          f"data {jkse.index[0]:%d %b %Y} to {jkse.index[-1]:%d %b %Y}; today's filter: {'ON' if market_up.iloc[-1] else 'OFF'}")
    with ProcessPoolExecutor() as pool:
        tables = {f: pd.DataFrame([r for part in pool.map(partial(trades, market_up=market_up, filtered=f, exit="r2"),
                                                          frames.items(), chunksize=5) for r in part])
                  for f in (True, False)}
    yes, everything = tables[True], tables[False]
    summary("\nSELL AT THE SECOND RESISTANCE (with the JKSE filter)", yes)
    print("  not traded:", yes.skipped[yes.skipped != ""].value_counts().to_dict())
    summary("\nSAME RULES WITHOUT THE JKSE FILTER", everything)
    summary("\nTRADES TAKEN ONLY WHILE THE FILTER WAS OFF", everything[~everything.market_up])
    print("\nYOUR RULES BY YEAR OF PURCHASE")
    for year, y in yes.groupby("year"):
        summary(str(year), y)


if __name__ == "__main__":
    main()
