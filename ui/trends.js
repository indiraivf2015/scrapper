// Research > Trends: Google Trends interest over time, rising / top related searches, interest by region.

import { $, describeError, download, el, slug, toCsv } from "./common.js";

const SVG = "http://www.w3.org/2000/svg";
const COLORS = ["var(--series-1)", "var(--series-2)", "var(--series-3)", "var(--series-4)", "var(--series-5)"];
const st = { data: null, busy: false };

export function initTrends({ onPlan }) {
  st.onPlan = onPlan;
  $("tr-form").addEventListener("submit", (e) => { e.preventDefault(); run(); });
  $("tr-csv").addEventListener("click", exportCsv);
  $("tr-now-refresh").addEventListener("click", () => loadTrending());
  loadTrending();
  loadStates().then(demo);
}

// ---- Trending now: what is spiking on any topic (Google searches, YouTube most popular, Reddit hot)
const NOW_TABS = [["google", "Google searches"], ["x", "X (Twitter)"], ["youtube", "YouTube"], ["reddit", "Reddit"]];
const now = { data: null, tab: "google" };

async function loadTrending() {
  $("tr-now-body").replaceChildren(el("p", { class: "muted" }, "Loading what's trending…"));
  try {
    const res = await fetch("/api/trending?geo=IN");
    if (!res.ok) throw new Error(`Server error ${res.status}`);
    now.data = await res.json();
    renderTrending();
  } catch (err) {
    $("tr-now-body").replaceChildren(el("p", { class: "none" }, `Couldn't load trending topics. ${err.message}`));
  }
}

function pickTrend(term) {
  $("tr-keywords").value = term;
  $("tr-form").requestSubmit();
  $("tr-form").scrollIntoView({ behavior: "smooth", block: "start" });
}

function renderTrending() {
  const d = now.data;
  $("tr-now-tabs").replaceChildren(...NOW_TABS.map(([id, label]) => el("button", {
    type: "button", class: "tab", role: "tab", "aria-selected": String(now.tab === id),
    onclick: () => { now.tab = id; renderTrending(); },
  }, label, el("span", { class: "n" }, (d[id] || []).length))));
  const rows = d[now.tab] || [];
  const fmt = new Intl.NumberFormat("en", { notation: "compact" });
  const item = (r) => {
    const term = r.title;
    const meta = now.tab === "google" ? r.traffic ? `${r.traffic} searches` : ""
      : now.tab === "youtube" ? `${fmt.format(r.views)} views · ${r.channel}`
      : now.tab === "x" ? r.tweets ? `${r.tweets} posts` : ""
      : `${fmt.format(r.score)} upvotes · ${r.comments} comments`;
    const news = now.tab === "google" && r.news?.[0] ? el("span", { class: "t-news" }, `${r.news[0].source ? r.news[0].source + ": " : ""}${r.news[0].title}`) : null;
    return el("li", {}, el("span", {},
      el("button", { type: "button", class: "linkish", title: "Show this trend over time", onclick: () => pickTrend(term) }, term), news),
      el("span", { class: "t-meta" }, meta));
  };
  const note = [...(d.notes || [])].map((n) => el("p", { class: "muted small" }, n));
  $("tr-now-body").replaceChildren(
    rows.length ? el("ol", {}, ...rows.map(item)) : el("p", { class: "none" }, "Nothing available from this source right now."),
    ...note);
}

/** --dummy-data mode: open the page already filled in (keywords, Udaipur, 12 months) so it never looks empty. */
async function demo() {
  try {
    const info = await fetch("/api/platforms").then((r) => r.json());
    if (!info.dummy_data || st.data) return;
    $("tr-keywords").value = "ivf cost, iui, pcos";
    const udaipur = [...$("tr-state").options].find((o) => o.value === "city|Rajasthan|Udaipur");
    $("tr-state").value = udaipur ? udaipur.value : "Rajasthan";
    run();
  } catch { /* the page still works by hand */ }
}

/** Open the Trends page pre-filled (used from other pages). */
export function showTrends({ keywords = [], state = "" } = {}) {
  location.hash = "#trends";
  if (keywords.length) $("tr-keywords").value = keywords.join(", ");
  if (state) $("tr-state").value = state;
}

// Place: All India, a state, or a city. Google Trends filters India by state at most, so a city
// (value "city|<state>|<city>") runs for its state broken down by city, with the city picked out.
async function loadStates() {
  try {
    const [geo, regions] = await Promise.all([
      fetch("/static/geo.json").then((r) => r.json()),
      fetch("/static/regions.json").then((r) => r.json()).catch(() => ({ cities: {} })),
    ]);
    const states = Object.keys(geo.states);
    const cities = Object.entries(regions.cities || {}).flatMap(([state, list]) => list.map((c) => [c, state]))
      .filter(([, state]) => states.includes(state))
      .sort((a, b) => a[0].localeCompare(b[0]));
    $("tr-state").append(
      ...states.map((s) => el("option", { value: s }, s)),
      el("option", { value: "", disabled: true }, "── Cities ──"),
      ...cities.map(([c, s]) => el("option", { value: `city|${s}|${c}` }, `${c}, ${s}`)));
  } catch { /* India-wide still works */ }
}

function place() {
  const v = $("tr-state").value;
  if (!v.startsWith("city|")) return { state: v || null, city: null };
  const [, state, city] = v.split("|");
  return { state, city };
}

async function run() {
  if (st.busy) return;
  const keywords = $("tr-keywords").value.split(",").map((k) => k.trim()).filter(Boolean).slice(0, 5);
  if (!keywords.length) { note("Enter up to 5 comma-separated keywords."); return; }
  st.busy = true;
  $("tr-run").disabled = true;
  $("tr-run").textContent = "Loading…";
  note("");
  try {
    const res = await fetch("/api/trends", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ keywords, ...place(), timeframe: $("tr-time").value }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(describeError(body.detail) || `Server error ${res.status}`);
    st.data = body;
    render();
  } catch (err) {
    note(err.message === "Failed to fetch" ? "Can't reach the server. Is python server.py running?" : err.message);
  } finally {
    st.busy = false;
    $("tr-run").disabled = false;
    $("tr-run").textContent = "Show trends";
  }
}

function note(text) {
  $("tr-notice").textContent = text;
  $("tr-notice").hidden = !text;
}

function render() {
  const d = st.data;
  $("tr-report").hidden = false;
  const where = d.city ? `${d.city}, ${d.state}` : d.state || "India";
  $("tr-title").textContent = `${d.keywords.join(" vs ")} · ${where}`;
  const fetched = d.fetched_at ? new Date(d.fetched_at * 1000).toLocaleString() : "";
  $("tr-sub").textContent = `${d.note}${d.cached ? ` Cached result from ${fetched} (refreshes after 12 hours).` : ""}`;

  $("tr-summary").replaceChildren(...d.summary.map((s, i) => el("div", { class: "stat" },
    el("span", { class: "stat-n" }, el("i", { class: "sw-line", style: `background:${COLORS[i]}` }), s.keyword),
    el("span", { class: `stat-l dir-${s.direction.replace(" ", "-")}` },
      s.direction === "no data" ? "no data" : `${s.direction} (${s.change_pct > 0 ? "+" : ""}${s.change_pct}%) · avg ${s.average} · peak ${s.peak}`))));
  $("tr-chart").replaceChildren(chart(d));

  $("tr-related").replaceChildren(...Object.entries(d.related).map(([kw, r]) => el("div", { class: "card" },
    el("h3", {}, `Searches related to “${kw}”`),
    el("div", { class: "two-col" },
      el("div", {}, el("h4", {}, "Rising"), list(r.rising, "Nothing rising sharply.")),
      el("div", {}, el("h4", {}, "Top"), list(r.top, "No data."))))));

  $("tr-regions-title").textContent = d.city ? `${d.city} and other cities in ${d.state}` : d.state ? `Interest by city in ${d.state}` : "Interest by state";
  const cityNote = !d.city ? null : d.city_rank
    ? el("p", { class: "city-callout" }, el("b", {}, d.city), ` ranks #${d.city_rank} of ${d.by_region.length} cities in ${d.state} · interest `,
        el("b", {}, d.city_values.join(" / ")), d.keywords.length > 1 ? ` (${d.keywords.join(" / ")})` : "")
    : el("p", { class: "city-callout muted" }, `Google Trends doesn't list ${d.city} separately for these keywords (too few searches). The chart above is for all of ${d.state}.`);
  $("tr-regions").replaceChildren(...[cityNote, d.by_region.length
    ? el("ol", { class: "region-list" }, ...d.by_region.map((r, i) => el("li", { class: d.city_rank === i + 1 ? "is-picked" : "" },
        el("span", {}, r.region), el("span", { class: "muted" }, r.values.join(" / ")))))
    : el("p", { class: "none" }, "Not enough data by region.")].filter(Boolean));
}

function list(items, empty) {
  if (!items?.length) return el("p", { class: "none" }, empty);
  return el("ol", { class: "related" }, ...items.map((q) => el("li", {},
    el("button", { type: "button", class: "linkish", title: "Plan content for this search",
                   onclick: () => st.onPlan?.(q.query) }, q.query),
    el("span", { class: q.value === "Breakout" ? "badge b-local" : "muted" }, q.value))));
}

function chart(d) {
  const W = 760, H = 220, P = 28;
  const n = d.points.length;
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("class", "trend-svg");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `Relative search interest over time for ${d.keywords.join(", ")}`);
  if (n < 2) return el("p", { class: "none" }, "Not enough data points.");
  const x = (i) => P + (i * (W - 2 * P)) / (n - 1);
  const y = (v) => H - P - (v / 100) * (H - 2 * P);
  for (const v of [0, 50, 100]) {
    const line = document.createElementNS(SVG, "line");
    Object.entries({ x1: P, x2: W - P, y1: y(v), y2: y(v), class: "grid" }).forEach(([k, val]) => line.setAttribute(k, val));
    const t = document.createElementNS(SVG, "text");
    Object.entries({ x: 4, y: y(v) + 4, class: "axis" }).forEach(([k, val]) => t.setAttribute(k, val));
    t.textContent = v;
    svg.append(line, t);
  }
  d.keywords.forEach((_, k) => {
    const path = document.createElementNS(SVG, "polyline");
    path.setAttribute("points", d.points.map((p, i) => `${x(i)},${y(p.values[k] ?? 0)}`).join(" "));
    path.setAttribute("fill", "none");
    path.setAttribute("stroke", COLORS[k]);
    path.setAttribute("stroke-width", "2");
    svg.append(path);
  });
  for (const i of [0, Math.floor((n - 1) / 2), n - 1]) {
    const t = document.createElementNS(SVG, "text");
    Object.entries({ x: x(i), y: H - 6, class: "axis", "text-anchor": i === 0 ? "start" : i === n - 1 ? "end" : "middle" })
      .forEach(([k, val]) => t.setAttribute(k, val));
    t.textContent = d.points[i].time;
    svg.append(t);
  }
  return svg;
}

function exportCsv() {
  const d = st.data;
  if (!d) return;
  const rows = d.points.map((p) => Object.fromEntries([["time", p.time], ...d.keywords.map((k, i) => [k, p.values[i]])]));
  download(`trends-${slug(d.keywords.join("-"))}-${slug(d.state || "india")}-${d.timeframe}.csv`, "text/csv;charset=utf-8",
    toCsv(rows, ["time", ...d.keywords]));
}
