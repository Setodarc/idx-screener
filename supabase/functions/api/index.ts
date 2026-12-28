// Edge function "api": everything that needs a secret.
import { createClient } from "https://esm.sh/@supabase/supabase-js@2";

const env = (n: string) => Deno.env.get(n) ?? "";
const cors = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type",
  "Access-Control-Allow-Methods": "POST, OPTIONS",
};
const reply = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { ...cors, "Content-Type": "application/json" } });

const b64 = (u: Uint8Array) => btoa(String.fromCharCode(...u));
const unb64 = (s: string) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
const aes = () => crypto.subtle.importKey("raw", unb64(env("ENC_KEY")), "AES-GCM", false, ["encrypt", "decrypt"]);

async function seal(text: string, aad: string) {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.encrypt(
    { name: "AES-GCM", iv, additionalData: new TextEncoder().encode(aad) }, await aes(), new TextEncoder().encode(text)));
  const out = new Uint8Array(12 + ct.length);
  out.set(iv); out.set(ct, 12);
  return b64(out);
}
async function open(blob: string, aad: string) {
  const raw = unb64(blob);
  return new TextDecoder().decode(await crypto.subtle.decrypt(
    { name: "AES-GCM", iv: raw.slice(0, 12), additionalData: new TextEncoder().encode(aad) }, await aes(), raw.slice(12)));
}

// ---- Qanvo (MCP over HTTP) ----
async function qanvo(key: string, query: string) {
  let session = "", id = 0;
  async function rpc(method: string, params: unknown, notify = false) {
    const res = await fetch("https://qanvo.app/mcp", {
      method: "POST",
      signal: AbortSignal.timeout(60000),
      headers: {
        "Content-Type": "application/json", Accept: "application/json, text/event-stream",
        Authorization: `Bearer ${key}`, ...(session ? { "Mcp-Session-Id": session } : {}),
      },
      body: JSON.stringify({ jsonrpc: "2.0", method, params, ...(notify ? {} : { id: ++id }) }),
    });
    session = res.headers.get("mcp-session-id") ?? session;
    const text = await res.text();
    if (!res.ok) throw new Error(`Qanvo answered ${res.status}`);
    if (notify) return null;
    const msgs = text.trimStart().startsWith("{") ? [text]
      : text.split("\n").filter((l) => l.startsWith("data:")).map((l) => l.slice(5));
    const msg = msgs.map((m) => JSON.parse(m)).find((m) => m.id === id);
    if (!msg) throw new Error("Qanvo sent no answer");
    if (msg.error) throw new Error(`Qanvo: ${msg.error.message}`);
    return msg.result;
  }
  await rpc("initialize", { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "idx-screener", version: "1" } });
  await rpc("notifications/initialized", {}, true);
  const tool = (await rpc("tools/list", {})).tools.find((t: any) => t.name === "market_query");
  if (!tool) throw new Error("Qanvo has no market_query tool any more");
  const props = tool.inputSchema?.properties ?? {};
  const arg = ["query", "question", "prompt"].find((n) => n in props) ?? tool.inputSchema?.required?.[0] ?? "query";
  const result = await rpc("tools/call", { name: "market_query", arguments: { [arg]: query } });
  const texts = (result.content ?? []).filter((c: any) => c.type === "text").map((c: any) => c.text);
  if (result.isError) throw new Error(`Qanvo: ${texts.join(" ").slice(0, 200)}`);
  return parseQanvo(result.structuredContent, texts);
}

const TICKER_KEYS = ["symbol", "ticker", "displaysymbol", "displayticker", "tickersymbol", "code"];
const lower = (r: any) => Object.fromEntries(Object.entries(r).map(([k, v]) => [k.toLowerCase().replace(/_/g, ""), v]));
const tickerOf = (r: any): string => {
  const key = TICKER_KEYS.find((k) => typeof r[k] === "string" && r[k]) ??
    Object.keys(r).find((k) => /ticker|symbol/.test(k) && typeof r[k] === "string" && r[k]);
  return key ? r[key] : "";
};

// A short outline of the answer: the column names and the first row of each list.
function outline(v: any, depth = 0): any {
  if (Array.isArray(v)) return v.length ? { count: v.length, first: outline(v[0], depth + 1) } : [];
  if (v && typeof v === "object") {
    return Object.fromEntries(Object.entries(v)
      .filter(([k]) => !["interpretation", "criteria", "summary"].includes(k))
      .map(([k, x]) => [k, k === "columns" && Array.isArray(x) ? x.map((c: any) => c?.name ?? c) : depth > 3 ? "…" : outline(x, depth + 1)]));
  }
  return typeof v === "string" ? v.slice(0, 40) : v;
}

function parseQanvo(structured: unknown, texts: string[]) {
  const roots: any[] = structured ? [structured] : [];
  for (const t of texts) { try { roots.push(JSON.parse(t)); } catch { /* plain text */ } }
  let rows: any[] | null = null, total = 0, more = false;
  const walk = (v: any, name = "") => {
    if (Array.isArray(v)) {
      const hits = v.filter((r) => r && typeof r === "object" && !Array.isArray(r)).map(lower).filter(tickerOf);
      if (hits.length && hits.length > (rows?.length ?? 0)) rows = hits;
      if (!v.length && !rows && /^(results|rows|matches|stocks|data)$/i.test(name)) rows = [];
      v.forEach((x) => walk(x));
    } else if (v && typeof v === "object") {
      // table form: column names once, then each row as a plain list
      const cols = Array.isArray(v.columns) ? v.columns.map((c: any) => String(c?.name ?? c)) : null;
      for (const [k, x] of Object.entries<any>(v)) {
        if (/^(total|total_?count|total_?results|total_?matches|match_?count|row_?count)$/i.test(k) && typeof x === "number") total = Math.max(total, x);
        if (/^(has_?more|truncated|is_?truncated)$/i.test(k) && x === true) more = true;
        if (cols && k !== "columns" && Array.isArray(x) && x.length && x.every(Array.isArray)) {
          walk(x.map((row: any[]) => Object.fromEntries(cols.map((c: string, i: number) => [c, row[i]]))), k);
        } else walk(x, k);
      }
    }
  };
  roots.forEach((r) => walk(r));
  const found = rows as any[] | null;
  return {
    understood: found !== null,
    symbols: (found ?? []).map(tickerOf),
    total: total || null,
    incomplete: more || total > (found?.length ?? 0),
    raw: (roots.length ? JSON.stringify(outline(roots[0])) : texts.join("\n")).slice(0, 4000),
  };
}

async function testArthara(key: string) {
  const res = await fetch("https://data.arthara.id/v1/prices/daily?ticker=BBCA&limit=5", {
    headers: { Authorization: `Bearer ${key}` }, signal: AbortSignal.timeout(30000),
  });
  if (!res.ok) throw new Error(`Arthara answered ${res.status}`);
  const rows = (await res.json()).data ?? [];
  return { rows: rows.length, quota_left: res.headers.get("x-quota-remaining") };
}

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response("ok", { headers: cors });
  try {
    const db = createClient(env("SUPABASE_URL"), env("SUPABASE_SERVICE_ROLE_KEY"));
    const token = (req.headers.get("Authorization") ?? "").replace("Bearer ", "");
    const { data: { user } } = await db.auth.getUser(token);
    if (!user) return reply({ error: "Please sign in again." }, 401);
    const body = await req.json();
    const provider = body.provider;
    const aad = `${user.id}:${provider}`;
    const stored = async (p: string) => {
      const { data } = await db.from("user_keys").select("cipher").eq("user_id", user.id).eq("provider", p).maybeSingle();
      return data ? await open(data.cipher, `${user.id}:${p}`) : null;
    };

    if (["save_key", "delete_key", "test_key"].includes(body.action) && !["qanvo", "arthara"].includes(provider)) {
      return reply({ error: "Unknown service." }, 400);
    }
    if (body.action === "save_key") {
      const key = String(body.key ?? "").trim();
      if (key.length < 8 || key.length > 500) return reply({ error: "That key doesn't look complete." }, 400);
      const { error } = await db.from("user_keys").upsert({
        user_id: user.id, provider, cipher: await seal(key, aad), last4: key.slice(-4), updated_at: new Date().toISOString(),
      });
      if (error) throw error;
      return reply({ ok: true });
    }
    if (body.action === "delete_key") {
      await db.from("user_keys").delete().eq("user_id", user.id).eq("provider", provider);
      return reply({ ok: true });
    }
    if (body.action === "test_key") {
      const key = await stored(provider);
      if (!key) return reply({ error: "No key saved yet." }, 400);
      return reply(provider === "arthara" ? await testArthara(key) : await qanvo(key,
        "Indonesia Stock Exchange stocks where the daily MACD line crossed above the signal line today, include micro caps"));
    }
    if (body.action === "preview") {
      const key = await stored("qanvo");
      if (!key) return reply({ error: "Add a Qanvo key in Settings first." }, 400);
      return reply(await qanvo(key, String(body.query ?? "").slice(0, 500)));
    }
    if (body.action === "run_now") {
      // one request every 5 minutes per user
      const since = new Date(Date.now() - 5 * 60000).toISOString();
      const { data: slot } = await db.from("profiles").update({ last_run_request: new Date().toISOString() })
        .eq("id", user.id).or(`last_run_request.is.null,last_run_request.lt.${since}`).select("id");
      if (!slot?.length) return reply({ error: "Please wait 5 minutes between runs." }, 429);
      const { data: s } = await db.from("screeners").select("id").eq("id", body.screener_id).eq("user_id", user.id).maybeSingle();
      if (!s) return reply({ error: "Screener not found." }, 404);
      const res = await fetch(`https://api.github.com/repos/${env("GH_REPO")}/actions/workflows/daily.yml/dispatches`, {
        method: "POST",
        headers: { Authorization: `Bearer ${env("GH_TOKEN")}`, Accept: "application/vnd.github+json", "User-Agent": "idx-screener" },
        body: JSON.stringify({ ref: "main", inputs: { user_id: user.id, screener_id: s.id } }),
      });
      if (!res.ok) return reply({ error: "Couldn't start the run. Check GH_REPO and GH_TOKEN." }, 502);
      return reply({ ok: true });
    }
    return reply({ error: "Unknown action." }, 400);
  } catch (e) {
    return reply({ error: e instanceof Error ? e.message : "Something went wrong." }, 500);
  }
});
