"""Rule-based analysis of one stock: levels, Fibonacci, and a trend label (uptrend / downtrend / mixed)."""
import json
import re

import requests

from indicators import macd, rsi, sma

TOP_N = 20
DISCLAIMER = ("DISCLAIMER: Trend labels are produced automatically from price data by fixed technical rules, "
              "for personal information and education only. This is not investment advice, a recommendation "
              "or an offer to buy or sell any security, and not the work of a licensed investment adviser. "
              "Data may be late or wrong. Do your own research; you bear all decisions and losses.\n"
              "SANGGAHAN: Label tren dibuat otomatis dan bukan nasihat investasi, rekomendasi, ajakan membeli "
              "atau menjual efek. Keputusan dan risiko sepenuhnya ada pada Anda (DYOR).")


def pivots(series, high, window=5):
    """Swing highs (or lows): the extreme of the 5 days either side."""
    roll = series.rolling(2 * window + 1, center=True)
    return series[series == (roll.max() if high else roll.min())].dropna()


def levels(df):
    d = df.tail(120)
    close = float(d["close"].iloc[-1])
    points = sorted(float(v) for v in list(pivots(d["high"], True)) + list(pivots(d["low"], False))
                    + [d["high"].max(), d["low"].min()])
    groups = []
    for p in points:  # merge levels within 2%
        if groups and p <= groups[-1][0] * 1.02:
            groups[-1].append(p)
        else:
            groups.append([p])
    merged = [round(sum(g) / len(g)) for g in groups]
    support = sorted((x for x in merged if x < close), reverse=True)[:2]
    resistance = sorted(x for x in merged if x > close)[:2]
    return support, resistance


def fibonacci(df):
    d = df.tail(120).reset_index(drop=True)
    hi, lo = float(d["high"].max()), float(d["low"].min())
    rising = d["high"].idxmax() > d["low"].idxmin()  # which came last decides the direction
    return {"swing": "up" if rising else "down", "low": round(lo), "high": round(hi),
            "levels": {p: round(hi - (hi - lo) * r if rising else lo + (hi - lo) * r)
                       for p, r in (("38.2%", .382), ("50%", .5), ("61.8%", .618))}}


def analyze(df):
    if len(df) < 60:
        return None
    c, v = df["close"], df["volume"]
    close = float(c.iloc[-1])
    line, signal = macd(c)
    r = float(rsi(c).iloc[-1])
    s20, s50 = float(sma(c, 20).iloc[-1]), float(sma(c, 50).iloc[-1])
    checks = [(close > s20, "price above SMA20", "price at or below SMA20"),
              (s20 > s50, "SMA20 above SMA50", "SMA20 at or below SMA50"),
              (line.iloc[-1] > signal.iloc[-1], "MACD above signal", "MACD at or below signal"),
              (line.iloc[-1] > 0, "MACD above zero", "MACD at or below zero"),
              (r > 50, "RSI above 50", "RSI at or below 50")]
    score = sum(1 if ok else -1 for ok, _, _ in checks)
    call = "UPTREND" if score >= 3 else "DOWNTREND" if score <= -3 else "MIXED"
    note = "RSI is overbought." if r > 70 else "RSI is oversold." if r < 30 else ""
    support, resistance = levels(df)
    base = v.iloc[-21:-1].mean()
    out = {"call": call, "score": score, "close": round(close), "rsi": round(r), "support": support,
           "resistance": resistance, "fib": fibonacci(df), "as_of": f"{df.index[-1]:%Y-%m-%d}",
           "volume_ratio": round(float(v.iloc[-1] / base), 1) if base > 0 else 0,
           "reasons": [yes if ok else no for ok, yes, no in checks]}
    watch = ""
    if call == "UPTREND" and support:
        watch = f"This view weakens on a close below support {support[0]:,}."
    elif call == "DOWNTREND" and resistance:
        watch = f"This view weakens on a close above resistance {resistance[0]:,}."
    fmt = lambda xs, k: " and ".join(f"{k}{i} {x:,} ({percent(x, close)})" for i, x in enumerate(xs, 1)) or "none in the last 120 days"
    pairs = ratios(out["close"], support, resistance)
    if pairs:
        shown = ", ".join(f"{name} {value:.2f} to 1" for name, value in pairs)
        watch = f"{watch} Profit/loss ratio: {shown}.".strip()
    out["text"] = " ".join(x for x in (
        f"Trend {call}: {', '.join(out['reasons'])}. RSI is {out['rsi']}; volume is "
        f"{out['volume_ratio']}x its 20-day average.", note, f"Support (downside): {fmt(support, 'S')}. Resistance (upside): {fmt(resistance, 'R')}.",
        watch) if x)
    return out


def percent(level, close):
    """Distance from the latest close: positive is upside, negative is downside."""
    return f"{(level / close - 1) * 100:+.1f}%"


def profit_loss(close, support, resistance, i=0):
    """Upside to resistance i+1 divided by downside to support i+1 (i=0 is the nearest); None if either is missing."""
    if len(support) <= i or len(resistance) <= i or close <= support[i]:
        return None
    return (resistance[i] - close) / (close - support[i])


def ratios(close, support, resistance):
    """[("R1/S1", value), ("R2/S2", value)] for the pairs that exist."""
    found = [(f"R{i + 1}/S{i + 1}", profit_loss(close, support, resistance, i)) for i in (0, 1)]
    return [(name, value) for name, value in found if value is not None]


def numbers(text):
    return {float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}


def gemini_commentary(key, items):
    """Rewrites the facts as short commentary. Any text with a new number or a different call is dropped."""
    prompt = ("For each stock write 2-3 plain English sentences of technical commentary using ONLY the facts given. "
              "Keep its trend label, write it in capitals, never tell anyone to buy, sell or hold, add no price targets, news or other numbers. "
              'Return JSON {"SYMBOL": "text", ...}.\n' + json.dumps({s: a["text"] for s, a in items.items()}))
    r = requests.post("https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-lite-latest:generateContent",
                      headers={"x-goog-api-key": key}, timeout=90,
                      json={"contents": [{"parts": [{"text": prompt}]}],
                            "generationConfig": {"responseMimeType": "application/json"}})
    r.raise_for_status()
    answer = json.loads(r.json()["candidates"][0]["content"]["parts"][0]["text"])
    for symbol, a in items.items():
        text = answer.get(symbol)
        if not isinstance(text, str):
            continue
        calls = set(re.findall(r"\b(UPTREND|DOWNTREND|MIXED)\b", text))
        advice = re.search(r"\b(buy|sell|hold)(ing|s)?\b", text, re.I)
        if calls == {a["call"]} and not advice and numbers(text) <= numbers(a["text"]):
            a["text"], a["by"] = text.strip(), "Gemini"


def add_analysis(sections, frames, gemini_key=None):
    """Analyses the TOP_N most traded matches of each screener. A failure here never stops a report."""
    done = {}
    for s in sections:
        def traded(m):
            f = frames.get(m["symbol"])
            return float((f["close"] * f["volume"]).tail(20).mean()) if f is not None else 0
        top = sorted(s["matches"], key=traded, reverse=True)[:TOP_N]
        s["matches"].sort(key=traded, reverse=True)
        for m in top:
            symbol = m["symbol"]
            if symbol not in done:
                try:
                    done[symbol] = analyze(frames[symbol]) if symbol in frames else None
                except Exception as e:
                    print(f"one analysis failed: {type(e).__name__}")
                    done[symbol] = None
            if done[symbol]:
                m["analysis"] = done[symbol]
        if len(s["matches"]) > TOP_N:
            s["notes"].append(f"Trend analysis is shown for the {TOP_N} most traded matches.")
    items = {k: a for k, a in done.items() if a}
    if gemini_key and items:
        try:
            gemini_commentary(gemini_key, dict(list(items.items())[:40]))
        except Exception as e:
            print(f"commentary fell back to the template: {type(e).__name__}")
    return items
