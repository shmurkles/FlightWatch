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
// The same amount in the other currency, so prices compare at a glance with sites that use it.
const otherMoney = (n) => {
  const r = state.result?.meta?.cad_per_usd;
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
  if (p.currency) { $("#currency").value = p.currency; state.currency = p.currency; }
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
async function loadWatches() {
  const box = $("#watches");
  let list;
  try { list = await api("/api/watches"); } catch (e) { box.textContent = e.message; return; }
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
        <div class="watch__status"><span class="dot ${checked ? "on" : ""}"></span>${checked ? `Last checked ${esc(checked)}` : "Waiting for its first check"}${low ? ` · Lowest: ${esc(low)}` : ""}</div>
        ${(w.events || []).length ? `<ul class="events">${w.events.map((e) => `<li><span class="ev ev-${esc(e.kind)}">${esc(evName[e.kind] || e.kind)}</span> ${esc(e.text)} <span class="muted">· ${esc(when(e.at))}</span></li>`).join("")}</ul>` : ""}
      </div>
      <div class="watch__side">
        <div class="watch__label">Lowest seen</div>
        <div class="best">${w.best_price != null ? money(w.best_price, p.currency || "usd") : "—"}</div>
        <svg class="spark" data-spark="${w.id}" viewBox="0 0 140 28"></svg>
      </div>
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
  for (const w of list) drawSpark(w.id);
  box.querySelectorAll(".watch").forEach((row) => {
    const id = +row.dataset.id, w = list.find((x) => x.id === id);
    row.querySelector('[data-act="sens"]').onchange = async (e) => {
      await api(`/api/watches/${id}/sensitivity`, { method: "PUT", body: JSON.stringify({ sensitivity: e.target.value }) });
      status(`${w.name}: alert setting saved.`);
    };
    row.querySelector('[data-act="load"]').onclick = () => { applyParams(w.params); runSearch(); $("#preview_title").scrollIntoView({ behavior: "smooth" }); };
    row.querySelector('[data-act="check"]').onclick = async (e) => {
      e.target.disabled = true; e.target.textContent = "Checking…";
      try {
        const r = await api(`/api/watches/${id}/check`, { method: "POST" });
        status(r.best ? `${w.name}: cheapest now ${money(r.best.price)}${r.best.deal ? ` (${dealText(r.best.deal)})` : ""}${r.new_low ? " · new low" : ""}${(r.alerted || []).length ? ` · ${r.alerted.length} Discord alert(s) sent` : " · nothing alert-worthy changed"}` : `${w.name}: nothing found right now.`);
      } catch (err) { status(err.message, "error"); }
      loadWatches();
    };
    row.querySelector('[data-act="del"]').onclick = async () => {
      if (!confirm(`Delete the watch "${w.name}"?`)) return;
      await api(`/api/watches/${id}`, { method: "DELETE" }); loadWatches();
    };
  });
}
async function drawSpark(id) {
  const svg = document.querySelector(`[data-spark="${id}"]`);
  const pts = (await api(`/api/watches/${id}/history`)).filter((h) => h.best_price != null);
  if (pts.length < 2) return;
  const ys = pts.map((p) => p.best_price), lo = Math.min(...ys), hi = Math.max(...ys);
  const d = pts.map((p, i) => `${i ? "L" : "M"}${(i / (pts.length - 1)) * 138 + 1},${hi === lo ? 14 : 26 - ((p.best_price - lo) / (hi - lo)) * 24}`).join(" ");
  svg.innerHTML = `<path d="${d}"><title>${money(lo)} – ${money(hi)} over ${pts.length} checks</title></path>`;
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
  if (!saved?.currency) { state.currency = st.currency; $("#currency").value = st.currency; }
  $("#currency").onchange = () => { state.currency = $("#currency").value; if (state.result) runSearch(); };
  state.googleMax = st.google_max_searches; state.googleDelay = st.google_delay_seconds;
  $("#google_fill_label").hidden = !st.google;
  $("#google_fill").onchange = runSearch;
  if (st.demo) { $("#mode").hidden = false; $("#mode").textContent = "Demo mode: no API token set, prices are made up"; }
  $("#watch_note").innerHTML = [
    `⏱ Re-checked every ${st.check_interval_hours} h`,
    st.discord ? "💬 Alerts go to Discord" : "💬 Set DISCORD_WEBHOOK_URL in .env for alerts",
    st.google ? `🔎 Google searches today: ${st.google_used_today} / ${st.google_daily_budget}` : null,
  ].filter(Boolean).map((t, i) => `<span style="--i:${i}">${esc(t)}</span>`).join("");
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
