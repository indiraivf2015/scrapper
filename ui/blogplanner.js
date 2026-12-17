// Campaigns > Blog planner: runs the research (market, searches, Trends, social listening), plans 30 days of blog
// topics across the patient funnel (TOFU / MOFU / BOFU), saves the plan per project and exports it as a Claude
// skill file that writes each blog in a human voice, in English and a local language, within the NMC rules.
// Topic and research text is model / web output: inserted as text only.

import { $, el, runJob } from "./common.js";
import { api, can, show } from "./auth.js";
import { confirmDialog } from "./dialog.js";
import { studioKeywords } from "./keywords.js";
import { socialInsights } from "./campaign.js";

const FUNNEL = {
  TOFU: { label: "TOFU · Awareness", goal: "Attract: symptoms, causes, tests, when to get checked." },
  MOFU: { label: "MOFU · Consideration", goal: "Build trust: choosing a centre, costs explained, options compared, questions to ask." },
  BOFU: { label: "BOFU · Conversion", goal: "Convert: first consultation, documents, counselling, estimates, how to book." },
};
const bp = { plan: null, history: [], open: new Set() };

export function initBlogPlanner() {
  $("bp-cancel").addEventListener("click", () => bp.ctrl?.abort());
  const next = new Date();
  next.setMonth(next.getMonth() + 1);
  $("bp-month").value = `${next.getFullYear()}-${String(next.getMonth() + 1).padStart(2, "0")}`;
  $("bp-form").addEventListener("submit", (e) => { e.preventDefault(); void createPlan(); });
  for (const id of ["bp-tofu", "bp-mofu", "bp-bofu", "bp-count"]) $(id).addEventListener("input", renderSplit);
  $("bp-count").addEventListener("change", renderSplit);
  $("bp-skill").addEventListener("click", () => bp.plan && downloadSkill(bp.plan.id));
  $("bp-src-kw").addEventListener("change", () => { bp.kwTouched = true; });
  $("bp-src-social").addEventListener("change", () => { bp.socialTouched = true; });
  $("bp-excel").addEventListener("click", () => bp.plan && downloadExcel(bp.plan.id));
  $("bp-skill-copy").addEventListener("click", copySkill);
  renderSplit();
}

function ago(iso) {
  const mins = Math.round((Date.now() - new Date(iso).getTime()) / 60000);
  if (!Number.isFinite(mins)) return "";
  if (mins < 60) return mins <= 1 ? "just now" : `${mins} minutes ago`;
  const hours = Math.round(mins / 60);
  return hours < 24 ? `${hours} hour${hours === 1 ? "" : "s"} ago` : `${Math.round(hours / 24)} days ago`;
}

/** The project's saved Keyword research searches (server) and the last Social listening run (this browser). */
async function renderSources() {
  let saved = [];
  try { saved = (await api("/api/searches")).searches || []; } catch { /* the planner still works without them */ }
  const pick = $("bp-src-kw-pick");
  const before = pick.value;
  const label = (s) => `${s.keyword}${s.region ? ` · ${s.region}` : ""} · ${(s.total_keywords ?? 0).toLocaleString()} ideas · ${ago(s.created_at)}`;
  const studio = studioKeywords();
  pick.replaceChildren(...saved.map((s) => el("option", { value: s.id }, label(s))),
    ...(studio ? [el("option", { value: "studio" }, `Keyword calendar: ${studio.seed} · ${studio.keywords.length} keywords · ${ago(studio.run_at)}`)] : []));
  if (before && [...pick.options].some((o) => o.value === before)) pick.value = before;
  const any = pick.options.length > 0;
  $("bp-src-kw").disabled = !any;
  if (!any) $("bp-src-kw").checked = false;
  else if (!bp.kwTouched) $("bp-src-kw").checked = true;
  pick.closest(".cs")?.toggleAttribute("hidden", !any);
  pick.hidden = !any;
  $("bp-src-kw-hint").textContent = any
    ? "Your saved searches for this project (newest first). The planner uses up to 400 ideas from the one you pick."
    : "No saved search for this project yet. Run one on Keyword research to add it.";
  // Social listening runs: saved on the server per project (and the last one in this browser, from before)
  let runs = [];
  try { runs = (await api("/api/social-runs")).items || []; } catch { /* the fresh run still happens */ }
  const spick = $("bp-src-social-pick");
  const sbefore = spick.value;
  const local = socialInsights();
  spick.replaceChildren(...runs.map((r) => el("option", { value: r.id },
    `${r.query}${r.location && !r.query.toLowerCase().includes(r.location.toLowerCase()) ? ` · ${r.location}` : ""} · ${r.questions} questions, ${r.pain_points} worries · ${ago(r.created_at)}`)),
  ...(local && !runs.length ? [el("option", { value: "browser" }, `${local.query} · ${local.open_queries.length} questions · ${ago(local.run_at)} (this browser)`)] : []));
  if (sbefore && [...spick.options].some((o) => o.value === sbefore)) spick.value = sbefore;
  const anyRun = spick.options.length > 0;
  $("bp-src-social").disabled = !anyRun;
  if (!anyRun) $("bp-src-social").checked = false;
  else if (!bp.socialTouched) $("bp-src-social").checked = true;
  spick.closest(".cs")?.toggleAttribute("hidden", !anyRun);
  spick.hidden = !anyRun;
  $("bp-src-social-hint").textContent = anyRun
    ? "Your saved Social listening runs for this project (newest first). The one you pick is added to the fresh run."
    : "No saved run for this project yet. Run Social listening once in this project to add it; the fresh run above still happens.";
}

export async function showBlogPlanner() {
  void renderSources();
  try {
    bp.history = (await api("/api/blog-plans")).items;
  } catch (error) {
    show($("bp-msg"), error.message, true);
    return;
  }
  renderHistory();
  if (bp.plan && !bp.history.some((h) => h.id === bp.plan.id)) { bp.plan = null; $("bp-plan").hidden = true; } // other project
}

function mix() {
  const v = (id) => Math.max(0, Math.min(100, Number($(id).value) || 0));
  return { TOFU: v("bp-tofu"), MOFU: v("bp-mofu"), BOFU: v("bp-bofu") };
}

/** How many blogs each stage gets (same rounding as the server). */
function quotas(count, m) {
  const total = Object.values(m).reduce((a, b) => a + b, 0) || 100;
  const raw = Object.fromEntries(Object.entries(m).map(([f, v]) => [f, (count * v) / total]));
  const out = Object.fromEntries(Object.entries(raw).map(([f, v]) => [f, Math.floor(v)]));
  const left = count - Object.values(out).reduce((a, b) => a + b, 0);
  Object.keys(raw).sort((a, b) => (raw[b] - out[b]) - (raw[a] - out[a])).slice(0, left).forEach((f) => { out[f] += 1; });
  return out;
}

function renderSplit() {
  const m = mix();
  const sum = m.TOFU + m.MOFU + m.BOFU;
  const q = quotas(Number($("bp-count").value), m);
  $("bp-split").textContent = sum
    ? `${q.TOFU} TOFU · ${q.MOFU} MOFU · ${q.BOFU} BOFU blogs${sum !== 100 ? ` (percentages add up to ${sum}; they're scaled to 100)` : ""}`
    : "Give at least one stage a percentage.";
}

// ---------------------------------------------------------------- plan

async function createPlan() {
  const m = mix();
  if (!(m.TOFU + m.MOFU + m.BOFU)) { show($("bp-msg"), "Give at least one funnel stage a percentage.", true); return; }
  const place = $("bp-place").value.trim();
  if (place && !/^[A-Za-z][A-Za-z0-9 .&'-]*$/.test(place)) { show($("bp-msg"), "Place can only contain letters, numbers, spaces and . & ' -", true); return; }
  show($("bp-msg"), "");
  $("bp-run").disabled = true;
  $("bp-progress").hidden = false;
  $("bp-elapsed").textContent = "";
  bp.ctrl = new AbortController();
  const socialPick = $("bp-src-social").checked ? $("bp-src-social-pick").value : "";
  const social = socialPick === "browser" ? socialInsights() : null;
  try {
    const plan = await runJob("/api/blog-plans", {
      month: $("bp-month").value, place: place || null, count: Number($("bp-count").value), mix: m,
      languages: ["en", $("bp-lang").value].filter(Boolean),
      seeds: $("bp-seeds").value.split(",").map((s) => s.trim()).filter(Boolean).slice(0, 5),
      search_ids: $("bp-src-kw").checked && $("bp-src-kw-pick").value && $("bp-src-kw-pick").value !== "studio"
        ? [$("bp-src-kw-pick").value] : [],
      keywords: $("bp-src-kw").checked && $("bp-src-kw-pick").value === "studio"
        ? (studioKeywords()?.keywords || []).slice(0, 300).map((k) => ({
          keyword: k.keyword, label: k.label || "", intent: k.intent || "", group: k.group || "", brand: k.brand || null,
          position: Number.isFinite(k.position) ? k.position : 99 })) : [],
      social: social ? { query: social.query, run_at: social.run_at, sentiment: social.sentiment,
        open_queries: social.open_queries.slice(0, 60), pain_points: social.pain_points.slice(0, 20),
        trending_topics: social.trending_topics.slice(0, 20) } : null,
      social_run_ids: socialPick && socialPick !== "browser" ? [socialPick] : [],
      use_trends: $("bp-src-trends").checked,
    }, { signal: bp.ctrl.signal, onTick: (s) => { $("bp-elapsed").textContent = `(${Math.round(s / 60 * 10) / 10} min so far)`; } });
    openPlan(plan);
    await showBlogPlanner();
    show($("bp-msg"), `Planned ${plan.items.length} new topics. None repeats an earlier plan. Download the Claude skill to write them.`);
  } catch (error) {
    if (error.name === "AbortError") show($("bp-msg"), "Blog plan cancelled. Nothing was saved and no more API calls were made.");
    else show($("bp-msg"), error.message, true);
  } finally {
    bp.ctrl = null;
    $("bp-run").disabled = !can("CAMPAIGNS_BLOGS_RUN");
    $("bp-progress").hidden = true;
  }
}

function openPlan(plan) {
  bp.plan = plan;
  bp.open = new Set();
  bp.researchOpen = false; // research stays tucked away until someone opens it
  $("bp-plan").hidden = false;
  renderPlan();
  $("bp-plan").scrollIntoView({ behavior: "smooth", block: "start" });
}

const monthName = (m) => new Date(`${m}-01T00:00:00`).toLocaleDateString(undefined, { month: "long", year: "numeric" });
const fmtDate = (d) => new Date(`${d}T00:00:00`).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
const LANGS = { en: "English", bn: "Bengali", hi: "Hindi", mr: "Marathi", gu: "Gujarati", ta: "Tamil", te: "Telugu",
  kn: "Kannada", or: "Odia", as: "Assamese", pa: "Punjabi", ml: "Malayalam" };

function sourcesLine(p) {
  const s = p.sources || {};
  return [s.market ? `market research (${s.market_events || 0} local events)` : "no market research",
    `${s.searches ?? p.searches_used ?? 0} live searches`,
    s.keyword_research ? `${s.keyword_research} Keyword research keywords` : "",
    s.trends ? `Google Trends for ${s.trends} keywords` : `no Google Trends${s.trends_note ? ` (${/api key/i.test(s.trends_note) ? "SerpApi key not valid" : tidy(s.trends_note, 50)})` : ""}`,
    s.social_run ? `social listening “${s.social_run}” (${s.social_questions} questions, ${s.social_pain_points} worries)` : "no social listening",
  ].filter(Boolean).join(", ");
}

function renderPlan() {
  const p = bp.plan;
  if (!p) return;
  const langs = (p.languages || ["en"]).map((l) => LANGS[l] || l).join(" + ");
  $("bp-title").textContent = `${monthName(p.month)} · ${p.place || "India"} · ${langs}`;
  $("bp-sub").textContent = `${p.items.length} topics · built from ${sourcesLine(p)} · planned ${new Date(p.created_at).toLocaleDateString()}${p.created_by ? ` by ${p.created_by}` : ""}`;
  renderResearch(p.research || {});
  $("bp-funnels").replaceChildren(...Object.keys(FUNNEL).map((f) => {
    const mine = p.items.filter((i) => i.funnel === f);
    return el("section", { class: `bp-funnel fg-${f.toLowerCase()}` },
      el("div", { class: "bp-funnel-head" }, el("h3", {}, FUNNEL[f].label, el("span", { class: "bp-count" }, mine.length)),
        el("p", { class: "muted small" }, FUNNEL[f].goal)),
      mine.length ? el("ol", { class: "bp-topics" }, ...mine.map(topicRow)) : el("p", { class: "muted small bp-none" }, "No topics in this stage."));
  }));
}

// Social listening can catch posts that only share a word with the search: show what's about fertility care.
const ON_TOPIC = /\b(ivf|iui|icsi|ttc|fertil\w*|infertil\w*|pregnan\w*|conceiv\w*|embryo\w*|sperm\w*|semen|eggs?|ovar\w*|ovulat\w*|amh|pcos|pcod|endometrio\w*|fibroid\w*|uter\w*|tubes?|tubal|miscarri\w*|implant\w*|transfer|test tube|hormone\w*|periods?|menstru\w*|bab(y|ies)|gynae\w*)\b|বন্ধ্যা|গর্ভ|আইভিএফ|সন্তান/i;
/** Readable research text: no raw links, one line, cut at a word. */
function tidy(text, limit = 140) {
  const t = String(text || "").replace(/\(?https?:\/\/\S+\)?/g, "").replace(/\s+/g, " ").trim();
  return t.length <= limit ? t : `${t.slice(0, limit).replace(/\s+\S*$/, "")}…`;
}
const ICON_RESEARCH = '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5.5 5.5M8 10.5h5M10.5 8v5"/></svg>';
const ICON_CHEVRON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>';

/** The research the plan was built from: a closed bar with counts; open it to see the cards (the skill has it all). */
function renderResearch(r) {
  const market = r.market?.brief || {};
  const social = r.social || {};
  const events = (market.events || []).slice().sort((a, b) => String(a.date).localeCompare(String(b.date)));
  const questions = (social.open_questions || []).map((q) => tidy(q)).filter((q) => q && ON_TOPIC.test(q));
  const worries = (social.pain_points || []).map((w) => tidy(w, 160)).filter((w) => w && ON_TOPIC.test(w.slice(0, 70))); // about IVF in its title or opening line
  const lang = market.languages;
  const care = (market.sensitivities || []).map((s) => tidy(s, 160)).filter(Boolean);
  const searches = (r.searches || []).length;
  const card = (title, count, body) => el("div", { class: "bp-r-card" },
    el("h4", {}, title, count ? el("span", { class: "bp-r-n" }, count) : ""), body);
  const list = (items, render = (x) => x) => el("ul", {}, ...items.map((x) => el("li", { title: typeof x === "string" ? x : "" }, render(x))));
  const blocks = [
    events.length ? card("Local dates and events", events.length, list(events.slice(0, 8), (e) => [el("b", {}, `${tidy(e.date, 25)} `), tidy(e.name, 80),
      e.verify ? el("span", { class: "muted small" }, " · verify date") : ""])) : null,
    questions.length ? card("What people ask online", questions.length, list(questions.slice(0, 8))) : null,
    worries.length ? card("Worries people voice", worries.length, list(worries.slice(0, 5))) : null,
    lang?.primary || care.length ? card("Language and care", 0, [
      lang?.primary ? el("p", { class: "small" }, el("b", {}, "Language: "), tidy(`${lang.primary}${lang.tone_notes ? `. ${lang.tone_notes}` : ""}`, 260)) : "",
      care.length ? list(care.slice(0, 4)) : ""]) : null,
  ].filter(Boolean);
  if (!blocks.length) { $("bp-research").replaceChildren(); return; }
  const counts = [events.length && `${events.length} local events`, questions.length && `${questions.length} questions`,
    worries.length && `${worries.length} worries`, searches && `${searches} searches`].filter(Boolean).join(" · ");
  const icon = el("span", { class: "bp-r-icon" }); icon.innerHTML = ICON_RESEARCH; // static markup
  const chev = el("span", { class: `bp-r-chev${bp.researchOpen ? " is-open" : ""}` }); chev.innerHTML = ICON_CHEVRON;
  const toggle = el("button", { type: "button", class: "bp-r-toggle", "aria-expanded": String(Boolean(bp.researchOpen)), "aria-controls": "bp-r-body",
    onclick: () => { bp.researchOpen = !bp.researchOpen; renderResearch(r); } },
  icon, el("span", { class: "bp-r-label" }, el("b", {}, "Research used"), el("span", { class: "muted small" }, counts)),
  el("span", { class: "bp-r-action" }, bp.researchOpen ? "Hide" : "View"), chev);
  $("bp-research").replaceChildren(toggle, bp.researchOpen ? el("div", { class: "bp-r-grid", id: "bp-r-body" }, ...blocks) : "");
}

function topicRow(item) {
  const open = bp.open.has(item.id);
  const toggle = () => { open ? bp.open.delete(item.id) : bp.open.add(item.id); renderPlan(); };
  const bf = item.built_from || {};
  const why = [bf.keyword && `search “${bf.keyword}”`, bf.trend && `trend: ${bf.trend}`, bf.social && `social: ${bf.social}`].filter(Boolean).join(" · ");
  return el("li", { class: `bp-topic${open ? " is-open" : ""}` },
    el("div", { class: "bp-topic-row" },
      el("span", { class: "bp-date" }, fmtDate(item.date)),
      el("div", { class: "bp-topic-main" },
        el("button", { type: "button", class: "bp-topic-title", "aria-expanded": String(open), onclick: toggle }, item.title),
        item.local_title ? el("span", { class: "bp-local-title" }, item.local_title) : "",
        el("span", { class: "muted small" }, `Keyword: ${item.target_keyword}`)),
      el("div", { class: "row-actions" }, ...[
        el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: toggle }, open ? "Hide" : "Details"),
        can("CAMPAIGNS_BLOGS_DELETE") ? el("button", { type: "button", class: "btn btn-ghost btn-sm icon-only danger", title: "Remove topic",
          "aria-label": `Remove ${item.title}`, onclick: () => removeTopic(item) }, "✕") : null,
      ].filter(Boolean))),
    open ? el("div", { class: "bp-topic-body" },
      item.angle ? el("p", { class: "small" }, el("strong", {}, "Angle: "), item.angle) : "",
      item.outline?.length ? el("div", { class: "small" }, el("strong", {}, "Questions it answers:"), el("ul", {}, ...item.outline.map((o) => el("li", {}, o)))) : "",
      item.cta ? el("p", { class: "small" }, el("strong", {}, "Closing line allowed: "), item.cta) : "",
      why ? el("p", { class: "small muted" }, el("strong", {}, "Built from: "), why) : "") : "");
}

async function removeTopic(item) {
  if (!await confirmDialog({ title: "Remove this topic?", message: `“${item.title}” will be removed from the plan and the skill file.`,
    confirmText: "Remove topic", danger: true })) return;
  try {
    await api(`/api/blog-plans/${bp.plan.id}/items/${item.id}`, "DELETE");
    bp.plan.items = bp.plan.items.filter((i) => i.id !== item.id);
    renderPlan();
    void showBlogPlanner();
  } catch (error) {
    show($("bp-msg"), error.message, true);
  }
}

// ---------------------------------------------------------------- the Claude skill file

async function fetchSkill(id) {
  const res = await fetch(`/api/blog-plans/${id}/skill`);
  if (!res.ok) throw new Error(`Couldn't build the skill file (HTTP ${res.status}).`);
  const name = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") || "")?.[1] || "blog-plan-SKILL.md";
  return { name, text: await res.text() };
}

function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = el("a", { href: url, download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

async function downloadSkill(id) {
  try {
    const { name, text } = await fetchSkill(id);
    saveBlob(new Blob([text], { type: "text/markdown;charset=utf-8" }), name);
  } catch (error) {
    show($("bp-msg"), error.message, true);
  }
}

/** The publishing-portal workbook with the calendar pre-filled; Claude completes it with the skill. */
async function downloadExcel(id) {
  try {
    const res = await fetch(`/api/blog-plans/${id}/excel`);
    if (!res.ok) throw new Error(`Couldn't build the Excel template (HTTP ${res.status}).`);
    const name = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") || "")?.[1] || "blogs.xlsx";
    saveBlob(await res.blob(), name);
  } catch (error) {
    show($("bp-msg"), error.message, true);
  }
}

async function copySkill() {
  if (!bp.plan) return;
  try {
    const { text } = await fetchSkill(bp.plan.id);
    await navigator.clipboard.writeText(text);
    $("bp-skill-copy").textContent = "Copied";
    setTimeout(() => { $("bp-skill-copy").textContent = "Copy skill"; }, 1500);
  } catch (error) {
    show($("bp-msg"), error.message || "Couldn't copy. Use Download instead.", true);
  }
}

// ---------------------------------------------------------------- saved plans

function renderHistory() {
  $("bp-count-plans").textContent = bp.history.length ? `(${bp.history.length})` : "";
  $("bp-history").replaceChildren(...(bp.history.length ? bp.history.map((h) => el("tr", {},
    el("td", {}, el("button", { type: "button", class: "linkish", onclick: () => loadPlan(h.id) }, monthName(h.month))),
    el("td", {}, h.place || "India"),
    el("td", {}, el("span", { class: "funnel-mini" },
      ...["TOFU", "MOFU", "BOFU"].map((f) => el("span", { class: `fm fg-${f.toLowerCase()}`, title: FUNNEL[f].label }, `${f} ${h.funnel?.[f] ?? 0}`)))),
    el("td", { class: "num" }, h.topics),
    el("td", {}, `${new Date(h.created_at).toLocaleDateString()}${h.created_by ? ` · ${h.created_by}` : ""}`),
    el("td", {}, el("div", { class: "row-actions" }, ...[
      el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => loadPlan(h.id) }, "Open"),
      el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => downloadSkill(h.id) }, "Skill .md"),
      el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => downloadExcel(h.id) }, "Excel"),
      can("CAMPAIGNS_BLOGS_DELETE") ? el("button", { type: "button", class: "btn btn-ghost btn-sm danger", onclick: () => deletePlan(h) }, "Delete") : null,
    ].filter(Boolean))))) : [el("tr", {}, el("td", { colspan: "6", class: "muted center empty-row" }, "No blog plans yet. Research and plan your first month above."))]));
}

async function loadPlan(id) {
  try {
    openPlan(await api(`/api/blog-plans/${id}`));
  } catch (error) {
    show($("bp-msg"), error.message, true);
  }
}

async function deletePlan(h) {
  if (!await confirmDialog({ title: `Delete the ${monthName(h.month)} plan?`,
    message: `${h.topics} topics and their research will be deleted. Their topics can then be planned again.`,
    confirmText: "Delete plan", danger: true })) return;
  try {
    await api(`/api/blog-plans/${h.id}`, "DELETE");
    if (bp.plan?.id === h.id) { bp.plan = null; $("bp-plan").hidden = true; }
    await showBlogPlanner();
  } catch (error) {
    show($("bp-msg"), error.message, true);
  }
}
