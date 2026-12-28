"""PDF report: summary pages, then one daily chart per matching stock."""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages

from indicators import macd, sma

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
                lines.append((f"    {m['symbol']:<10} {price}", 9))
        lines.append(("", 10))
    lines.append(("For information only. This is not investment advice.", 8))
    return lines


def make_pdf(path, day, sections, frames):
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
            pdf.savefig(chart(symbol, frames[symbol])); plt.close("all")
        if len(symbols) > MAX_CHARTS:
            fig = plt.figure(figsize=A4)
            fig.text(0.08, 0.9, f"Charts are shown for the first {MAX_CHARTS} of {len(symbols)} stocks.")
            pdf.savefig(fig); plt.close(fig)


def chart(symbol, full):
    line, signal = macd(full["close"])
    df = full.tail(90)
    x = range(len(df))
    fig, (price, vol, m) = plt.subplots(3, 1, figsize=(11.69, 8.27), sharex=True,
                                        gridspec_kw={"height_ratios": [3, 1, 1.3]})
    colors = ["#15803d" if c >= o else "#b91c1c" for o, c in zip(df["open"], df["close"])]
    price.vlines(x, df["low"], df["high"], color=colors, linewidth=0.8)
    price.vlines(x, df[["open", "close"]].min(axis=1), df[["open", "close"]].max(axis=1), color=colors, linewidth=4)
    for n in (20, 50):
        price.plot(x, sma(full["close"], n).tail(90).values, linewidth=1, label=f"SMA {n}")
    price.legend(loc="upper left", frameon=False)
    price.set_title(f"{symbol}  daily  (to {df.index[-1]:%d %b %Y})", loc="left")
    vol.bar(x, df["volume"], color=colors); vol.set_ylabel("Volume")
    m.plot(x, line.tail(90).values, label="MACD"); m.plot(x, signal.tail(90).values, label="Signal")
    m.axhline(0, color="#999", linewidth=0.6); m.legend(loc="upper left", frameon=False)
    ticks = list(range(0, len(df), 15))
    m.set_xticks(ticks, [f"{df.index[i]:%d %b}" for i in ticks])
    fig.tight_layout()
    return fig
