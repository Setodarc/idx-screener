"""Screener rules. Each takes a daily DataFrame (open, high, low, close, volume) and returns True/False."""
import pandas as pd

MIN_BARS = 35


def sma(s, n):
    return s.rolling(int(n)).mean()


def macd(close):
    line = close.ewm(span=12, adjust=False).mean() - close.ewm(span=26, adjust=False).mean()
    return line, line.ewm(span=9, adjust=False).mean()


def rsi(close, n=14):
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    down = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return (100 * up / (up + down)).fillna(50)


def crossed_up(a, b):
    return bool(a.iloc[-2] <= b.iloc[-2] and a.iloc[-1] > b.iloc[-1])


def check(df, rule):
    c, v = df["close"], df["volume"]
    kind = rule["type"]
    if kind in ("macd_bull", "macd_bear"):
        line, signal = macd(c)
        return crossed_up(line, signal) if kind == "macd_bull" else crossed_up(signal, line)
    if kind == "price_cross_above_sma":
        return crossed_up(c, sma(c, rule["n"]))
    if kind == "price_cross_below_sma":
        return crossed_up(sma(c, rule["n"]), c)
    if kind == "sma_golden_cross":
        return crossed_up(sma(c, rule["fast"]), sma(c, rule["slow"]))
    if kind == "rsi_below":
        return bool(rsi(c).iloc[-1] < rule["value"])
    if kind == "rsi_above":
        return bool(rsi(c).iloc[-1] > rule["value"])
    if kind == "volume_spike":  # today against the previous 20 days
        base = v.iloc[-21:-1].mean()
        return bool(base > 0 and v.iloc[-1] > rule["value"] * base)
    if kind == "min_price":
        return bool(c.iloc[-1] >= rule["value"])
    if kind == "min_value":  # average daily traded value over 20 days
        return bool((c * v).iloc[-20:].mean() >= rule["value"])
    raise ValueError(f"unknown rule {kind}")


def matches(df, rules):
    return bool(rules) and len(df) >= MIN_BARS and all(check(df, r) for r in rules)


def sentence(rules):
    words = {
        "macd_bull": lambda r: "the daily MACD line crossed above its signal line today",
        "macd_bear": lambda r: "the daily MACD line crossed below its signal line today",
        "price_cross_above_sma": lambda r: f"price crossed above the {r['n']}-day simple moving average today",
        "price_cross_below_sma": lambda r: f"price crossed below the {r['n']}-day simple moving average today",
        "sma_golden_cross": lambda r: f"the {r['fast']}-day SMA crossed above the {r['slow']}-day SMA today",
        "rsi_below": lambda r: f"14-day RSI is below {r['value']}",
        "rsi_above": lambda r: f"14-day RSI is above {r['value']}",
        "volume_spike": lambda r: f"today's volume is more than {r['value']} times the previous 20-day average",
        "min_price": lambda r: f"price is at least {r['value']} rupiah",
        "min_value": lambda r: f"20-day average traded value is at least {r['value']} rupiah",
    }
    return "Indonesia Stock Exchange stocks where " + " and ".join(words[r["type"]](r) for r in rules) + ", include micro caps"
