"use strict";
/* crypto-straddle dashboard: follows live paper runs and replays finished runs. */

const RUNS_POLL_MS = 3000;
const LIVE_POLL_MS = 1000;
const $ = (id) => document.getElementById(id);

// ---------- formatting ----------
const money = (v, digits = 2) =>
  v == null || !isFinite(v) ? "–" : v.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });
const signedMoney = (v) => (v == null || !isFinite(v) ? "–" : (v > 0 ? "+" : v < 0 ? "−" : "") + money(Math.abs(v)));
const pct = (v, digits = 2) => (v == null || !isFinite(v) ? "–" : `${v > 0 ? "+" : v < 0 ? "−" : ""}${Math.abs(v).toFixed(digits)}%`);
const qty = (v) => (v == null || !isFinite(v) ? "–" : v.toFixed(3));
const timeOf = (ts) => (ts == null ? "–" : new Date(ts * 1000).toLocaleTimeString([], { hour12: false }));
const dateTimeOf = (ts) => (ts == null ? "–" : new Date(ts * 1000).toLocaleString([], { hour12: false }));
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const escapeHtml = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

function pnlHtml(v, text) {
  if (v == null || !isFinite(v)) return `<span class="pnl">–</span>`;
  const cls = v > 0 ? "up" : v < 0 ? "down" : "";
  const arrow = v > 0 ? "▲ " : v < 0 ? "▼ " : "";
  return `<span class="pnl ${cls}">${arrow}${text}</span>`;
}

// ---------- state ----------
const state = {
  runs: [],
  runsKey: "",
  selected: null,
  run: null, // per-run data, see emptyRun()
  charts: {},
  playing: false,
  following: true,
  pollTimer: null,
  playFrame: null,
};

function emptyRun(name) {
  return {
    name, start: null, end: null, status: "stopped", summary: null, offset: 0,
    t: [], bid: [], mid: [], ask: [], equity: [], position: [], iv: [], rv: [], spot: [],
    buy: [], sell: [], legs: [], peak: [], dd: [], fills: [], hedge: [], cursor: 0,
  };
}

// ---------- data ingestion ----------
function ingest(run, events) {
  for (const e of events) {
    if (e.type === "start") run.start = e;
    else if (e.type === "end") run.end = e;
    else if (e.type === "tick") {
      const i = run.t.length;
      run.t.push(e.ts);
      run.bid.push(e.bid);
      run.mid.push(e.mid);
      run.ask.push(e.ask);
      run.equity.push(e.equity);
      run.position.push(e.position);
      run.iv.push(e.iv == null ? null : e.iv * 100);
      run.rv.push(e.rv == null ? null : e.rv * 100);
      run.spot.push(e.spot);
      run.legs.push(e.legs || []);
      run.hedge.push(e.hedge || null);
      run.buy.push(null);
      run.sell.push(null);
      const peak = i ? Math.max(run.peak[i - 1], e.equity) : e.equity;
      run.peak.push(peak);
      const dd = peak > 0 ? ((peak - e.equity) / peak) * 100 : 0;
      run.dd.push(i ? Math.max(run.dd[i - 1], dd) : dd);
      // fills emitted just before this tick belong to it
      for (const f of run.fills) if (f.idx === -1) attachFill(run, f, i);
    } else if (e.type === "fill") {
      const f = { ...e, idx: -1 };
      run.fills.push(f);
      const last = run.t.length - 1;
      if (last >= 0 && run.t[last] === e.ts) attachFill(run, f, last); // e.g. the final close
    }
  }
}

function attachFill(run, fill, i) {
  fill.idx = i;
  const target = fill.contracts > 0 ? run.buy : run.sell;
  target[i] = fill.price;
}

async function fetchJson(url) {
  const res = await fetch(url, { cache: "no-store" });
  if (!res.ok) throw new Error(`${res.status} ${url}`);
  return res.json();
}

async function pullEvents(run) {
  // read everything available, in chunks
  for (let guard = 0; guard < 200; guard++) {
    const data = await fetchJson(`/api/runs/${encodeURIComponent(run.name)}/events?offset=${run.offset}`);
    run.status = data.status;
    run.summary = data.summary;
    if (!data.events.length) break;
    ingest(run, data.events);
    run.offset = data.next;
  }
}

// ---------- runs list ----------
async function refreshRuns() {
  try {
    const data = await fetchJson("/api/runs");
    setConn(true);
    const key = JSON.stringify(data.runs);
    if (key === state.runsKey) return; // nothing changed: keep the DOM (and focus) as is
    state.runsKey = key;
    state.runs = data.runs;
    renderRuns();
  } catch (err) {
    setConn(false);
  }
}

function setConn(ok) {
  const el = $("conn");
  el.textContent = ok ? "Connected" : "Disconnected";
  el.className = `conn ${ok ? "ok" : "down"}`;
}

function renderRuns() {
  const body = $("runs-body");
  const focused = document.activeElement && document.activeElement.closest && document.activeElement.closest("#runs-body tr");
  const focusedName = focused ? focused.dataset.name : null;
  $("runs-empty").hidden = state.runs.length > 0;
  $("runs-count").textContent = state.runs.length ? `${state.runs.length}` : "";
  body.innerHTML = state.runs
    .map((r) => {
      const label = { live: "Live", finished: "Done", stopped: "Stopped" }[r.status] || r.status;
      const sel = r.name === state.selected ? "selected" : "";
      return `<tr class="${sel}" data-name="${escapeHtml(r.name)}" tabindex="0" title="${escapeHtml(r.name)}">
        <td><div class="run-name">${escapeHtml(r.strategy)} · ${escapeHtml(r.product)}</div>
            <div class="run-sub">${escapeHtml(r.mode)} · ${escapeHtml(r.venue)} · ${dateTimeOf(r.started)}</div></td>
        <td><span class="status ${r.status}">${label}</span></td>
        <td class="num">${pnlHtml(r.pnl, signedMoney(r.pnl))}<div class="run-sub">${pct(r.return_pct)}</div></td>
      </tr>`;
    })
    .join("");
  for (const tr of body.querySelectorAll("tr")) {
    tr.addEventListener("click", () => selectRun(tr.dataset.name));
    tr.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); selectRun(tr.dataset.name); } });
    if (tr.dataset.name === focusedName) tr.focus();
  }
}

// ---------- selecting a run ----------
async function selectRun(name) {
  if (state.selected === name) return;
  stopPlayback();
  clearTimeout(state.pollTimer);
  state.selected = name;
  renderRuns();
  const run = emptyRun(name);
  state.run = run;
  $("empty-state").hidden = true;
  $("run-view").hidden = false;
  try {
    await pullEvents(run);
  } catch (err) {
    setConn(false);
    return;
  }
  if (state.run !== run) return; // another run was selected meanwhile
  run.cursor = run.t.length;
  state.following = run.status === "live";
  buildCharts();
  render();
  if (run.status === "live") schedulePoll(run);
}

function schedulePoll(run) {
  state.pollTimer = setTimeout(async () => {
    if (state.run !== run) return;
    const before = run.t.length;
    try {
      await pullEvents(run);
      setConn(true);
    } catch (err) {
      setConn(false);
    }
    if (state.run !== run) return;
    if (state.following) run.cursor = run.t.length;
    if (run.t.length !== before || run.end) render();
    if (run.status === "live") schedulePoll(run);
    else render();
  }, LIVE_POLL_MS);
}

// ---------- charts ----------
function axes(yFormat) {
  const stroke = css("--text-3");
  const grid = { stroke: css("--grid"), width: 1 };
  return [
    { stroke, grid, ticks: { stroke: css("--grid") } },
    { stroke, grid, ticks: { stroke: css("--grid") }, size: 64, values: (u, vals) => vals.map(yFormat) },
  ];
}

// Pad the data range a little; flat data (e.g. equity before any trade) gets a small window
// around its value instead of uPlot's default 0..2x range.
function tightRange(u, min, max) {
  if (min == null || max == null) return [0, 1];
  const span = max - min;
  const pad = span > 0 ? span * 0.08 : Math.max(Math.abs(max) * 0.002, 1);
  return [min - pad, max + pad];
}

function baseOpts(el, height, series, yFormat, extra = {}) {
  return {
    width: Math.max(320, el.clientWidth),
    height,
    cursor: { sync: { key: "run" }, points: { size: 8 } },
    legend: { live: true },
    scales: { x: { time: true }, y: { range: tightRange } },
    axes: axes(yFormat),
    series: [{ label: "Time", value: readout(timeOf) }, ...series],
    ...extra,
  };
}

// Legend readout: the hovered value, or the latest value when the cursor is off the chart.
function readout(fmt) {
  return (u, v, si, i) => {
    if (i == null) {
      const d = u.data[si] || [];
      for (let k = d.length - 1; k >= 0; k--) if (d[k] != null) { v = d[k]; break; }
    }
    return v == null ? "–" : fmt(v);
  };
}

function line(label, color, width, fmt, more = {}) {
  return { label, stroke: color, width, value: readout(fmt), points: { show: false }, ...more };
}

function markers(label, color, fmt) {
  return {
    label, stroke: color, fill: color, width: 0,
    paths: () => null,
    points: { show: true, size: 11, width: 2, stroke: css("--surface"), fill: color },
    value: (u, v) => (v == null ? "–" : fmt(v)),
  };
}

function buildCharts() {
  for (const c of Object.values(state.charts)) c.destroy();
  state.charts = {};
  if (typeof uPlot === "undefined") {
    for (const id of ["chart-price", "chart-equity", "chart-position", "chart-vol", "chart-spot"]) {
      $(id).textContent = "Charts need the uPlot library from cdn.jsdelivr.net (no internet connection?).";
    }
    return;
  }
  const s1 = css("--series-1"), s2 = css("--series-2"), s3 = css("--series-3"), neutral = css("--neutral");
  const usd = (v) => money(v, 2);
  const usd0 = (v) => money(v, 0);
  const empty = (n) => Array.from({ length: n + 1 }, () => []);

  const price = $("chart-price");
  state.charts.price = new uPlot(
    baseOpts(price, 280, [
      line("Bid", neutral, 1, usd),
      line("Mid", s1, 2, usd),
      line("Ask", neutral, 1, usd),
      markers("▲ Buy fill", s3, usd),
      markers("▼ Sell fill", s2, usd),
    ], usd0, { bands: [{ series: [3, 1], fill: css("--band") }] }),
    empty(5), price);

  const eq = $("chart-equity");
  state.charts.equity = new uPlot(baseOpts(eq, 200, [line("Equity", s1, 2, usd)], usd0), empty(1), eq);

  const pos = $("chart-position");
  state.charts.position = new uPlot(
    baseOpts(pos, 200, [line("Position", s1, 2, qty, { paths: uPlot.paths.stepped({ align: 1 }) })], (v) => v.toFixed(2)),
    empty(1), pos);

  const vol = $("chart-vol");
  state.charts.vol = new uPlot(
    baseOpts(vol, 200, [line("Implied", s1, 2, (v) => `${v.toFixed(1)}%`), line("Realized", s2, 2, (v) => `${v.toFixed(1)}%`)], (v) => `${v.toFixed(0)}%`),
    empty(2), vol);

  const spot = $("chart-spot");
  state.charts.spot = new uPlot(baseOpts(spot, 200, [line("Spot", s1, 2, usd)], usd0), empty(1), spot);
}

function resizeCharts() {
  const pairs = [["price", "chart-price"], ["equity", "chart-equity"], ["position", "chart-position"], ["vol", "chart-vol"], ["spot", "chart-spot"]];
  for (const [key, id] of pairs) {
    const c = state.charts[key];
    if (c) c.setSize({ width: Math.max(320, $(id).clientWidth), height: c.height });
  }
}

// ---------- rendering ----------
function render() {
  const run = state.run;
  if (!run) return;
  const n = run.cursor;
  const s = (arr) => arr.slice(0, n);
  const x = s(run.t);

  if (state.charts.price) {
    state.charts.price.setData([x, s(run.bid), s(run.mid), s(run.ask), s(run.buy), s(run.sell)]);
    state.charts.equity.setData([x, s(run.equity)]);
    state.charts.position.setData([x, s(run.position)]);
    state.charts.vol.setData([x, s(run.iv), s(run.rv)]);
    state.charts.spot.setData([x, s(run.spot)]);
  }
  renderHeader(run);
  renderKpis(run);
  renderLegs(run);
  renderTrades(run);
  renderPlayback(run);
}

function renderHeader(run) {
  const st = run.start || {};
  $("run-title").textContent = `${st.strategy || "?"} on ${st.underlying || "?"} ${st.product || ""}`.trim();
  const chips = [
    st.mode && `${st.mode}`,
    st.venue && `venue: ${st.venue}`,
    st.capital && `capital: ${money(st.capital, 0)}`,
    st.ts && `started ${dateTimeOf(st.ts)}`,
    st.delta_hedge && "delta-hedged",
    run.end && run.end.error && `error: ${run.end.error}`,
  ].filter(Boolean);
  $("run-meta").innerHTML = chips.map((c) => `<span class="chip">${escapeHtml(c)}</span>`).join("");
}

function renderKpis(run) {
  const n = run.cursor;
  const capital = (run.start && run.start.capital) || 0;
  const atEnd = run.end && !run.end.error && n === run.t.length;
  const equity = atEnd ? run.end.equity : n ? run.equity[n - 1] : capital;
  const pnl = equity - capital;
  const shownFills = run.fills.filter((f) => f.idx !== -1 && f.idx < n || (atEnd && f.idx !== -1));
  const fees = shownFills.reduce((a, f) => a + f.fees, 0);
  const position = atEnd ? 0 : n ? run.position[n - 1] : 0;
  const dd = n ? run.dd[n - 1] : 0;
  const tiles = [
    ["Equity", money(equity), `from ${money(capital, 0)}`],
    ["Net PnL", pnlHtml(pnl, signedMoney(pnl)), pct(capital ? (pnl / capital) * 100 : null)],
    ["Fees paid", money(fees), capital ? `${((fees / capital) * 100).toFixed(2)}% of capital` : ""],
    ["Trades", String(shownFills.length), ""],
    ["Position", qty(position), position > 0 ? "long" : position < 0 ? "short" : "flat"],
    ["Max drawdown", `${dd.toFixed(2)}%`, ""],
  ];
  const hedge = n ? run.hedge[n - 1] : null;
  if (hedge) {
    const hedgePnl = atEnd && run.end.hedge ? run.end.hedge.pnl : hedge.pnl;
    const hedgePosition = atEnd ? 0 : hedge.position;
    tiles[2][0] = "Option fees";
    tiles[3][0] = "Option trades";
    tiles.push(
      ["Options PnL", pnlHtml(pnl - hedgePnl, signedMoney(pnl - hedgePnl)), "without the hedge"],
      ["Hedge PnL", pnlHtml(hedgePnl, signedMoney(hedgePnl)), `perp position ${qty(hedgePosition)}`],
    );
  }
  $("kpis").innerHTML = tiles
    .map(([label, value, sub]) => `<div class="kpi"><div class="kpi-label">${label}</div><div class="kpi-value">${value}</div><div class="kpi-sub">${sub}</div></div>`)
    .join("");
}

function renderLegs(run) {
  const n = run.cursor;
  const legs = n ? run.legs[n - 1] : [];
  $("quotes-time").textContent = n ? `at ${timeOf(run.t[n - 1])}` : "";
  $("legs-body").innerHTML = legs.length
    ? legs.map((l) => `<tr>
        <td>${l.ratio < 0 ? "−" : ""}${escapeHtml(l.name)}</td>
        <td class="num">${qty(l.bid_size)}</td><td class="num">${money(l.bid)}</td>
        <td class="num">${money(l.ask)}</td><td class="num">${qty(l.ask_size)}</td>
        <td class="num">${l.iv == null ? "–" : (l.iv * 100).toFixed(1) + "%"}</td>
        <td class="num">${l.delta == null ? "–" : l.delta.toFixed(3)}</td></tr>`).join("")
    : `<tr class="empty-row"><td colspan="7">No quotes yet</td></tr>`;
}

function renderTrades(run) {
  const n = run.cursor;
  const atEnd = n === run.t.length;
  const shown = run.fills.filter((f) => f.idx !== -1 && (f.idx < n || atEnd)).slice(-300).reverse();
  $("trades-count").textContent = shown.length ? `(${shown.length})` : "";
  $("trades-body").innerHTML = shown.length
    ? shown.map((f) => `<tr>
        <td>${timeOf(f.ts)}</td>
        <td class="${f.contracts > 0 ? "side-buy" : "side-sell"}">${f.contracts > 0 ? "Buy" : "Sell"}</td>
        <td class="num">${qty(Math.abs(f.contracts))}</td>
        <td class="num">${money(f.price)}</td>
        <td class="num">${money(f.fees)}</td>
        <td>${escapeHtml(f.reason)}</td></tr>`).join("")
    : `<tr class="empty-row"><td colspan="6">No trades yet</td></tr>`;
}

function renderPlayback(run) {
  const total = run.t.length;
  const live = run.status === "live";
  const scrub = $("scrubber");
  scrub.max = String(Math.max(1, total));
  scrub.value = String(Math.max(1, run.cursor));
  $("live-badge").hidden = !live;
  $("btn-live").hidden = !live || state.following;
  $("btn-play").textContent = state.playing ? "⏸" : "▶";
  $("btn-play").setAttribute("aria-label", state.playing ? "Pause" : "Play");
  $("clock").textContent = total ? `${timeOf(run.t[Math.max(0, run.cursor - 1)])} · ${run.cursor}/${total}` : "waiting for data…";
}

// ---------- playback ----------
function startPlayback() {
  const run = state.run;
  if (!run || !run.t.length) return;
  if (run.cursor >= run.t.length) run.cursor = 1;
  state.playing = true;
  state.following = false;
  let simTs = run.t[run.cursor - 1];
  let lastFrame = performance.now();
  let lastRender = 0;
  const step = (now) => {
    if (!state.playing || state.run !== run) return;
    const speed = Number($("speed").value);
    simTs += ((now - lastFrame) / 1000) * speed;
    lastFrame = now;
    while (run.cursor < run.t.length && run.t[run.cursor] <= simTs) run.cursor++;
    if (now - lastRender > 80) { render(); lastRender = now; }
    if (run.cursor >= run.t.length) {
      stopPlayback();
      if (run.status === "live") state.following = true;
      render();
      return;
    }
    state.playFrame = requestAnimationFrame(step);
  };
  state.playFrame = requestAnimationFrame(step);
  render();
}

function stopPlayback() {
  state.playing = false;
  if (state.playFrame) cancelAnimationFrame(state.playFrame);
  state.playFrame = null;
}

// ---------- theme ----------
function applyTheme(theme) {
  if (theme) document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
  if (state.run) { buildCharts(); render(); }
}

function currentTheme() {
  const set = document.documentElement.dataset.theme;
  if (set) return set;
  return matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
}

// ---------- wiring ----------
function init() {
  try {
    const saved = localStorage.getItem("straddle-theme");
    if (saved) document.documentElement.dataset.theme = saved;
  } catch (err) { /* storage unavailable: follow the OS */ }

  $("theme-toggle").addEventListener("click", () => {
    const next = currentTheme() === "dark" ? "light" : "dark";
    try { localStorage.setItem("straddle-theme", next); } catch (err) { /* ignore */ }
    applyTheme(next);
  });
  $("btn-play").addEventListener("click", () => (state.playing ? (stopPlayback(), render()) : startPlayback()));
  $("btn-restart").addEventListener("click", () => {
    if (!state.run) return;
    stopPlayback();
    state.run.cursor = 1;
    startPlayback();
  });
  $("scrubber").addEventListener("input", (ev) => {
    if (!state.run) return;
    stopPlayback();
    state.run.cursor = Number(ev.target.value);
    state.following = state.run.status === "live" && state.run.cursor >= state.run.t.length;
    render();
  });
  $("btn-live").addEventListener("click", () => {
    if (!state.run) return;
    stopPlayback();
    state.following = true;
    state.run.cursor = state.run.t.length;
    render();
  });
  let resizeTimer;
  window.addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(resizeCharts, 120); });

  refreshRuns();
  setInterval(refreshRuns, RUNS_POLL_MS);
}

init();
