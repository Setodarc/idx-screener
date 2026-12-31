"""Replays the app's trend label and profit/loss ratio on past IDX data.

For each sampled day the analysis sees only the prices up to that day. A trade then enters at the next
day's open, with the nearest resistance as target and the nearest support as stop.
Prints summary tables only; it reads no user data.
"""
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from analysis import analyze, profit_loss
from sources import Yahoo

STEP = 5                  # sample one day a week
WINDOW = 300              # bars the analysis sees
HOLD = (20, 60)           # trading days before giving up
BUY_FEE, SELL_FEE = 0.0015, 0.0025
MIN_TRADED = 1e9          # Rp a day, 20-day average: skip stocks that are hard to trade


def outcome(o, h, l, c, entry_i, target, stop, hold):
    """(result, net return) of a buy at the open of bar entry_i. A bar touching both levels counts as the stop."""
    entry = o[entry_i]
    end = entry_i + hold - 1
    for j in range(entry_i, end + 1):
        if j > entry_i and o[j] <= stop:            # gapped through: filled at the open
            result, price = "stop", o[j]
        elif j > entry_i and o[j] >= target:
            result, price = "target", o[j]
        elif l[j] <= stop:
            result, price = "stop", stop
        elif h[j] >= target:
            result, price = "target", target
        else:
            continue
        break
    else:
        result, price = "time", c[end]
    return result, price * (1 - SELL_FEE) / (entry * (1 + BUY_FEE)) - 1


def trades(item):
    symbol, df = item
    o, h, l, c, v = (df[k].to_numpy(float) for k in ("open", "high", "low", "close", "volume"))
    traded = pd.Series(c * v).rolling(20).mean().to_numpy()
    out = []
    for i in range(130, len(df) - max(HOLD), STEP):
        if not traded[i] >= MIN_TRADED or v[i + 1] <= 0:
            continue
        a = analyze(df.iloc[max(0, i + 1 - WINDOW):i + 1])
        if not a:
            continue
        ratio = profit_loss(a["close"], a["support"], a["resistance"])
        if ratio is None:
            continue
        stop, target = a["support"][0], a["resistance"][0]
        if not stop < o[i + 1] < target:            # opened beyond a level: no trade
            continue
        for hold in HOLD:
            result, ret = outcome(o, h, l, c, i + 1, target, stop, hold)
            out.append((symbol, df.index[i].year, hold, a["call"], ratio, result, ret))
    return out


def stats(d):
    if not len(d):
        return "no trades"
    share = d.result.value_counts(normalize=True)
    return (f"{len(d):>7,} trades | target first {share.get('target', 0):>4.0%} | stop first {share.get('stop', 0):>4.0%} "
            f"| neither {share.get('time', 0):>4.0%} | made money {(d.ret > 0).mean():>4.0%} "
            f"| average {d.ret.mean():+.2%} | median {d.ret.median():+.2%}")


def report(t):
    buckets = {"ratio under 1": t.ratio < 1, "ratio 1 to 2": (t.ratio >= 1) & (t.ratio < 2), "ratio 2 or more": t.ratio >= 2}
    for hold in HOLD:
        d = t[t.hold == hold]
        print(f"\nHOLDING UP TO {hold} TRADING DAYS")
        print(f"  {'every signal':<26}{stats(d)}")
        for call in ("UPTREND", "MIXED", "DOWNTREND"):
            for name, mask in buckets.items():
                print(f"  {call + ', ' + name:<26}{stats(d[(d.call == call) & mask.reindex(d.index)])}")
        print("  UPTREND with ratio 2 or more, by year of the signal (compare with every signal that year):")
        for year, y in d.groupby("year"):
            print(f"    {year} UP 2+       {stats(y[(y.call == 'UPTREND') & (y.ratio >= 2)])}")
            print(f"    {year} everything  {stats(y)}")


def main():
    yahoo = Yahoo()
    universe = yahoo.universe()
    frames = yahoo.history(universe, 5)
    print(f"price history for {len(frames)} of {len(universe)} IDX stocks")
    if len(frames) < len(universe) / 2:
        raise SystemExit("too little data downloaded; results would be misleading")
    with ProcessPoolExecutor() as pool:
        rows = [r for part in pool.map(trades, frames.items(), chunksize=5) for r in part]
    t = pd.DataFrame(rows, columns=["symbol", "year", "hold", "call", "ratio", "result", "ret"])
    print(f"{t.symbol.nunique()} stocks were liquid enough; fees {BUY_FEE:.2%} to buy and {SELL_FEE:.2%} to sell")
    report(t)


if __name__ == "__main__":
    main()
