const C = window.CONFIG;
const sb = supabase.createClient(C.SUPABASE_URL, C.SUPABASE_PUBLISHABLE_KEY);
const root = document.getElementById("app");
let user = null, profile = null, tab = "screeners";

// Builds elements with text only, so names and results can never inject HTML.
function el(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (k in n && k !== "list") n[k] = v;
    else n.setAttribute(k, v);
  }
  n.append(...kids.flat().filter((x) => x !== null && x !== undefined && x !== false));
  return n;
}
const card = (...kids) => el("div", { className: "card" }, ...kids);
const muted = (t) => el("p", { className: "muted" }, t);
const button = (text, onclick, className = "") => el("button", { type: "button", className, onclick: guard(onclick) }, text);
function field(label, attrs = {}) {
  const input = el("input", attrs);
  return { input, node: el("div", {}, el("label", {}, label, input)) };
}
function guard(fn) {
  return async (e) => {
    const b = e?.currentTarget?.tagName === "BUTTON" ? e.currentTarget : null;
    if (b) b.disabled = true;
    try { await fn(e); } catch (err) { alert(err.message || String(err)); }
    if (b) b.disabled = false;
  };
}
async function q(promise) {
  const { data, error } = await promise;
  if (error) throw error;
  return data;
}
async function api(body) {
  const { data, error } = await sb.functions.invoke("api", { body });
  if (error) {
    const detail = await error.context?.json?.().catch(() => null);
    throw new Error(detail?.error || error.message);
  }
  if (data.error) throw new Error(data.error);
  return data;
}

// ---------- automatic sign-out ----------
// The time of the last tap, key or scroll is stored, so closing the app doesn't reset the clock.
const IDLE_MS = 20 * 60 * 1000, SEEN = "lastActive";
let idleNotice = false;
let loadedAt = Date.now();
const seen = {
  get: () => { try { return Number(localStorage.getItem(SEEN)) || loadedAt; } catch { return loadedAt; } },
  set: () => { loadedAt = Date.now(); try { localStorage.setItem(SEEN, loadedAt); } catch {} },
  clear: () => { loadedAt = Date.now(); try { localStorage.removeItem(SEEN); } catch {} },
};
async function expireIfIdle() {
  if (!user || Date.now() - seen.get() < IDLE_MS) return false;
  idleNotice = true;
  user = profile = null;
  tab = "screeners";
  await sb.auth.signOut({ scope: "local" }); // this device only
  seen.clear();
  authScreen();
  return true;
}
async function activity() {
  if (user && !(await expireIfIdle())) seen.set();
}
for (const type of ["pointerdown", "keydown", "scroll", "touchmove"]) addEventListener(type, activity, { capture: true, passive: true });
setInterval(expireIfIdle, 15000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) expireIfIdle(); });

// ---------- sign in / register ----------
function authScreen(mode = "signin") {
  const email = field("Email", { type: "email", autocomplete: "email", required: true });
  const pass = field("Password (at least 8 characters)", { type: "password", minLength: 8, required: true, autocomplete: mode === "register" ? "new-password" : "current-password" });
  const msg = el("p", { role: "status" }, idleNotice ? "You were signed out after 20 minutes of inactivity." : "");
  idleNotice = false;
  const submit = guard(async (e) => {
    e.preventDefault();
    msg.className = ""; msg.textContent = "";
    const creds = { email: email.input.value.trim(), password: pass.input.value };
    const redirect = location.origin + location.pathname;
    let error;
    seen.clear(); // a new sign-in starts a new 20 minutes
    if (mode === "signin") ({ error } = await sb.auth.signInWithPassword(creds));
    if (mode === "register") ({ error } = await sb.auth.signUp({ ...creds, options: { emailRedirectTo: redirect } }));
    if (mode === "forgot") ({ error } = await sb.auth.resetPasswordForEmail(creds.email, { redirectTo: redirect }));
    if (error) {
      msg.className = "error";
      msg.textContent = error.message;
    } else if (mode === "register") msg.textContent = "Check your email and open the confirmation link, then sign in here.";
    else if (mode === "forgot") msg.textContent = "If that email has an account, a reset link is on its way.";
  });
  const title = { signin: "Sign in", register: "Register", forgot: "Reset password" }[mode];
  root.replaceChildren(el("h1", {}, "Stock Screener"), card(
    el("form", { onsubmit: submit },
      el("h2", {}, title), email.node, mode !== "forgot" && pass.node,
      el("div", { className: "row" }, el("button", { className: "primary" }, title)), msg),
    el("div", { className: "row" },
      mode !== "signin" && button("Back to sign in", () => authScreen("signin"), "link"),
      mode === "signin" && button("Create an account", () => authScreen("register"), "link"),
      mode === "signin" && button("Forgot password?", () => authScreen("forgot"), "link"))));
}

function newPasswordScreen() {
  const pass = field("New password", { type: "password", minLength: 8 });
  root.replaceChildren(el("h1", {}, "Choose a new password"), card(pass.node, el("div", { className: "row" },
    button("Save", async () => { await q(sb.auth.updateUser({ password: pass.input.value })); await start(); }, "primary"))));
}

// ---------- API keys ----------
function keyCard(provider, title, help, saved) {
  const key = field(saved ? `Saved key ends in ${saved.last4}. Paste a new one to replace it.` : "Paste your API key", { type: "password", autocomplete: "off" });
  const out = el("div", {});
  return card(el("h2", {}, title), muted(help), key.node, el("div", { className: "row" },
    button(saved ? "Replace" : "Save", async () => {
      await api({ action: "save_key", provider, key: key.input.value });
      await render();
    }, "primary"),
    saved && button("Test", async () => {
      out.replaceChildren(muted("Testing…"));
      try {
        const r = await api({ action: "test_key", provider });
        if (provider === "gemini") out.replaceChildren(el("p", {}, r.rules.length ? "Works." : "Connected, but the test sentence wasn't understood."));
        else if (provider === "arthara") out.replaceChildren(el("p", {}, `Works. Received ${r.rows} rows. Requests left: ${r.quota_left ?? "not stated"}.`));
        else out.replaceChildren(qanvoResult(r, true));
      } catch (e) { out.replaceChildren(el("p", { className: "error" }, e.message)); }
    }),
    saved && button("Remove", async () => {
      if (confirm("Remove this key?")) { await api({ action: "delete_key", provider }); await render(); }
    }, "danger")), out);
}
function qanvoResult(r, showRaw) {
  return el("div", {},
    el("p", { className: r.understood ? "" : "error" }, r.understood
      ? `${r.symbols.length} stocks returned${r.total ? ` of ${r.total}` : ""}.${r.incomplete ? " This is NOT the full list." : ""}`
      : "Connected, but the app couldn't read the answer."),
    r.symbols.length ? muted(r.symbols.join(", ")) : null,
    (showRaw || !r.understood) && el("details", {}, el("summary", {}, "Qanvo's raw answer"), el("pre", {}, r.raw)));
}
const QANVO_HELP = "Used for plain-English screeners, and as a backup for rule-based ones. Create a free key in your qanvo.app account.";
const ARTHARA_HELP = "Optional. Used first for Indonesian screening, prices and charts; otherwise Yahoo. Paid plan from arthara.id.";
const GEMINI_HELP = "Optional. Turns a plain sentence into rules when you build a screener. Create a key at aistudio.google.com. On the free tier, Google may use and review what you type.";
async function savedKeys() {
  const rows = await q(sb.from("user_keys").select("provider,last4"));
  return Object.fromEntries(rows.map((r) => [r.provider, r]));
}

async function onboarding() {
  const keys = await savedKeys();
  root.replaceChildren(el("h1", {}, "Connect your data"),
    muted("Both are optional. Without a key the app uses Yahoo Finance. You can change these later in Settings."),
    keyCard("qanvo", "Qanvo API key", QANVO_HELP, keys.qanvo),
    keyCard("arthara", "Arthara API key", ARTHARA_HELP, keys.arthara),
    keyCard("gemini", "Gemini API key", GEMINI_HELP, keys.gemini),
    button(keys.qanvo || keys.arthara || keys.gemini ? "Continue" : "Skip for now", async () => {
      await q(sb.from("profiles").update({ onboarded: true }).eq("id", user.id));
      profile.onboarded = true;
      await render();
    }, "primary"));
}

// ---------- running scans ----------
const pending = new Map(); // screener id -> what it looked like when Run now was tapped
const GIVE_UP_MS = 15 * 60000;
async function runNow(s) {
  await api({ action: "run_now", screener_id: s.id });
  pending.set(s.id, { before: s.last_run_at, started: Date.now() });
  tab = "results";
  await render();
  scrollTo(0, 0);
}
const finished = (s) => pending.has(s.id) && s.last_run_at !== pending.get(s.id).before;
const tooLong = (id) => pending.has(id) && Date.now() - pending.get(id).started > GIVE_UP_MS;
let warned = new Set();
setInterval(async () => {
  if (!user || tab !== "results" || !pending.size || document.hidden) return;
  const { data } = await sb.from("screeners").select("id,last_run_at");
  if (!data || tab !== "results") return;
  const news = data.some(finished) || [...pending.keys()].some((id) => tooLong(id) && !warned.has(id));
  if (news) await render();
}, 8000);

// ---------- screeners ----------
const RULES = {
  sma_above_sma: ["SMA higher than SMA", ["fast", "First SMA periods", 10], ["slow", "Second SMA periods", 20]],
  sma_below_sma: ["SMA lower than SMA", ["fast", "First SMA periods", 10], ["slow", "Second SMA periods", 20]],
  ema_above_ema: ["EMA higher than EMA", ["fast", "First EMA periods", 12], ["slow", "Second EMA periods", 26]],
  ema_below_ema: ["EMA lower than EMA", ["fast", "First EMA periods", 12], ["slow", "Second EMA periods", 26]],
  price_above_sma: ["Price higher than SMA", ["n", "Periods", 20]], price_below_sma: ["Price lower than SMA", ["n", "Periods", 20]],
  macd_bull: ["MACD crosses above signal"], macd_bear: ["MACD crosses below signal"],
  macd_above_signal: ["MACD higher than signal"], macd_below_signal: ["MACD lower than signal"], macd_above_zero: ["MACD higher than zero"],
  change_up: ["Up more than (%)", ["value", "Percent", 3]], change_down: ["Down more than (%)", ["value", "Percent", 3]],
  price_cross_above_sma: ["Price crosses above SMA", ["n", "Periods", 20]],
  price_cross_below_sma: ["Price crosses below SMA", ["n", "Periods", 20]],
  sma_golden_cross: ["SMA crosses up over SMA", ["fast", "First SMA periods", 10], ["slow", "Second SMA periods", 20]],
  sma_cross_below: ["SMA crosses down under SMA", ["fast", "First SMA periods", 10], ["slow", "Second SMA periods", 20]],
  ema_cross_above: ["EMA crosses up over EMA", ["fast", "First EMA periods", 12], ["slow", "Second EMA periods", 26]],
  ema_cross_below: ["EMA crosses down under EMA", ["fast", "First EMA periods", 12], ["slow", "Second EMA periods", 26]],
  macd_zero_up: ["MACD crosses up over zero"], macd_zero_down: ["MACD crosses down under zero"],
  rsi_cross_above: ["RSI (14) crosses up over", ["value", "Level", 30]],
  rsi_cross_below: ["RSI (14) crosses down under", ["value", "Level", 70]],
  rsi_below: ["RSI (14) below", ["value", "Level", 30]], rsi_above: ["RSI (14) above", ["value", "Level", 70]],
  tsi_bull: ["TSI crosses above signal"], tsi_bear: ["TSI crosses below signal"],
  tsi_above_signal: ["TSI higher than signal"], tsi_below_signal: ["TSI lower than signal"],
  tsi_zero_up: ["TSI crosses up over zero"], tsi_zero_down: ["TSI crosses down under zero"],
  tsi_above: ["TSI above", ["value", "Level", 0]], tsi_below: ["TSI below", ["value", "Level", 0]],
  volume_spike: ["Volume above 20-candle average", ["value", "Times", 2]],
  min_price: ["Price at least (Rp)", ["value", "Rupiah", 100]],
  min_value: ["Average traded value at least (Rp)", ["value", "Rupiah", 1000000000]],
};
const EVENTS = new Set(["macd_bull", "macd_bear", "macd_zero_up", "macd_zero_down", "price_cross_above_sma", "price_cross_below_sma",
  "sma_golden_cross", "sma_cross_below", "ema_cross_above", "ema_cross_below", "rsi_cross_above", "rsi_cross_below",
  "volume_spike", "change_up", "change_down", "tsi_bull", "tsi_bear", "tsi_zero_up", "tsi_zero_down"]);
const TIMEFRAMES = { D: "Daily", W: "Weekly", M: "Monthly" };
const LEVELS = ["tsi_above", "tsi_below"];  // these levels may be zero or negative
const PERIODS = {
  D: { 1: "Today", 3: "Last 3 trading days", 5: "Last week (5 trading days)", 10: "Last 2 weeks (10 trading days)" },
  W: { 1: "This week", 3: "Last 3 weeks", 5: "Last 5 weeks", 10: "Last 10 weeks" },
  M: { 1: "This month", 3: "Last 3 months", 5: "Last 5 months", 10: "Last 10 months" },
};
const describe = (s) => s.mode === "plain" ? s.query
  : s.rules.map((r) => [r.tf && r.tf !== "D" ? TIMEFRAMES[r.tf] : "", RULES[r.type][0], ...RULES[r.type].slice(1).map(([k]) => r[k].toLocaleString()),
    r.within > 1 ? `(${PERIODS[r.tf ?? "D"][r.within].toLowerCase()})` : ""].join(" ").trim()).join(" and ");

async function screeners() {
  const [list, keys] = await Promise.all([q(sb.from("screeners").select("*").order("created_at")), savedKeys()]);
  return [el("h1", {}, "Screeners"), button("New screener", () => builder(null, keys), "primary"), el("p"),
    list.length ? list.map((s) => {
      const sec = s.last_result;
      return card(el("h2", {}, s.name), muted(describe(s)),
        el("label", {}, el("input", { type: "checkbox", checked: s.enabled, onchange: guard(async (e) => {
          await q(sb.from("screeners").update({ enabled: e.target.checked }).eq("id", s.id));
        }) }), "Include in daily report"),
        s.mode === "plain" && !keys.qanvo && el("p", { className: "error" }, "Needs a Qanvo key to run."),
        muted(s.last_run_at ? `Last run ${new Date(s.last_run_at).toLocaleString()}: ${sec?.error ? "not run, " + sec.error : s.last_count + " matches"}` : "Not run yet"),
        el("div", { className: "row" },
          button("Run now", () => runNow(s)),
          button("Edit", () => builder(s, keys)),
          button("Duplicate", async () => {
            await q(sb.from("screeners").insert({ name: (s.name + " copy").slice(0, 80), mode: s.mode, query: s.query, rules: s.rules, enabled: false }));
            await render();
          }),
          button("Delete", async () => {
            if (confirm(`Delete "${s.name}"?`)) { await q(sb.from("screeners").delete().eq("id", s.id)); await render(); }
          }, "danger")));
    }) : muted("No screeners yet. Tap New screener to make your first one.")];
}

function builder(s, keys) {
  const name = field("Name", { value: s?.name ?? "", maxLength: 80, placeholder: "MACD bullish crossover" });
  const mode = el("select", {}, el("option", { value: "rules" }, "Choose rules"),
    (keys.qanvo || s?.mode === "plain") && el("option", { value: "plain" }, "Plain English (Qanvo)"));
  mode.value = s?.mode ?? "rules";
  const query = el("textarea", { rows: 3, maxLength: 500, value: s?.query ?? "Indonesia Stock Exchange stocks where the daily MACD line crossed above the signal line today" });
  const rows = el("div", {}), preview = el("div", {});
  const conditions = [];
  function addRule(rule = { type: "macd_bull" }) {
    const type = el("select", {}, Object.entries(RULES).map(([k, v]) => el("option", { value: k }, v[0])));
    type.value = rule.type;
    const params = el("div", { className: "row" });
    const tf = el("select", {}, Object.entries(TIMEFRAMES).map(([k, v]) => el("option", { value: k }, v)));
    tf.value = rule.tf ?? "D";
    tf.addEventListener("change", () => {  // rename the "When" choices, keeping the numbers typed
      for (const o of params.querySelectorAll("select.when option")) o.textContent = PERIODS[tf.value][o.value];
    });
    const item = { read: null };
    const draw = () => {
      const inputs = RULES[type.value].slice(1).map(([k, label, def]) => [k, field(label, { type: "number", step: "any", min: LEVELS.includes(type.value) ? -100 : 0, value: rule[k] ?? def })]);
      let when = null;
      if (EVENTS.has(type.value)) {
        when = el("select", {}, Object.entries(PERIODS[tf.value]).map(([k, v]) => el("option", { value: k }, v)));
        when.className = "when";
        when.value = String(rule.within ?? 1);
      }
      const timed = type.value !== "min_price";  // a price is the same on any timeframe
      params.replaceChildren(...(timed ? [el("div", { className: "grow" }, el("label", {}, "Timeframe", tf))] : []),
        ...inputs.map(([, f]) => el("div", { className: "grow" }, f.node)),
        ...(when ? [el("div", { className: "grow" }, el("label", {}, "When", when))] : []));
      item.read = () => Object.fromEntries([["type", type.value], ...(timed ? [["tf", tf.value]] : []), ...(when ? [["within", Number(when.value)]] : []), ...inputs.map(([k, f]) => {
        const v = Number(f.input.value);
        if (!(LEVELS.includes(type.value) ? f.input.value !== "" && Math.abs(v) <= 100 : v > 0) || (["n", "fast", "slow"].includes(k) && (!Number.isInteger(v) || v < 2 || v > 200))) throw new Error("Check the numbers. SMA periods must be 2 to 200.");
        return [k, v];
      })]);
    };
    type.addEventListener("change", () => { rule = {}; draw(); });
    const node = el("div", {}, el("div", { className: "row" }, el("div", { className: "grow" }, type),
      button("✕", () => { conditions.splice(conditions.indexOf(item), 1); node.remove(); }, "danger")), params);
    draw(); conditions.push(item); rows.append(node);
  }
  (s?.rules?.length ? s.rules : [undefined]).forEach((r) => addRule(r));
  const sentence = el("textarea", { rows: 2, maxLength: 500, placeholder: "MACD bullish crossover with volume twice the average" });
  const note = el("div", { role: "status" });
  const translate = button("Turn into rules", async () => {
    note.replaceChildren(muted("Asking Gemini…"));
    try {
      const r = await api({ action: "translate", text: sentence.value });
      if (r.unsupported.length || !r.rules.length) {
        note.replaceChildren(el("p", { className: "error" }, "The app can't screen for: " + (r.unsupported.join("; ") || "that description") + ". Your conditions were not changed."));
        return;
      }
      conditions.length = 0; rows.replaceChildren(); r.rules.forEach((x) => addRule(x));
      note.replaceChildren(el("p", {}, "Check the conditions below, then tap Save."));
    } catch (e) { note.replaceChildren(el("p", { className: "error" }, e.message)); }
  });
  const describeBox = keys.gemini
    ? el("div", {}, el("label", {}, "Describe it in your own words (Gemini)", sentence), el("div", { className: "row" }, translate), note)
    : muted("Add a Gemini key in Settings to describe screeners in your own words.");
  const rulesBox = el("div", {}, describeBox, muted("All conditions must be true. Indonesian stocks. Pick daily, weekly or monthly candles for each condition; the current week or month is unfinished until it ends."), rows,
    el("div", { className: "row" }, button("Add condition", () => addRule())));
  const plainBox = el("div", {}, el("label", {}, "Describe the screener", query), el("div", { className: "row" },
    button("Preview", async () => {
      preview.replaceChildren(muted("Asking Qanvo… (may use credits)"));
      try { preview.replaceChildren(qanvoResult(await api({ action: "preview", query: query.value }), true)); }
      catch (e) { preview.replaceChildren(el("p", { className: "error" }, e.message)); }
    })), preview);
  const show = () => { rulesBox.hidden = mode.value !== "rules"; plainBox.hidden = mode.value !== "plain"; };
  mode.addEventListener("change", show); show();
  root.replaceChildren(el("h1", {}, s ? "Edit screener" : "New screener"), card(
    name.node, el("label", {}, "How to build it", mode), rulesBox, plainBox,
    el("div", { className: "row" },
      button("Save", async () => {
        const plain = mode.value === "plain";
        const row = { name: name.input.value.trim(), mode: mode.value, query: plain ? query.value.trim() : null, rules: plain ? [] : conditions.map((c) => c.read()) };
        if (!row.name) throw new Error("Give the screener a name.");
        if (plain ? !row.query : !row.rules.length) throw new Error("Add a condition first.");
        await q(s ? sb.from("screeners").update(row).eq("id", s.id) : sb.from("screeners").insert(row));
        await render();
      }, "primary"),
      button("Cancel", render))));
}

// ---------- reports ----------
function spark(values) {
  if (!values?.length) return "";
  const ns = "http://www.w3.org/2000/svg", lo = Math.min(...values), span = Math.max(...values) - lo || 1;
  const svg = document.createElementNS(ns, "svg"), line = document.createElementNS(ns, "polyline");
  svg.setAttribute("class", "spark"); svg.setAttribute("viewBox", "0 0 120 34");
  line.setAttribute("points", values.map((v, i) => `${(i / Math.max(values.length - 1, 1)) * 120},${32 - ((v - lo) / span) * 30}`).join(" "));
  line.setAttribute("fill", "none"); line.setAttribute("stroke", "currentColor"); line.setAttribute("stroke-width", "1.5");
  svg.append(line);
  return svg;
}
const DISCLAIMER = "Trend labels are automatic results of fixed technical rules, for information and education only. Not investment advice, a recommendation or an offer to buy or sell, and not from a licensed investment adviser. Do your own research; all decisions and losses are yours. Bukan ajakan membeli atau menjual efek (DYOR).";
const TRENDS = { BUY: "UPTREND", SELL: "DOWNTREND", WAIT: "MIXED" };  // names used by older results
function analysisRows(m) {
  const a = m.analysis;
  const trend = TRENDS[a.call] ?? a.call;
  const label = trend[0] + trend.slice(1).toLowerCase();
  const list = (xs, k) => xs.map((x, i) => {
    const p = (x / a.close - 1) * 100;  // distance from the latest close
    return `${k}${i + 1} ${x.toLocaleString()} (${p > 0 ? "+" : ""}${p.toFixed(1)}%)`;
  }).join(", ") || "none";
  const ratios = [0, 1].map((i) => {
    const s = a.support[i], r = a.resistance[i];
    const value = s && r && a.close > s ? `${((r - a.close) / (a.close - s)).toFixed(2)} : 1` : "not available";
    return el("p", {}, el("strong", {}, `Profit/loss ratio R${i + 1}/S${i + 1}: ${value}`));
  });
  const detail = el("tr", { hidden: true }, el("td", { colSpan: 4 },
    el("p", {}, a.text.replace(/Technical signal (BUY|SELL|WAIT)/, (_, c) => `Trend ${TRENDS[c]}`).replace("The signal weakens", "This view weakens")),
    el("p", { className: "down" }, `Support (downside/loss): ${list(a.support, "S")}`),
    el("p", { className: "up" }, `Resistance (upside/profit): ${list(a.resistance, "R")}`),
    ratios,
    muted(`Fibonacci (${a.fib.swing} swing ${a.fib.low.toLocaleString()} to ${a.fib.high.toLocaleString()}): ` +
      Object.entries(a.fib.levels).map(([p, v]) => `${p} = ${v.toLocaleString()}`).join(", ")),
    muted(`Prices to ${a.as_of}.`)));
  const toggle = el("button", { type: "button", className: `signal ${trend.toLowerCase()}`, onclick: () => {
    detail.hidden = !detail.hidden;
    toggle.setAttribute("aria-expanded", String(!detail.hidden));
  } }, `${label} · Analysis`);
  toggle.setAttribute("aria-expanded", "false");
  return { toggle, detail };
}
function section(s) {
  return el("div", {}, el("h3", {}, `${s.name}: ${s.error ? "not run" : s.matches.length + " matches"}`),
    s.error ? el("p", { className: "error" }, s.error) : muted(`Screened by ${s.source}. ${s.notes.join(" ")}`),
    s.matches.some((m) => m.analysis) && el("p", { className: "muted" }, DISCLAIMER),
    el("table", {}, s.matches.flatMap((m) => {
      const extra = m.analysis && analysisRows(m);
      const row = el("tr", {},
        el("td", {}, el("div", { className: "name" }, el("strong", {}, m.symbol.replace(".JK", "")), extra && extra.toggle)),
      el("td", {}, m.close === null ? "no data" : m.close.toLocaleString()),
      el("td", { className: m.change >= 0 ? "up" : "down" }, m.change === null ? "" : `${m.change > 0 ? "+" : ""}${m.change}%`),
      el("td", {}, spark(m.spark)));
      return extra ? [row, extra.detail] : [row];
    })));
}
async function results() {
  const list = await q(sb.from("screeners").select("*").order("last_run_at", { ascending: false, nullsFirst: false }));
  list.filter(finished).forEach((s) => { pending.delete(s.id); warned.delete(s.id); });
  list.sort((a, b) => pending.has(b.id) - pending.has(a.id));
  const shown = list.filter((s) => pending.has(s.id) || s.last_result);
  return [el("h1", {}, "Results"), muted("The latest scan of each screener. This page updates by itself."),
    shown.length ? shown.map((s) => {
      const running = pending.has(s.id), late = tooLong(s.id);
      if (late) warned.add(s.id);
      return card(el("h2", {}, s.name), muted(describe(s)),
        running && el("p", { role: "status", className: late ? "error" : "" }, late
          ? "No result after 15 minutes. The scan may have failed. Try again, or check the Actions page on GitHub."
          : `Scanning… started ${new Date(pending.get(s.id).started).toLocaleTimeString()}. This can take several minutes.`),
        s.last_result && muted(`${running ? "Previous result, from" : "Scanned"} ${new Date(s.last_run_at).toLocaleString()}`),
        s.last_result && section(s.last_result),
        (!running || late) && el("div", { className: "row" }, button("Run again", () => runNow(s))));
    }) : muted("Nothing yet. Tap Run now on a screener.")];
}

async function reports() {
  const list = await q(sb.from("reports").select("*").order("trade_date", { ascending: false }).limit(10));
  const label = { complete: "Complete", partial: "Partly complete", failed: "Failed" };
  return [el("h1", {}, "Reports"), muted("Last 10 trading days"),
    list.length ? list.map((r) => {
      const body = el("div", { hidden: true }, r.summary.map(section));
      const total = r.summary.reduce((n, s) => n + s.matches.length, 0);
      return card(el("h2", {}, r.trade_date),
        muted(`${label[r.status]}. ${r.summary.length} screeners, ${total} matches.`),
        el("div", { className: "row" },
          button("Show details", () => { body.hidden = !body.hidden; }),
          r.pdf_path && button("Download PDF", async () => {
            const { signedUrl } = await q(sb.storage.from("reports").createSignedUrl(r.pdf_path, 120, { download: true }));
            location.href = signedUrl;
          })), body);
    }) : muted("No reports yet. The first one appears after the next trading day closes.")];
}

// ---------- settings ----------
const fromB64 = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
async function enablePush() {
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) throw new Error("On iPad, first use Share → Add to Home Screen, then open the app from that icon.");
  if (await Notification.requestPermission() !== "granted") throw new Error("Notifications were not allowed.");
  const reg = await navigator.serviceWorker.ready;
  const sub = (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: fromB64(C.VAPID_PUBLIC_KEY) })).toJSON();
  await sb.from("push_subs").delete().eq("endpoint", sub.endpoint);
  await q(sb.from("push_subs").insert({ endpoint: sub.endpoint, p256dh: sub.keys.p256dh, auth: sub.keys.auth }));
  alert("Notifications are on for this device.");
}
async function settings() {
  const keys = await savedKeys();
  const email = field("Report and sign-in email", { type: "email", value: user.email });
  const pass = field("New password", { type: "password", minLength: 8, autocomplete: "new-password" });
  const toggle = (column, text) => el("label", {}, el("input", { type: "checkbox", checked: profile[column], onchange: guard(async (e) => {
    await q(sb.from("profiles").update({ [column]: e.target.checked }).eq("id", user.id));
    profile[column] = e.target.checked;
  }) }), text);
  const parts = [el("h1", {}, "Settings"),
    keyCard("qanvo", "Qanvo API key", QANVO_HELP, keys.qanvo),
    keyCard("arthara", "Arthara API key", ARTHARA_HELP, keys.arthara),
    keyCard("gemini", "Gemini API key", GEMINI_HELP, keys.gemini),
    card(el("h2", {}, "Reports"), toggle("email_on", "Email me the PDF"), toggle("push_on", "Send notifications"),
      el("div", { className: "row" }, button("Turn on notifications on this device", enablePush))),
    card(el("h2", {}, "Account"), email.node, el("div", { className: "row" }, button("Change email", async () => {
      await q(sb.auth.updateUser({ email: email.input.value.trim() }, { emailRedirectTo: location.origin + location.pathname }));
      alert("Check your email to confirm the change.");
    })), pass.node, el("div", { className: "row" },
      button("Change password", async () => { await q(sb.auth.updateUser({ password: pass.input.value })); pass.input.value = ""; alert("Password changed."); }),
      button("Sign out", () => sb.auth.signOut())))];
  return parts;
}

// ---------- shell ----------
async function render() {
  if (!profile.onboarded) return onboarding();
  const views = { screeners, results, reports, settings };
  const wanted = tab;
  const content = await views[wanted]();
  if (wanted !== tab) return;
  root.replaceChildren(...content.flat(), el("nav", {}, ["screeners", "results", "reports", "settings"].map((t) =>
    el("button", { "aria-current": t === tab ? "page" : "false", onclick: guard(async () => { tab = t; await render(); }) }, t[0].toUpperCase() + t.slice(1)))));
}
async function start() {
  const { data: { session } } = await sb.auth.getSession();
  user = session?.user ?? null;
  if (!user) return authScreen();
  if (await expireIfIdle()) return;
  seen.set();
  profile = await q(sb.from("profiles").select("*").eq("id", user.id).single());
  await render();
}
let recovering = false;
sb.auth.onAuthStateChange((event, session) => {
  // deferred: Supabase calls must not run inside this callback
  setTimeout(() => {
    if (event === "PASSWORD_RECOVERY") { recovering = true; user = session.user; newPasswordScreen(); }
    else if (event === "SIGNED_OUT" && user) { user = profile = null; tab = "screeners"; pending.clear(); seen.clear(); authScreen(); }
    else if (event === "SIGNED_IN" && !recovering && session.user.id !== user?.id) start().catch((e) => alert(e.message));
  }, 0);
});
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js");
start().catch((e) => { root.textContent = "Couldn't load: " + e.message; });
