"""Screener rules. Each takes a daily DataFrame (open, high, low, close, volume) and returns True/False.
A rule's "tf" picks daily (D, the default), weekly (W) or monthly (M) candles."""
import pandas as pd

MIN_BARS = 35
# Candles needed before an indicator is meaningful (moving averages return "no value" by themselves).
NEEDS = {"macd": 35, "rsi": 15, "tsi": 45, "volume": 21, "min_value": 20, "change": 2}

# Rules that describe something happening on a day, so they can look back over several days.
EVENTS = {"macd_bull", "macd_bear", "macd_zero_up", "macd_zero_down", "price_cross_above_sma", "price_cross_below_sma",
          "sma_golden_cross", "sma_cross_below", "ema_cross_above", "ema_cross_below", "rsi_cross_above",
          "rsi_cross_below", "volume_spike", "change_up", "change_down",
          "tsi_bull", "tsi_bear", "tsi_zero_up", "tsi_zero_down"}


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


def tsi(close):
    """True Strength Index (25, 13) with a 7-period signal line."""
    d = close.diff().fillna(0)
    smooth = lambda s: s.ewm(span=25, adjust=False).mean().ewm(span=13, adjust=False).mean()
    line = (100 * smooth(d) / smooth(d.abs())).fillna(0)
    return line, line.ewm(span=7, adjust=False).mean()


def stochastic(df, k=14, smooth=1, d=3):
    """%K and %D, 0 to 100."""
    low, high = df["low"].rolling(k).min(), df["high"].rolling(k).max()
    fast = (100 * (df["close"] - low) / (high - low)).where(high > low, 50).where(low.notna())
    line = fast.rolling(smooth).mean()
    return line, line.rolling(d).mean()


def candles(df, tf):
    """Daily bars grouped into weeks or months. The current one is unfinished until the period ends."""
    if tf == "D":
        return df
    how = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    return df.resample({"W": "W-FRI", "M": "MS"}[tf]).agg(how).dropna()


def ema(s, n):
    return s.ewm(span=int(n), adjust=False, min_periods=int(n)).mean()


def crossed_up(a, b):
    return bool(a.iloc[-2] <= b.iloc[-2] and a.iloc[-1] > b.iloc[-1])


def check(df, rule):
    """For events, "within" counts candles back (1 = the latest one only)."""
    df = candles(df, rule.get("tf", "D"))
    need = next((n for k, n in NEEDS.items() if rule["type"].startswith(k)), 2)
    if len(df) < need:
        return False
    days = int(rule.get("within", 1)) if rule["type"] in EVENTS else 1
    return any(check_latest(df.iloc[:len(df) - back], rule) for back in range(min(days, len(df) - need + 1)))


def check_latest(df, rule):
    c, v = df["close"], df["volume"]
    kind = rule["type"]
    if kind.startswith("tsi_"):
        line, signal = tsi(c)
        zero = line * 0
        if kind in ("tsi_bull", "tsi_bear"):
            return crossed_up(line, signal) if kind == "tsi_bull" else crossed_up(signal, line)
        if kind in ("tsi_zero_up", "tsi_zero_down"):
            return crossed_up(line, zero) if kind == "tsi_zero_up" else crossed_up(zero, line)
        if kind in ("tsi_above_signal", "tsi_below_signal"):
            return bool(line.iloc[-1] > signal.iloc[-1] if kind == "tsi_above_signal" else line.iloc[-1] < signal.iloc[-1])
        return bool(line.iloc[-1] > rule["value"] if kind == "tsi_above" else line.iloc[-1] < rule["value"])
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
    if kind in ("macd_zero_up", "macd_zero_down"):
        line = macd(c)[0]
        zero = line * 0
        return crossed_up(line, zero) if kind == "macd_zero_up" else crossed_up(zero, line)
    if kind == "sma_cross_below":
        return crossed_up(sma(c, rule["slow"]), sma(c, rule["fast"]))
    if kind in ("ema_cross_above", "ema_cross_below"):
        a, b = ema(c, rule["fast"]), ema(c, rule["slow"])
        return crossed_up(a, b) if kind == "ema_cross_above" else crossed_up(b, a)
    if kind in ("rsi_cross_above", "rsi_cross_below"):
        r = rsi(c)
        level = r * 0 + rule["value"]
        return crossed_up(r, level) if kind == "rsi_cross_above" else crossed_up(level, r)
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
    words.update({
        "macd_zero_up": lambda r: "the daily MACD line crossed above zero today",
        "macd_zero_down": lambda r: "the daily MACD line crossed below zero today",
        "sma_cross_below": lambda r: f"the {r['fast']}-day SMA crossed below the {r['slow']}-day SMA today",
        "ema_cross_above": lambda r: f"the {r['fast']}-day EMA crossed above the {r['slow']}-day EMA today",
        "ema_cross_below": lambda r: f"the {r['fast']}-day EMA crossed below the {r['slow']}-day EMA today",
        "rsi_cross_above": lambda r: f"14-day RSI crossed above {r['value']} today",
        "rsi_cross_below": lambda r: f"14-day RSI crossed below {r['value']} today",
    })

    for kind, text in (("tsi_bull", "TSI crossed above its signal line today"), ("tsi_bear", "TSI crossed below its signal line today"),
                       ("tsi_zero_up", "TSI crossed above zero today"), ("tsi_zero_down", "TSI crossed below zero today"),
                       ("tsi_above_signal", "TSI is above its signal line"), ("tsi_below_signal", "TSI is below its signal line")):
        words[kind] = lambda r, text=text: text
    words["tsi_above"] = lambda r: f"TSI is above {r['value']}"
    words["tsi_below"] = lambda r: f"TSI is below {r['value']}"

    def phrase(r):
        text, days = words[r["type"]](r), int(r.get("within", 1))
        if r["type"] in EVENTS and days > 1:
            text = text.replace(" today", "").replace("today's ", "") + f" on any of the last {days} trading days"
        return text

    return "Indonesia Stock Exchange stocks where " + " and ".join(phrase(r) for r in rules) + ", include micro caps"
