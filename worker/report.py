"""PDF report: summary pages, then one daily chart per matching stock."""
import textwrap

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages

from analysis import DISCLAIMER, percent, ratios
from indicators import macd, sma, stochastic, tsi

MAX_CHARTS = 120
A4 = (8.27, 11.69)


def summary_lines(day, sections):
    lines = [("Daily screener report", 16), (f"Trading day {day}", 11), ("", 10)]
    for s in sections:
        lines.append((s["name"].replace("$", r"\$"), 12))
        if s["error"]:
            lines.append((f"NOT RUN: {s['error']}", 9))
        else:
            lines.append((f"{len(s['matches'])} match(es). Screened by {s['source']}.", 9))
            for note in s["notes"]:
                lines.append((note, 9))
            for m in s["matches"]:
                price = "no price data" if m["close"] is None else f"close {m['close']:,.0f}   {m['change']:+.2f}%"
                call = m["analysis"]["call"] if "analysis" in m else ""
                lines.append((f"    {m['symbol']:<10} {price}   {call}", 9))
        lines.append(("", 10))
    for part in DISCLAIMER.split("\n"):
        lines += [(x, 8) for x in textwrap.wrap(part, 105)]
    return lines


def make_pdf(path, day, sections, frames, analyses=None):
    analyses = analyses or {}
    with PdfPages(path) as pdf:
        fig, y = plt.figure(figsize=A4), 0.95
        for text, size in summary_lines(day, sections):
            if y < 0.05:
                pdf.savefig(fig); plt.close(fig)
                fig, y = plt.figure(figsize=A4), 0.95
            fig.text(0.08, y, text, fontsize=size, parse_math=True)
            y -= size / 600
        pdf.savefig(fig); plt.close(fig)

        symbols = list(dict.fromkeys(m["symbol"] for s in sections for m in s["matches"] if m["symbol"] in frames))
        for symbol in symbols[:MAX_CHARTS]:
            pdf.savefig(chart(symbol, frames[symbol], analyses.get(symbol))); plt.close("all")
        if len(symbols) > MAX_CHARTS:
            fig = plt.figure(figsize=A4)
            fig.text(0.08, 0.9, f"Charts are shown for the first {MAX_CHARTS} of {len(symbols)} stocks.")
            pdf.savefig(fig); plt.close(fig)


def chart(symbol, full, a=None):
    line, signal = macd(full["close"])
    df = full.tail(90)
    x = range(len(df))
    fig, (price, vol, m, t, st) = plt.subplots(5, 1, figsize=(11.69, 8.27), sharex=True,
                                           gridspec_kw={"height_ratios": [3, 0.9, 1, 1, 1]})
    colors = ["#15803d" if c >= o else "#b91c1c" for o, c in zip(df["open"], df["close"])]
    price.vlines(x, df["low"], df["high"], color=colors, linewidth=0.8)
    price.vlines(x, df[["open", "close"]].min(axis=1), df[["open", "close"]].max(axis=1), color=colors, linewidth=4)
    for n, color in ((10, "#22c55e"), (20, "#ef4444"), (50, "#2563eb")):
        price.plot(x, sma(full["close"], n).tail(90).values, color=color, linewidth=1.3, label=f"SMA {n}")
    low, high = price.get_ylim()
    price.set_ylim(low, high + (high - low) * 0.12)  # room for the legend
    price.legend(loc="upper left", frameon=False, ncol=3, fontsize=8)
    price.set_title(f"{symbol}  daily  (to {df.index[-1]:%d %b %Y})", loc="left")
    vol.bar(x, df["volume"], color=colors); vol.set_ylabel("Volume")
    vol.plot(x, sma(full["volume"], 20).tail(90).values, color="#111827", linewidth=1.2, label="Average volume (20 days)")
    vol.set_ylim(0, vol.get_ylim()[1] * 1.35)  # room for the legend
    vol.legend(loc="upper left", frameon=False, fontsize=8)
    m.plot(x, line.tail(90).values, label="MACD"); m.plot(x, signal.tail(90).values, label="Signal")
    m.axhline(0, color="#999", linewidth=0.6); m.legend(loc="upper left", frameon=False, ncol=2, fontsize=8)
    strength, trigger = tsi(full["close"])
    t.plot(x, strength.tail(90).values, label="TSI (25, 13)"); t.plot(x, trigger.tail(90).values, label="TSI signal (7)")
    t.axhline(0, color="#999", linewidth=0.6); t.legend(loc="upper left", frameon=False, ncol=2, fontsize=8)
    k, d = stochastic(full)
    st.plot(x, k.tail(90).values, label="Stochastic %K (14, 1)"); st.plot(x, d.tail(90).values, label="%D (3)")
    for level in (20, 80):  # oversold and overbought
        st.axhline(level, color="#999", linewidth=0.6, linestyle="--")
    st.set_ylim(0, 165); st.set_yticks([20, 80]); st.legend(loc="upper left", frameon=False, ncol=2, fontsize=8)
    for panel in (m, t):  # room for the legend
        low, high = panel.get_ylim()
        panel.set_ylim(low, high + (high - low) * 0.6)
    ticks = list(range(0, len(df), 15))
    m.set_xticks(ticks, [f"{df.index[i]:%d %b}" for i in ticks])
    if not a:
        fig.tight_layout()
        return fig
    marks = [(x, "#15803d", "--", f"S{i}") for i, x in enumerate(a["support"], 1)] + [(x, "#b91c1c", "--", f"R{i}") for i, x in enumerate(a["resistance"], 1)]
    marks += [(x, "#7c3aed", ":", f"Fib {p}") for p, x in a["fib"]["levels"].items()]
    for value, color, style, _ in marks:
        price.axhline(value, color=color, linestyle=style, linewidth=0.8)
    low, high = price.get_ylim()
    gap, previous = (high - low) * 0.06, None
    for value, color, _, label in sorted(marks, key=lambda x: x[0]):  # keep nearby labels from printing over each other
        previous = value if previous is None else max(value, previous + gap)
        extra = "" if label.startswith("Fib") else f" ({percent(value, a['close'])})"
        price.annotate(f"{label} {value:,}{extra}", (1.0, previous), xycoords=("axes fraction", "data"),
                       fontsize=6.5, color=color, va="center")
    extra = "".join(f"   {name} {value:.2f} : 1" for name, value in ratios(a["close"], a["support"], a["resistance"]))
    price.set_title(f"TREND: {a['call']}{extra}", loc="right", fontweight="bold")
    fib = a["fib"]
    text = textwrap.fill(a["text"], 185).replace("$", r"\$")
    text += f"\nFibonacci of the {fib['swing']} swing {fib['low']:,} to {fib['high']:,} (last 120 days)."
    fig.text(0.02, 0.2, text, fontsize=8, va="top")
    fig.text(0.02, 0.07, "\n".join(textwrap.fill(x, 210) for x in DISCLAIMER.split("\n")), fontsize=6, va="top", color="#555")
    fig.tight_layout(rect=(0, 0.22, 0.91, 1))
    return fig
