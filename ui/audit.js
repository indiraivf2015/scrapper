// Optimization > Site audit and Schema & llms.txt.
// Audit results contain text from the audited website: inserted with textContent only (el()).

import { $, describeError, download, el, link, pkey, runJob } from "./common.js";
import { confirmDialog } from "./dialog.js";
import { can, projectHints } from "./auth.js";

const AREAS = { seo: "SEO", geo: "GEO · AI search", aeo: "AEO · Answer engines" };
const STATUS = { fail: "Fix", warn: "Improve", pass: "Passed", na: "Not checked" };
const ROLE = { search: "AI search / answers", agent: "Browses for a user", training: "Model training" };
const st = { audit: null, tab: "issues", area: "all", history: [] };

async function api(url, method = "GET", body) {
  const res = await fetch(url, { method, headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined });
  const data = res.status === 204 ? {} : await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(describeError(data.detail) || `HTTP ${res.status}`);
  return data;
}

const band = (score) => (score == null ? "na" : score >= 80 ? "good" : score >= 50 ? "ok" : "poor");
const when = (ts) => new Date(ts * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

function notice(message, isError = true) {
  const box = $("audit-notice");
  box.hidden = !message;
  box.textContent = message || "";
  box.classList.toggle("error", isError);
}

async function copy(text, button) {
  try {
    await navigator.clipboard.writeText(text);
    const label = button.textContent;
    button.textContent = "Copied";
    setTimeout(() => { button.textContent = label; }, 1500);
  } catch { /* clipboard blocked: the text is still selectable */ }
}

// ---------------------------------------------------------------- run + history

async function runAudit(event) {
  event.preventDefault();
  const url = $("audit-url").value.trim();
  if (!url) return notice("Enter a website address.");
  notice("");
  $("audit-run").disabled = true;
  $("audit-progress").hidden = false;
  $("audit-elapsed").textContent = "";
  st.ctrl = new AbortController();
  try {
    const audit = await runJob("/api/audit", { url, max_pages: Number($("audit-pages").value) }, {
      signal: st.ctrl.signal, onTick: (s) => { $("audit-elapsed").textContent = `(${s}s so far)`; } });
    try { localStorage.setItem(pkey("seo-connect:audit-url"), url); } catch { /* storage blocked */ }
    showResult(audit);
    loadHistory();
  } catch (error) {
    notice(error.name === "AbortError" ? "Audit cancelled. Nothing was saved." : error.message, error.name !== "AbortError");
  } finally {
    st.ctrl = null;
    $("audit-run").disabled = false;
    $("audit-progress").hidden = true;
  }
}

async function loadHistory() {
  try {
    st.history = (await api("/api/audits")).items;
  } catch { st.history = []; }
  $("audit-count").textContent = st.history.length ? `(${st.history.length})` : "";
  $("audit-history-empty").hidden = st.history.length > 0;
  $("audit-history-table").hidden = !st.history.length;
  $("audit-history").replaceChildren(...st.history.map((a) => el("tr", {},
    el("td", { class: "kw-cell" }, el("a", { href: "#audit", onclick: (e) => { e.preventDefault(); openAudit(a.id); } }, a.site.replace(/^https?:\/\//, ""))),
    ...["seo", "geo", "aeo"].map((k) => el("td", { class: "num" }, el("span", { class: `score-pill ${band(a.scores[k])}`,
      title: k === "aeo" && a.scores.aeo == null ? "Audited before AEO existed: run the audit again" : "" }, a.scores[k] ?? "–"))),
    el("td", {}, `${a.pages_crawled} pages`),
    el("td", { class: "muted" }, when(a.audited_at)),
    el("td", {}, el("div", { class: "row-actions" },
      el("button", { class: "btn btn-ghost btn-sm", type: "button", onclick: () => openAudit(a.id) }, "Open"),
      can("OPTIMIZATION_AUDIT_DELETE") ? el("button", { class: "btn btn-ghost btn-sm danger", type: "button", onclick: () => removeAudit(a) }, "Delete") : null)))));
}

async function openAudit(id) {
  try {
    showResult(await api(`/api/audits/${id}`));
    window.scrollTo({ top: 0, behavior: "smooth" });
  } catch (error) { notice(error.message); }
}

async function removeAudit(a) {
  if (!await confirmDialog({ title: "Delete this audit?", message: `The audit of ${a.site.replace(/^https?:\/\//, "")} will be removed for everyone in this project.`,
    confirmText: "Delete audit", danger: true })) return;
  try {
    await api(`/api/audits/${a.id}`, "DELETE");
    if (st.audit?.id === a.id) { st.audit = null; $("audit-result").hidden = true; }
    loadHistory();
  } catch (error) { notice(error.message); }
}

// ---------------------------------------------------------------- results

const AREA_SUB = { seo: "Google and Bing", geo: "ChatGPT, Claude, Perplexity, AI Overviews", aeo: "Featured snippets, People Also Ask, voice" };
const AREA_SHORT = { seo: "SEO", geo: "GEO", aeo: "AEO" };
const SVG = "http://www.w3.org/2000/svg";
const grade = (s) => (s == null ? "Not scored" : s >= 90 ? "Excellent" : s >= 80 ? "Good" : s >= 50 ? "Needs work" : "Poor");

function svg(tag, attrs) {
  const node = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, String(v));
  return node;
}

/** Small score ring: the arc is the score, the number sits inside. */
function ring(score) {
  const r = 22, c = 2 * Math.PI * r, filled = ((score || 0) / 100) * c;
  const box = svg("svg", { viewBox: "0 0 56 56", class: "ring-svg", "aria-hidden": "true" });
  box.append(svg("circle", { cx: 28, cy: 28, r, class: "ring-track" }),
    svg("circle", { cx: 28, cy: 28, r, class: "ring-arc", "stroke-dasharray": `${filled.toFixed(1)} ${c.toFixed(1)}`,
      transform: "rotate(-90 28 28)" }));
  return el("span", { class: "ring" }, box, el("span", { class: "ring-num" }, score ?? "–"));
}

function scoreItem(key, s) {
  const active = st.area === key;
  const chips = [];
  if (s.failed) chips.push(el("span", { class: "chip-s fail" }, `${s.failed} to fix`));
  if (s.warnings) chips.push(el("span", { class: "chip-s warn" }, `${s.warnings} to improve`));
  if (!s.failed && !s.warnings) chips.push(el("span", { class: "chip-s pass" }, "All checks passed"));
  return el("button", {
    type: "button", class: `score-item ${band(s.score)}${active ? " is-active" : ""}`, "aria-pressed": String(active),
    "aria-label": `${AREAS[key]}: ${s.score ?? "not scored"} out of 100, ${grade(s.score)}. Show these issues.`,
    onclick: () => {
      st.area = active ? "all" : key;
      st.tab = "issues";
      showResult(st.audit);
      $("audit-panel").scrollIntoView({ behavior: "smooth", block: "start" });
    },
  },
  ring(s.score),
  el("span", { class: "score-text" },
    el("span", { class: "score-name" }, AREA_SHORT[key], el("span", { class: "score-grade" }, grade(s.score))),
    el("span", { class: "score-sub" }, AREA_SUB[key]),
    el("span", { class: "score-chips" }, ...chips, el("span", { class: "score-passed" }, `${s.passed} passed`))));
}

function showResult(audit) {
  st.audit = audit;
  $("audit-result").hidden = false;
  const box = $("audit-scores");
  box.className = "card score-panel";
  box.replaceChildren(
    el("div", { class: "score-head" },
      el("h2", {}, "Audit scores"),
      el("p", { class: "muted" }, link(audit.site, audit.site.replace(/^https?:\/\//, "")),
        ` · ${audit.pages_crawled} pages · ${when(audit.audited_at)}`, audit.by ? ` · ${audit.by}` : "")),
    el("div", { class: "score-row" }, ...Object.keys(AREAS).map((key) => scoreItem(key, audit.scores[key]))));
  renderTab();
}

function renderFilter() {
  const box = $("audit-filter");
  box.hidden = st.tab !== "issues";
  box.replaceChildren(...[["all", "All"], ["seo", "SEO"], ["geo", "GEO"], ["aeo", "AEO"]].map(([key, label]) =>
    el("button", { type: "button", role: "radio", "aria-checked": String(st.area === key),
      onclick: () => { st.area = key; renderTab(); } }, label)));
}

function renderTab() {
  for (const t of document.querySelectorAll("#audit-tabs .tab")) t.setAttribute("aria-selected", String(t.dataset.tab === st.tab));
  renderFilter();
  const panel = $("audit-panel");
  const a = st.audit;
  const view = { issues, bots, pages, fixes }[st.tab] || issues;
  panel.replaceChildren(...view(a).filter(Boolean));
}

function checkRow(c) {
  return el("li", { class: `check-row s-${c.status}` },
    el("span", { class: `check-badge s-${c.status}` }, STATUS[c.status]),
    el("div", { class: "check-body" },
      el("div", { class: "check-head" }, el("b", {}, c.title), el("span", { class: "check-area" }, AREAS[c.area])),
      el("p", { class: "check-detail" }, c.detail),
      c.status !== "pass" && c.fix ? el("p", { class: "check-fix" }, el("span", {}, "How to fix: "), c.fix) : null,
      c.urls.length ? el("details", { class: "check-urls" },
        el("summary", {}, `${c.affected} affected page${c.affected === 1 ? "" : "s"}`),
        el("ul", {}, ...c.urls.map((u) => el("li", {}, u.startsWith("http") ? link(u, u) : u)))) : null));
}

function issues(a) {
  const mine = a.checks.filter((c) => st.area === "all" || c.area === st.area);
  const open = mine.filter((c) => c.status === "fail" || c.status === "warn");
  const done = mine.filter((c) => c.status === "pass" || c.status === "na");
  return [
    open.length ? el("ul", { class: "check-list" }, ...open.map(checkRow))
      : el("p", { class: "none" }, "Nothing to fix here."),
    done.length ? el("details", { class: "passed-block" }, el("summary", {}, `Passed or not checked (${done.length})`),
      el("ul", { class: "check-list" }, ...done.map(checkRow))) : null,
  ];
}

function bots(a) {
  return [
    el("p", { class: "muted small panel-note" }, "From robots.txt. Blocking search and agent crawlers keeps the site out of AI answers; blocking training crawlers only opts out of model training."),
    el("div", { class: "table-wrap" }, el("table", { class: "data-table" },
      el("thead", {}, el("tr", {}, el("th", {}, "Crawler"), el("th", {}, "Company"), el("th", {}, "What it does"), el("th", {}, "Access"))),
      el("tbody", {}, ...a.bots.map((b) => el("tr", {},
        el("td", {}, el("code", {}, b.agent)), el("td", {}, b.owner), el("td", {}, `${ROLE[b.role]} · ${b.label}`),
        el("td", {}, el("span", { class: `pill ${b.allowed ? "pill-green" : "pill-red"}` }, b.allowed ? "Allowed" : "Blocked"))))))),
  ];
}

function pages(a) {
  return [el("div", { class: "table-wrap" }, el("table", { class: "data-table" },
    el("thead", {}, el("tr", {}, el("th", {}, "Page"), el("th", {}, "Status"), el("th", { class: "num" }, "Words"),
      el("th", {}, "Structured data"), el("th", { class: "num" }, "Response"))),
    el("tbody", {}, ...a.pages.map((p) => el("tr", {},
      el("td", { class: "page-cell" }, link(p.url, p.title || p.url), el("span", { class: "muted small block" }, p.url.replace(a.site, "") || "/")),
      el("td", {}, el("span", { class: `pill ${p.status === 200 ? "pill-green" : "pill-red"}` }, p.status || p.error || "error")),
      el("td", { class: "num" }, p.words ?? ""),
      el("td", { class: "muted small" }, (p.schema || []).join(", ") || "none"),
      el("td", { class: "num muted" }, p.seconds != null ? `${p.seconds}s` : "")))))) ];
}

function codeBlock(title, hint, text, filename) {
  const copyBtn = el("button", { class: "btn btn-primary btn-sm", type: "button" }, "Copy");
  copyBtn.addEventListener("click", () => copy(text, copyBtn));
  return el("section", { class: "fix-block" },
    el("div", { class: "schema-out-head" }, el("h3", {}, title),
      el("div", { class: "ex-actions" }, copyBtn,
        filename ? el("button", { class: "btn btn-ghost btn-sm", type: "button",
          onclick: () => download(filename, "text/plain;charset=utf-8", text) }, "Download") : null)),
    el("p", { class: "muted small" }, hint),
    el("pre", { class: "code-block" }, text));
}

function fixes(a) {
  return [
    codeBlock("llms.txt", "Upload to the site root as /llms.txt. Edit the summary line to describe the clinic in one sentence.", a.llms_txt, "llms.txt"),
    codeBlock("robots.txt: allow AI search and agents", "Add these lines to /robots.txt (keep your existing rules).", a.robots_snippet, null),
    el("p", { class: "fix-next" }, "Structured data for clinics, doctors and FAQs: ",
      el("a", { href: "#schema" }, "open the schema generator"), " (it can fill in details found by this audit)."),
  ];
}

export function initAudit() {
  $("audit-form").addEventListener("submit", runAudit);
  $("audit-cancel").addEventListener("click", () => st.ctrl?.abort());
  for (const t of document.querySelectorAll("#audit-tabs .tab")) {
    t.addEventListener("click", () => { st.tab = t.dataset.tab; renderTab(); });
  }
  try { $("audit-url").value = localStorage.getItem(pkey("seo-connect:audit-url")) || ""; } catch { /* storage blocked */ }
  initSchema();
}

export function showAudit() { loadHistory(); }

// ---------------------------------------------------------------- schema generator + llms.txt

// [key, label, example, options]. options: wide (full row), multi (one per line), kind (url | number | phone).
const title = (s) => s.replace(/\b\w/g, (c) => c.toUpperCase());
const faqExample = () => {
  const h = projectHints();
  return h.kwList.length
    ? { q: `How long does recovery after ${h.kw} treatment take?`, a: `It depends on the procedure and your health; your ${h.specialist} will explain what to expect for you.` }
    : { q: "What happens at the first consultation?", a: "A short, factual answer patients can understand, the same text that's on the page." };
};
const forms = (h = projectHints()) => ({
  clinic: [
    ["Basics", [
      ["name", "Clinic name", `${h.brand}, Jaipur`, { wide: true }],
      ["url", "Page URL", `${h.site}/jaipur`, { kind: "url" }],
      ["telephone", "Phone", "+91 98765 43210", { kind: "phone" }],
      ["logo", "Logo URL", `${h.site}/logo.png`, { kind: "url", wide: true }],
    ]],
    ["Address and map", [
      ["streetAddress", "Street address", "2nd floor, Tonk Road", { wide: true }],
      ["addressLocality", "City", "Jaipur"], ["addressRegion", "State", "Rajasthan"],
      ["postalCode", "PIN code", "302015"], ["latitude", "Latitude", "26.9124", { kind: "number" }],
      ["longitude", "Longitude", "75.7873", { kind: "number" }],
    ]],
    ["Hours and services", [
      ["openingHours", "Opening hours", "Mo-Sa 09:00-18:00", { multi: true, hint: "one per line" }],
      ["services", "Services", (h.kwList.length ? h.kwList.map((k) => (k.length <= 4 ? k.toUpperCase() : title(k))) : ["Consultation", "Diagnostics"]).join("\n"),
        { multi: true, hint: "one per line" }],
    ]],
    ["Booking and profiles", [
      ["bookingUrl", "Booking page URL", `${h.site}/book-appointment`, { kind: "url", wide: true }],
      ["sameAs", "Official profiles", `https://www.youtube.com/@${h.handle}`, { multi: true, wide: true, hint: "one link per line" }],
    ]],
  ],
  doctor: [
    ["Doctor", [
      ["name", "Full name", "Dr. Asha Rao", { wide: true }],
      ["qualifications", "Qualifications", "MBBS, MS"], ["specialty", "Specialty", title(h.specialty)],
      ["url", "Profile page URL", `${h.site}/doctors/asha-rao`, { kind: "url", wide: true }],
      ["image", "Photo URL", `${h.site}/doctors/asha-rao.jpg`, { kind: "url", wide: true }],
    ]],
    ["Works at", [
      ["clinic", "Clinic name", `${h.brand}, Jaipur`],
      ["clinicUrl", "Clinic page URL", `${h.site}/jaipur`, { kind: "url" }],
      ["sameAs", "Profiles", "https://www.linkedin.com/in/…", { multi: true, wide: true, hint: "one link per line" }],
    ]],
  ],
});
const NEEDED = {
  clinic: { required: ["name", "url", "telephone", "streetAddress", "addressLocality"],
            recommended: ["postalCode", "latitude", "longitude", "openingHours", "bookingUrl", "logo", "sameAs"] },
  doctor: { required: ["name", "url", "specialty"], recommended: ["qualifications", "image", "clinic"] },
};
const LABELS = Object.fromEntries(Object.entries(forms({ brand: "", site: "", kwList: [], specialty: "", handle: "" })).map(([kind, groups]) =>
  [kind, Object.fromEntries(groups.flatMap(([, fields]) => fields.map(([k, l]) => [k, l])))]));
const sch = { kind: "clinic", values: {}, faq: [{ q: "", a: "" }], prefill: null, audit: null, llms: {} };
const lines = (v) => (v || "").split(/\n+/).map((s) => s.trim()).filter(Boolean);
const clean = (o) => {
  for (const k of Object.keys(o)) {
    const v = o[k];
    if (v == null || v === "" || (Array.isArray(v) && !v.length)) delete o[k];
    else if (typeof v === "object" && !Array.isArray(v)) { clean(v); if (Object.keys(v).length <= 1 && v["@type"]) delete o[k]; }
  }
  return o;
};

function fieldError(kind, value) {
  if (!value) return "";
  if (kind === "url") return lines(value).every((u) => /^https:\/\/[^\s/]+\.[^\s]+/.test(u)) ? "" : "Use a full link starting with https://";
  if (kind === "number") return Number.isFinite(Number(value)) ? "" : "Numbers only, e.g. 26.9124";
  if (kind === "phone") return /^[+\d][\d\s()-]{6,}$/.test(value) ? "" : "Digits, spaces and + only";
  return "";
}

function save() {
  try { localStorage.setItem(pkey("seo-connect:schema"), JSON.stringify({ values: sch.values, faq: sch.faq, llms: sch.llms })); } catch { /* ignore */ }
}

function status(missing, extra, okText) {
  const box = $("schema-status");
  box.replaceChildren(...[missing.length // replaceChildren would print "null" for the empty optional line
    ? el("div", { class: "schema-state warn" }, el("b", {}, "Missing: "), missing.join(", "))
    : el("div", { class: "schema-state ok" }, el("b", {}, okText)),
  extra.length ? el("p", { class: "muted small" }, "Also recommended: ", extra.join(", ")) : null].filter(Boolean));
}

function buildSchema() {
  if (sch.kind === "llms") return buildLlms();
  const v = sch.values[sch.kind] || {};
  let data;
  if (sch.kind === "clinic") {
    data = { "@context": "https://schema.org", "@type": "MedicalClinic", name: v.name, url: v.url, logo: v.logo,
      telephone: v.telephone,
      address: { "@type": "PostalAddress", streetAddress: v.streetAddress, addressLocality: v.addressLocality,
        addressRegion: v.addressRegion, postalCode: v.postalCode, addressCountry: "IN" },
      geo: v.latitude && v.longitude ? { "@type": "GeoCoordinates", latitude: Number(v.latitude), longitude: Number(v.longitude) } : null,
      openingHours: lines(v.openingHours),
      availableService: lines(v.services).map((s) => ({ "@type": "MedicalProcedure", name: s })),
      potentialAction: v.bookingUrl ? { "@type": "ReserveAction", target: { "@type": "EntryPoint", urlTemplate: v.bookingUrl } } : null,
      sameAs: lines(v.sameAs) };
  } else if (sch.kind === "doctor") {
    data = { "@context": "https://schema.org", "@type": "Physician", name: v.name, url: v.url, image: v.image,
      honorificSuffix: v.qualifications, medicalSpecialty: v.specialty,
      memberOf: v.clinic ? { "@type": "MedicalClinic", name: v.clinic, url: v.clinicUrl } : null, sameAs: lines(v.sameAs) };
  } else {
    data = { "@context": "https://schema.org", "@type": "FAQPage",
      mainEntity: sch.faq.filter((f) => f.q.trim() && f.a.trim()).map((f) => ({ "@type": "Question", name: f.q.trim(),
        acceptedAnswer: { "@type": "Answer", text: f.a.trim() } })) };
  }
  for (const k of ["geo", "potentialAction", "memberOf"]) if (data[k] === null) delete data[k];
  const json = JSON.stringify(clean(data), null, 2).replace(/</g, "\\u003c"); // never closes the script tag early
  $("schema-code").textContent = `<script type="application/ld+json">\n${json}\n</script>`;
  $("schema-out-title").textContent = { clinic: "Clinic JSON-LD", doctor: "Doctor JSON-LD", faq: "FAQ JSON-LD" }[sch.kind];
  $("schema-hint").textContent = "Paste into the page's <head>, then check it with Test in Google.";
  $("schema-extra").replaceChildren();
  if (sch.kind === "faq") {
    const done = sch.faq.filter((f) => f.q.trim() && f.a.trim()).length;
    status(done ? [] : ["at least one question with its answer"], [], `Ready to publish · ${done} question${done === 1 ? "" : "s"}`);
  } else {
    const need = NEEDED[sch.kind];
    const label = (k) => LABELS[sch.kind][k];
    const bad = Object.entries(sch.errors || {}).filter(([, e]) => e).map(([k]) => `${label(k)} (check format)`);
    status([...need.required.filter((k) => !(v[k] || "").trim()).map(label), ...bad],
      need.recommended.filter((k) => !(v[k] || "").trim()).map(label), "Ready to publish");
  }
  save();
}

function fieldControl(key, label, example, opt, v) {
  const id = `sf-${sch.kind}-${key}`;
  const err = el("span", { class: "field-error", id: `${id}-err` });
  const attrs = { id, placeholder: `e.g. ${example.split("\n")[0]}${example.includes("\n") ? " …" : ""}`,
    "aria-describedby": `${id}-err`, autocomplete: "off" };
  const control = opt.multi
    ? el("textarea", { ...attrs, rows: key === "services" || key === "openingHours" ? 4 : 3 }, v[key] || "")
    : el("input", { ...attrs, type: opt.kind === "url" ? "url" : "text", inputmode: opt.kind === "number" ? "decimal" : opt.kind === "phone" ? "tel" : null, value: v[key] || "" });
  const check = () => {
    const message = fieldError(opt.kind, control.value.trim());
    err.textContent = message;
    control.setAttribute("aria-invalid", String(Boolean(message)));
    (sch.errors ||= {})[key] = message;
  };
  control.addEventListener("input", () => { v[key] = control.value; if (err.textContent) check(); buildSchema(); });
  control.addEventListener("blur", () => { check(); buildSchema(); });
  if (v[key]) check();
  const required = NEEDED[sch.kind]?.required.includes(key);
  return el("label", { class: `sf-field${opt.wide ? " wide" : ""}`, for: id },
    el("span", { class: "sf-label" }, label, required ? el("span", { class: "req", "aria-label": "required" }, " *") : null,
      opt.hint ? el("span", { class: "hint" }, ` ${opt.hint}`) : null),
    control, err);
}

/** Hide a control but keep its space, so switching tabs never moves the layout. */
function setGone(node, gone) {
  node.hidden = false;
  node.classList.toggle("is-invisible", gone);
  node.toggleAttribute("aria-hidden", gone);
  node.tabIndex = gone ? -1 : 0;
}

function renderSchemaForm() {
  for (const t of document.querySelectorAll("#schema-tabs .tab")) t.setAttribute("aria-selected", String(t.dataset.kind === sch.kind));
  if (sch.prefill) setGone($("schema-prefill"), !["clinic", "doctor"].includes(sch.kind));
  setGone($("schema-reset"), sch.kind === "llms");
  setGone($("schema-test"), sch.kind === "llms");
  $("schema-download").textContent = "Download";
  sch.errors = {};
  const form = $("schema-form");
  if (sch.kind === "llms") return renderLlms(form);
  if (sch.kind === "faq") {
    form.replaceChildren(
      el("div", { class: "sf-intro" }, el("h2", { class: "card-title" }, "Questions and answers"),
        el("p", { class: "muted small" }, "Use real patient questions. Answer directly in 2–3 sentences; the same text must appear on the page.")),
      ...sch.faq.map((f, i) => el("div", { class: "faq-card" },
        el("div", { class: "faq-card-head" }, el("span", { class: "faq-num" }, i + 1),
          sch.faq.length > 1 ? el("button", { type: "button", class: "icon-btn", "aria-label": `Remove question ${i + 1}`, title: "Remove",
            onclick: () => { sch.faq.splice(i, 1); renderSchemaForm(); } }, "✕") : null),
        el("label", { class: "sf-field wide" }, el("span", { class: "sf-label" }, "Question"),
          el("input", { type: "text", maxlength: "200", value: f.q, placeholder: `e.g. ${faqExample().q}`,
            oninput: (e) => { f.q = e.target.value; buildSchema(); } })),
        el("label", { class: "sf-field wide" }, el("span", { class: "sf-label" }, "Answer"),
          el("textarea", { rows: "3", maxlength: "1000", placeholder: `e.g. ${faqExample().a}`,
            oninput: (e) => { f.a = e.target.value; buildSchema(); } }, f.a)))),
      el("button", { type: "button", class: "btn btn-ghost add-q", onclick: () => { sch.faq.push({ q: "", a: "" }); renderSchemaForm(); } }, "+ Add question"));
  } else {
    const v = (sch.values[sch.kind] ||= {});
    form.replaceChildren(...forms()[sch.kind].map(([title, fields]) => el("fieldset", { class: "sf-group" },
      el("legend", {}, title),
      el("div", { class: "sf-grid" }, ...fields.map(([key, label, example, opt = {}]) => fieldControl(key, label, example, opt, v))))),
      el("p", { class: "muted small" }, el("span", { class: "req" }, "*"), " required for a valid result"));
  }
  buildSchema();
}

// ---------------------------------------------------------------- llms.txt tab

function renderLlms(form) {
  const a = sch.audit;
  $("schema-out-title").textContent = "llms.txt";
  if (!a) {
    form.replaceChildren(el("div", { class: "empty" }, el("h2", {}, "Run a site audit first"),
      el("p", {}, "The llms.txt draft is built from the pages the audit finds."),
      el("p", {}, el("a", { class: "btn btn-primary btn-sm", href: "#audit" }, "Open Site audit"))));
    $("schema-code").textContent = "";
    $("schema-hint").textContent = "";
    $("schema-status").replaceChildren();
    $("schema-extra").replaceChildren();
    return;
  }
  const key = a.site;
  const box = el("textarea", { class: "llms-editor", rows: "18", spellcheck: "false", "aria-label": "llms.txt" }, sch.llms[key] ?? a.llms_txt);
  box.addEventListener("input", () => { sch.llms[key] = box.value; buildLlms(); });
  form.replaceChildren(
    el("div", { class: "sf-intro" }, el("h2", { class: "card-title" }, "Edit the draft"),
      el("p", { class: "muted small" }, "From the audit of ", link(a.site, a.site.replace(/^https?:\/\//, "")),
        ". Rewrite the summary line (after >) in one plain sentence about the clinic, and remove pages you don't want AI tools to start from.")),
    box,
    el("div", { class: "ex-actions" }, el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => {
      delete sch.llms[key]; renderSchemaForm(); } }, "Reset to the audit draft")));
  buildLlms();
}

function buildLlms() {
  const a = sch.audit;
  if (!a) return;
  const text = sch.llms[a.site] ?? a.llms_txt;
  $("schema-code").textContent = text;
  $("schema-hint").textContent = `Upload as ${a.site.replace(/\/$/, "")}/llms.txt (plain text, in the site root).`;
  const links = (text.match(/^- \[/gm) || []).length;
  const hasSummary = /^>\s*\S/m.test(text);
  status([!/^#\s*\S/m.test(text) ? "a # title line" : null, !hasSummary ? "a > summary line" : null, !links ? "at least one page link" : null].filter(Boolean),
    [], `Ready to publish · ${links} page${links === 1 ? "" : "s"} listed`);
  const robotsCopy = el("button", { type: "button", class: "btn btn-ghost btn-sm" }, "Copy");
  robotsCopy.addEventListener("click", () => copy(a.robots_snippet, robotsCopy));
  $("schema-extra").replaceChildren(el("div", { class: "schema-sub" },
    el("div", { class: "schema-out-head" }, el("h3", {}, "robots.txt: let AI search and agents in"), robotsCopy),
    el("p", { class: "muted small" }, "Add these lines to /robots.txt, keeping your existing rules."),
    el("pre", { class: "code-block" }, a.robots_snippet)));
  save();
}

// ---------------------------------------------------------------- prefill, actions, init

async function loadPrefill() {
  try {
    const items = (await api("/api/audits")).items;
    if (items.length) {
      sch.audit = await api(`/api/audits/${items[0].id}`);
      sch.prefill = sch.audit.prefill;
      $("schema-prefill").textContent = `Fill from audit of ${items[0].site.replace(/^https?:\/\//, "").replace(/\/$/, "")}`;
    }
  } catch { sch.prefill = null; }
  renderSchemaForm();
}

function applyPrefill() {
  const p = sch.prefill;
  if (!p) return;
  const v = (sch.values[sch.kind] ||= {});
  const set = (k, val) => { if (val && !(v[k] || "").trim()) v[k] = val; };
  if (sch.kind === "clinic") {
    set("name", p.name); set("url", p.url); set("logo", p.logo); set("telephone", p.telephone);
    set("sameAs", (p.sameAs || []).join("\n"));
  } else {
    set("clinic", p.name); set("clinicUrl", p.url);
  }
  renderSchemaForm();
  const notice = $("schema-notice");
  notice.hidden = false;
  notice.classList.remove("error");
  notice.textContent = "Filled the empty fields from the audit. Check them before publishing.";
  setTimeout(() => { notice.hidden = true; }, 5000);
}

function initSchema() {
  try {
    const saved = JSON.parse(localStorage.getItem(pkey("seo-connect:schema")) || "null");
    if (saved) { sch.values = saved.values || {}; sch.faq = saved.faq?.length ? saved.faq : sch.faq; sch.llms = saved.llms || {}; }
  } catch { /* storage blocked */ }
  for (const t of document.querySelectorAll("#schema-tabs .tab")) {
    t.addEventListener("click", () => { sch.kind = t.dataset.kind; renderSchemaForm(); });
  }
  $("schema-copy").addEventListener("click", (e) => copy($("schema-code").textContent, e.currentTarget));
  $("schema-download").addEventListener("click", () => {
    const llms = sch.kind === "llms";
    download(llms ? "llms.txt" : `${sch.kind}-schema.html`, "text/plain;charset=utf-8", $("schema-code").textContent);
  });
  $("schema-prefill").addEventListener("click", applyPrefill);
  $("schema-reset").addEventListener("click", async () => {
    if (!await confirmDialog({ title: "Clear this form?", message: "Everything typed on this tab will be removed.", confirmText: "Clear form", danger: true })) return;
    if (sch.kind === "faq") sch.faq = [{ q: "", a: "" }]; else sch.values[sch.kind] = {};
    renderSchemaForm();
  });
}

export function showSchema() { renderSchemaForm(); loadPrefill(); }
