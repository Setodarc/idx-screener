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


def ema(s, n):
    return s.ewm(span=int(n), adjust=False, min_periods=int(n)).mean()


def crossed_up(a, b):
    return bool(a.iloc[-2] <= b.iloc[-2] and a.iloc[-1] > b.iloc[-1])


def check(df, rule):
    c, v = df["close"], df["volume"]
    kind = rule["type"]
    if kind in ("macd_bull", "macd_bear"):
        line, signal = macd(c)
        return crossed_up(line, signal) if kind == "macd_bull" else crossed_up(signal, line)
    if kind in ("macd_above_signal", "macd_below_signal", "macd_above_zero"):
        line, signal = macd(c)
        if kind == "macd_above_zero":
            return bool(line.iloc[-1] > 0)
        return bool(line.iloc[-1] > signal.iloc[-1] if kind == "macd_above_signal" else line.iloc[-1] < signal.iloc[-1])
    if kind == "price_above_sma":
        return bool(c.iloc[-1] > sma(c, rule["n"]).iloc[-1])
    if kind == "price_below_sma":
        return bool(c.iloc[-1] < sma(c, rule["n"]).iloc[-1])
    if kind in ("sma_above_sma", "sma_below_sma", "ema_above_ema", "ema_below_ema"):
        avg = ema if kind.startswith("ema") else sma
        a, b = avg(c, rule["fast"]).iloc[-1], avg(c, rule["slow"]).iloc[-1]
        return bool(a > b if "above" in kind else a < b)  # False if there isn't enough history
    if kind in ("change_up", "change_down"):  # today against the previous close, in percent
        change = (c.iloc[-1] / c.iloc[-2] - 1) * 100
        return bool(change > rule["value"] if kind == "change_up" else change < -rule["value"])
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
        "macd_above_signal": lambda r: "the daily MACD line is above its signal line",
        "macd_below_signal": lambda r: "the daily MACD line is below its signal line",
        "macd_above_zero": lambda r: "the daily MACD line is above zero",
        "price_above_sma": lambda r: f"price is above the {r['n']}-day simple moving average",
        "price_below_sma": lambda r: f"price is below the {r['n']}-day simple moving average",
        "sma_above_sma": lambda r: f"the {r['fast']}-day SMA is higher than the {r['slow']}-day SMA",
        "sma_below_sma": lambda r: f"the {r['fast']}-day SMA is lower than the {r['slow']}-day SMA",
        "ema_above_ema": lambda r: f"the {r['fast']}-day EMA is higher than the {r['slow']}-day EMA",
        "ema_below_ema": lambda r: f"the {r['fast']}-day EMA is lower than the {r['slow']}-day EMA",
        "change_up": lambda r: f"price is up more than {r['value']}% today",
        "change_down": lambda r: f"price is down more than {r['value']}% today",
        "rsi_below": lambda r: f"14-day RSI is below {r['value']}",
        "rsi_above": lambda r: f"14-day RSI is above {r['value']}",
        "volume_spike": lambda r: f"today's volume is more than {r['value']} times the previous 20-day average",
        "min_price": lambda r: f"price is at least {r['value']} rupiah",
        "min_value": lambda r: f"20-day average traded value is at least {r['value']} rupiah",
    }
    return "Indonesia Stock Exchange stocks where " + " and ".join(words[r["type"]](r) for r in rules) + ", include micro caps"
