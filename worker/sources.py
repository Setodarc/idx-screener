"""Price and screening sources: Qanvo, Arthara, Yahoo."""
import json
import re
import time
from datetime import date, timedelta

import pandas as pd
import requests

COLS = ["open", "high", "low", "close", "volume"]


class SourceError(Exception):
    pass


# ---------- Qanvo (MCP over HTTP) ----------
def qanvo_query(key, query):
    http, ids = requests.Session(), [0]
    http.headers.update({"Accept": "application/json, text/event-stream", "Authorization": f"Bearer {key}"})

    def rpc(method, params, notify=False):
        body = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            ids[0] += 1
            body["id"] = ids[0]
        r = http.post("https://qanvo.app/mcp", json=body, timeout=90)
        if not r.ok:
            raise SourceError(f"Qanvo answered {r.status_code}")
        if r.headers.get("mcp-session-id"):
            http.headers["Mcp-Session-Id"] = r.headers["mcp-session-id"]
        if notify:
            return None
        text = r.content.decode()
        parts = [text] if text.lstrip().startswith("{") else [l[5:] for l in text.splitlines() if l.startswith("data:")]
        for part in parts:
            msg = json.loads(part)
            if msg.get("id") == ids[0]:
                if "error" in msg:
                    raise SourceError(f"Qanvo: {msg['error'].get('message')}")
                return msg["result"]
        raise SourceError("Qanvo sent no answer")

    rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "idx-screener", "version": "1"}})
    rpc("notifications/initialized", {}, notify=True)
    tool = next((t for t in rpc("tools/list", {})["tools"] if t["name"] == "market_query"), None)
    if not tool:
        raise SourceError("Qanvo has no market_query tool any more")
    schema = tool.get("inputSchema", {})
    arg = next((n for n in ("query", "question", "prompt") if n in schema.get("properties", {})),
               (schema.get("required") or ["query"])[0])
    result = rpc("tools/call", {"name": "market_query", "arguments": {arg: query}})
    texts = [c["text"] for c in result.get("content", []) if c.get("type") == "text"]
    if result.get("isError"):
        raise SourceError("Qanvo: " + " ".join(texts)[:200])
    return parse_qanvo(result.get("structuredContent"), texts, query)


def parse_qanvo(structured, texts, query):
    """Returns (yahoo-style symbols, incomplete, info). Raises rather than report a false 'no matches'."""
    roots = [structured] if structured else []
    for t in texts:
        try:
            roots.append(json.loads(t))
        except ValueError:
            pass
    state = {"rows": None, "total": 0, "more": False}

    def walk(v, name=""):
        if isinstance(v, list):
            hits = [r for r in (_lower(x) for x in v if isinstance(x, dict)) if _ticker(r)]
            if hits and len(hits) > len(state["rows"] or []):
                state["rows"] = hits
            if not v and state["rows"] is None and re.fullmatch("results|rows|matches|stocks|data", name, re.I):
                state["rows"] = []
            for x in v:
                walk(x)
        elif isinstance(v, dict):
            cols = v.get("columns")
            cols = [str(c.get("name") if isinstance(c, dict) else c) for c in cols] if isinstance(cols, list) else None
            for k, x in v.items():
                if re.fullmatch("total|total_?count|total_?results|total_?matches|match_?count|row_?count", k, re.I) and isinstance(x, int):
                    state["total"] = max(state["total"], x)
                if re.fullmatch("has_?more|truncated|is_?truncated", k, re.I) and x is True:
                    state["more"] = True
                if cols and k != "columns" and isinstance(x, list) and x and all(isinstance(r, list) for r in x):
                    walk([dict(zip(cols, r)) for r in x], k)  # table form
                else:
                    walk(x, k)

    for root in roots:
        walk(root)
    if state["rows"] is None:
        raise SourceError("Couldn't read Qanvo's answer")
    indo = re.search(r"indonesia|\bidx\b|ihsg|jakarta", query, re.I)
    out = []
    for r in state["rows"]:
        s = _ticker(r).upper().strip()
        exchange = str(r.get("exchange") or r.get("mic") or "")
        idx = re.match("(X?IDX):", s) or re.search(r"\.(JKT|ID)$", s)
        if idx:
            s = re.sub(r"^X?IDX:|\.(JKT|ID)$", "", s) + ".JK"
        elif re.fullmatch("[A-Z]{4}", s) and (re.search("IDX|JK|Jakarta|Indonesia", exchange, re.I) or (indo and not exchange)):
            s += ".JK"
        out.append(s)
    info = {"as_of": None, "credits": None}  # price date and credits left, if Qanvo says
    for root in roots:
        if isinstance(root, dict):
            info["as_of"] = info["as_of"] or str((root.get("asOf") or {}).get("prices") or "")[:10] or None
            left = (root.get("usage") or {}).get("remaining")
            info["credits"] = left if isinstance(left, int) else info["credits"]
    return list(dict.fromkeys(out)), state["more"] or state["total"] > len(state["rows"]), info


TICKER_KEYS = ("symbol", "ticker", "displaysymbol", "displayticker", "tickersymbol", "code")


def _lower(row):
    return {k.lower().replace("_", ""): v for k, v in row.items()}


def _ticker(row):
    keys = list(TICKER_KEYS) + [k for k in row if "ticker" in k or "symbol" in k]
    return next((row[k] for k in keys if isinstance(row.get(k), str) and row[k]), "")


# ---------- Arthara (Indonesia only; one instance per user, never shared) ----------
class Arthara:
    name = "Arthara"
    base = "https://data.arthara.id"

    def __init__(self, key):
        self.http = requests.Session()
        self.http.headers["Authorization"] = f"Bearer {key}"
        self.cache = {}

    def _pages(self, path, params):
        while True:
            for attempt in range(4):
                r = self.http.get(self.base + path, params=params, timeout=60)
                if r.status_code != 429 or attempt == 3:
                    break
                time.sleep(int(r.headers.get("retry-after", "20") or 20))
            if not r.ok:
                raise SourceError(f"Arthara answered {r.status_code}")
            body = r.json()
            yield from body.get("data", [])
            cursor = (body.get("meta") or {}).get("next_cursor")
            if not cursor:
                return
            params = {**params, "cursor": cursor}

    def universe(self):
        rows = self._pages("/v1/tickers", {"limit": 5000})
        return [(r.get("ticker") or r.get("code")) + ".JK" for r in rows
                if str(r.get("status", "")).lower() not in ("delisted",) and not r.get("delisting_date")]

    def history(self, symbols):
        want = [s for s in symbols if s.endswith(".JK") and s not in self.cache]
        start = (date.today() - timedelta(days=365)).isoformat()
        for i in range(0, len(want), 3):  # Investor plan: 3 tickers per request
            batch = [s[:-3] for s in want[i:i + 3]]
            rows = list(self._pages("/v1/prices/daily", {"ticker": ",".join(batch), "from": start, "limit": 1000}))
            for t in batch:
                mine = [r for r in rows if r.get("ticker", batch[0]) == t]
                if mine:
                    df = pd.DataFrame(mine)
                    df.index = pd.to_datetime(df["date"])
                    self.cache[t + ".JK"] = df[COLS].astype(float).sort_index()
            time.sleep(1.05)  # stay under 60 requests a minute
        return {s: self.cache[s] for s in symbols if s in self.cache}


# ---------- Yahoo (unofficial; last resort; downloaded once per run for everyone) ----------
class Yahoo:
    name = "Yahoo"

    def __init__(self):
        self.cache = {}
        self.years = {}
        self._universe = None

    def universe(self):
        if self._universe is None:
            import yfinance as yf
            found, offset = [], 0
            while True:
                page = yf.screen(yf.EquityQuery("eq", ["region", "id"]), size=250, offset=offset)
                quotes = page.get("quotes", [])
                found += [q["symbol"] for q in quotes if q["symbol"].endswith(".JK")]
                offset += 250
                if not quotes or offset >= page.get("total", 0):
                    break
                time.sleep(1)
            if not found:
                raise SourceError("Yahoo returned no list of Indonesian stocks")
            self._universe = sorted(set(found))
        return self._universe

    def history(self, symbols, years=1):
        import yfinance as yf
        want = [s for s in symbols if s not in self.cache or self.years.get(s, 1) < years]
        for i in range(0, len(want), 100):
            batch = want[i:i + 100]
            data = yf.download(batch, period=f"{years}y", interval="1d", group_by="ticker",
                               auto_adjust=False, progress=False, threads=4)
            for s in batch:
                try:
                    df = data[s] if isinstance(data.columns, pd.MultiIndex) else data
                    df = df.rename(columns=str.lower)[COLS].dropna()
                    if len(df):
                        df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
                        self.cache[s], self.years[s] = df, years
                except KeyError:
                    pass
            time.sleep(2)
        return {s: self.cache[s] for s in symbols if s in self.cache}
