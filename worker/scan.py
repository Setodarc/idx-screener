"""Daily scan (and "Run now"). Logs must not contain emails, keys or results: they can be public."""
import base64
import json
import os
import re
import smtplib
import time
import tempfile
from datetime import datetime, timezone
from email.message import EmailMessage
from zoneinfo import ZoneInfo

import requests
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import indicators
from analysis import DISCLAIMER, add_analysis
from report import make_pdf
from sources import Arthara, SourceError, Yahoo, qanvo_query

KEEP_DAYS = 10
MAX_MATCHES = 300


class Supabase:
    def __init__(self, url, key):
        self.url = url.rstrip("/")
        self.http = requests.Session()
        self.http.headers["apikey"] = key
        if key.startswith("eyJ"):
            self.http.headers["Authorization"] = f"Bearer {key}"

    def call(self, method, path, **kw):
        r = self.http.request(method, self.url + path, timeout=90, **kw)
        if not r.ok:
            raise RuntimeError(f"Supabase {method} {path.split('?')[0]} failed: {r.status_code}")
        return r

    def rows(self, table, **params):
        return self.call("GET", f"/rest/v1/{table}", params=params).json()


def decrypt(blob, aad):
    raw = base64.b64decode(blob)
    return AESGCM(base64.b64decode(os.environ["ENC_KEY"])).decrypt(raw[:12], raw[12:], aad.encode()).decode()


def user_keys(db, uid):
    return {r["provider"]: decrypt(r["cipher"], f"{uid}:{r['provider']}")
            for r in db.rows("user_keys", user_id=f"eq.{uid}", select="provider,cipher")}


def why(e):
    return str(e) if isinstance(e, SourceError) else f"unexpected {type(e).__name__}"


def run_screener(s, keys, arthara, yahoo, day):
    """Rules: Arthara (if there is a key), then Yahoo, then Qanvo. Plain English: Qanvo only."""
    out = {"name": s["name"], "source": None, "matches": [], "notes": [], "error": None, "symbols": [], "partial": False}
    failures = []
    years, daily_only = 1, True
    if s["mode"] == "rules":
        timeframes = {r.get("tf", "D") for r in s["rules"]}
        years = 10 if "M" in timeframes else 5 if "W" in timeframes else 1
        daily_only = years == 1 and not any(r["type"].startswith("tsi") for r in s["rules"])
        first = arthara if years == 1 else None  # weekly and monthly need more than a year of history
        for src in [x for x in (first, yahoo) if x]:
            try:
                universe = src.universe()
                frames = src.history(universe, years) if years > 1 else src.history(universe)
                fresh = {k: f for k, f in frames.items() if day is None or f.index[-1].date() == day}
                if len(fresh) < 0.5 * len(universe):
                    raise SourceError(f"{src.name} had today's data for only {len(fresh)} of {len(universe)} stocks")
                out.update(source=src.name, symbols=[k for k, f in fresh.items() if indicators.matches(f, s["rules"])])
                out["partial"] = len(fresh) < 0.9 * len(universe)
                if len(fresh) < len(universe):
                    out["notes"].append(f"{len(universe) - len(fresh)} stocks had no data for this day "
                                        "(suspended, not traded or not downloaded) and were not checked.")
                if day is None and fresh:
                    out["notes"].append(f"Latest prices are from {max(f.index[-1] for f in fresh.values()):%Y-%m-%d}; "
                                        "during market hours the day is not finished.")
                break
            except Exception as e:
                failures.append(why(e))
    if not out["source"] and "qanvo" in keys and daily_only:  # Qanvo can't be trusted with TSI or W/M
        try:
            query = s["query"] if s["mode"] == "plain" else indicators.sentence(s["rules"])
            symbols, incomplete, info = qanvo_query(keys["qanvo"], query)
            stale = day is not None and info["as_of"] != str(day)
            dated = f"Qanvo's prices are from {info['as_of']}" if info["as_of"] else "Qanvo didn't give a price date"
            if info["credits"] is not None:
                out["notes"].append(f"Qanvo credits left: {info['credits']}.")
            if stale and s["mode"] == "rules":
                raise SourceError(dated)
            if stale:
                out["notes"].append(f"WARNING: {dated}, so these may not be matches for {day}.")
                out["partial"] = True
            elif day is None:
                out["notes"].append(dated + ".")
            out.update(source="Qanvo", symbols=symbols)
            if incomplete:
                out["notes"].append("Qanvo did not return the full list.")
                out["partial"] = True
        except Exception as e:
            failures.append(why(e))
    if not out["source"]:
        fallback = "plain-English screeners need a Qanvo key" if s["mode"] == "plain" else "no data source worked"
        out["error"] = "; ".join(failures) or fallback
        return out
    if failures:
        out["notes"].append(f"Fell back to {out['source']} because: {'; '.join(failures)}")
    if len(out["symbols"]) > MAX_MATCHES:
        out["notes"].append(f"Showing the first {MAX_MATCHES} of {len(out['symbols'])} matches.")
        out["symbols"] = out["symbols"][:MAX_MATCHES]
        out["partial"] = True
    return out


def add_prices(sections, arthara, yahoo):
    """Charts and prices: Arthara first, then Yahoo."""
    wanted = list(dict.fromkeys(sym for s in sections for sym in s["symbols"]))
    frames, used = {}, {}
    for src in [x for x in (arthara, yahoo) if x]:
        missing = [w for w in wanted if w not in frames]
        if not missing:
            break
        try:
            for k, f in src.history(missing).items():
                frames[k], used[k] = f, src.name
        except Exception as e:
            print(f"price source {src.name} failed: {type(e).__name__}")
    for s in sections:
        for sym in s["symbols"]:
            f = frames.get(sym)
            m = {"symbol": sym, "close": None, "change": None, "spark": [], "source": used.get(sym)}
            if f is not None and len(f) > 1:
                c = f["close"]
                m.update(close=float(c.iloc[-1]), change=round(float(c.iloc[-1] / c.iloc[-2] - 1) * 100, 2),
                         spark=[round(float(v), 2) for v in c.tail(60)])
            s["matches"].append(m)
        names = sorted({used[x] for x in s["symbols"] if x in used})
        if names:
            s["notes"].append("Prices and charts from " + " and ".join(names) + ".")
    return frames


def send_email(to, subject, text, pdf_path):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = os.environ["SMTP_USER"], to, subject
    msg.set_content(text)
    with open(pdf_path, "rb") as f:
        msg.add_attachment(f.read(), maintype="application", subtype="pdf", filename=os.path.basename(pdf_path))
    for attempt in range(3):  # the mail server sometimes drops the connection
        step = "connect"
        try:
            with smtplib.SMTP_SSL(os.environ.get("SMTP_HOST") or "smtp.gmail.com", 465, timeout=60) as s:
                step = "login"
                s.login(os.environ["SMTP_USER"].strip(), os.environ["SMTP_PASS"].replace(" ", "").strip())
                step = "send"
                s.send_message(msg)
            return
        except (smtplib.SMTPServerDisconnected, ConnectionError, TimeoutError) as e:
            print(f"mail attempt {attempt + 1} dropped at {step}: {hide(e)}")
            if attempt == 2:
                raise
            time.sleep(20)


def hide(e):
    """A server message with addresses removed, because the run logs are public."""
    return re.sub(r"\S*@\S*", "[address]", str(e))[:200]


def send_push(db, uid, title, body):
    from pywebpush import WebPushException, webpush
    for sub in db.rows("push_subs", user_id=f"eq.{uid}"):
        try:
            webpush({"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}},
                    json.dumps({"title": title, "body": body}),
                    vapid_private_key=os.environ["VAPID_PRIVATE_KEY"],
                    vapid_claims={"sub": "mailto:" + os.environ["SMTP_USER"]}, ttl=86400, timeout=30)
        except WebPushException as e:
            if e.response is not None and e.response.status_code in (404, 410):
                db.call("DELETE", "/rest/v1/push_subs", params={"endpoint": f"eq.{sub['endpoint']}"})
            else:
                print("a notification failed")


def prune(db, uid):
    old = db.rows("reports", user_id=f"eq.{uid}", select="trade_date,pdf_path",
                  order="trade_date.desc", offset=KEEP_DAYS)
    for r in old:
        if r["pdf_path"]:
            db.call("DELETE", "/storage/v1/object/reports", json={"prefixes": [r["pdf_path"]]})
        db.call("DELETE", "/rest/v1/reports", params={"user_id": f"eq.{uid}", "trade_date": f"eq.{r['trade_date']}"})


def daily_report(db, profile, day, yahoo):
    uid = profile["id"]
    if db.rows("reports", user_id=f"eq.{uid}", trade_date=f"eq.{day}", status="neq.failed"):
        return
    screeners = db.rows("screeners", user_id=f"eq.{uid}", enabled="eq.true", order="created_at")
    if not screeners:
        return
    keys = user_keys(db, uid)
    arthara = Arthara(keys["arthara"]) if "arthara" in keys else None
    sections = [run_screener(s, keys, arthara, yahoo, day) for s in screeners]
    frames = add_prices(sections, arthara, yahoo)
    analyses = add_analysis(sections, frames, keys.get("gemini"))

    bad = [s for s in sections if s["error"]]
    partial = bad or any(s["partial"] for s in sections)
    status = "failed" if len(bad) == len(sections) else "partial" if partial else "complete"
    total = sum(len(s["matches"]) for s in sections)
    headline = f"{total} matches across {len(sections) - len(bad)} screeners"
    if bad:
        headline += f", {len(bad)} not run"

    with tempfile.TemporaryDirectory() as tmp:
        pdf = os.path.join(tmp, f"screener-{day}.pdf")
        make_pdf(pdf, day, sections, frames, analyses)
        path = f"{uid}/screener-{day}.pdf"
        with open(pdf, "rb") as f:
            db.call("POST", f"/storage/v1/object/reports/{path}", data=f.read(),
                    headers={"Content-Type": "application/pdf", "x-upsert": "true"})
        summary = [{k: v for k, v in s.items() if k != "symbols"} for s in sections]
        db.call("POST", "/rest/v1/reports", headers={"Prefer": "resolution=merge-duplicates"},
                json={"user_id": uid, "trade_date": str(day), "status": status, "summary": summary, "pdf_path": path})
        for s, sec in zip(screeners, sections):
            save_result(db, s["id"], sec)
        if profile["email_on"]:
            try:
                email = db.call("GET", f"/auth/v1/admin/users/{uid}").json()["email"]
                text = headline + ".\n\n" + "\n".join(
                    f"{s['name']}: " + (f"NOT RUN ({s['error']})" if s["error"] else
                                        ", ".join(m["symbol"] + (f" [{m['analysis']['call']}]" if "analysis" in m else "") for m in s["matches"]) or "no matches")
                    + "".join(f"\n  {n}" for n in s["notes"] if n.startswith("WARNING")) for s in sections)
                text += "\n\n" + DISCLAIMER
                send_email(email, f"Screener report {day}: {headline}", text, pdf)
            except Exception as e:
                print(f"an email failed: {type(e).__name__}")
    if profile["push_on"]:
        try:
            send_push(db, uid, f"Screener report {day}", headline)
        except Exception as e:
            print(f"notifications failed: {type(e).__name__}")
    prune(db, uid)


def resend(db):
    """Emails the owner (the first account) their newest report again. Never emails anyone else."""
    users = db.call("GET", "/auth/v1/admin/users", params={"per_page": 1000}).json()["users"]
    owner = min(users, key=lambda u: u["created_at"])
    found = db.rows("reports", user_id=f"eq.{owner['id']}", pdf_path="not.is.null",
                    order="trade_date.desc", limit="1")
    if not found:
        raise SystemExit("The first account has no report to send.")
    day = found[0]["trade_date"]
    with tempfile.TemporaryDirectory() as tmp:
        pdf = os.path.join(tmp, f"screener-{day}.pdf")
        with open(pdf, "wb") as f:
            f.write(db.call("GET", f"/storage/v1/object/reports/{found[0]['pdf_path']}").content)
        print(f"sending the report of {day}, PDF {os.path.getsize(pdf) // 1024} KB")
        sender, password = os.environ.get("SMTP_USER", "").strip(), os.environ.get("SMTP_PASS", "").replace(" ", "").strip()
        print("sender is a gmail address:", bool(re.fullmatch(r"[^@\s]+@(gmail|googlemail)\.com", sender, re.I)))
        print("password has the form of a Google app password:", bool(re.fullmatch(r"[a-z]{16}", password)))
        try:
            send_email(owner["email"], f"Screener report {day}", "Your report is attached.\n\n" + DISCLAIMER, pdf)
        except Exception as e:
            raise SystemExit(f"the email failed: {type(e).__name__} {getattr(e, 'smtp_code', '')} {hide(getattr(e, 'smtp_error', ''))}")
    print("the email was accepted by the mail server")


def save_result(db, screener_id, sec):
    db.call("PATCH", "/rest/v1/screeners", params={"id": f"eq.{screener_id}"}, json={
        "last_run_at": datetime.now(timezone.utc).isoformat(),
        "last_count": None if sec["error"] else len(sec["matches"]),
        "last_result": {k: v for k, v in sec.items() if k != "symbols"}})


def run_now(db, uid, screener_id, yahoo):
    found = db.rows("screeners", id=f"eq.{screener_id}", user_id=f"eq.{uid}")
    if not found:
        return
    keys = user_keys(db, uid)
    arthara = Arthara(keys["arthara"]) if "arthara" in keys else None
    sec = run_screener(found[0], keys, arthara, yahoo, None)
    frames = add_prices([sec], arthara, yahoo)
    add_analysis([sec], frames, keys.get("gemini"))
    save_result(db, screener_id, sec)


def trading_day(yahoo, today):
    """Today's date if IDX traded today, else None (holiday, or data not ready)."""
    try:
        bars = yahoo.history(["^JKSE"]).get("^JKSE")
    except Exception:
        bars = None
    if bars is None:
        return today  # can't tell; each source still has to show today's data
    return today if bars.index[-1].date() == today else None


def main():
    db = Supabase(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SECRET_KEY"])
    yahoo = Yahoo()
    if os.environ.get("RESEND") == "true":
        resend(db)
        return
    if os.environ.get("RUN_USER_ID"):
        run_now(db, os.environ["RUN_USER_ID"], os.environ["RUN_SCREENER_ID"], yahoo)
        return
    now = datetime.now(ZoneInfo("Asia/Jakarta"))
    if now.weekday() >= 5 or now.hour < 16 or (now.hour == 16 and now.minute < 30):
        print("Not after a weekday close; nothing to do.")
        return
    day = trading_day(yahoo, now.date())
    if not day:
        print("No data for today (market holiday or data not ready).")
        return
    errors = 0
    for profile in db.rows("profiles", select="id,email_on,push_on"):
        try:
            daily_report(db, profile, day, yahoo)
        except Exception as e:
            errors += 1
            print(f"one user's report failed: {type(e).__name__}")
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
