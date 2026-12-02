"use strict";
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const state = {
  origins: [], destinations: [], airlines: [],  // chosen codes
  airlineNames: {}, currency: "usd", result: null, day: null, shown: 40,
};

// ---------- helpers ----------
async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(body.detail ? (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail)) : `HTTP ${r.status}`);
  return body;
}
// Always label the currency (CA$ / US$), the way Google Flights and booking sites do.
const money = (n, cur) => ((cur || state.currency) === "cad" ? "CA$" : "US$") + Math.round(n).toLocaleString("en-US");
// Watches store prices in the currency they were created with; show them in the one picked up top.
const toCur = (n, from) => n == null || from === state.currency || !state.cadPerUsd ? n
  : from === "usd" ? n * state.cadPerUsd : n / state.cadPerUsd;
const wm = (n, from) => from === state.currency || state.cadPerUsd ? money(toCur(n, from), state.currency) : money(n, from);
// The same amount in the other currency, so prices compare at a glance with sites that use it.
const otherMoney = (n) => {
  const r = state.result?.meta?.cad_per_usd || state.cadPerUsd;
  if (!r) return "";
  return state.currency === "cad" ? "≈ " + money(n / r, "usd") : "≈ " + money(n * r, "cad");
};
const fmtDate = (iso, opts = { weekday: "short", month: "short", day: "numeric" }) => new Date(iso.slice(0, 10) + "T12:00:00").toLocaleDateString(undefined, opts);
const fmtTime = (iso) => iso.length > 10 ? iso.slice(11, 16) : "";
const fmtDur = (m) => m ? `${Math.floor(m / 60)}h ${m % 60 ? (m % 60) + "m" : ""}`.trim() : "";
const stopsText = (n) => n === 0 ? "Nonstop" : `${n} stop${n > 1 ? "s" : ""}`;
const isoDay = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
function status(msg, kind = "") {
  const el = $("#status");
  el.hidden = !msg; el.className = "status " + kind; el.textContent = msg || "";
}

// ---------- place chips with autocomplete ----------
function renderChips(list) {
  const box = document.querySelector(`.chips[data-for="${list}"]`);
  box.querySelectorAll(".chip").forEach((c) => c.remove());
  const input = box.querySelector("input");
  for (const code of state[list]) {
    const chip = document.createElement("span");
    chip.className = "chip";
    chip.innerHTML = `${esc(code)}<button type="button" aria-label="Remove ${esc(code)}">×</button>`;
    chip.querySelector("button").onclick = () => { state[list] = state[list].filter((c) => c !== code); renderChips(list); };
    box.insertBefore(chip, input);
  }
}
function setupChips(list) {
  const box = document.querySelector(`.chips[data-for="${list}"]`);
  const input = box.querySelector("input");
  let menu = null, timer = null, items = [], active = -1;
  const close = () => { menu?.remove(); menu = null; items = []; active = -1; };
  const add = (code) => {
    code = code.trim().toUpperCase();
    if (/^[A-Z]{3}$/.test(code) && !state[list].includes(code) && state[list].length < 5) state[list].push(code);
    input.value = ""; close(); renderChips(list);
  };
  const show = () => {
    menu?.remove(); menu = null;
    if (!items.length) return;
    menu = document.createElement("div");
    menu.className = "suggest";
    items.forEach((p, i) => {
      const row = document.createElement("div");
      row.innerHTML = `<b>${esc(p.code)}</b><span>${esc(p.type === "airport" ? p.name + " · " + p.city : p.name + " (all airports)")}<span class="muted"> ${esc(p.country || "")}</span></span>`;
      row.onmousedown = (e) => { e.preventDefault(); add(p.code); };
      if (i === active) row.className = "active";
      menu.appendChild(row);
    });
    box.appendChild(menu);
  };
  input.addEventListener("input", () => {
    clearTimeout(timer);
    const term = input.value.trim();
    if (term.length < 2) return close();
    timer = setTimeout(async () => {
      try { items = (await api(`/api/places?term=${encodeURIComponent(term)}`)).slice(0, 8); active = 0; show(); }
      catch { close(); }
    }, 200);
  });
  input.addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" && items.length) { active = (active + 1) % items.length; show(); e.preventDefault(); }
    else if (e.key === "ArrowUp" && items.length) { active = (active - 1 + items.length) % items.length; show(); e.preventDefault(); }
    else if (e.key === "Enter" || e.key === "," || e.key === "Tab") {
      if (items[active]) { add(items[active].code); e.preventDefault(); }
      else if (input.value.trim()) { add(input.value); e.preventDefault(); }
    } else if (e.key === "Backspace" && !input.value && state[list].length) { state[list].pop(); renderChips(list); }
    else if (e.key === "Escape") close();
  });
  input.addEventListener("blur", () => { if (/^[A-Za-z]{3}$/.test(input.value.trim())) add(input.value); setTimeout(close, 100); });
  box.addEventListener("click", () => input.focus());
}

// ---------- form state ----------
function params() {
  const stops = $("#max_stops").value;
  return {
    origins: state.origins, destinations: state.destinations,
    trip_type: $("#trip_type").value,
    date_from: $("#date_from").value, date_to: $("#date_to").value,
    min_nights: +$("#min_nights").value || 0, max_nights: +$("#max_nights").value || 0,
    max_stops: stops === "" ? null : +stops,
    airlines: state.airlines, sort: $("#sort").value, currency: $("#currency").value,
    google_fill: !$("#google_fill_label").hidden && $("#google_fill").checked,
  };
}
function applyParams(p) {
  state.origins = p.origins || []; state.destinations = p.destinations || [];
  state.airlines = p.airlines || [];
  $("#trip_type").value = p.trip_type || "roundtrip";
  if (p.date_from) $("#date_from").value = p.date_from;
  if (p.date_to) $("#date_to").value = p.date_to;
  $("#min_nights").value = p.min_nights ?? 5; $("#max_nights").value = p.max_nights ?? 9;
  $("#max_stops").value = p.max_stops ?? ""; $("#sort").value = p.sort || "destination";
  // (currency comes from the top-bar switch, not from saved form values)
  $("#google_fill").checked = !!p.google_fill;
  renderChips("origins"); renderChips("destinations"); syncTripType();
}
function syncTripType() {
  document.querySelectorAll(".rt").forEach((el) => (el.hidden = $("#trip_type").value !== "roundtrip"));
}

// ---------- search ----------
let searchSeq = 0;
async function runSearch() {
  const p = params();
  if (!p.origins.length || !p.destinations.length) return status("Add at least one origin and one destination.", "error");
  if (!p.date_from || !p.date_to) return status("Pick a departure window.", "error");
  localStorage.setItem("fw.params", JSON.stringify(p));
  const seq = ++searchSeq;
  const routes = p.origins.length * p.destinations.length;
  const estSeconds = p.google_fill ? routes * state.googleMax * (state.googleDelay + 1) : 3 + routes;
  status("");
  startProgress(estSeconds, p.google_fill
    ? `Checking Google Flights one day at a time (up to ~${Math.ceil(estSeconds / 60)} min, faster when cached)`
    : "Searching fares");
  $("#search button[type=submit]").disabled = true;
  try {
    const res = await api("/api/search", { method: "POST", body: JSON.stringify(p) });
    if (seq !== searchSeq) return;
    await finishProgress();
    state.result = res; state.day = null; state.shown = 40;
    const m = res.meta;
    const g = m.google || {};
    let src = m.demo ? "Demo data (made-up prices)" : `Travelpayouts: ${m.api_calls} calls (${m.from_cache} cached)`;
    if (p.google_fill && m.google_available) src += ` · Google Flights: ${g.searched + g.from_cache} days checked, ${g.fares} fares`;
    if (g.error) src += ` · Google error: ${g.error}`;
    status(res.total ? `${res.total} fares match · ${src}. Prices are cached from recent searches, so confirm before booking.`
      : res.relaxed ? `Nothing matches your ${res.relaxed.loosened.join(" and ")} filter · ${src}.`
      : `No prices found for these routes and dates · ${src}.`);
    $("#filters").hidden = false; $("#preview_title").hidden = false;
    renderAirlineMenu(); renderCalendar(); renderResults(); renderCoverage(p);
    if (res.total) confetti(70);
  } catch (e) {
    if (seq === searchSeq) { stopProgress(); status(e.message, "error"); }
  } finally {
    $("#search button[type=submit]").disabled = false;
  }
}

// ---------- loading bars & confetti ----------
let progTimer = null, progVal = 0;
function startProgress(estSeconds, label) {
  clearInterval(progTimer);
  progVal = 0;
  $("#loadbar").classList.add("on");
  $("#progress").hidden = false;
  $("#progress_text").textContent = label + "…";
  const t0 = Date.now();
  progTimer = setInterval(() => {
    // Ease toward 95% over the estimate; never claims done before the server answers.
    const x = (Date.now() - t0) / 1000 / estSeconds;
    progVal = Math.min(95, 95 * (1 - Math.exp(-2.2 * x)));
    $("#progress_fill").style.width = progVal + "%";
    $("#progress_pct").textContent = Math.floor(progVal) + "%";
  }, 120);
}
async function finishProgress() {
  clearInterval(progTimer);
  $("#progress_fill").style.width = "100%";
  $("#progress_pct").textContent = "100%";
  await new Promise((r) => setTimeout(r, 450));
  stopProgress();
}
function stopProgress() {
  clearInterval(progTimer);
  $("#loadbar").classList.remove("on");
  $("#progress").hidden = true;
  $("#progress_fill").style.width = "0";
}
function confetti(n = 80) {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const colors = ["#3876ff", "#7c5cff", "#ff5ca8", "#12b76a", "#ffc53d", "#ff7a45"];
  for (let i = 0; i < n; i++) {
    const c = document.createElement("i");
    c.className = "confetti";
    c.style.left = Math.random() * 100 + "vw";
    c.style.background = colors[i % colors.length];
    c.style.animationDuration = 1.6 + Math.random() * 1.8 + "s";
    c.style.animationDelay = Math.random() * 0.4 + "s";
    c.style.transform = `rotate(${Math.random() * 360}deg)`;
    document.body.appendChild(c);
    setTimeout(() => c.remove(), 4200);
  }
}

// ---------- op-art wave columns behind the hero ----------
function startWaves() {
  const cv = $("#waves");
  if (!cv) return;
  const ctx = cv.getContext("2d");
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  let w, h;
  const size = () => { w = cv.width = cv.offsetWidth * devicePixelRatio; h = cv.height = cv.offsetHeight * devicePixelRatio; };
  size(); addEventListener("resize", size);
  const draw = (t) => {
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = getComputedStyle(document.documentElement).getPropertyValue("--wave");
    const cols = Math.ceil(w / (14 * devicePixelRatio));
    const colW = w / cols;
    for (let i = 0; i < cols; i++) {
      const phase = i * 0.32 + t / 900;
      for (let y = 0; y < h; y += 10 * devicePixelRatio) {
        const amp = Math.sin(y / (h / 3) + phase) * 0.5 + 0.5;
        const bw = colW * (0.15 + 0.65 * amp);
        ctx.fillRect(i * colW + (colW - bw) / 2, y, bw, 6 * devicePixelRatio);
      }
    }
    if (!still) requestAnimationFrame(draw);
  };
  requestAnimationFrame(draw);
}

function renderCalendar() {
  const card = $("#calendar_card"), cal = $("#calendar");
  const days = state.result?.calendar || [];
  card.hidden = !days.length;
  if (!days.length) return;
  const byDate = Object.fromEntries(days.map((d) => [d.date, d]));
  const prices = days.map((d) => d.price);
  const min = Math.min(...prices), max = Math.max(...prices);
  const start = new Date(params().date_from + "T12:00:00"), end = new Date(params().date_to + "T12:00:00");
  let html = "", idx = 0;
  for (let d = new Date(start); d <= end; d.setDate(d.getDate() + 1), idx++) {
    const key = isoDay(d), item = byDate[key];
    const h = item ? 15 + 85 * (max === min ? 1 : (item.price - min) / (max - min)) : 0;
    const label = d.getDate() === 1 || (+d === +start && d.getDate() <= 24) ?`<span class="month">${d.toLocaleDateString(undefined, { month: "short" })}</span>` : "";
    const cls = ["day", item ? "" : "gap", item && item.price === min ? "best" : "", item && item.level ? "lvl-" + item.level : "", state.day === key ? "sel" : ""].join(" ");
    const title = item ? `${fmtDate(key)}: ${money(item.price)}${item.nights != null ? ` (${item.nights} nights)` : ""}` : `${fmtDate(key)}: no data`;
    html += `<div class="${cls}" data-day="${key}" title="${esc(title)}">${label}<div class="bar" style="height:${h}%; --i:${idx}"></div></div>`;
  }
  cal.innerHTML = html;
  cal.classList.toggle("dense", idx > 120);   // long windows (up to a year) still fit
  card.querySelector(".cal-legend")?.remove();
  card.insertAdjacentHTML("beforeend", `<div class="cal-legend"><span>Cheapest: <b>${money(min)}</b> · highest daily low ${money(max)}</span><span>Click a day to see only its fares</span></div>`);
  cal.querySelectorAll(".day:not(.gap)").forEach((el) => (el.onclick = () => {
    state.day = state.day === el.dataset.day ? null : el.dataset.day; state.shown = 40;
    renderCalendar(); renderResults();
  }));
  $("#clear_day").hidden = !state.day;
}



function dealText(d) {
  const pct = Math.round(-d.pct_below * 100);
  return `${pct > 0 ? "+" : ""}${pct}% vs normal`;
}
function dealBadge(d) {
  // Only worth showing when it's meaningfully cheap; otherwise stay out of the way.
  if (!d || d.pct_below < 0.05) return "";
  return `<span class="deal deal-${d.level}">${dealText(d)} <span class="deal-base">(${money(d.expected)})</span></span>`;
}

function renderCoverage(p) {
  const box = $("#coverage");
  const cov = state.result?.coverage || [];
  const empty = cov.filter((c) => c.fares === 0);
  const thin = cov.filter((c) => c.fares > 0 && c.days < 5);
  if (!empty.length && !thin.length) { box.hidden = true; return; }
  const names = (list) => list.map((c) => `<b>${esc(c.origin)} → ${esc(c.destination)}</b>`).join(", ");
  const canGoogle = !$("#google_fill_label").hidden && !p.google_fill;
  const mins = Math.max(1, Math.ceil((empty.length + thin.length) * state.googleMax * (state.googleDelay + 1.5) / 60));
  box.innerHTML =
    (empty.length ? `<div>No cached prices at all for ${names(empty)}. Aviasales only knows routes its own users searched recently, and nobody has searched these.</div>` : "") +
    (thin.length ? `<div>Only a few days have prices for ${names(thin)}.</div>` : "") +
    (canGoogle ? `<button type="button" class="primary" id="cov_google">Check Google Flights for these (≈${mins} min)</button>
       <span class="muted small">Or add a watch: watches fill these from Google in the background.</span>`
      : p.google_fill ? `<div class="muted small">Google was checked too (${state.googleMax} days per route per search). Add a watch to keep filling the rest in the background.</div>` : "");
  box.hidden = false;
  $("#cov_google")?.addEventListener("click", () => { $("#google_fill").checked = true; runSearch(); });
}

function renderResults() {
  const box = $("#results");
  let fares = state.result?.fares || [];
  const relaxed = state.result?.relaxed;
  if (!fares.length && relaxed) {
    // Nothing matched every filter: show the cheapest fares with some filters loosened.
    fares = relaxed.fares;
    box.dataset.relaxed = "1";
  } else delete box.dataset.relaxed;
  if (state.day) fares = fares.filter((f) => f.departure_at.slice(0, 10) === state.day);
  const leg = (when, from, to, stops, dur) => `
    <div class="leg"><span class="when">${esc(fmtDate(when))} ${esc(fmtTime(when))}</span>
      <span>${esc(from)} → ${esc(to)}</span>
      ${stops == null ? `<span class="meta">return flight details on Google</span>`
        : `<span class="${stops === 0 ? "stops0" : ""}">${stopsText(stops)}</span>`}
      <span class="meta">${esc(fmtDur(dur))}</span></div>`;
  const airlineName = (f) => state.airlineNames[f.airline] || (f.airline_names || []).join(" + ") || f.airline;
  const cheapest = Math.min(...fares.map((f) => f.price));
  const relaxNote = box.dataset.relaxed
    ? `<div class="relaxed-note">There are flights for your dates and trip length, but none match your <b>${esc(relaxed.loosened.join(" and "))}</b> filter. Here's what that filter is hiding:</div>` : "";
  const grouped = $("#sort").value === "destination";
  const groupInfo = {};
  if (grouped) for (const f of fares) {
    const g = (groupInfo[f.pair[1]] ||= { n: 0, min: Infinity });
    g.n++; g.min = Math.min(g.min, f.price);
  }
  let lastGroup = null;
  const header = (f) => {
    if (!grouped || f.pair[1] === lastGroup) return "";
    lastGroup = f.pair[1];
    const g = groupInfo[lastGroup];
    return `<h3 class="group-head"><span>→ ${esc(lastGroup)}</span><span class="muted">${g.n} fare${g.n > 1 ? "s" : ""} · from ${money(g.min)}</span></h3>`;
  };
  box.innerHTML = relaxNote + fares.slice(0, state.shown).map((f, i) => header(f) + `
    <article class="fare${f.price === cheapest ? " top" : ""}" style="--i:${Math.min(i, 20)}">
      <div class="legs">
        ${leg(f.departure_at, f.origin, f.destination, f.stops_out, f.duration_to)}
        ${f.return_at ? leg(f.return_at, f.destination, f.origin, f.stops_back, f.duration_back) : ""}
        <div class="meta">${esc(airlineName(f))}${f.flight_number ? " · " + esc(f.airline + f.flight_number) : ""}${f.nights != null ? ` · ${f.nights} nights` : " · one way"}<span class="src">${f.source === "google" ? "Google Flights" : "Aviasales cache"}</span></div>
      </div>
      <div>
        <div class="price">${money(f.price)}${f.price === cheapest ? `<span class="deal-tag">Cheapest</span>` : ""}</div>
        <div class="alt-cur">${otherMoney(f.price)}</div>
        <div class="deal-row">${dealBadge(f.deal)}</div>
        <div class="actions">
          <a href="${esc(f.google_url)}" target="_blank" rel="noopener">Check on Google Flights</a>
          ${f.aviasales_url ? `<a href="${esc(f.aviasales_url)}" target="_blank" rel="noopener">Aviasales</a>` : ""}
        </div>
      </div>
    </article>`).join("") +
    (fares.length > state.shown ? `<div class="more"><button type="button" id="more">Show more (${fares.length - state.shown} left)</button></div>` : "");
  $("#more")?.addEventListener("click", () => { state.shown += 40; renderResults(); });
}

function renderAirlineMenu() {
  const menu = $("#airlines_menu");
  const codes = [...new Set([...(state.result?.airlines_found || []), ...state.airlines])]
    .sort((a, b) => (state.airlineNames[a] || a).localeCompare(state.airlineNames[b] || b));
  menu.innerHTML = `<div class="menu-actions"><button type="button" class="link" data-act="all">All airlines</button><button type="button" class="link" data-act="apply">Apply</button></div>` +
    (codes.length ? codes.map((c) => `<label><input type="checkbox" value="${esc(c)}" ${state.airlines.includes(c) ? "checked" : ""}> ${esc(state.airlineNames[c] || c)} <span class="muted">${esc(c)}</span></label>`).join("")
      : `<p class="muted small">No airlines in these results yet.</p>`);
  $("#airlines_btn").textContent = state.airlines.length
    ? `Airlines: ${state.airlines.length === 1 ? (state.airlineNames[state.airlines[0]] || state.airlines[0]) : state.airlines.length + " selected"}`
    : "Airlines: all";
  menu.querySelector('[data-act="all"]').onclick = () => { state.airlines = []; menu.hidden = true; runSearch(); };
  menu.querySelector('[data-act="apply"]').onclick = () => {
    state.airlines = [...menu.querySelectorAll("input:checked")].map((i) => i.value);
    menu.hidden = true; runSearch();
  };
}

// ---------- watches ----------
const ago = (t) => {
  const s = Math.max(0, Date.now() / 1000 - t);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min ago`;
  return `${Math.round(s / 86400)} days ago`;
};
const until = (t) => {
  const s = t - Date.now() / 1000;
  if (s <= 60) return "within a minute";
  if (s < 3600) return `in ${Math.round(s / 60)} min`;
  return `in ${Math.floor(s / 3600)} h ${Math.round((s % 3600) / 60)} min`;
};
const clock = (t) => new Date(t * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
const took = (r) => r.finished_at ? `${Math.max(1, Math.round((r.finished_at - r.started_at) / 60))} min` : "";
const TRIGGER = { schedule: "scheduled", manual: "you clicked Check now", new: "first check" };

function runLine(r, cur) {
  const s = r.summary || {};
  if (r.status === "error") return `❌ Failed: ${esc(r.error || "unknown error")}`;
  if (r.status === "interrupted") return `⚠️ Cut off (${esc(r.error || "server restarted")}); retrying automatically`;
  if (r.status === "running") return "⏳ Running…";
  const parts = [
    `${s.fares} fares`,
    `${s.days_priced} of ${s.days_total} departure days priced`,
    s.cheapest != null ? `cheapest ${wm(s.cheapest, cur)}` : null,
    s.google_searched ? `${s.google_searched} Google searches` : null,
  ].filter(Boolean).join(" · ");
  return `✅ ${esc(parts)}`;
}

function runStatus(w) {
  const cur = w.params.currency || "usd";
  const last = (w.runs || []).find((r) => r.status !== "running");
  let head;
  if (w.running_since) {
    head = `<div class="run run--live"><span class="dot live"></span><b>Checking now</b> · started ${esc(ago(w.running_since))}. This takes a few minutes: it searches each route day by day.</div>`;
  } else if (!last) {
    head = `<div class="run"><span class="dot"></span><b>Not checked yet</b> · first check starts ${esc(until(w.next_check))}</div>`;
  } else {
    const s = last.summary || {};
    const cls = last.status === "ok" ? "ok" : last.status === "error" ? "bad" : "warn";
    head = `<div class="run run--${cls}"><span class="dot ${cls === "ok" ? "on" : cls}"></span>
      <b>Last check ${esc(ago(last.started_at))}</b> (${esc(clock(last.started_at))}${took(last) ? ", took " + esc(took(last)) : ""})
      <div class="run__detail">${runLine(last, cur)}</div>
      ${s.note ? `<div class="run__note">${esc(s.note)}</div>` : ""}
      ${(s.empty_routes || []).length ? `<div class="run__note warn">No prices found for ${esc(s.empty_routes.join(", "))}</div>` : ""}
      ${s.google_error ? `<div class="run__note warn">Google: ${esc(s.google_error)}</div>` : ""}
    </div>`;
  }
  const next = w.running_since ? "" : `<div class="run__next">🕒 Next automatic check ${esc(until(w.next_check))} (${esc(clock(w.next_check))})</div>`;
  const log = (w.runs || []).length ? `<details class="runlog"><summary>Check log (last ${w.runs.length})</summary><ul>${w.runs.map((r) =>
    `<li><span class="muted">${esc(clock(r.started_at))} · ${esc(TRIGGER[r.trigger] || r.trigger)}${took(r) ? " · " + esc(took(r)) : ""}</span><br>${runLine(r, cur)}${r.summary?.note ? ` <span class="muted">· ${esc(r.summary.note)}</span>` : ""}</li>`).join("")}</ul></details>` : "";
  return head + next + log;
}

// Right side of a watch card: the cheapest fare matching its settings from the latest check,
// whether or not it's a deal, plus how it compares with the usual price.
function priceBox(w) {
  const cur = w.params.currency || "usd";
  const lastOk = (w.runs || []).find((r) => r.status === "ok" && r.summary);
  const b = lastOk?.summary?.best;
  const day = (d) => fmtDate(d, { month: "short", day: "numeric" });
  if (!b) {
    return `<aside class="watch__side pb">
      <div class="pb__head"><div class="watch__label">Cheapest right now</div>
        <div class="best">${w.best_price != null ? wm(w.best_price, cur) : "—"}</div></div>
      <div class="pb__empty">${w.running_since ? "Shows up when this check finishes" : "Shows up after the first check"}</div>
    </aside>`;
  }
  const airline = state.airlineNames[b.airline] || (b.airline_names || []).join(" + ") || b.airline || "";
  const vs = b.pct_below == null ? `<span class="vs">No normal price to compare yet</span>`
    : b.pct_below >= 0.05 ? `<span class="vs good">▼ ${Math.round(b.pct_below * 100)}% below normal</span>`
    : b.pct_below > -0.05 ? `<span class="vs">≈ the normal price</span>`
    : `<span class="vs high">▲ ${Math.round(-b.pct_below * 100)}% above normal</span>`;
  const fact = (k, v) => v ? `<div class="pb__fact"><dt>${k}</dt><dd>${esc(v)}</dd></div>` : "";
  const lowest = w.best_price != null && w.best_price < b.price;
  return `<aside class="watch__side pb">
    <div class="pb__head">
      <div class="watch__label">Cheapest right now</div>
      <div class="best">${wm(b.price, cur)}</div>
      ${vs}
    </div>
    <dl class="pb__facts">
      ${fact("Route", b.route.replace("-", " → "))}
      ${fact("Dates", `${day(b.departure_at)}${b.return_at ? " – " + day(b.return_at) : " · one way"}`)}
      ${fact("Stops", b.stops != null ? stopsText(b.stops) : "")}
      ${fact("Airline", airline)}
    </dl>
    <div class="pb__compare">
      ${b.expected != null ? `<div><span>Normal price</span><b>${wm(b.expected, cur)}</b></div>` : ""}
      ${lowest ? `<div><span>Lowest ever seen</span><b class="good">${wm(w.best_price, cur)}</b></div>` : ""}
    </div>
    ${b.google_url ? `<a class="pb__link" href="${esc(b.google_url)}" target="_blank" rel="noopener">View on Google Flights <span>→</span></a>` : ""}
  </aside>`;
}

// Price chart, two views:
//   "days": cheapest known fare for every departure day in the window (fills in fast)
//   "time": the cheapest fare overall at each check (how the watch's best price moves)
// Hover (or tap) shows the details of the nearest point.
const chartData = new Map();   // watch id -> {w, hist, days}
const chartMode = new Map();   // watch id -> "days" | "time"
const chartDrawn = new Set();  // animate a chart only the first time it appears
async function loadChart(w) {
  const [hist, days] = await Promise.all([
    api(`/api/watches/${w.id}/history`).catch(() => []),
    api(`/api/watches/${w.id}/days`).catch(() => []),
  ]);
  chartData.set(w.id, { w, hist: hist.filter((h) => h.best_price != null), days });
  drawChart(w.id);
}

const dayLbl = (iso, opts = { month: "short", day: "numeric" }) => fmtDate(iso, opts);
function fareBits(o) {
  return [o.route ? o.route.replace("-", " → ") : null,
    o.stops != null ? stopsText(o.stops) : null,
    o.airline ? (state.airlineNames[o.airline] || o.airline) : null].filter(Boolean).join(" · ");
}

function drawChart(id) {
  const el = document.querySelector(`[data-chart="${id}"]`);
  const data = chartData.get(id);
  if (!el || !data) return;
  const { w } = data;
  const wcur = w.params.currency || "usd", cur = state.currency;
  const hist = data.hist.map((h) => ({ ...h, best_price: toCur(h.best_price, wcur) }));
  const days = data.days.map((d) => ({ ...d, price: toCur(d.price, wcur) }));
  const mode = chartMode.get(id) || (days.length >= 2 ? "days" : "time");
  const normal = toCur((w.runs || []).find((r) => r.status === "ok" && r.summary?.best)?.summary.best.expected, wcur);

  // ---- points for the chosen view: {x (0..1), price, tip, xlabel}
  let pts = [], xTicks = [], xTitle, line, slot = 0;
  if (mode === "days") {
    const p = w.params;
    const start = new Date(Math.max(new Date(p.date_from + "T12:00:00"), new Date(new Date().toDateString())));
    const lastDep = new Date(p.date_to + "T12:00:00");
    const shown = days.filter((d) => new Date(d.date + "T12:00:00") >= start && new Date(d.date + "T12:00:00") <= lastDep);
    const end = lastDep;
    slot = 1 / Math.max(1, (end - start) / 864e5);   // one day's width, as a fraction of the axis
    const span = Math.max(1, (end - start) / 864e5);
    const pos = (iso) => (new Date(iso + "T12:00:00") - start) / 864e5 / span;
    const nightsOf = (d) => d.return_at ? Math.round((new Date(d.return_at + "T12:00:00") - new Date(d.date + "T12:00:00")) / 864e5) : null;
    const long = { weekday: "short", month: "short", day: "numeric" };
    // One bar per week: the cheapest trip leaving that week. (Checks price dates a day or two
    // apart, which looked like duplicates when drawn per day.)
    const weeks = new Map();
    for (const d of shown) {
      const wk = Math.floor((new Date(d.date + "T12:00:00") - start) / (7 * 864e5));
      const g = weeks.get(wk) || { wk, best: null, n: 0 };
      g.n += 1;
      if (!g.best || d.price < g.best.price) g.best = d;
      weeks.set(wk, g);
    }
    slot = 7 / span;
    pts = [...weeks.values()].sort((x, y) => x.wk - y.wk).map(({ wk, best: d, n }) => {
      const ws = new Date(start.getTime() + wk * 7 * 864e5), we = new Date(ws.getTime() + 6 * 864e5);
      const mid = Math.min(1, (wk * 7 + 3.5) / span);
      return {
        x: mid, x2: null, price: d.price, level: d.level,
        tip: `<div class="tip__muted">Week of ${esc(dayLbl(isoDay(ws)))} – ${esc(dayLbl(isoDay(we)))} · ${n} date${n > 1 ? "s" : ""} priced</div>
          <div class="tip__price">${wm(d.price, cur)}</div>
          <div class="tip__trip"><span>Leave</span><b>${esc(dayLbl(d.date, long))}</b>
            ${d.return_at ? `<span>Return</span><b>${esc(dayLbl(d.return_at, long))}</b>` : ""}</div>
          ${fareBits(d) ? `<div>${esc(fareBits(d))}</div>` : ""}
          <div class="tip__muted">${d.seen ? "Price seen " + esc(ago(d.seen)) : "From an earlier check"}</div>`,
      };
    });
    // A tick on the 1st of each month (and the start).
    for (let m = new Date(start.getFullYear(), start.getMonth() + 1, 1); m <= end; m.setMonth(m.getMonth() + 1)) {
      const iso = isoDay(m);
      xTicks.push({ x: pos(iso), label: m.toLocaleDateString(undefined, { month: "short", ...(m.getMonth() === 0 ? { year: "numeric" } : {}) }) });
    }
    const totalDays = Math.round((lastDep - start) / 864e5) + 1;
    xTitle = `Departure week · ${shown.length} of ${totalDays} days priced so far · lower is cheaper`;
    line = false;
  } else {
    const n = hist.length;
    const when = (t) => new Date(t * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
    pts = hist.map((h, i) => ({
      x: n === 1 ? 0.5 : i / (n - 1), price: h.best_price,
      tip: `<b>Check: ${esc(when(h.checked_at))}</b>
        <div class="tip__price">${wm(h.best_price, cur)}</div>
        ${h.departure_at ? `<div>${esc(dayLbl(h.departure_at))}${h.return_at ? " – " + esc(dayLbl(h.return_at)) : ""}</div>` : ""}
        ${fareBits(h) ? `<div>${esc(fareBits(h))}</div>` : ""}`,
      label: when(h.checked_at),
    }));
    xTitle = `Each automatic or manual check · ${n} so far`;
    line = true;
  }

  const tabs = `<div class="chart__tabs" role="tablist">
      <button type="button" role="tab" data-mode="days" class="${mode === "days" ? "on" : ""}">By departure date</button>
      <button type="button" role="tab" data-mode="time" class="${mode === "time" ? "on" : ""}">Over time</button></div>`;
  const legend = line
    ? `<div class="chart__legend"><span class="lg lg--line"></span>Cheapest at each check
        ${normal != null ? `<span class="lg lg--normal"></span>Normal price` : ""} <span class="lg lg--low"></span>Lowest</div>`
    : `<div class="chart__legend"><span class="lg lg--sw lv-typical"></span>Cheapest round trip leaving that week <span class="lg lg--sw lv-deal"></span>Cheapest week</div>`;
  const head = `<div class="chart__head"><div class="watch__label">Price history</div>${tabs}${legend}</div>`;
  const wire = () => el.querySelectorAll(".chart__tabs button").forEach((btn) => btn.onclick = () => { chartMode.set(id, btn.dataset.mode); drawChart(id); });
  if (!pts.length) {
    el.innerHTML = head + `<p class="chart__empty">${mode === "days" ? "No departure days priced yet. They fill in with every check." : "Fills in as checks run."}</p>`;
    wire(); return;
  }

  // ---- geometry
  const W = Math.max(320, Math.round(el.clientWidth - 30)), H = 270, L = 90, R = 20, T = 26, B = 58;
  const vals = pts.map((p) => p.price).concat(normal != null && line ? [normal] : []);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const pad = (hi - lo) * 0.12 || hi * 0.08; lo = Math.max(0, lo - pad); hi += pad;
  const step = [5, 10, 20, 25, 50, 100, 200, 250, 500, 1000].find((s) => (hi - lo) / s <= 5) || 1000;
  lo = Math.floor(lo / step) * step; hi = Math.ceil(hi / step) * step;
  const px = (f) => L + 10 + f * (W - L - R - 20);
  const py = (v) => T + ((hi - v) / (hi - lo)) * (H - T - B);
  const yAxis = [];
  for (let v = lo; v <= hi + 1e-9; v += step) yAxis.push(`<line class="grid" x1="${L}" x2="${W - R}" y1="${py(v)}" y2="${py(v)}"/>
      <line class="tick" x1="${L - 5}" x2="${L}" y1="${py(v)}" y2="${py(v)}"/>
      <text class="axis" x="${L - 9}" y="${py(v) + 4}" text-anchor="end">${wm(v, cur)}</text>`);
  if (mode === "time") {   // date labels at least ~120px apart, always the latest
    const n = pts.length, every = Math.max(1, Math.ceil(120 / ((W - L - R) / Math.max(1, n - 1))));
    xTicks = pts.map((p, i) => ({ i, p })).filter(({ i }) => i === n - 1 || (i % every === 0 && n - 1 - i >= every))
      .map(({ p }) => ({ x: p.x, label: p.label }));
  }
  const xAxis = xTicks.map((t) => `<line class="tick" x1="${px(t.x)}" x2="${px(t.x)}" y1="${H - B}" y2="${H - B + 5}"/>
      ${mode === "days" ? `<line class="grid grid--v" x1="${px(t.x)}" x2="${px(t.x)}" y1="${T}" y2="${H - B}"/>` : ""}
      <text class="axis" x="${px(t.x)}" y="${H - B + 19}" text-anchor="middle">${esc(t.label)}</text>`).join("");
  const min = Math.min(...pts.map((p) => p.price));
  const path = line && pts.length > 1 ? pts.map((p, i) => `${i ? "L" : "M"}${px(p.x).toFixed(1)},${py(p.price).toFixed(1)}`).join(" ") : "";
  const area = path ? `${path} L${px(pts[pts.length - 1].x)},${H - B} L${px(pts[0].x)},${H - B} Z` : "";
  const r = line ? 4.5 : pts.length > 120 ? 3 : 4;
  const lv = (l) => l === "mega" || l === "great" ? "lv-deal" : l === "high" ? "lv-high" : "lv-typical";
  const dots = pts.map((p, i) => {
    const cls = p.price === min ? " pt--low" : p.level === "mega" || p.level === "great" ? " pt--deal" : "";
    const showVal = (line && pts.length <= 8) || p.price === min;
    const y0 = py(p.price), x1 = px(p.x), x2 = p.x2 != null ? px(p.x2) : null;
    const lbl = showVal ? `<text class="val" x="${x2 != null ? (x1 + x2) / 2 : x1}" y="${y0 - 11}" text-anchor="middle">${wm(p.price, cur)}</text>` : "";
    if (!line) {   // one bar per departure day: taller = pricier, the cheapest day in green
      const bw = Math.max(3, Math.min(22, slot * (W - L - R - 20) * 0.75));
      return `<g class="pt day${p.price === min ? " pt--low" : ""}" style="--d:${Math.min(i, 40)}">
        <rect x="${x1 - bw / 2}" y="${y0}" width="${bw}" height="${Math.max(1, H - B - y0)}" rx="${Math.min(3, bw / 2)}"/>${lbl}</g>`;
    }
    return `<g class="pt${cls}" style="--d:${Math.min(i, 40)}"><circle cx="${x1}" cy="${y0}" r="${p.price === min ? r + 1.5 : r}"/>${lbl}</g>`;
  }).join("");
  const norm = normal != null && line ? `<line class="normal" x1="${L}" x2="${W - R}" y1="${py(normal)}" y2="${py(normal)}"/>
      <text class="normal-lbl" x="${W - R}" y="${py(normal) - 6}" text-anchor="end">normal ${wm(normal, cur)}</text>` : "";
  const anim = chartDrawn.has(id + mode) ? "" : " anim";
  chartDrawn.add(id + mode);
  el.innerHTML = head + `<div class="chart__wrap">
    <svg class="chart${anim}${line ? "" : " chart--dots"}" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img"
        aria-label="${mode === "days" ? "Cheapest fare by departure date" : "Cheapest fare at each check"}, lowest ${wm(min, cur)}">
      <defs><linearGradient id="cg${id}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" class="ga"/><stop offset="1" class="gb"/></linearGradient></defs>
      ${yAxis.join("")}${xAxis}${norm}
      <line class="axisline" x1="${L}" x2="${L}" y1="${T}" y2="${H - B}"/>
      <line class="axisline" x1="${L}" x2="${W - R}" y1="${H - B}" y2="${H - B}"/>
      <text class="axis-title" x="${(L + W - R) / 2}" y="${H - 8}" text-anchor="middle">${esc(xTitle)}</text>
      <text class="axis-title" transform="translate(14 ${(T + H - B) / 2}) rotate(-90)" text-anchor="middle">Cheapest fare (${cur === "cad" ? "CA$" : "US$"})</text>
      ${area ? `<path class="area" d="${area}" fill="url(#cg${id})"/>` : ""}
      ${path ? `<path class="line" d="${path}"/>` : ""}
      <line class="cross" x1="0" x2="0" y1="${T}" y2="${H - B}" visibility="hidden"/>
      ${dots}
      <rect class="hit" x="${L}" y="${T}" width="${W - L - R}" height="${H - T - B}"/>
    </svg>
    <div class="chart__tip" hidden></div>
  </div>`;
  wire();

  // ---- hover / tap: nearest point by x
  const svg = el.querySelector("svg"), tip = el.querySelector(".chart__tip"), cross = svg.querySelector(".cross");
  const groups = [...svg.querySelectorAll(".pt")];
  let active = -1;
  const show = (ev) => {
    const box = svg.getBoundingClientRect(), k = W / box.width;
    const mx = (ev.clientX - box.left) * k, my = (ev.clientY - box.top) * k;
    let best = 0, bd = Infinity;
    pts.forEach((p, i) => {
      const a = px(p.x), b = p.x2 != null ? px(p.x2) : a;
      const dx = mx < a ? a - mx : mx > b ? mx - b : 0;
      const d = Math.abs(a - mx);
      if (d < bd) { bd = d; best = i; }
    });
    if (best !== active) { groups[active]?.classList.remove("hot"); groups[best].classList.add("hot"); active = best; }
    const p = pts[best], cx = p.x2 != null ? (px(p.x) + px(p.x2)) / 2 : px(p.x), cy = py(p.price);
    cross.setAttribute("x1", cx); cross.setAttribute("x2", cx); cross.setAttribute("visibility", "visible");
    tip.innerHTML = p.tip; tip.hidden = false;
    const left = cx / k, top = cy / k, tw = tip.offsetWidth;
    tip.style.left = `${Math.min(Math.max(left - tw / 2, 0), box.width - tw)}px`;
    tip.style.top = `${Math.max(top - tip.offsetHeight - 14, 0)}px`;
  };
  const hide = () => { tip.hidden = true; cross.setAttribute("visibility", "hidden"); groups[active]?.classList.remove("hot"); active = -1; };
  svg.addEventListener("pointermove", show);
  svg.addEventListener("pointerdown", show);
  svg.addEventListener("pointerleave", hide);
}
// Redraw a chart whenever its box changes width (first layout, window resize, theme/font changes).
const chartWidths = new Map();
const chartObserver = new ResizeObserver((entries) => {
  for (const e of entries) {
    const id = +e.target.dataset.chart, wNow = Math.round(e.contentRect.width);
    if (wNow && chartWidths.get(id) !== wNow) { chartWidths.set(id, wNow); drawChart(id); }
  }
});

let watchTimer = null;
async function loadStatusChips() {
  let st; try { st = await api("/api/status"); } catch { return; }
  if (st.cad_per_usd) state.cadPerUsd = st.cad_per_usd;
  const hb = st.heartbeat || {};
  // Busy with a long check counts as alive; only a silent, idle checker is a problem.
  const alive = st.checking > 0 || (hb.scheduler && Date.now() / 1000 - hb.scheduler < 180);
  const label = st.checking > 0 ? `🟢 Checker busy: checking ${st.checking} watch${st.checking > 1 ? "es" : ""} now` : alive ? "🟢 Checker running" : "🔴 Checker not responding";
  $("#watch_note").innerHTML = [
    `<span class="${alive ? "ok" : "bad"}">${label} · server up since ${esc(clock(st.started_at))}</span>`,
    `<span>⏱ Each watch re-checked every ${st.check_interval_hours} h</span>`,
    hb.trickle ? `<span title="Refreshes a few stale dates every ${st.trickle_minutes} min to build price history">🔄 Background refresh ${esc(ago(hb.trickle))}: ${esc(hb.trickle_note || "running")}</span>` : "",
    `<span>${st.discord ? "💬 Alerts go to Discord" : "💬 Discord not set up"}</span>`,
    st.google ? `<span>🔎 Google searches today: ${st.google_used_today} / ${st.google_daily_budget}</span>` : "",
  ].join("");
}
async function loadWatches() {
  const box = $("#watches");
  let list;
  clearTimeout(watchTimer);
  try { list = await api("/api/watches"); } catch (e) { box.textContent = e.message; watchTimer = setTimeout(loadWatches, 30000); return; }
  // Refresh on its own: every 5 s while a check runs, every minute otherwise.
  watchTimer = setTimeout(loadWatches, list.some((w) => w.running_since) ? 5000 : 60000);
  const openLogs = new Set([...box.querySelectorAll("details.runlog[open]")].map((d) => d.closest(".watch").dataset.id));
  loadStatusChips();
  if (!list.length) { box.innerHTML = `<p class="muted small">No watches yet. Set one up below: pick routes and dates, then click 🔔 Start watching.</p>`; return; }
  box.innerHTML = list.map((w, i) => {
    const p = w.params, f = w.best_fare;
    const route = `${p.origins.join("/")} → ${p.destinations.join("/")}`;
    const day = (d, y) => fmtDate(d, { month: "short", day: "numeric", ...(y ? { year: "numeric" } : {}) });
    const tags = [
      `✈ ${p.trip_type === "roundtrip" ? `Round trip · ${p.min_nights}–${p.max_nights} nights` : "One way"}`,
      `📅 ${day(p.date_from)} – ${day(p.date_to, true)}`,
      p.max_stops != null ? (p.max_stops === 0 ? "Nonstop only" : `≤ ${p.max_stops} stop${p.max_stops > 1 ? "s" : ""}`) : null,
      p.airlines.length ? p.airlines.join(", ") : null,
    ].filter(Boolean);
    const when = (t) => new Date(t * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
    const checked = w.last_checked ? when(w.last_checked) : null;
    const low = f ? `${fmtDate(f.departure_at)}${f.return_at ? " – " + fmtDate(f.return_at) : ""} · ${state.airlineNames[f.airline] || f.airline} · ${stopsText(f.max_stops)}${f.deal ? ` · ${dealText(f.deal)}` : ""}` : null;
    const evName = { new_low: "new low", deal: "deal", move: "move" };
    return `<article class="watch" data-id="${w.id}" style="--i:${i}">
      <div class="watch__main">
        <div class="watch__title">${esc(w.name)}</div>
        ${w.name !== route ? `<div class="watch__route">${esc(route)}</div>` : ""}
        <div class="tags">${tags.map((t, j) => `<span class="tag" style="--j:${j}">${esc(t)}</span>`).join("")}</div>
        ${low ? `<div class="watch__status">Lowest so far: ${esc(low)}</div>` : ""}
        ${runStatus(w)}
        ${(w.events || []).length ? `<ul class="events">${w.events.map((e) => `<li><span class="ev ev-${esc(e.kind)}">${esc(evName[e.kind] || e.kind)}</span> ${esc(e.text)} <span class="muted">· ${esc(when(e.at))}</span></li>`).join("")}</ul>` : ""}
      </div>
      ${priceBox(w)}
      <section class="watch__chart" data-chart="${w.id}"></section>
      <div class="watch__foot">
        <label class="sens">🔔 Alert me about
          <select data-act="sens">
            <option value="deals" ${w.sensitivity === "deals" ? "selected" : ""}>New lows + great deals</option>
            <option value="mega" ${w.sensitivity === "mega" ? "selected" : ""}>Only mega deals</option>
            <option value="all" ${w.sensitivity === "all" ? "selected" : ""}>Every big price move</option>
          </select></label>
        <div class="btns">
          <button type="button" class="pill" data-act="load">Preview</button>
          <button type="button" class="pill pill--accent" data-act="check">Check now</button>
          <button type="button" class="pill pill--danger" data-act="del">Delete</button>
        </div>
      </div>
    </article>`;
  }).join("");
  box.querySelectorAll(".watch").forEach((el) => { if (openLogs.has(el.dataset.id)) el.querySelector("details.runlog")?.setAttribute("open", ""); });
  requestAnimationFrame(() => box.classList.add("settled"));
  for (const w of list) { chartWidths.delete(w.id); chartObserver.observe(box.querySelector(`[data-chart="${w.id}"]`)); drawChart(w.id); loadChart(w); }
  box.querySelectorAll(".watch").forEach((row) => {
    const id = +row.dataset.id, w = list.find((x) => x.id === id);
    row.querySelector('[data-act="sens"]').onchange = async (e) => {
      await api(`/api/watches/${id}/sensitivity`, { method: "PUT", body: JSON.stringify({ sensitivity: e.target.value }) });
      status(`${w.name}: alert setting saved.`);
    };
    row.querySelector('[data-act="load"]').onclick = () => { applyParams(w.params); runSearch(); $("#preview_title").scrollIntoView({ behavior: "smooth" }); };
    row.querySelector('[data-act="check"]').onclick = async (e) => {
      e.target.disabled = true; e.target.textContent = "Starting…";
      try { await api(`/api/watches/${id}/check`, { method: "POST" }); }
      catch (err) { status(err.message, "error"); }
      loadWatches();
    };
    row.querySelector('[data-act="del"]').onclick = async () => {
      if (!confirm(`Delete the watch "${w.name}"?`)) return;
      await api(`/api/watches/${id}`, { method: "DELETE" }); loadWatches();
    };
  });
}
// One currency for the whole page: watches, charts, preview results and the form.
function setCurrency(cur, user) {
  state.currency = cur; $("#currency").value = cur;
  document.querySelectorAll("#cur_toggle button").forEach((b) => b.setAttribute("aria-checked", b.dataset.cur === cur));
  if (!user) return;
  localStorage.setItem("fw.cur", cur);
  loadWatches();
  if (state.result) runSearch();
}

// ---------- wiring ----------
async function init() {
  startWaves();
  $("#theme_toggle").onclick = () => {
    const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("fw.theme", next);
  };
  setupChips("origins"); setupChips("destinations");
  const today = new Date(); const later = new Date(); later.setMonth(later.getMonth() + 3);
  $("#date_from").value = isoDay(today); $("#date_to").value = isoDay(later);
  const saved = JSON.parse(localStorage.getItem("fw.params") || "null");
  if (saved && !localStorage.getItem("fw.grouped")) { saved.sort = "destination"; localStorage.setItem("fw.grouped", "1"); }
  if (saved) applyParams(saved); else syncTripType();

  const [st, names] = await Promise.all([api("/api/status"), api("/api/airlines").catch(() => ({}))]);
  state.airlineNames = names;
  state.cadPerUsd = st.cad_per_usd;
  setCurrency(localStorage.getItem("fw.cur") || saved?.currency || st.currency, false);
  document.querySelectorAll("#cur_toggle button").forEach((b) => b.onclick = () => setCurrency(b.dataset.cur, true));
  state.googleMax = st.google_max_searches; state.googleDelay = st.google_delay_seconds;
  $("#google_fill_label").hidden = !st.google;
  $("#google_fill").onchange = runSearch;
  if (st.demo) { $("#mode").hidden = false; $("#mode").textContent = "Demo mode: no API token set, prices are made up"; }
  $("#test_discord").hidden = !st.discord;

  $("#search").addEventListener("submit", (e) => { e.preventDefault(); runSearch(); });
  $("#trip_type").addEventListener("change", () => { syncTripType(); if (state.result) runSearch(); });
  $("#swap").onclick = () => { [state.origins, state.destinations] = [state.destinations, state.origins]; renderChips("origins"); renderChips("destinations"); };
  $("#max_stops").onchange = runSearch;
  $("#sort").onchange = runSearch;
  $("#clear_day").onclick = () => { state.day = null; renderCalendar(); renderResults(); };
  $("#airlines_btn").onclick = () => { $("#airlines_menu").hidden = !$("#airlines_menu").hidden; };
  document.addEventListener("click", (e) => { if (!e.target.closest(".dropdown")) $("#airlines_menu").hidden = true; });
  $("#test_discord").onclick = async () => {
    try { await api("/api/notify/test", { method: "POST" }); status("Test message sent to Discord."); }
    catch (e) { status(e.message, "error"); }
  };
  const nudgeForm = () => {
    $("#new_watch_title").scrollIntoView({ behavior: "smooth" });
    $("#search").classList.remove("nudge"); void $("#search").offsetWidth; $("#search").classList.add("nudge");
  };
  $("#add_watch").onclick = () => { nudgeForm(); setTimeout(() => $("#search .chips input").focus(), 400); };
  $("#watch_btn").onclick = () => {
    const p = params();
    if (!p.origins.length || !p.destinations.length || !p.date_from || !p.date_to) {
      nudgeForm();
      return status("Pick at least one origin, one destination and a departure window first.", "error");
    }
    $("#watch_name").value = `${p.origins.join("/")} → ${p.destinations.join("/")}`;
    $("#watch_sensitivity").value = "deals";
    $("#watch_dialog").showModal();
  };
  $("#watch_dialog").addEventListener("close", async () => {
    if ($("#watch_dialog").returnValue !== "ok") return;
    status("Saving the watch and running its first check (this can take a minute)…");
    try {
      await api("/api/watches", { method: "POST", body: JSON.stringify({ name: $("#watch_name").value, params: params(), sensitivity: $("#watch_sensitivity").value }) });
      status("Watching! You'll get a Discord alert when prices drop."); confetti(40); await loadWatches();
      $(".watches-card").scrollIntoView({ behavior: "smooth" });
    } catch (e) { status(e.message, "error"); }
  });
  loadWatches();
  const io = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); } }), { threshold: 0.12 });
  document.querySelectorAll(".reveal").forEach((el) => io.observe(el));
}
init();
