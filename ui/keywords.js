// SEO planner tab: keyword research → topic wheel → channel-wise monthly calendar.
// All keyword text comes from Google autocomplete (external), so it is only inserted as text.

import { $, describeError, download, dummyMode, el, pkey, slug, toCsv } from "./common.js";
import { articleView, downloadArticles, requestBlog } from "./blogs.js";
import { can, currentProject } from "./auth.js";
import { confirmDialog } from "./dialog.js";

const CHANNELS = [
  { id: "blog", label: "Website blog", short: "Blog", perWeek: 3 },
  { id: "instagram", label: "Instagram", short: "Instagram", perWeek: 4 },
  { id: "youtube", label: "YouTube", short: "YouTube", perWeek: 2 },
  { id: "facebook", label: "Facebook", short: "Facebook", perWeek: 2 },
  { id: "gbp", label: "Google Business Profile", short: "Google Business", perWeek: 1 },
];
const CHANNEL = Object.fromEntries(CHANNELS.map((c) => [c.id, c]));
const GROUP_LABELS = {
  questions: "Questions", past: "In the past", prepositions: "Prepositions", comparisons: "Comparisons",
  alphabetical: "Letters", query: "Query", local: "Local", youtube: "YouTube searches",
};
const INTENTS = ["informational", "commercial", "transactional", "navigational"];

const POPULAR_REGIONS = ["Delhi NCR", "Mumbai", "Bengaluru", "Hyderabad", "Chennai", "Kolkata", "Pune",
  "Ahmedabad", "Jaipur", "Lucknow", "Chandigarh", "Indore", "Patna", "Bhopal"];
const STATES = ["Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh", "Goa", "Gujarat", "Haryana",
  "Himachal Pradesh", "Jharkhand", "Karnataka", "Kerala", "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya",
  "Mizoram", "Nagaland", "Odisha", "Punjab", "Rajasthan", "Sikkim", "Tamil Nadu", "Telangana", "Tripura",
  "Uttar Pradesh", "Uttarakhand", "West Bengal", "Delhi", "Jammu and Kashmir", "Ladakh", "Puducherry",
  "Chandigarh", "Andaman and Nicobar Islands", "Dadra and Nagar Haveli and Daman and Diu", "Lakshadweep"];
const MORE_CITIES = ["Surat", "Nagpur", "Kanpur", "Visakhapatnam", "Vadodara", "Ludhiana", "Agra", "Nashik",
  "Varanasi", "Udaipur", "Jodhpur", "Kota", "Ajmer", "Bikaner", "Raipur", "Ranchi", "Guwahati", "Bhubaneswar",
  "Coimbatore", "Kochi", "Madurai", "Mysuru", "Dehradun", "Noida", "Gurugram", "Ghaziabad", "Faridabad", "Thane",
  "Navi Mumbai", "Amritsar", "Jammu", "Srinagar", "Siliguri", "Vijayawada", "Thiruvananthapuram", "Mangaluru",
  "Aurangabad", "Rajkot", "Gwalior", "Jabalpur", "Prayagraj", "Meerut", "Bareilly", "Gorakhpur", "Hubballi"];
const REGION_OK = /^[A-Za-z][A-Za-z0-9 .&'-]*$/;
const PREFS_KEY = "seo-connect:planner";
const SVG = "http://www.w3.org/2000/svg";

const st = {
  step: 1,
  region: null,
  data: null,
  tab: "calendar",
  hiddenChannels: new Set(),
  kwFilter: { text: "", group: "all", intent: "all", topic: null },
  openItem: null,
  timer: null,
  onScan: () => {},
};

// ---------------------------------------------------------------- setup

export function initKeywords({ onScan }) {
  st.onScan = onScan;
  const next = new Date();
  next.setMonth(next.getMonth() + 1, 1);
  $("kw-month").value = `${next.getFullYear()}-${String(next.getMonth() + 1).padStart(2, "0")}`;

  const prefs = loadPrefs();
  if (prefs.country) $("kw-country").value = prefs.country;
  if (prefs.language) $("kw-language").value = prefs.language;
  renderChannelInputs(prefs.cadence || {});
  renderRegionChips();
  loadRegionList();

  $("kw-form").addEventListener("submit", onSubmit);
  $("kw-back").addEventListener("click", () => setStep(1));
  $("kw-country").addEventListener("change", () => { if (st.step > 1) setStep(2); });
  $("region-input").addEventListener("input", (e) => {
    if (e.target.value.trim()) { st.region = null; renderRegionChips(); }
  });

  for (const tab of $("kw-tabs").querySelectorAll(".tab")) {
    tab.addEventListener("click", () => showTab(tab.dataset.tab));
  }
  $("kw-filter").addEventListener("input", (e) => { st.kwFilter.text = e.target.value; renderKeywords(); });
  $("kw-group").addEventListener("change", (e) => { st.kwFilter.group = e.target.value; renderKeywords(); });
  $("kw-intent").addEventListener("change", (e) => { st.kwFilter.intent = e.target.value; renderKeywords(); });
  $("kw-copy").addEventListener("click", copyKeywords);
  $("kw-xlsx").addEventListener("click", exportExcel);
  $("kw-csv").addEventListener("click", exportCsv);
  $("kw-claude").addEventListener("click", fillWithClaude);
  $("kw-saved-refresh").addEventListener("click", () => loadSavedCalendars());
  $("item-copy").addEventListener("click", copyBrief);
  $("item-gen").addEventListener("click", generateBrief);
  $("item-blog").addEventListener("click", () => st.openItem && writeItemBlog(st.openItem, Boolean(st.openItem.blogArticle)));
  $("cal-blog-all").addEventListener("click", writeAllCalendarBlogs);
  $("cal-blog-stop").addEventListener("click", () => { st.blogRun?.abort(); });
  $("cal-blog-md").addEventListener("click", () => downloadCalendarBlogs("md"));
  $("cal-blog-html").addEventListener("click", () => downloadCalendarBlogs("html"));
  $("cal-brief-all").addEventListener("click", writeAllBriefs);
  $("cal-brief-stop").addEventListener("click", () => { st.briefRun?.abort(); });
  $("cal-brief-md").addEventListener("click", downloadAllBriefs);
  $("item-dialog").addEventListener("close", () => { st.scriptAbort?.abort(); });
  $("item-scan").addEventListener("click", () => {
    $("item-dialog").close();
    if (st.openItem) st.onScan(st.openItem.keyword);
  });
  for (const id of ["kw-mix-tofu", "kw-mix-mofu", "kw-mix-bofu"]) {
    if (prefs.mix && prefs.mix[id] != null) $(id).value = prefs.mix[id];
  }
  void loadSavedCalendars();
}

// ---------------------------------------------------------------- saved calendars (server)

const CAL_STATUSES = ["Not started", "Scripted", "Shot / Written", "Edited", "NMC & medical approved", "Published"];

function savedMsg(message, isError = false) {
  $("kw-saved-msg").hidden = !message;
  $("kw-saved-msg").textContent = message || "";
  $("kw-saved-msg").classList.toggle("error", isError);
}

async function jsonOrThrow(res) {
  const data = res.status === 204 ? {} : await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(describeError(data.detail) || `Server error ${res.status}`);
  return data;
}

/** The project's saved calendars, newest first (refreshed after every build and on demand). */
export async function loadSavedCalendars() {
  let items;
  try {
    items = (await jsonOrThrow(await fetch("/api/calendars"))).items || [];
    savedMsg("");
  } catch (err) {
    $("kw-saved").hidden = false;
    savedMsg(`Couldn't load saved calendars: ${err.message}`, true);
    return;
  }
  $("kw-saved").hidden = !items.length;
  $("kw-saved-count").textContent = items.length ? `(${items.length})` : "";
  const canEdit = can("CAMPAIGNS_CALENDAR_RUN");
  $("kw-saved-rows").replaceChildren(...items.map((c) => el("tr", { class: st.data?.calendarId === c.id ? "is-open" : "" },
    el("td", { class: "kw-cell" }, el("a", { href: "#keywords", onclick: (e) => { e.preventDefault(); openSavedCalendar(c.id); } },
      c.seed || "(no keyword)")),
    el("td", {}, c.month ? monthName(c.month) : ""),
    el("td", {}, c.region || "All India"),
    el("td", {}, `${c.funnel?.TOFU ?? 0} / ${c.funnel?.MOFU ?? 0} / ${c.funnel?.BOFU ?? 0}`),
    el("td", {}, `${c.written ?? 0} of ${c.total_posts ?? 0}`),
    el("td", { class: "muted" }, c.by || ""),
    el("td", { class: "row-actions" },
      el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => openSavedCalendar(c.id) }, "Open"),
      el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => downloadCalendarXlsx(c.id, c.seed, c.month) }, "Excel"),
      canEdit ? el("button", { type: "button", class: "btn btn-ghost btn-sm", "aria-label": `Delete the ${c.seed} calendar for ${c.month}`,
        onclick: () => deleteCalendar(c) }, "Delete") : ""))));
}

async function deleteCalendar(c) {
  if (!(await confirmDialog({ title: `Delete the “${c.seed}” calendar for ${c.month ? monthName(c.month) : ""}?`,
    message: "Its posts, scripts and statuses are removed for everyone in this project. The keyword research it used is kept.",
    confirmText: "Delete", danger: true }))) return;
  try {
    await jsonOrThrow(await fetch(`/api/calendars/${c.id}`, { method: "DELETE" }));
    if (st.data?.calendarId === c.id) { st.data = null; $("kw-report").hidden = true; $("kw-empty").hidden = false; }
    await loadSavedCalendars();
  } catch (err) {
    savedMsg(err.message, true);
  }
}

/** A saved calendar as the page's data (research summary + keywords + the plan with every saved edit). */
function fromSaved(cal) {
  const research = cal.research || {};
  const google = (cal.keywords || []).filter((k) => k.source !== "youtube");
  const yt = (cal.keywords || []).filter((k) => k.source === "youtube");
  for (const item of cal.plan.items) {
    if (item.blog_article && !item.blogArticle) item.blogArticle = item.blog_article;
  }
  return {
    calendarId: cal.id,
    research: { keyword: research.keyword || cal.seed, region: research.region ?? cal.region, country: research.country || cal.country,
      total_keywords: research.total_keywords ?? google.length, counts: research.counts || {}, intents: research.intents || {},
      requests: research.requests || { failed: 0 }, people_also_ask: research.people_also_ask || [], keywords: google,
      clusters: cal.clusters || [] },
    youtube: yt.length ? { keywords: yt, total_keywords: cal.youtube_total || yt.length } : null,
    plan: cal.plan,
  };
}

async function openSavedCalendar(id, { quiet = false } = {}) {
  try {
    const cal = await jsonOrThrow(await fetch(`/api/calendars/${id}`));
    st.data = fromSaved(cal);
    st.hiddenChannels.clear();
    st.kwFilter = { text: "", group: "all", intent: "all", topic: null };
    renderReport();
    void loadSavedCalendars();
    if (!quiet) $("kw-report").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (err) {
    savedMsg(`Couldn't open this calendar: ${err.message}`, true);
  }
}

/** Save one post's change for the team. UI-only fields (busy flags) stay on the card. */
async function saveItem(item, changes) {
  if (!st.data?.calendarId || item.id == null) return;
  try {
    const res = await fetch(`/api/calendars/${st.data.calendarId}/items/${encodeURIComponent(item.id)}`, {
      method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(changes) });
    const data = await jsonOrThrow(res);
    for (const key of ["date", "title", "status", "owner", "updated_by", "updated_at"]) {
      if (data.item?.[key] !== undefined) item[key] = data.item[key];
    }
    item.saveError = "";
  } catch (err) {
    item.saveError = err.message;
    notice(`Not saved: ${err.message}`);
  }
}

async function downloadCalendarXlsx(id, seed, month) {
  try {
    const res = await fetch(`/api/calendars/${id}/xlsx`);
    if (!res.ok) throw new Error(`Export failed (${res.status})`);
    const blob = await res.blob();
    download(`content-calendar-${slug(seed || "plan")}-${month}.xlsx`, blob.type, blob);
  } catch (err) {
    savedMsg(err.message, true);
  }
}

function fillWithClaude() {
  const id = st.data?.calendarId;
  const box = $("kw-claude-msg");
  if (!id) { box.hidden = false; box.textContent = "Build or open a saved calendar first."; return; }
  const project = currentProject();
  const prompt = `In SEO Connect, open calendar ${id} in project "${project?.name || project?.id || ""}" with get_calendar. `
    + "Write every post that isn't written yet, following the guide it returns (brand, clinic facts, NMC rules, "
    + "format and funnel instructions), and save them with save_calendar_posts, 20 at a time, until to_write is 0. "
    + "Then give me the Excel link.";
  const pre = el("pre", { class: "brief-card kw-claude-prompt" }, prompt);
  box.hidden = false;
  box.classList.remove("error");
  box.replaceChildren(
    el("strong", {}, "Free with your Claude plan: "),
    "paste this into Claude (claude.ai, Claude Desktop or Claude Code) with SEO Connect connected under My account → Claude access. ",
    "Claude writes every post here, then click Refresh to see them.",
    pre,
    el("div", { class: "ex-actions" },
      el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: (e) => copyText(prompt, e.currentTarget) }, "Copy prompt"),
      el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => openSavedCalendar(id, { quiet: true }) }, "Refresh")));
}

function readMix() {
  const n = (id) => Math.max(0, Math.min(100, Number($(id).value) || 0));
  return { TOFU: n("kw-mix-tofu"), MOFU: n("kw-mix-mofu"), BOFU: n("kw-mix-bofu") };
}

/** Open the planner at step 2 with a keyword chosen elsewhere (e.g. the keyword explorer). */
export function startPlan({ keyword, country, region }) {
  location.hash = "#keywords";
  $("kw-input").value = keyword;
  if (country && [...$("kw-country").options].some((o) => o.value === country)) $("kw-country").value = country;
  const known = ["All India", ...POPULAR_REGIONS].find((r) => r.toLowerCase() === (region || "").toLowerCase());
  st.region = known && known !== "All India" ? known : null;
  $("region-input").value = region && !known ? region : "";
  setStep(2);
}

/** --dummy-data mode: the calendar opens with "ivf" in Udaipur filled in and built once. */
let demoPlanRan = false;
export async function demoPlan() {
  if (demoPlanRan || !(await dummyMode())) return;
  demoPlanRan = true;
  $("kw-input").value = "ivf";
  $("region-input").value = "Udaipur";
  st.region = null;
  setStep(2);
  $("kw-form").requestSubmit();
}

/** Fill the shared <datalist>: every state, every city (labelled with its state) and the areas
 *  inside big cities ("Dwarka Delhi", labelled "Area in Delhi"). Falls back to the short list. */
async function loadRegionList() {
  const opt = (value, label, popular = false) => el("option", { value, label, "data-popular": popular ? "1" : null });
  let options = [...POPULAR_REGIONS, ...MORE_CITIES, ...STATES].map((r) => opt(r, ""));
  try {
    const res = await fetch("/static/regions.json");
    if (res.ok) {
      const data = await res.json();
      const seen = new Set();
      const add = (value, label, popular = false) => {
        const key = value.toLowerCase();
        if (seen.has(key) || !REGION_OK.test(value)) return null;
        seen.add(key);
        return opt(value, label, popular);
      };
      const stateOf = {};  // popular cities show their state, like every other city
      for (const [state, cities] of Object.entries(data.cities)) for (const c of cities) stateOf[c.toLowerCase()] ||= state;
      options = [
        ...POPULAR_REGIONS.map((r) => add(r, stateOf[r.toLowerCase()] || (r === "Delhi NCR" ? "Delhi and nearby" : "Popular"), true)),
        ...Object.entries(data.cities).flatMap(([state, cities]) => cities.map((c) => add(c, state))),
        ...data.states.map((s) => add(s, "State / UT")),
        ...Object.entries(data.areas).flatMap(([city, areas]) =>
          areas.map((a) => add(a.toLowerCase().includes(city.toLowerCase()) ? a : `${a} ${city}`, `Area in ${city}`))),
      ].filter(Boolean);
    }
  } catch { /* keep the short built-in list */ }
  $("region-list").replaceChildren(...options);
}

function loadPrefs() {
  try { return JSON.parse(localStorage.getItem(pkey(PREFS_KEY)) || "{}"); } catch { return {}; }
}

function savePrefs() {
  try {
    localStorage.setItem(pkey(PREFS_KEY), JSON.stringify({
      country: $("kw-country").value, language: $("kw-language").value, cadence: readCadence(),
      mix: Object.fromEntries(["kw-mix-tofu", "kw-mix-mofu", "kw-mix-bofu"].map((id) => [id, $(id).value])),
    }));
  } catch { /* storage unavailable */ }
}

function renderChannelInputs(saved) {
  $("channel-grid").replaceChildren(...CHANNELS.map((c) => {
    const n = saved[c.id] ?? c.perWeek;
    return el("div", { class: `channel-row ch-${c.id}` },
      el("label", { class: "check" },
        el("input", { type: "checkbox", id: `ch-on-${c.id}`, checked: n > 0 }),
        el("span", { class: "sw-ch", "aria-hidden": "true" }), c.label),
      el("label", { class: "per-week" },
        el("input", { type: "number", id: `ch-n-${c.id}`, min: 1, max: 7, value: n > 0 ? n : c.perWeek,
                      "aria-label": `${c.label} posts per week` }),
        el("span", { class: "muted" }, "/ week")));
  }));
}

function readCadence() {
  return Object.fromEntries(CHANNELS.map((c) => {
    const on = $(`ch-on-${c.id}`).checked;
    const n = Math.max(1, Math.min(7, Number($(`ch-n-${c.id}`).value) || c.perWeek));
    return [c.id, on ? n : 0];
  }));
}

function renderRegionChips() {
  const india = $("kw-country").value === "in";
  const options = india ? ["All India", ...POPULAR_REGIONS] : [];
  $("region-chips").replaceChildren(...options.map((name) => {
    const value = name === "All India" ? null : name;
    const typed = $("region-input").value.trim();
    const checked = !typed && st.region === value;
    return el("button", {
      type: "button", class: "chip", role: "radio", "aria-checked": String(checked),
      onclick: () => { st.region = value; $("region-input").value = ""; renderRegionChips(); },
    }, name);
  }));
}

function setStep(step) {
  st.step = step;
  const later = step > 1;
  $("region-step").hidden = !later;
  $("channel-step").hidden = !later;
  $("kw-next").hidden = later;
  if (later) {
    const india = $("kw-country").value === "in";
    $("region-title").textContent = india ? "Which region in India?" : "Which city or region? (optional)";
    renderRegionChips();
    ($("region-chips").querySelector("[aria-checked='true']") || $("region-input")).focus();
  } else {
    $("kw-input").focus();
  }
}

function notice(message) {
  $("kw-notice").hidden = !message;
  $("kw-notice").textContent = message || "";
  $("kw-notice").classList.toggle("error", Boolean(message));
}

// ---------------------------------------------------------------- run

function onSubmit(event) {
  event.preventDefault();
  notice("");
  if (!$("kw-input").value.trim()) {
    notice("Enter a keyword to research.");
    $("kw-input").focus();
    return;
  }
  if (st.step === 1) {
    setStep(2);
    return;
  }
  runPlan();
}

async function runPlan() {
  const keyword = $("kw-input").value.trim();
  const region = $("region-input").value.trim() || st.region || null;
  if (region && !REGION_OK.test(region)) {
    notice("Region can only contain letters, numbers, spaces, '.', '&', ''' and '-'.");
    return;
  }
  const cadence = readCadence();
  if (!Object.values(cadence).some(Boolean)) {
    notice("Pick at least one channel.");
    return;
  }
  savePrefs();

  const body = {
    keyword, region, cadence,
    country: $("kw-country").value, language: $("kw-language").value,
    month: $("kw-month").value, include_serp: $("kw-serp").checked, funnel_mix: readMix(),
  };
  if (!(body.funnel_mix.TOFU + body.funnel_mix.MOFU + body.funnel_mix.BOFU)) {
    notice("Give at least one funnel stage a percentage.");
    return;
  }
  if (!/^20\d\d-\d\d$/.test(body.month)) {
    notice("Pick a month.");
    return;
  }

  setBusy(true, keyword, region);
  try {
    const res = await fetch("/api/plan", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(describeError(err.detail) || `Server error ${res.status}`);
    }
    const data = await res.json();
    data.calendarId = data.calendar_id; // saved for the project: posts keep the server's ids (p001...)
    st.data = data;
    void loadSavedCalendars();
    saveStudioKeywords(data.research);
    st.hiddenChannels.clear();
    st.kwFilter = { text: "", group: "all", intent: "all", topic: null };
    $("kw-filter").value = "";
    $("kw-intent").value = "all";
    renderReport();
  } catch (err) {
    notice(err.message === "Failed to fetch" ? "Can't reach the server. Is python server.py running?" : err.message);
  } finally {
    setBusy(false);
  }
}

function setBusy(busy, keyword = "", region = null) {
  $("kw-run").disabled = busy;
  $("kw-progress").hidden = !busy;
  clearInterval(st.timer);
  if (!busy) return;
  $("kw-empty").hidden = true;
  const started = Date.now();
  const tick = () => {
    const s = Math.round((Date.now() - started) / 1000);
    $("kw-progress-text").textContent =
      ` “${keyword}”${region ? ` in ${region}` : ""} · Google + YouTube autocomplete · ${s}s (usually 15–25s)`;
  };
  tick();
  st.timer = setInterval(tick, 1000);
}

// ---------------------------------------------------------------- report

// ---------------------------------------------------------------- shared with the Campaign planner

const STUDIO_KEY = "seo-connect:studio-keywords";
const STUDIO_MAX = 300;
let lastStudio = null;

// Local terms first, then Google's own ranking; rival brands never leave this tab.
function saveStudioKeywords(research) {
  const isLocal = (k) => k.group === "local" || k.label === "Local" || k.label === "Location";
  const usable = (research?.keywords || []).filter((k) => k.keyword && k.brand !== "competitor");
  const rest = usable.filter((k) => !isLocal(k)).sort((a, b) => (a.position ?? 99) - (b.position ?? 99));
  lastStudio = {
    seed: research.keyword, region: research.region || null, run_at: new Date().toISOString(),
    keywords: [...usable.filter(isLocal), ...rest].slice(0, STUDIO_MAX).map((k) => ({
      keyword: String(k.keyword).slice(0, 120), label: String(k.label || "").slice(0, 30),
      intent: String(k.intent || "").slice(0, 30), group: String(k.group || "").slice(0, 30),
      brand: k.brand === "own" ? "own" : null, position: Math.min(Math.max(Number(k.position) || 99, 0), 999),
    })),
  };
  try { localStorage.setItem(pkey(STUDIO_KEY), JSON.stringify(lastStudio)); } catch { /* storage unavailable */ }
}

/** Latest Keyword research results ({seed, region, run_at, keywords}) or null. */
export function studioKeywords() {
  if (lastStudio) return lastStudio;
  try {
    const saved = JSON.parse(localStorage.getItem(pkey(STUDIO_KEY)) || "null");
    return Array.isArray(saved?.keywords) && saved.keywords.length ? saved : null;
  } catch { return null; }
}

function monthName(month) {
  const [y, m] = month.split("-").map(Number);
  return new Date(y, m - 1, 1).toLocaleDateString(undefined, { month: "long", year: "numeric" });
}

function allKeywords() {
  const { research, youtube } = st.data;
  const google = research.keywords.map((k) => ({ ...k, source: "google" }));
  const seen = new Set(google.map((k) => k.keyword));
  const yt = (youtube?.keywords || []).filter((k) => !seen.has(k.keyword))
    .map((k) => ({ ...k, group: "youtube", source: "youtube" }));
  return [...google, ...yt];
}

function renderReport() {
  const { research, youtube, plan } = st.data;
  $("kw-report").hidden = false;
  $("kw-empty").hidden = true;
  $("kw-title").textContent = `“${research.keyword}”${research.region ? ` · ${research.region}` : ""}`;
  const totalKw = research.total_keywords + (youtube?.total_keywords || 0);
  $("kw-sub").textContent = `${totalKw} keywords · ${plan.total_items} posts planned for ${monthName(plan.month)}`
    + (research.requests.failed ? ` · ${research.requests.failed} autocomplete requests failed` : "");

  const counts = { ...research.counts, youtube: youtube?.total_keywords || 0 };
  const tiles = Object.entries(counts).filter(([, n]) => n).map(([g, n]) =>
    el("button", {
      type: "button", class: "stat", title: `Show ${GROUP_LABELS[g] || g}`,
      onclick: () => { st.kwFilter.group = g; st.kwFilter.topic = null; showTab("keywords"); },
    }, el("span", { class: "stat-n" }, n), el("span", { class: "stat-l" }, GROUP_LABELS[g] || g)));
  $("kw-stats").replaceChildren(...tiles, intentBar(research.intents));

  renderCalendar();
  renderWheel();
  renderKeywords();
  renderPaa();
  showTab(st.tab);
}

export function intentBar(intents) {
  const total = INTENTS.reduce((s, i) => s + (intents[i] || 0), 0) || 1;
  const bar = el("div", { class: "intent-bar", role: "img",
    "aria-label": INTENTS.map((i) => `${intents[i] || 0} ${i}`).join(", ") });
  const legend = el("div", { class: "intent-legend" });
  INTENTS.forEach((intent, i) => {
    const n = intents[intent] || 0;
    if (!n) return;
    const seg = el("span", { class: `seg c${i + 1}`, title: `${intent}: ${n}` });
    seg.style.flexGrow = String(n / total);
    bar.append(seg);
    legend.append(el("span", {}, el("i", { class: `sw c${i + 1}` }), `${intent} `, el("b", {}, n)));
  });
  return el("div", { class: "intent" }, el("span", { class: "stat-l" }, "Search intent"), bar, legend);
}

function showTab(tab) {
  st.tab = tab;
  for (const btn of $("kw-tabs").querySelectorAll(".tab")) {
    btn.setAttribute("aria-selected", String(btn.dataset.tab === tab));
  }
  for (const panel of document.querySelectorAll("#kw-report [data-panel]")) {
    panel.hidden = panel.dataset.panel !== tab;
  }
  if (tab === "keywords") renderKeywords();
}

// ---------------------------------------------------------------- calendar

const iso = (y, m, d) => `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;

// Funnel stage from the item's funnel value (awareness / consideration / decision); the raw value is kept.
const FUNNEL_STAGES = [{ id: "Top", code: "TOFU", label: "Top funnel" }, { id: "Middle", code: "MOFU", label: "Middle funnel" },
  { id: "Bottom", code: "BOFU", label: "Bottom funnel" }];

function funnelStage(funnel) {
  const f = String(funnel || "").toLowerCase();
  if (/^(decision|purchase|conversion|bottom|bofu|action|retention)/.test(f)) return FUNNEL_STAGES[2];
  if (/^(consideration|evaluation|middle|mofu|interest)/.test(f)) return FUNNEL_STAGES[1];
  return FUNNEL_STAGES[0]; // awareness, unknown or empty
}

function funnelBadge(item) {
  const s = funnelStage(item.funnel);
  return el("span", { class: `badge b-funnel f-${s.code.toLowerCase()}`, title: `${s.label} (${item.funnel || "awareness"})` }, s.code);
}

function renderCalendar() {
  const { plan } = st.data;
  const [y, m] = plan.month.split("-").map(Number);
  $("cal-title").textContent = `Content plan · ${monthName(plan.month)}`;
  const funnelPick = st.funnelFilter || "all";
  const stageCount = { Top: 0, Middle: 0, Bottom: 0 };
  for (const it of plan.items) stageCount[funnelStage(it.funnel).id]++;
  const funnelChips = [{ id: "all", code: "", label: "All stages" }, ...FUNNEL_STAGES].map((s) =>
    el("button", {
      type: "button", class: "chip chip-funnel", "aria-pressed": String(funnelPick === s.id),
      title: s.code ? `${s.label} (${s.code})` : "Show every funnel stage",
      onclick: () => { st.funnelFilter = s.id; renderCalendar(); },
    }, s.id === "all" ? "All stages" : `${s.id} (${s.code})`,
    s.id === "all" ? el("span", { class: "note" }, plan.items.length) : el("span", { class: "note" }, stageCount[s.id])));

  $("cal-filters").replaceChildren(...CHANNELS.filter((c) => plan.summary[c.id]).map((c) =>
    el("button", {
      type: "button", class: `chip ch-${c.id}`, "aria-pressed": String(!st.hiddenChannels.has(c.id)),
      onclick: () => {
        st.hiddenChannels.has(c.id) ? st.hiddenChannels.delete(c.id) : st.hiddenChannels.add(c.id);
        renderCalendar();
      },
    }, el("span", { class: "sw-ch", "aria-hidden": "true" }), c.label, el("span", { class: "note" }, plan.summary[c.id]))),
    el("span", { class: "muted", "aria-hidden": "true" }, "·"), ...funnelChips);

  const byDate = {};
  for (const item of plan.items) {
    if (st.hiddenChannels.has(item.channel)) continue;
    if (funnelPick !== "all" && funnelStage(item.funnel).id !== funnelPick) continue;
    (byDate[item.date] ||= []).push(item);
  }

  const grid = el("div", { class: "cal-grid" });
  for (const d of ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]) grid.append(el("div", { class: "cal-dow" }, d));
  const firstDow = new Date(y, m - 1, 1).getDay();
  for (let i = 0; i < firstDow; i++) grid.append(el("div", { class: "cal-day blank", "aria-hidden": "true" }));

  const days = new Date(y, m, 0).getDate();
  for (let d = 1; d <= days; d++) {
    const date = iso(y, m, d);
    const items = byDate[date] || [];
    const weekday = new Date(y, m - 1, d).toLocaleDateString(undefined, { weekday: "short" });
    const cell = el("div", { class: `cal-day${items.length ? "" : " empty-day"}`, "data-date": date },
      el("div", { class: "cal-date" }, el("span", { class: "cal-wd" }, weekday), el("span", {}, d)),
      ...items.map(calendarCard));
    cell.addEventListener("dragover", (e) => { e.preventDefault(); cell.classList.add("drop"); });
    cell.addEventListener("dragleave", () => cell.classList.remove("drop"));
    cell.addEventListener("drop", (e) => {
      e.preventDefault();
      cell.classList.remove("drop");
      moveItem(e.dataTransfer.getData("text/plain"), date);
    });
    grid.append(cell);
  }
  $("calendar").replaceChildren(grid);
  renderRegionSummary(plan);
  calendarBlogsBar();
  calendarBriefsBar();
}

function renderRegionSummary(plan) {
  const box = $("cal-region");
  const place = plan.place || {};
  if (!plan.region && !(plan.events || []).length) { box.replaceChildren(); return; }
  const where = [place.area, place.city, place.state].filter(Boolean).join(", ") || plan.region || "All India";
  const unknown = plan.region && !place.state;
  box.replaceChildren(
    el("p", {},
      el("strong", {}, where),
      plan.languages?.length ? ` · Write in ${plan.languages.join(" / ")}` : "",
      ` · ${plan.local_items || 0} cards use local searches`,
      plan.nmc_reframed ? ` · ${plan.nmc_reframed} keywords reframed for NMC compliance` : ""),
    unknown ? el("p", { class: "muted" }, `"${plan.region}" isn't in the place list, so state festivals and language could not be matched. Pick the nearest city or the state from the suggestions.`) : "",
    (plan.events || []).length ? el("ul", { class: "event-list" }, ...plan.events.map((e) =>
      el("li", { class: `ev-${e.kind}` }, el("span", { class: "ev-date" }, e.date.slice(8)), " ", e.name,
        e.verify ? el("span", { class: "muted" }, " (verify date)") : ""))) : "");
}

function calendarCard(item) {
  const c = CHANNEL[item.channel];
  const pop = el("span", { class: "pop-fill" });
  pop.style.width = `${Math.round((item.popularity - 1) * 100)}%`;
  const card = el("div", {
    class: `cal-card ch-${item.channel}`, draggable: "true", tabindex: "0", role: "button",
    "aria-label": `${c.label} ${item.format}: ${item.keyword}`,
    ondragstart: (e) => { e.dataTransfer.setData("text/plain", String(item.id)); e.dataTransfer.effectAllowed = "move"; },
    onclick: () => openItem(item),
    onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openItem(item); } },
  },
    el("div", { class: "cal-card-top" }, el("span", { class: "ch-tag" }, c.short), el("span", {}, item.format)),
    el("div", { class: "cal-kw" }, item.keyword),
    cardBadges(item),
    item.blogArticle ? el("span", { class: "badge b-blog" }, "\u2713 Blog written") : item.blogBusy ? el("span", { class: "badge" }, "Writing blog\u2026") : "",
    item.channel !== "blog" && item.brief ? el("span", { class: "badge b-blog" }, "\u2713 Script & creative")
      : item.briefBusy ? el("span", { class: "badge" }, "Writing script\u2026") : "",
    el("div", { class: "cal-card-foot" },
      el("span", { class: `intent-tag ${item.intent}` }, item.intent),
      el("span", { class: "pop", title: `Popularity ${item.popularity} of 2 (autocomplete rank)` }, pop)));
  return card;
}

function cardBadges(item) {
  const badges = [funnelBadge(item)];
  if (item.status && item.status !== "Not started") badges.push(el("span", {
    class: `badge b-status s-${slug(item.status)}`, title: "Status" }, item.status));
  if (item.owner) badges.push(el("span", { class: "badge b-owner", title: "Owner" }, item.owner));
  if (item.kind === "event") badges.push(el("span", { class: `badge b-${item.event.kind}` },
    item.event.kind === "health" ? "Health day" : "Festival"));
  if (item.local) badges.push(el("span", { class: "badge b-local" }, "Local"));
  if (item.nmc?.flags?.length) badges.push(el("span", {
    class: "badge b-nmc", title: item.nmc.flags.map((f) => `${f.match}: ${f.issue} (Cl. ${f.clause})`).join("\n"),
  }, "NMC: reframed"));
  return badges.length ? el("div", { class: "badges" }, ...badges) : "";
}

function moveItem(id, date) {
  const item = st.data.plan.items.find((it) => String(it.id) === String(id));
  if (!item || item.date === date) return;
  if (!can("CAMPAIGNS_CALENDAR_RUN")) { notice("You can view this calendar but not reschedule it."); return; }
  item.date = date;
  st.data.plan.items.sort((a, b) => a.date.localeCompare(b.date));
  renderCalendar();
  void saveItem(item, { date });
}

function openItem(item) {
  st.openItem = item;
  const c = CHANNEL[item.channel];
  const [y, m] = st.data.plan.month.split("-").map(Number);
  const dateInput = el("input", {
    type: "date", value: item.date, min: iso(y, m, 1), max: iso(y, m, new Date(y, m, 0).getDate()),
    "aria-label": "Move to date", disabled: !can("CAMPAIGNS_CALENDAR_RUN"),
    onchange: (e) => { if (e.target.value) moveItem(item.id, e.target.value); },
  });
  const row = (label, value) => [el("dt", {}, label), el("dd", {}, value)];
  const editable = can("CAMPAIGNS_CALENDAR_RUN") && Boolean(st.data.calendarId);
  const statusSel = el("select", { id: "item-status", disabled: !editable,
    onchange: (e) => { item.status = e.target.value; renderCalendar(); void saveItem(item, { status: item.status }); } },
    ...CAL_STATUSES.map((s) => el("option", { value: s, selected: (item.status || "Not started") === s }, s)));
  const ownerIn = el("input", { id: "item-owner", type: "text", maxlength: 80, value: item.owner || "", disabled: !editable,
    placeholder: "Who makes this post", onchange: (e) => { item.owner = e.target.value.trim(); renderCalendar();
      void saveItem(item, { owner: item.owner }); } });
  $("item-body").replaceChildren(
    el("p", { class: "dialog-eyebrow" }, el("span", { class: `sw-ch ch-${item.channel}`, "aria-hidden": "true" }),
       `${c.label} · ${item.format}`),
    el("h3", {}, item.title),
    el("div", { class: "item-meta" },
      el("label", { for: "item-status" }, "Status", statusSel),
      el("label", { for: "item-owner" }, "Owner", ownerIn),
      item.updated_by ? el("span", { class: "muted small" }, `Last change: ${item.updated_by}`) : ""),
    el("dl", { class: "brief" },
      row("Date", dateInput),
      row("Target keyword", item.keyword),
      row("Topic cluster", item.topic),
      row("Intent", `${item.intent} (${item.funnel})`),
      row("Funnel stage", el("span", {}, funnelBadge(item), ` ${funnelStage(item.funnel).label}`)),
      row("Popularity", `${item.popularity} of 2 · from ${item.source === "youtube" ? "YouTube" : "Google"} autocomplete rank`),
      item.hashtags?.length ? row("Hashtags", item.hashtags.join(" ")) : [],
      item.local ? row("Local", "Uses a search people make in this region") : [],
      item.kind === "event" ? row("Rule", `${item.event.rule}${item.event.verify ? ". Verify the date against the local calendar." : "."}`) : [],
      item.nmc?.flags?.length ? row("NMC check", el("div", {},
        el("p", { class: "nmc-warn" }, "The keyword invites a prohibited claim, so the title above is a compliant angle. Target the keyword for SEO; never repeat the claim."),
        el("ul", {}, ...item.nmc.flags.map((f) => el("li", {}, `"${f.match}": ${f.issue} (Cl. ${f.clause})`))))) : []));
  $("item-dialog").classList.remove("wide");
  const blogBtn = $("item-blog");
  blogBtn.hidden = item.channel !== "blog" || item.kind === "event";
  blogBtn.disabled = Boolean(item.blogBusy) || !can("CAMPAIGNS_PLANNER_RUN");
  blogBtn.textContent = item.blogBusy ? "Writing blog\u2026" : item.blogArticle ? "Rewrite blog" : "Write full blog";
  const gen = $("item-gen");
  gen.disabled = !can("CAMPAIGNS_CALENDAR_RUN");
  if (item.blogArticle) {
    $("item-script").replaceChildren(...articleView(item.blogArticle));
    $("item-dialog").classList.add("wide");
    gen.textContent = item.brief ? "Regenerate brief" : "Generate brief";
  } else if (item.brief) {
    renderBrief(item.brief);
    $("item-dialog").classList.add("wide");
    gen.textContent = "Regenerate brief";
  } else {
    $("item-script").replaceChildren();
    gen.textContent = "Generate brief";
  }
  $("item-dialog").showModal();
}

// ---------------------------------------------------------------- full blog articles (blog cards)

function blogSlot(item) {
  const c = item.brief?.content;
  return {
    date: item.date, format: item.format, title: item.title, target_keyword: item.keyword,
    search_term: item.search_term || item.keyword, theme: item.topic, intent: item.intent, funnel: item.funnel,
    local: Boolean(item.local),
    deliverable: c ? { objective: c.objective, key_messages: c.key_messages, questions_to_answer: c.questions_to_answer,
      outline: (c.outline || []).map((o) => `${o.part}: ${(o.points || []).join("; ")}`), must_include: c.must_include,
      avoid: c.avoid, allowed_cta: c.allowed_cta } : null,
  };
}

const blogContext = () => ({ month: st.data.plan.month, territory: st.data.plan.region || "India" });

async function writeItemBlog(item, refresh = false, signal = undefined) {
  item.blogBusy = true;
  item.blogError = "";
  if (st.openItem === item) {
    $("item-blog").disabled = true;
    $("item-blog").textContent = "Writing blog\u2026";
    $("item-dialog").classList.add("wide");
    $("item-script").replaceChildren(el("p", { class: "muted" },
      "Writing the full article in a natural, human voice, then checking it for AI-sounding phrases and NMC claims. Usually 1\u20133 minutes."));
  }
  renderCalendar();
  try {
    item.blogArticle = await requestBlog(blogSlot(item), blogContext(), signal, refresh);
    void saveItem(item, { blog_article: item.blogArticle }); // a paid article is kept with the calendar
  } catch (err) {
    if (err.name !== "AbortError") item.blogError = err.message;
  }
  item.blogBusy = false;
  renderCalendar();
  if (st.openItem === item && $("item-dialog").open) {
    if (item.blogArticle) $("item-script").replaceChildren(...articleView(item.blogArticle, () => writeItemBlog(item, true)));
    else if (item.blogError) $("item-script").replaceChildren(el("p", { class: "nmc-warn" }, `Couldn't write this blog: ${item.blogError}`));
    $("item-blog").disabled = !can("CAMPAIGNS_PLANNER_RUN");
    $("item-blog").textContent = item.blogArticle ? "Rewrite blog" : "Write full blog";
  }
}

function calendarBlogItems() {
  return (st.data?.plan?.items || []).filter((i) => i.channel === "blog" && i.kind !== "event");
}

function calendarBlogsBar() {
  const items = calendarBlogItems();
  $("cal-blogs").hidden = !items.length;
  if (!items.length) return;
  const done = items.filter((i) => i.blogArticle).length;
  const busy = items.filter((i) => i.blogBusy).length;
  const failed = items.filter((i) => i.blogError && !i.blogArticle).length;
  const words = items.reduce((n, i) => n + (i.blogArticle?.word_count || 0), 0);
  $("cal-blog-progress").textContent = [`${done} of ${items.length} written`, busy ? `${busy} being written` : "",
    failed ? `${failed} failed` : "", words ? `${words.toLocaleString()} words` : ""].filter(Boolean).join(" \u00b7 ");
  const running = Boolean(st.blogRun);
  $("cal-blog-all").hidden = running;
  $("cal-blog-all").disabled = done === items.length || !can("CAMPAIGNS_PLANNER_RUN");
  $("cal-blog-all").textContent = done === items.length ? "All blogs written" : done ? "Write the rest" : "Write all blogs";
  $("cal-blog-stop").hidden = !running;
  $("cal-blog-md").disabled = $("cal-blog-html").disabled = !done;
}

async function writeAllCalendarBlogs() {
  if (st.blogRun) return;
  const ctrl = new AbortController();
  st.blogRun = ctrl;
  const queue = calendarBlogItems().filter((i) => !i.blogArticle && !i.blogBusy);
  const worker = async () => {
    while (!ctrl.signal.aborted && queue.length) await writeItemBlog(queue.shift(), false, ctrl.signal);
  };
  calendarBlogsBar();
  await Promise.all([worker(), worker()]); // two at a time
  st.blogRun = null;
  calendarBlogsBar();
}

function downloadCalendarBlogs(kind) {
  const articles = calendarBlogItems().filter((i) => i.blogArticle).sort((a, b) => a.date.localeCompare(b.date)).map((i) => i.blogArticle);
  downloadArticles(articles, `blogs-${slug(st.data.plan.region || "india")}-${st.data.plan.month}`, kind);
}

// ---------------------------------------------------------------- scripts & creatives for every card

/** Every card except blogs (they get full articles) has a script and creative copy to write. */
function calendarBriefItems() {
  return (st.data?.plan?.items || []).filter((i) => i.channel !== "blog");
}

function calendarBriefsBar() {
  const items = calendarBriefItems();
  $("cal-briefs").hidden = !items.length;
  if (!items.length) return;
  const done = items.filter((i) => i.brief).length;
  const busy = items.filter((i) => i.briefBusy).length;
  const failed = items.filter((i) => i.briefError && !i.brief).length;
  $("cal-brief-progress").textContent = [`${done} of ${items.length} written`, busy ? `${busy} being written` : "",
    failed ? `${failed} failed` : ""].filter(Boolean).join(" \u00b7 ");
  const running = Boolean(st.briefRun);
  $("cal-brief-all").hidden = running;
  $("cal-brief-all").disabled = done === items.length || !can("CAMPAIGNS_CALENDAR_RUN");
  $("cal-brief-all").textContent = done === items.length ? "All scripts written" : done ? "Write the rest" : "Write all scripts & creatives";
  $("cal-brief-stop").hidden = !running;
  $("cal-brief-md").disabled = !done;
}

async function writeAllBriefs() {
  if (st.briefRun) return;
  const items = calendarBriefItems().filter((i) => !i.brief && !i.briefBusy);
  if (items.length > 10 && !(await confirmDialog({ title: `Write ${items.length} scripts and creatives?`,
    message: "Each card makes two paid Claude API requests (the brief, then the draft script), about 20\u201360 seconds per card, three cards at a time. You can stop at any point. Free alternative: “Fill with Claude (free)” at the top writes every post with your own Claude plan.",
    confirmText: "Write them" }))) return;
  const ctrl = new AbortController();
  st.briefRun = ctrl;
  const worker = async () => {
    while (!ctrl.signal.aborted && items.length) {
      const item = items.shift();
      item.briefBusy = true;
      item.briefError = "";
      renderCalendar();
      try {
        item.brief = await requestBrief(item, ctrl.signal);
        await saveItem(item, { brief: item.brief }); // paid once, kept for the team
      } catch (err) {
        if (err.name !== "AbortError") item.briefError = err.message;
      }
      item.briefBusy = false;
      renderCalendar();
    }
  };
  calendarBriefsBar();
  await Promise.all([worker(), worker(), worker()]);
  st.briefRun = null;
  calendarBriefsBar();
}

function downloadAllBriefs() {
  const items = calendarBriefItems().filter((i) => i.brief).sort((a, b) => a.date.localeCompare(b.date));
  const { plan } = st.data;
  const text = [`# Scripts and creatives: ${st.data.research?.keyword || plan.seed || ""} · ${plan.month}`, "",
    "Drafts for the team to edit. Every piece needs NMC compliance sign-off before posting.", "",
    ...items.flatMap((it) => [briefMarkdown(it.brief.content, it).replace(/^# /, "## ").replace(/\n## /g, "\n### "), "", "---", ""])].join("\n");
  download(`scripts-${slug(st.data.research?.keyword || "plan")}-${plan.month}.md`, "text/markdown", text);
}

// ---------------------------------------------------------------- deliverable brief

/** Brief with draft script and creative copy for one card (shared by the card dialog and "Write all"). */
async function requestBrief(item, signal) {
  const { date, channel, channel_label, format, keyword, title, intent, funnel, hashtags, event } = item;
  const res = await fetch("/api/brief", {
    method: "POST", headers: { "Content-Type": "application/json" }, signal,
    body: JSON.stringify({
      item: { date, channel, channel_label: channel_label || "", format, keyword, title,
              intent: intent || "", funnel: funnel || "", hashtags: hashtags || [], event: event || null },
      month: st.data.plan.month, region: st.data.plan.region || null,
      country: st.data.research?.country || $("kw-country").value,
    }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(describeError(err.detail) || `Server error ${res.status}`);
  }
  return res.json();
}

async function generateBrief() {
  const item = st.openItem;
  if (!item) return;
  const gen = $("item-gen");
  const out = $("item-script");
  st.scriptAbort?.abort();
  const ctrl = new AbortController();
  st.scriptAbort = ctrl;
  gen.disabled = true;
  gen.textContent = "Planning…";
  $("item-dialog").classList.add("wide");
  out.replaceChildren(el("p", { class: "muted" },
    "Planning what this piece must achieve and contain: hooks, key messages, outline, visual direction and NMC checklist. Usually 20–60 seconds."));
  try {
    const result = await requestBrief(item, ctrl.signal);
    item.brief = result;
    item.briefError = "";
    void saveItem(item, { brief: result }); // paid once, kept for the team
    calendarBriefsBar();
    if (st.openItem === item) {
      renderBrief(result);
      gen.textContent = "Regenerate brief";
    }
  } catch (err) {
    if (err.name === "AbortError") return;
    out.replaceChildren(el("p", { class: "nmc-warn" },
      err.message === "Failed to fetch" ? "Can't reach the server. Is python server.py running?" : err.message));
    gen.textContent = "Try again";
  } finally {
    gen.disabled = false;
  }
}

/**
 * A brief with every field present. Briefs from the app's generator have them all; posts written by Claude over
 * MCP (save_calendar_posts) carry only hook, script / outline / slides, copy and compliance.
 */
function normBrief(raw) {
  const c = raw || {};
  const v = c.visual_direction || {};
  const comp = c.compliance || {};
  return {
    ...c, title: c.title || "", objective: c.objective || "", audience: c.audience || "", regional_angle: c.regional_angle || "",
    language_plan: c.language_plan || "", content_class: c.content_class || "A",
    hook_options: c.hook_options || [], key_messages: c.key_messages || [], questions_to_answer: c.questions_to_answer || [],
    outline: (c.outline || []).map((o) => ({ part: o.part || "", purpose: o.purpose || "", points: o.points || [], approx_length: o.approx_length || "" })),
    must_include: c.must_include || [], avoid: c.avoid || [], hashtags: c.hashtags || [], caption_direction: c.caption_direction || "",
    allowed_cta: c.allowed_cta || "", sources_to_cite: c.sources_to_cite || [], kpis: c.kpis || [],
    visual_direction: { canvas: v.canvas || "", look_and_feel: v.look_and_feel || "", motifs: v.motifs || [], exclusions: v.exclusions || [],
      ai_mark: v.ai_mark || "", alt_text: v.alt_text || "" },
    compliance: { verdict: comp.verdict || "AMBER", notes: comp.notes || "", checklist: comp.checklist || [],
      human_approval: comp.human_approval || [] },
  };
}

function renderBrief(result) {
  const c = normBrief(result.content);
  const autoCheck = result.auto_check || [];
  const sec = (heading, ...body) => el("section", { class: "script-sec" }, el("h4", {}, heading), ...body);
  const bullets = (items) => el("ul", {}, ...items.map((x) => el("li", {}, x)));
  const opt = (cond, node) => (cond ? node : "");
  const v = c.visual_direction;
  const verdictClass = c.compliance.verdict === "GREEN" ? "v-green" : "v-amber";
  $("item-script").replaceChildren(
    el("div", { class: `verdict ${verdictClass}` },
      el("strong", {}, `NMC check: ${c.compliance.verdict}`), ` · Class ${c.content_class}`,
      c.compliance.notes ? el("p", {}, c.compliance.notes) : ""),
    autoCheck.length ? el("div", { class: "nmc-warn" },
      el("strong", {}, "The automatic claim check found wording to fix:"),
      el("ul", {}, ...autoCheck.map((h) => el("li", {}, `"${h.match}": ${h.issue} (Cl. ${h.clause}). "${h.context}"`)))) : "",
    el("div", { class: "script-actions" },
      el("button", { type: "button", class: "btn btn-ghost", onclick: (e) => copyText(briefMarkdown(c), e.currentTarget) }, "Copy brief"),
      el("button", { type: "button", class: "btn btn-ghost", onclick: () => download(
        `${slug(`${st.openItem.date}-${st.openItem.channel}-${c.title}`)}-brief.md`, "text/markdown", briefMarkdown(c)) },
        "Download .md"),
      (c.script || []).length ? el("button", { type: "button", class: "btn btn-ghost", onclick: (e) => copyText(scriptMarkdown(c, "##").join("\n"), e.currentTarget) }, "Copy script") : ""),
    sec("Goal", el("p", {}, el("strong", {}, c.title)), opt(c.objective, el("p", {}, c.objective)),
      opt(c.audience, el("p", {}, el("strong", {}, "Audience: "), c.audience)),
      opt(c.regional_angle, el("p", {}, el("strong", {}, "Regional angle: "), c.regional_angle)),
      opt(c.language_plan, el("p", {}, el("strong", {}, "Language: "), c.language_plan))),
    opt(c.hook_options.length, sec(c.hook_options.length > 1 ? "Hook options" : "Hook", el("ol", {}, ...c.hook_options.map((h) => el("li", {}, h.english,
      h.regional ? el("div", { class: "muted" }, `${h.regional} (${h.back_translation})`) : ""))))),
    opt(c.key_messages.length || c.questions_to_answer.length, el("div", { class: "two-col" },
      opt(c.key_messages.length, sec("Key messages", bullets(c.key_messages))),
      opt(c.questions_to_answer.length, sec("Questions to answer", bullets(c.questions_to_answer))))),
    opt(c.outline.length, sec("Outline", el("div", { class: "table-wrap" }, el("table", { class: "script-table" },
      el("thead", {}, el("tr", {}, ...["Part", "Purpose", "Points", "Length"].map((h) => el("th", {}, h)))),
      el("tbody", {}, ...c.outline.map((o) => el("tr", {},
        el("td", {}, o.part), el("td", {}, o.purpose), el("td", {}, o.points.join(" · ")), el("td", { class: "nowrap" }, o.approx_length)))))))),
    opt(c.must_include.length || c.avoid.length, el("div", { class: "two-col" },
      opt(c.must_include.length, sec("Must include", bullets(c.must_include))),
      opt(c.avoid.length, sec("Avoid (NMC)", bullets(c.avoid))))),
    opt(v.canvas || v.look_and_feel || v.motifs.length, sec(v.canvas ? "Visual direction" : "Production notes", el("div", { class: "brief-card" },
      el("p", {}, opt(v.canvas, el("strong", {}, v.canvas)), v.canvas && v.look_and_feel ? " · " : "", v.look_and_feel),
      opt(v.motifs.length, el("p", {}, `Motifs: ${v.motifs.join(", ")}`)), opt(v.exclusions.length, el("p", {}, `Avoid: ${v.exclusions.join(", ")}`)),
      opt(v.ai_mark, el("p", {}, `AI mark (if AI-made): ${v.ai_mark}`)), opt(v.alt_text, el("p", {}, `Alt text: ${v.alt_text}`))))),
    opt(c.caption_direction || c.hashtags.length || c.allowed_cta, sec("Caption and CTA", opt(c.caption_direction, el("p", {}, c.caption_direction)),
      el("p", { class: "muted" }, c.hashtags.join(" ")),
      opt(c.allowed_cta, el("p", {}, el("strong", {}, "Allowed CTA: "), c.allowed_cta)))),
    scriptSection(c, sec),
    creativeSection(c, sec),
    el("div", { class: "two-col" },
      c.sources_to_cite.length ? sec("Sources to cite", bullets(c.sources_to_cite)) : "",
      c.kpis.length ? sec("KPIs", bullets(c.kpis)) : ""),
    opt(c.compliance.checklist.length, sec("Compliance checklist", el("ul", { class: "checklist" }, ...c.compliance.checklist.map((x) =>
      el("li", { class: `ck-${x.status.replace("/", "").toLowerCase()}` }, `${x.status} · ${x.check} (Cl. ${x.clause})`))))),
    c.compliance.human_approval.length ? sec("Before publishing (human sign-off)", bullets(c.compliance.human_approval)) : "",
    el("p", { class: "muted small" }, `Planned by ${result.model || "Claude"}. AI-assisted: verify facts and placeholders, and get compliance sign-off. Not legal advice or NMC approval.`));
}

function scriptSection(c, sec) {
  const script = c.script || [];
  if (c.draft_error) return sec("Script and creative copy", el("p", { class: "nmc-warn" },
    `The brief is ready, but the draft script couldn't be written: ${c.draft_error} Use “Regenerate brief” to try again.`));
  if (!script.length) return "";
  return sec("Script (draft for the team to edit)", el("div", { class: "table-wrap" }, el("table", { class: "script-table" },
    el("thead", {}, el("tr", {}, ...["Scene", "Voiceover", "On-screen text", "Visual"].map((h) => el("th", {}, h)))),
    el("tbody", {}, ...script.map((b) => el("tr", {},
      el("td", { class: "nowrap" }, b.scene), el("td", {}, b.voiceover || ""), el("td", {}, b.on_screen_text || ""), el("td", {}, b.visual || "")))))));
}

function creativeSection(c, sec) {
  const cr = c.creative;
  if (!cr) return "";
  return sec("Creative copy (draft)",
    el("p", {}, el("strong", {}, cr.headline)),
    el("p", { style: "white-space:pre-wrap" }, cr.body_copy),
    cr.cta_line ? el("p", {}, el("strong", {}, "CTA: "), cr.cta_line) : "",
    (cr.slides || []).length ? el("ol", {}, ...cr.slides.map((s) => el("li", {}, el("strong", {}, `${s.slide}: ${s.headline}. `), s.text))) : "",
    cr.image_prompt ? [el("p", {}, el("strong", {}, "Image prompt")),
      el("pre", { class: "brief-card", style: "white-space:pre-wrap;user-select:all" }, cr.image_prompt),
      el("button", { type: "button", class: "btn btn-ghost", onclick: (e) => copyText(cr.image_prompt, e.currentTarget) }, "Copy image prompt")] : "");
}

function briefMarkdown(raw, it = st.openItem) {
  const c = normBrief(raw);
  const v = c.visual_direction;
  const list = (items) => items.map((x) => `- ${x}`);
  return [`# Brief: ${c.title}`, "",
    `${CHANNEL[it.channel].label} · ${it.format} · ${it.date} · Keyword: ${it.keyword}`,
    `NMC: ${c.compliance.verdict} (Class ${c.content_class})`, "",
    `**Objective:** ${c.objective}`, `**Audience:** ${c.audience}`, `**Regional angle:** ${c.regional_angle}`,
    `**Language:** ${c.language_plan}`, "",
    "## Hook options", ...c.hook_options.map((h, i) => `${i + 1}. ${h.english}${h.regional ? ` / ${h.regional} (${h.back_translation})` : ""}`), "",
    "## Key messages", ...list(c.key_messages), "", "## Questions to answer", ...list(c.questions_to_answer), "",
    "## Outline", ...c.outline.map((o, i) => `${i + 1}. **${o.part}** (${o.approx_length}): ${o.purpose}. ${o.points.join("; ")}`), "",
    "## Must include", ...list(c.must_include), "", "## Avoid (NMC)", ...list(c.avoid), "",
    "## Visual direction", `- Canvas: ${v.canvas}`, `- Look: ${v.look_and_feel}`, `- Motifs: ${v.motifs.join(", ")}`,
    `- Avoid: ${v.exclusions.join(", ")}`, `- AI mark: ${v.ai_mark}`, `- Alt text: ${v.alt_text}`, "",
    "## Caption and CTA", c.caption_direction, "", c.hashtags.join(" "), "", `Allowed CTA: ${c.allowed_cta}`, "",
    ...scriptMarkdown(c, "##"),
    "## Sources", ...list(c.sources_to_cite), "", "## KPIs", ...list(c.kpis), "",
    "## Compliance checklist", ...c.compliance.checklist.map((x) => `- ${x.status}: ${x.check} (Cl. ${x.clause})`), "",
    "## Human sign-off", ...list(c.compliance.human_approval)].join("\n");
}

// Draft script and creative copy as markdown lines (older saved briefs have neither field).
function scriptMarkdown(c, h = "##") {
  const script = c.script || [];
  const cr = c.creative;
  const out = [];
  if (script.length) {
    out.push(`${h} Script`, ...script.map((b, i) => `${i + 1}. **${b.scene}**${b.voiceover ? `\n   - Voiceover: ${b.voiceover}` : ""}${b.on_screen_text ? `\n   - On-screen text: ${b.on_screen_text}` : ""}${b.visual ? `\n   - Visual: ${b.visual}` : ""}`), "");
  }
  if (cr) {
    out.push(`${h} Creative copy`, `**Headline:** ${cr.headline}`, "", cr.body_copy, "", `**CTA:** ${cr.cta_line}`, "");
    if ((cr.slides || []).length) out.push("**Slides**", ...cr.slides.map((s) => `- ${s.slide}: **${s.headline}**. ${s.text}`), "");
    out.push("**Image prompt:**", cr.image_prompt, "");
  }
  return out;
}

async function copyBrief() {
  const it = st.openItem;
  if (!it) return;
  const text = [`${CHANNEL[it.channel].label} · ${it.format} · ${it.date}`, `Title: ${it.title}`,
    `Keyword: ${it.keyword}`, `Topic: ${it.topic}`, `Intent: ${it.intent} (${it.funnel})`,
    it.hashtags?.length ? `Hashtags: ${it.hashtags.join(" ")}` : ""].filter(Boolean).join("\n");
  await copyText(text, $("item-copy"));
}

async function copyText(text, button) {
  const original = button.textContent;
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = "Copied";
  } catch {
    button.textContent = "Copy failed";
  }
  setTimeout(() => { button.textContent = original; }, 1500);
}

// ---------------------------------------------------------------- topic wheel

function svg(tag, attrs = {}, ...children) {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) if (v != null) node.setAttribute(k, String(v));
  for (const c of children.flat()) if (c != null) node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return node;
}

function wrapWords(text, max) {
  const lines = [];
  let line = "";
  for (const word of text.split(" ")) {
    if ((line + " " + word).trim().length > max && line) { lines.push(line); line = word; } else line = `${line} ${word}`.trim();
  }
  if (line) lines.push(line);
  return lines.length > 2 ? [lines[0], `${lines[1].slice(0, max - 1)}…`] : lines;
}

function renderWheel() {
  const { research } = st.data;
  const rank = new Map(research.keywords.map((k) => [k.keyword, k.position]));
  const clusters = research.clusters.filter((c) => c.topic !== "other").slice(0, 8);
  const otherCount = research.clusters.slice(clusters.length).reduce((s, c) => s + c.size, 0);
  if (!clusters.length) {
    $("wheel").replaceChildren(el("p", { class: "none" }, "Not enough keywords to form topics."));
    return;
  }

  const size = 760, cx = size / 2, cy = size / 2;
  const r0 = 82, r1 = 196, r2 = 200, r3 = 360;
  const pt = (r, a) => [cx + r * Math.sin(a), cy - r * Math.cos(a)];
  const arc = (rin, rout, a0, a1) => {
    const large = a1 - a0 > Math.PI ? 1 : 0;
    const [x0, y0] = pt(rout, a0), [x1, y1] = pt(rout, a1), [x2, y2] = pt(rin, a1), [x3, y3] = pt(rin, a0);
    return `M${x0},${y0} A${rout},${rout} 0 ${large} 1 ${x1},${y1} L${x2},${y2} A${rin},${rin} 0 ${large} 0 ${x3},${y3} Z`;
  };

  const groups = clusters.map((c) => ({
    ...c, top: [...c.keywords].sort((a, b) => (rank.get(a) ?? 99) - (rank.get(b) ?? 99)).slice(0, 6),
  }));
  const weight = groups.reduce((s, g) => s + Math.max(g.top.length, 3), 0);
  const root = svg("svg", { viewBox: `0 0 ${size} ${size}`, class: "wheel-svg", role: "img",
    "aria-label": `Topic wheel: ${groups.map((g) => `${g.topic} (${g.size} keywords)`).join(", ")}` });

  let angle = 0;
  groups.forEach((g, i) => {
    const span = (Math.max(g.top.length, 3) / weight) * Math.PI * 2;
    const a0 = angle, a1 = angle + span;
    angle = a1;
    const slot = `c${i + 1}`;
    const topicGroup = svg("g", { class: `wheel-topic ${slot}`, tabindex: "0", role: "button",
      "aria-label": `${g.topic}: ${g.size} keywords. Show them.` },
      svg("title", {}, `${g.topic}: ${g.size} keywords`),
      svg("path", { d: arc(r0, r1, a0, a1), class: "wheel-fill" }),
      svg("path", { d: arc(r1 - 6, r1, a0, a1), class: "wheel-edge" }));
    const mid = (a0 + a1) / 2;
    const [tx, ty] = pt((r0 + r1) / 2 + 4, mid);
    const lines = wrapWords(g.topic, 14);
    const label = svg("text", { x: tx, y: ty - (lines.length - 1) * 8, class: "wheel-topic-label", "text-anchor": "middle" },
      lines.map((line, j) => svg("tspan", { x: tx, dy: j ? 16 : 0 }, line)));
    const count = svg("text", { x: tx, y: ty + lines.length * 8 + 8, class: "wheel-count", "text-anchor": "middle" },
      `${g.size}`);
    topicGroup.append(label, count);
    const open = () => { st.kwFilter = { text: "", group: "all", intent: "all", topic: g.topic }; showTab("keywords"); };
    topicGroup.addEventListener("click", open);
    topicGroup.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } });
    root.append(topicGroup);

    const step = span / g.top.length;
    g.top.forEach((kw, j) => {
      const k0 = a0 + j * step, k1 = k0 + step, km = (k0 + k1) / 2;
      const deg = (km * 180) / Math.PI - 90;
      const left = km > Math.PI;
      const text = kw.length > 30 ? `${kw.slice(0, 29)}…` : kw;
      root.append(svg("g", { class: `wheel-kw ${slot}` },
        svg("title", {}, `${kw} (${g.topic})`),
        svg("path", { d: arc(r2, r3, k0, k1), class: "wheel-kw-fill" }),
        svg("text", {
          x: left ? cx - r2 - 10 : cx + r2 + 10, y: cy, class: "wheel-kw-label",
          "text-anchor": left ? "end" : "start", "dominant-baseline": "middle",
          transform: `rotate(${left ? deg + 180 : deg} ${cx} ${cy})`,
        }, text)));
    });
  });

  const seedLines = wrapWords(research.keyword, 16);
  root.append(svg("circle", { cx, cy, r: r0 - 6, class: "wheel-center" }),
    svg("text", { x: cx, y: cy - (seedLines.length - 1) * 9 - (research.region ? 6 : 0), class: "wheel-seed", "text-anchor": "middle" },
      seedLines.map((line, j) => svg("tspan", { x: cx, dy: j ? 18 : 0 }, line))),
    research.region ? svg("text", { x: cx, y: cy + seedLines.length * 9 + 8, class: "wheel-count", "text-anchor": "middle" }, research.region) : null);

  $("wheel").replaceChildren(root, otherCount
    ? el("p", { class: "muted wheel-note" }, `${otherCount} more keywords sit in smaller topics. See the Keywords tab.`)
    : null);
}

// ---------------------------------------------------------------- keyword lists

function filteredKeywords() {
  const { text, group, intent, topic } = st.kwFilter;
  const needle = text.trim().toLowerCase();
  const inTopic = topic ? new Set(st.data.research.clusters.find((c) => c.topic === topic)?.keywords || []) : null;
  return allKeywords().filter((k) =>
    (group === "all" || k.group === group) && (intent === "all" || k.intent === intent)
    && (!needle || k.keyword.includes(needle)) && (!inTopic || inTopic.has(k.keyword)));
}

function renderKeywords() {
  if (!st.data) return;
  const all = allKeywords();
  const groupCounts = all.reduce((acc, k) => ((acc[k.group] = (acc[k.group] || 0) + 1), acc), {});
  $("kw-group").replaceChildren(el("option", { value: "all" }, `All groups (${all.length})`),
    ...Object.keys(GROUP_LABELS).filter((g) => groupCounts[g]).map((g) =>
      el("option", { value: g, selected: st.kwFilter.group === g }, `${GROUP_LABELS[g]} (${groupCounts[g]})`)));
  $("kw-group").value = st.kwFilter.group;
  $("kw-intent").value = st.kwFilter.intent;

  const items = filteredKeywords();
  const topicNote = st.kwFilter.topic
    ? el("button", { type: "button", class: "chip", "aria-pressed": "true", title: "Clear topic filter",
        onclick: () => { st.kwFilter.topic = null; renderKeywords(); } }, `Topic: ${st.kwFilter.topic} ✕`)
    : null;
  $("kw-count").replaceChildren(`${items.length} keywords `, topicNote);

  const sections = [];
  for (const group of Object.keys(GROUP_LABELS)) {
    const inGroup = items.filter((k) => k.group === group);
    if (!inGroup.length) continue;
    const byModifier = new Map();
    for (const k of inGroup) {
      const key = group === "youtube" ? k.modifier : k.modifier;
      if (!byModifier.has(key)) byModifier.set(key, []);
      byModifier.get(key).push(k);
    }
    sections.push(el("section", { class: "kw-section" },
      el("h4", {}, GROUP_LABELS[group], el("span", { class: "muted" }, ` ${inGroup.length}`)),
      el("div", { class: "kw-cards" }, [...byModifier].map(([modifier, list]) =>
        el("div", { class: "kw-card" },
          el("div", { class: "kw-card-head" }, modifier, el("span", { class: "muted" }, list.length)),
          el("ul", {}, list.map((k) => el("li", {},
            el("span", { class: `idot ${k.intent}`, title: k.intent, "aria-label": k.intent }),
            el("span", { class: "kw-text" }, k.keyword),
            el("button", { type: "button", class: "kw-scan", title: `Market-scan “${k.keyword}”`,
                           onclick: () => st.onScan(k.keyword) }, "Scan")))))))));
  }
  $("kw-groups").replaceChildren(...(sections.length ? sections : [el("p", { class: "none" }, "No keywords match.")]));
}

async function copyKeywords() {
  await copyText(filteredKeywords().map((k) => k.keyword).join("\n"), $("kw-copy"));
}

function renderPaa() {
  const { research } = st.data;
  const paa = research.people_also_ask || [];
  const related = research.related_searches || [];
  if (!paa.length && !related.length) {
    $("paa").replaceChildren(el("p", { class: "none" },
      "Tick “Add Google People also ask” in step 3 to include these (uses 1 Serper credit)."));
    return;
  }
  const safe = (u) => { try { const x = new URL(u); return /^https?:$/.test(x.protocol) ? x.href : null; } catch { return null; } };
  $("paa").replaceChildren(
    el("h3", {}, "People also ask"),
    el("ol", { class: "questions" }, paa.map((q) => el("li", {},
      safe(q.link) ? el("a", { href: safe(q.link), target: "_blank", rel: "noopener noreferrer" }, q.question) : q.question,
      q.snippet ? el("p", { class: "muted paa-snippet" }, q.snippet) : null))),
    related.length ? el("h3", { class: "mt" }, "Related searches") : null,
    related.length ? el("div", { class: "chips" }, related.map((r) =>
      el("button", { type: "button", class: "chip", onclick: () => st.onScan(r) }, r))) : null);
}

// ---------------------------------------------------------------- export

async function exportExcel() {
  const button = $("kw-xlsx");
  button.disabled = true;
  try {
    const { plan, research } = st.data;
    if (st.data.calendarId) {
      const res = await fetch(`/api/calendars/${st.data.calendarId}/xlsx`);
      if (!res.ok) throw new Error(`Export failed (${res.status})`);
      const blob = await res.blob();
      download(`content-calendar-${slug(research.keyword)}-${plan.month}.xlsx`, blob.type, blob);
      return;
    }
    const res = await fetch("/api/plan/xlsx", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ plan, keywords: allKeywords(), clusters: research.clusters }),
    });
    if (!res.ok) throw new Error(`Export failed (${res.status})`);
    const blob = await res.blob();
    download(`content-plan-${slug(research.keyword)}-${plan.month}.xlsx`, blob.type, blob);
  } catch (err) {
    notice(err.message);
  } finally {
    button.disabled = false;
  }
}

function exportCsv() {
  const { plan, research } = st.data;
  const rows = plan.items.map((it) => ({ ...it, funnel_stage: funnelStage(it.funnel).code, hashtags: (it.hashtags || []).join(" ") }));
  download(`content-calendar-${slug(research.keyword)}-${plan.month}.csv`, "text/csv;charset=utf-8",
    toCsv(rows, ["date", "channel_label", "format", "title", "keyword", "topic", "intent", "funnel", "funnel_stage", "popularity", "hashtags",
      "status", "owner"]));
}
