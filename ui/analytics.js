// Optimization > Analytics: connect the project's Google Analytics 4 property and show the reports that matter
// for SEO, blogs and AI visibility. Page titles, paths and sources come from Google: inserted as text only (el()).

import { $, el } from "./common.js";
import { api, can, currentProject, show } from "./auth.js";
import { confirmDialog } from "./dialog.js";

const ga = { account: null, properties: null, picking: false, days: 28, report: null, loading: false };

const RESULT = {
  connected: ["Google Analytics connected. Choose the property to report on.", false],
  cancelled: ["Google sign-in was cancelled.", true],
  failed: ["Google refused the sign-in. Try again, or check the OAuth client in Google Cloud Console.", true],
  expired: ["That sign-in link expired. Click Connect Google Analytics again.", true],
  "no-client": ["The Google sign-in isn't set up on the server (YOUTUBE_OAUTH_CLIENT_ID and _SECRET in .env).", true],
  "bad-redirect": ["YOUTUBE_OAUTH_REDIRECT_URL must be this app's /api/youtube/callback address (or a localhost address).", true],
  "port-busy": ["The sign-in callback port is in use by another app (e.g. the marketing app). Stop it and try again.", true],
};

const notice = (message, isError = false) => show($("ga-notice"), message, isError);
const connectUrl = () => `/api/analytics/connect?project=${encodeURIComponent(currentProject()?.id || "")}`;
const fmt = (n) => (typeof n === "number" ? n.toLocaleString("en-IN") : "0");
const pct = (n) => `${Math.round((n || 0) * 1000) / 10}%`;

export function initAnalytics() {
  for (const tab of document.querySelectorAll("#ga-periods [data-days]")) {
    tab.addEventListener("click", () => { ga.days = Number(tab.dataset.days); void loadReport(); });
  }
  $("ga-refresh").addEventListener("click", () => void loadReport(true));
}

function resultFromUrl() {
  const params = new URLSearchParams(location.search);
  const result = params.get("analytics");
  if (!result) return null;
  history.replaceState(null, "", `${location.pathname}${location.hash || "#analytics"}`);
  return RESULT[result] || null;
}

export async function showAnalytics() {
  const result = resultFromUrl();
  notice(result ? result[0] : "", result ? result[1] : false);
  ga.properties = null;
  ga.picking = false;
  ga.report = null;
  $("ga-report").replaceChildren();
  try {
    ga.account = await api("/api/analytics/account");
  } catch (err) {
    notice(`Couldn't load Google Analytics: ${err.message}`, true);
    return;
  }
  renderConnection();
  if (ga.account.connected && !ga.account.property_id) await loadProperties();
  if (ga.account.property_id) await loadReport();
}

// ---------------------------------------------------------------- connection

async function loadProperties() {
  try {
    ga.properties = (await api("/api/analytics/properties")).properties;
  } catch (err) {
    notice(err.message, true);
    ga.properties = [];
  }
  renderConnection();
}

async function chooseProperty(id) {
  try {
    ga.account = { ...ga.account, ...await api("/api/analytics/property", "PUT", { property_id: id }) };
    ga.properties = null;
    ga.picking = false;
    notice("");
    renderConnection();
    await loadReport(true);
  } catch (err) {
    notice(err.message, true);
  }
}

async function disconnect() {
  if (!await confirmDialog({ title: "Disconnect Google Analytics?", message: "Reports stop for this project until someone connects again.",
    confirmText: "Disconnect", danger: true })) return;
  try {
    await api("/api/analytics/account", "DELETE");
    await showAnalytics();
  } catch (err) {
    notice(err.message, true);
  }
}

function propertyPicker() {
  if (ga.properties === null) return el("p", { class: "muted small" }, "Loading the properties this Google account can read…");
  if (!ga.properties.length) {
    return el("p", { class: "muted small" }, "This Google account can't read any GA4 property. Connect with an account that has access in Google Analytics.");
  }
  const select = el("select", { id: "ga-property", class: "ga-select", "aria-label": "Google Analytics property" },
    ga.properties.map((p) => el("option", { value: p.id, selected: p.id === ga.account.property_id },
      `${p.name} (${p.id})${p.account ? ` · ${p.account}` : ""}`)));
  return el("div", { class: "ga-pick" }, select,
    el("button", { type: "button", class: "btn btn-primary btn-sm", onclick: () => chooseProperty(select.value) }, "Use this property"));
}

function renderConnection() {
  const a = ga.account;
  const box = $("ga-connection");
  const manage = can("USERS_PROJECTS_UPDATE");
  $("ga-refresh").parentElement.hidden = !(a.connected && a.property_id);
  if (!a.connected) {
    box.replaceChildren(
      el("h2", { class: "card-title" }, "Connect Google Analytics"),
      el("p", { class: "muted" }, "Sign in with a Google account that can view this project's GA4 property. Access is read-only."),
      !a.client_configured ? el("p", { class: "muted small" }, "Not available until the Google sign-in is set up on the server.")
        : manage ? el("a", { class: "btn btn-primary", href: connectUrl() }, "Connect Google Analytics")
          : el("p", { class: "muted small" }, "Not connected for this project. Ask an admin to connect it."));
    return;
  }
  const who = el("p", { class: "ga-who" },
    el("strong", {}, a.property_name ? `${a.property_name} (${a.property_id})` : "No property chosen yet"),
    el("span", { class: "muted small" }, ` · signed in as ${a.email || "a Google account"}`));
  const actions = manage ? el("div", { class: "row-actions" },
    a.property_id ? el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => { ga.picking = true; ga.properties = null; renderConnection(); void loadProperties(); } }, "Change property") : null,
    el("a", { class: "btn btn-ghost btn-sm", href: connectUrl() }, "Switch account"),
    el("button", { type: "button", class: "btn btn-ghost btn-sm danger", onclick: disconnect }, "Disconnect")) : null;
  const picking = manage && (!a.property_id || ga.picking);
  box.replaceChildren(el("div", { class: "ga-conn-row" }, who, actions), picking ? propertyPicker() : null);
}

// ---------------------------------------------------------------- report

async function loadReport(refresh = false) {
  for (const tab of document.querySelectorAll("#ga-periods [data-days]")) {
    tab.setAttribute("aria-selected", String(Number(tab.dataset.days) === ga.days));
  }
  if (!ga.account?.property_id) return;
  if (ga.loading) { ga.again = true; return; } // a period picked mid-load is read as soon as this one finishes
  ga.loading = true;
  ga.again = false;
  const days = ga.days;
  $("ga-report").replaceChildren(el("section", { class: "card" }, el("p", { class: "muted" }, "Reading Google Analytics…")));
  try {
    const report = await api(`/api/analytics/report?days=${days}${refresh ? "&refresh=true" : ""}`);
    if (days === ga.days) { ga.report = report; renderReport(); }
  } catch (err) {
    $("ga-report").replaceChildren();
    notice(err.message, true);
  } finally {
    ga.loading = false;
    if (ga.again || days !== ga.days) void loadReport();
  }
}

function change(now, before) {
  if (!before) return null;
  const diff = Math.round(((now - before) / before) * 100);
  return el("span", { class: `ga-change ${diff >= 0 ? "up" : "down"}` }, `${diff >= 0 ? "+" : ""}${diff}%`);
}

function tile(labelText, key, format = fmt) {
  const { now = {}, before = {} } = ga.report.totals || {};
  return el("div", { class: "stat ga-stat" },
    el("span", { class: "stat-n" }, format(now[key] || 0)),
    el("span", { class: "stat-l" }, labelText, " ", change(now[key] || 0, before[key] || 0)));
}

function table(title, sub, rows, cols, empty) {
  return el("section", { class: "card ga-card" },
    el("h2", { class: "card-title" }, title),
    sub ? el("p", { class: "muted small card-sub" }, sub) : null,
    rows.length ? el("div", { class: "table-wrap" }, el("table", { class: "ex-table ga-table" },
      el("thead", {}, el("tr", {}, cols.map((c) => el("th", { scope: "col", class: c.num ? "num" : null }, c.label)))),
      el("tbody", {}, rows.map((r) => el("tr", {}, cols.map((c) => c.num
        ? el("td", { class: "num" }, fmt(r[c.key]))
        : el("td", { class: "ga-text" }, c.render ? c.render(r) : r[c.key] || "(not set)")))))))
      : el("p", { class: "muted ex-history-empty" }, empty));
}

const pageCell = (r) => el("span", { class: "ga-page" },
  el("span", { class: "ga-page-title" }, r.pageTitle && r.pageTitle !== "(not set)" ? r.pageTitle : r.pagePath),
  el("span", { class: "muted small" }, r.pagePath));

function renderReport() {
  const r = ga.report;
  const pageCols = [{ label: "Page", render: pageCell }, { label: "Views", key: "screenPageViews", num: true },
    { label: "Visitors", key: "activeUsers", num: true }, { label: "Key events", key: "keyEvents", num: true }];
  const when = r.fetched_at ? new Date(r.fetched_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "";
  $("ga-report").replaceChildren(
    el("section", { class: "card" },
      el("h2", { class: "card-title" }, `Last ${r.days} days`),
      el("p", { class: "muted small card-sub" }, `Compared with the ${r.days} days before. Up to yesterday. Read ${when}.`),
      el("div", { class: "stat-row" }, tile("Visitors", "activeUsers"), tile("Sessions", "sessions"),
        tile("Page views", "screenPageViews"), tile("Key events", "keyEvents"), tile("Engagement rate", "engagementRate", pct))),
    table("Visits from AI assistants", "ChatGPT, Perplexity, Gemini, Copilot, Claude and other answer engines that sent people to the site.",
      r.ai || [], [{ label: "Source", key: "sessionSource" }, { label: "Sessions", key: "sessions", num: true },
        { label: "Key events", key: "keyEvents", num: true }], "No visits from AI assistants in this period."),
    table("Blog posts", "Pages with “blog” in the address.", r.blogs || [], pageCols, "No blog page views in this period."),
    table("Top pages", null, r.pages || [], pageCols, "No page views in this period."),
    table("Where visitors came from", "google / organic is search traffic.", r.sources || [],
      [{ label: "Source / medium", key: "sessionSourceMedium" }, { label: "Sessions", key: "sessions", num: true },
        { label: "Visitors", key: "activeUsers", num: true }, { label: "Key events", key: "keyEvents", num: true }], "No sessions in this period."),
    table("Key events", "The actions marked as key events in Google Analytics (form sent, call click, booking…).", r.key_events || [],
      [{ label: "Event", key: "eventName" }, { label: "Count", key: "keyEvents", num: true }],
      "No key events recorded. Mark the consultation form and call clicks as key events in Google Analytics to count enquiries."));
}
