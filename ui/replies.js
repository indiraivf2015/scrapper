// Indira campaigns > Reply queue (ORM): draft -> approve -> post via API, or copy & post by hand.
// Every value shown here is scraped or user/model text: inserted with textContent only (el()).

import { $, describeError, dot, el, label, link } from "./common.js";
import { confirmDialog, promptDialog } from "./dialog.js";
import { can, currentProject, currentUser } from "./auth.js";

const REVIEWER_KEY = "seo-connect:reviewer";
const STATUS_LABEL = { draft: "Draft", approved: "Ready to post", posting: "Posting…", posted: "Posted", failed: "Post failed" };
const MAX_CHARS = 3000;
const st = { data: null, filter: "open", busy: new Set() };

export function initReplies() {
  $("rq-refresh").addEventListener("click", load);
  $("rq-setup-toggle").addEventListener("click", () => toggleSetup());
  const reviewer = $("rq-reviewer");
  try { reviewer.value = localStorage.getItem(REVIEWER_KEY) || ""; } catch { /* storage blocked */ }
  reviewer.addEventListener("change", () => {
    try { localStorage.setItem(REVIEWER_KEY, reviewer.value.trim()); } catch { /* storage blocked */ }
  });
  for (const tab of document.querySelectorAll("#rq-tabs [data-filter]")) {
    tab.addEventListener("click", () => { st.filter = tab.dataset.filter; render(); });
  }
}

function toggleSetup(open) {
  const panel = $("rq-setup-panel");
  const show = open ?? panel.hidden;
  panel.hidden = !show;
  $("rq-setup-toggle").setAttribute("aria-expanded", String(show));
}

export function showReplies() {
  if (!currentUser() && !$("rq-reviewer").value.trim()) toggleSetup(true); // login off: the reviewer name lives there
  load();
}

/** From an open query: add it to the queue (with any answers we have as context) and open the queue. */
export async function addToReplyQueue(q, reply = null) {
  const context = [...(q.answers || []), ...(q.manual_answers || [])].map((a) => a.text).filter(Boolean).slice(0, 10);
  const res = await fetch("/api/replies", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question: q.question, platform: q.platform, record_type: q.record_type || "question",
      source_url: q.source_url, graph_id: q.graph_id || null, context, reply }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(describeError(data.detail) || `HTTP ${res.status}`);
  st.highlight = data.id;
  location.hash = "#replies";
}

// Signed in, the server records the account's name; the typed field only exists with login turned off.
function reviewer() { return currentUser()?.name || $("rq-reviewer").value.trim(); }

function note(message, isError = false) {
  const box = $("rq-notice");
  box.hidden = !message;
  box.textContent = message || "";
  box.classList.toggle("error", isError);
}

async function api(path, method = "GET", body = undefined) {
  const res = await fetch(path, {
    method, headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(describeError(data.detail) || `HTTP ${res.status}`);
  return data;
}

const YOUTUBE_RESULT = {
  connected: ["YouTube account connected. Approved YouTube replies can now be posted from here.", false],
  cancelled: ["YouTube sign-in was cancelled.", true],
  failed: ["Google refused the YouTube sign-in. Try again, or check the OAuth client in Google Cloud Console.", true],
  expired: ["That YouTube sign-in link expired. Click Connect YouTube account again.", true],
  "no-client": ["Set YOUTUBE_OAUTH_CLIENT_ID and YOUTUBE_OAUTH_CLIENT_SECRET in .env (and restart) first.", true],
  "bad-redirect": ["YOUTUBE_OAUTH_REDIRECT_URL must be this app's /api/youtube/callback address (or a localhost address).", true],
  "port-busy": ["The sign-in callback port is in use by another app (e.g. the marketing app). Stop it and try again.", true],
};

/** After Google sends the browser back (/?youtube=...#replies): show the outcome once, then tidy the URL. */
function youtubeResultFromUrl() {
  const params = new URLSearchParams(location.search);
  const result = params.get("youtube");
  if (!result) return null;
  history.replaceState(null, "", `${location.pathname}${location.hash || "#replies"}`);
  return YOUTUBE_RESULT[result] || null;
}

async function load() {
  const ytResult = youtubeResultFromUrl();
  try {
    const [data, youtube] = await Promise.all([api("/api/replies"), api("/api/youtube/account").catch(() => null)]);
    st.data = data;
    st.youtube = youtube;
    note(ytResult ? ytResult[0] : "", ytResult ? ytResult[1] : false);
    render();
  } catch (err) {
    note(`Couldn't load the reply queue: ${err.message}`, true);
  }
}

// ---------------------------------------------------------------- posting setup panel

const connectUrl = () => `/api/youtube/connect?project=${encodeURIComponent(currentProject()?.id || "")}`;

function youtubeRow() {
  const yt = st.youtube;
  if (!yt) return null;
  let body;
  if (yt.connected) {
    const who = yt.email ? `Connected as ${yt.email}` : "Connected";
    const since = yt.connected_at ? ` since ${String(yt.connected_at).slice(0, 10)}` : "";
    const disconnect = yt.source === "app" ? el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: async () => {
      if (!await confirmDialog({ title: "Disconnect YouTube?", message: "Replies can't be posted to YouTube from this project until an account is connected again.",
        confirmText: "Disconnect", danger: true })) return;
      try { await api("/api/youtube/account", "DELETE"); await load(); } catch (err) { note(err.message, true); }
    } }, "Disconnect") : el("span", { class: "muted small" }, "(set in .env)");
    body = [el("span", { class: "rq-yt-state" }, who + since), can("USERS_PROJECTS_UPDATE") ? el("span", { class: "rq-yt-actions" }, disconnect,
      el("a", { class: "btn btn-ghost btn-sm", href: connectUrl() }, "Switch account")) : null];
  } else if (!yt.client_configured) {
    body = [el("span", { class: "muted small" }, "Not available until the YouTube sign-in is set up on the server.")];
  } else {
    body = can("USERS_PROJECTS_UPDATE")
      ? [el("span", { class: "muted small" }, "Sign in with the Google account that owns the channel."),
        el("a", { class: "btn btn-primary btn-sm", href: connectUrl() }, "Connect YouTube")]
      : [el("span", { class: "muted small" }, "Not connected for this project. Ask an admin to connect it.")];
  }
  return el("div", { class: "rq-yt" }, el("span", { class: "rq-yt-name" }, dot("youtube"), "YouTube account"), ...body);
}

function setupPanel(d) {
  const rows = Object.entries(d.capabilities).map(([p, c]) => el("tr", {},
    el("td", {}, el("span", { class: "nowrap" }, dot(p), " ", label(p))),
    el("td", {}, el("span", { class: `pill ${c.auto ? "pill-green" : "pill-slate"}` }, c.auto ? "Posts from here" : "Copy & post by hand")),
    el("td", { class: "muted small" }, c.auto ? "" : friendlyReason(p, c.reason))));
  $("rq-setup").replaceChildren(...[ // replaceChildren would print "null" for an empty slot
    !d.drafting ? el("p", { class: "notice error" }, "Claude drafting is off (no ANTHROPIC_API_KEY). Replies can still be written by hand.") : null,
    youtubeRow(),
    el("div", { class: "table-wrap" }, el("table", { class: "data-table rq-platforms" },
      el("thead", {}, el("tr", {}, el("th", {}, "Platform"), el("th", {}, "How replies go out"), el("th", {}, "Why"))),
      el("tbody", {}, ...rows))),
    el("p", { class: "muted small" }, `At most ${d.daily_limit} automatic posts per platform per day. Nothing is ever posted without a named approval and a confirmation.`),
  ].filter(Boolean));
}

/** Server reasons mention environment variables; people need the plain version (admins get the detail on hover). */
function friendlyReason(platform, reason = "") {
  if (/\b[A-Z][A-Z0-9_]{3,}\b/.test(reason)) return `${label(platform)} isn't connected on the server yet.`;
  if (/no posting api/i.test(reason)) return `${label(platform)} has no posting API.`;
  return reason;
}

function routeText(item) {
  const name = label(item.platform);
  if (item.auto_post) return { text: `Posts to ${name} from here after approval.`, tip: item.post_route };
  return { text: `Copy the reply and post it on ${name} yourself.`, tip: item.post_route };
}

// ---------------------------------------------------------------- list

function replaceItem(item) {
  const i = st.data.items.findIndex((x) => x.id === item.id);
  if (i >= 0) st.data.items[i] = item;
  render();
}

async function act(item, fn, busyText) {
  if (st.busy.has(item.id)) return;
  st.busy.add(item.id);
  const status = document.querySelector(`[data-status-for="${item.id}"]`);
  const card = document.getElementById(`rq-${item.id}`);
  card?.classList.add("is-busy");
  if (status) { status.textContent = busyText; status.classList.remove("error"); }
  try {
    const updated = await fn();
    if (updated) replaceItem(updated); else await load();
  } catch (err) {
    if (status) { status.textContent = err.message; status.classList.add("error"); }
  } finally {
    st.busy.delete(item.id);
    card?.classList.remove("is-busy");
  }
}

function counts(items) {
  const c = { open: 0, approved: 0, posted: 0, all: items.length };
  for (const i of items) {
    if (i.status === "posted") c.posted += 1;
    else c.open += 1;
    if (i.status === "approved" || i.status === "failed") c.approved += 1;
  }
  return c;
}

function render() {
  const d = st.data;
  if (!d) return;
  setupPanel(d);
  const c = counts(d.items);
  for (const tab of document.querySelectorAll("#rq-tabs [data-filter]")) {
    tab.setAttribute("aria-selected", String(tab.dataset.filter === st.filter));
    tab.querySelector(".n").textContent = c[tab.dataset.filter];
  }
  const inTab = (i) => ({ all: true, posted: i.status === "posted", approved: i.status === "approved" || i.status === "failed",
    open: i.status !== "posted" })[st.filter];
  const items = d.items.filter(inTab);
  $("rq-list").replaceChildren(...(items.length ? items.map((i) => card(i, d)) : [emptyState(d)]));
  if (st.highlight) {
    document.getElementById(`rq-${st.highlight}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
    st.highlight = null;
  }
}

function emptyState(d) {
  if (d.items.length) return el("section", { class: "empty" }, el("h2", {}, "Nothing here"), el("p", {}, "Try another tab."));
  return el("section", { class: "empty" }, el("h2", {}, "No replies yet"),
    el("p", {}, "In Social listening, open a question's answers and choose “Add to reply queue”."),
    el("p", {}, el("a", { class: "btn btn-ghost btn-sm", href: "#scan" }, "Go to Social listening")));
}

const fmt = (iso) => (iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "");

function stepper(item) {
  const posted = item.status === "posted";
  const approved = posted || item.status === "approved" || item.status === "failed" || item.status === "posting";
  const steps = [
    ["Drafted", true, item.reply ? "" : "Not written yet"],
    ["Approved", approved, approved && item.approved_by ? `${item.approved_by} · ${fmt(item.approved_at)}` : ""],
    ["Posted", posted, posted ? `${item.post_method === "api" ? "Automatically" : "By hand"} · ${item.posted_by || ""}` : ""],
  ];
  return el("ol", { class: "rq-steps", "aria-label": "Progress" }, ...steps.map(([name, done, sub]) =>
    el("li", { class: done ? "done" : "" }, el("span", { class: "rq-step-dot", "aria-hidden": "true" }),
      el("span", { class: "rq-step-text" }, el("b", {}, name), sub ? el("small", {}, sub) : null),
      el("span", { class: "visually-hidden" }, done ? " (done)" : " (to do)"))));
}

function checkChips(item, d) {
  if (!item.reply) return null;
  const chips = [];
  chips.push(el("li", { class: item.disclosure_ok ? "ok" : "bad" },
    item.disclosure_ok ? `Names ${d.brand_name}` : `Must name ${d.brand_name || "the institution"}`));
  if (item.nmc_flags.length) {
    chips.push(...item.nmc_flags.map((f) => el("li", { class: "bad", title: `${f.issue} (${f.clause})` }, `NMC risk: “${f.match}”`)));
  } else {
    chips.push(el("li", { class: "ok" }, "No NMC risk words"));
  }
  if (/\[[^\]]+\]/.test(item.reply)) chips.push(el("li", { class: "bad" }, "Fill in the [PLACEHOLDER]s"));
  const comp = item.compliance;
  const review = comp ? el("details", { class: `rq-review v-${String(comp.verdict).toLowerCase()}` },
    el("summary", {}, el("span", { class: "rq-verdict" }, comp.verdict), " Claude's compliance review",
      comp.notes?.length ? el("span", { class: "muted" }, ` · ${comp.notes.length} notes`) : null),
    comp.notes?.length ? el("ul", {}, ...comp.notes.map((n) => el("li", {}, n))) : null) : null;
  return el("div", { class: "rq-checks-wrap" }, el("ul", { class: "rq-chips", "aria-label": "Checks" }, ...chips), review);
}

function moreMenu(item) {
  const posted = item.status === "posted";
  const menu = el("details", { class: "rq-more" },
    el("summary", { "aria-label": "More actions", title: "More actions" }, "⋯"),
    el("div", { class: "menu" },
      link(item.source_url, "Open the question ↗"),
      item.posted_url ? link(item.posted_url, "Open the posted reply ↗") : null,
      !posted && can("CAMPAIGNS_REPLIES_DELETE") ? el("hr") : null,
      !posted && can("CAMPAIGNS_REPLIES_DELETE") ? el("button", { type: "button", class: "danger", onclick: () => {
        menu.open = false;
        confirmDialog({ title: "Remove this reply?", message: "It will be deleted from the queue. The question itself isn't affected.", confirmText: "Remove reply", danger: true })
          .then((ok) => { if (ok) act(item, () => api(`/api/replies/${item.id}`, "DELETE"), "Deleting…"); });
      } }, "Delete from queue") : null));
  return menu;
}

function card(item, d) {
  const posted = item.status === "posted";
  const btn = (text, onclick, cls = "btn-ghost") => el("button", { type: "button", class: `btn ${cls} btn-sm`, onclick }, text);
  const status = el("span", { class: "rq-status-line", role: "status", "data-status-for": item.id });

  // reply editor
  const mayEdit = can("CAMPAIGNS_REPLIES_UPDATE");
  const box = el("textarea", { class: "rq-editor", rows: 7, maxlength: MAX_CHARS, disabled: posted || !mayEdit || null,
    "aria-label": `Reply to: ${item.question}`, placeholder: d.drafting ? "Write the reply, or use “Draft with Claude”…" : "Write the reply…" });
  box.value = item.reply || "";
  const fit = () => { box.style.height = "auto"; box.style.height = `${Math.min(box.scrollHeight + 2, 640)}px`; };
  const count = el("span", { class: "rq-count" }, `${box.value.length} / ${MAX_CHARS}`);
  const save = btn("Save changes", () => act(item, () => api(`/api/replies/${item.id}`, "PUT", { reply: box.value }), "Saving…"));
  save.hidden = true;
  // Approval is refused while a red check fails; editing the text re-enables it (approve saves, then re-checks).
  const blocked = Boolean(item.reply) && (!item.disclosure_ok || item.nmc_flags.length > 0 || /\[[^\]]+\]/.test(item.reply));
  let approveBtn = null;
  box.addEventListener("input", () => {
    const dirty = box.value !== (item.reply || "");
    count.textContent = `${box.value.length} / ${MAX_CHARS}${dirty ? " · unsaved" : ""}`;
    save.hidden = !dirty;
    if (approveBtn) {
      approveBtn.disabled = blocked && !dirty;
      if (dirty && status.dataset.hint) { status.textContent = ""; delete status.dataset.hint; }
    }
    fit();
  });
  requestAnimationFrame(fit);
  document.fonts?.ready.then(fit); // re-measure once the web font has loaded (it changes line wrapping)

  const needReviewer = (fn) => () => {
    if (!reviewer()) { toggleSetup(true); status.textContent = "Add your name under Posting setup first."; $("rq-reviewer").focus(); return; }
    fn();
  };
  const copy = async (then) => {
    try { await navigator.clipboard.writeText(box.value); status.textContent = "Reply copied"; then?.(); }
    catch { box.select(); status.textContent = "Press Ctrl+C to copy the selected reply."; }
  };

  // one main action per stage, the rest small
  const secondary = [];
  let primary = null;
  if (!posted && mayEdit) {
    if (d.drafting) secondary.push(btn(item.reply ? "Redraft with Claude" : "Draft with Claude",
      () => act(item, () => api(`/api/replies/${item.id}/draft`, "POST"), "Drafting with Claude…")));
    secondary.push(save);
  }
  if (item.status === "draft" && !can("CAMPAIGNS_REPLIES_APPROVE")) {
    status.textContent = "Waiting for a reviewer to approve.";
  } else if (item.status === "draft") {
    primary = btn("Approve", needReviewer(() => act(item, async () => {
      if (box.value !== (item.reply || "")) await api(`/api/replies/${item.id}`, "PUT", { reply: box.value });
      return api(`/api/replies/${item.id}/approve`, "POST", { approver: reviewer() });
    }, "Checking and approving…")), "btn-primary");
    approveBtn = primary;
    if (blocked) {
      primary.disabled = true;
      primary.title = "Fix the red checks first";
      status.textContent = "Fix the red checks, then approve.";
      status.dataset.hint = "1";
    }
  } else if ((item.status === "approved" || item.status === "failed") && item.approved_by && !can("CAMPAIGNS_REPLIES_POST")) {
    status.textContent = "Approved. Waiting for someone who can post.";
    secondary.push(btn("Copy reply", () => copy()));
  } else if ((item.status === "approved" || item.status === "failed") && item.approved_by) {
    const markPosted = btn("Mark as posted", needReviewer(async () => {
      const url = await promptDialog({ title: "Mark as posted", message: "Paste the link to the reply you posted, so the team can find it later.",
        label: "Link to your reply (optional)", type: "url", placeholder: "https://…", optional: true, confirmText: "Mark as posted",
        validate: (v) => (v && !/^https?:\/\//.test(v) ? "Use a full link starting with https://" : "") });
      if (url === null) return;
      act(item, () => api(`/api/replies/${item.id}/mark-posted`, "POST", { by: reviewer(), url: url.trim() || null }), "Saving…");
    }));
    if (item.auto_post) {
      primary = btn(item.status === "failed" ? `Try posting again` : `Post to ${label(item.platform)}`, needReviewer(async () => {
        if (!await confirmDialog({ title: `Post publicly on ${label(item.platform)}?`, message: `This reply will be published as the brand account:\n\n${item.reply}`,
          confirmText: `Post to ${label(item.platform)}` })) return;
        act(item, () => api(`/api/replies/${item.id}/post`, "POST", { by: reviewer(), confirm: true }), "Posting…");
      }), "btn-primary");
      secondary.push(btn("Copy reply", () => copy()), markPosted);
    } else {
      primary = btn("Copy reply", () => copy(() => window.open(item.source_url, "_blank", "noopener")), "btn-primary");
      primary.title = "Copies the reply and opens the question so you can paste it";
      secondary.push(markPosted);
    }
  } else if (posted) {
    primary = item.posted_url ? el("a", { class: "btn btn-primary btn-sm", href: item.posted_url, target: "_blank", rel: "noopener noreferrer" }, "View posted reply ↗") : null;
    secondary.push(btn("Copy reply", () => copy()));
  }

  const route = routeText(item);
  const left = el("div", { class: "rq-left" },
    el("div", { class: "rq-head" },
      el("span", { class: "rq-platform" }, dot(item.platform), label(item.platform)),
      el("span", { class: `rq-status s-${item.status}` }, STATUS_LABEL[item.status] || item.status)),
    el("h3", { class: "rq-question" }, item.question),
    el("a", { class: "rq-source", href: item.source_url, target: "_blank", rel: "noopener noreferrer" }, "Open the question ↗"),
    stepper(item),
    item.context?.length ? el("details", { class: "rq-context" }, el("summary", {}, `Existing answers (${item.context.length})`),
      el("ul", {}, ...item.context.map((t) => el("li", {}, t)))) : null,
    item.log?.length ? el("details", { class: "rq-context rq-activity" }, el("summary", {}, `Activity (${item.log.length})`),
      el("ul", {}, ...item.log.map((e) => el("li", {}, `${fmt(e.at)} · ${e.event}${e.by ? ` · ${e.by}` : ""}${e.detail ? ` · ${e.detail}` : ""}`)))) : null);

  const right = el("div", { class: "rq-right" },
    el("div", { class: "rq-editor-head" }, el("span", { class: "rq-label" }, "Reply"), count),
    box,
    checkChips(item, d),
    item.error ? el("p", { class: "notice error" }, item.error) : null,
    el("p", { class: "rq-route", title: route.tip || "" }, route.text),
    el("div", { class: "rq-actions" },
      el("div", { class: "rq-actions-start" }, ...secondary),
      el("div", { class: "rq-actions-end" }, status, primary, moreMenu(item))));

  return el("article", { class: `card rq-card is-${item.status}`, id: `rq-${item.id}` }, left, right);
}
