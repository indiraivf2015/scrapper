// Sign-in, the header (project switcher + account menu), permissions in the UI, "My account" and "Users".
// Names and emails are user-entered text: inserted with textContent only (el()).

import { $, describeError, el, setStorageProject } from "./common.js";
import { avatar, pickImage } from "./images.js";
import { confirmDialog, promptDialog } from "./dialog.js";

const PROJECT_KEY = "seo-connect:project";
const session = { user: null, permissions: new Set(), projects: [], project: null, roleNames: [], uploads: false };
let started = false;

export const currentUser = () => session.user;
export const currentProject = () => session.projects.find((p) => p.id === session.project) || null;

/** Examples for placeholders and defaults, taken from the current project (Abha Surgy never shows IVF examples). */
export function projectHints() {
  const p = currentProject() || {};
  const kws = p.sample_keywords?.length ? p.sample_keywords : [];
  const brand = p.brand_name || p.name || "Your brand";
  const site = (p.website || "https://www.example.com").replace(/\/$/, "");
  return {
    kw: kws[0] || "keyword", kw2: kws[1] || kws[0] || "keyword", kws: (kws.length ? kws : ["keyword one", "keyword two"]).slice(0, 3).join(", "),
    kwList: kws, brand, site, specialty: p.specialty || "healthcare", specialist: p.specialist || "doctor",
    handle: brand.replace(/[^A-Za-z0-9]/g, ""),
  };
}

/** Fill data-ph (placeholder) and data-val (default value) templates such as "e.g. {kw}" for the current project. */
export function fillProjectText(root = document) {
  const h = projectHints();
  const fill = (tpl) => tpl.replace(/\{(\w+)\}/g, (m, k) => (k in h ? String(h[k]) : m));
  for (const node of root.querySelectorAll("[data-ph]")) node.placeholder = fill(node.dataset.ph);
  for (const node of root.querySelectorAll("[data-val]")) {
    const value = fill(node.dataset.val);
    // only replace what the user hasn't typed: an empty box or the previous project's default
    if (!node.value || node.value === node.dataset.autoValue) node.value = value;
    node.dataset.autoValue = value;
  }
}
export const projectList = () => session.projects;
/** Whether the signed-in account has a permission (login off: everything). */
export const can = (tag) => document.body.dataset.auth === "open" || session.permissions.has(tag);

// Which permission each page needs (the sidebar and the router both use this).
export const VIEW_PERMISSION = {
  explore: "RESEARCH_KEYWORDS_VIEW", scan: "RESEARCH_SOCIAL_VIEW", trends: "RESEARCH_TRENDS_VIEW", campaign: "CAMPAIGNS_PLANNER_VIEW",
  keywords: "CAMPAIGNS_CALENDAR_VIEW", blogs: "CAMPAIGNS_BLOGS_VIEW", replies: "CAMPAIGNS_REPLIES_VIEW", audit: "OPTIMIZATION_AUDIT_VIEW", schema: "OPTIMIZATION_SCHEMA_VIEW",
  analytics: "OPTIMIZATION_ANALYTICS_VIEW",
  projects: "USERS_PROJECTS_VIEW", users: "USERS_USERS_VIEW", roles: "USERS_ROLES_VIEW", account: null,
};
const VIEW_HASH = { explore: "#searches", scan: "#scan", trends: "#trends", campaign: "#campaign", keywords: "#keywords", blogs: "#blogs",
  replies: "#replies", audit: "#audit", schema: "#schema", analytics: "#analytics", projects: "#projects", users: "#users", roles: "#roles", account: "#account" };
export const canView = (view) => !VIEW_PERMISSION[view] || can(VIEW_PERMISSION[view]);
export const firstAllowedHash = () => VIEW_HASH[Object.keys(VIEW_HASH).find(canView)] || "#account";

export async function api(url, method = "GET", body) {
  const res = await fetch(url, {
    method, headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = res.status === 204 ? {} : await res.json().catch(() => ({}));
  if (!res.ok) {
    const error = new Error(describeError(data.detail) || `HTTP ${res.status}`);
    error.status = res.status;
    throw error;
  }
  return data;
}

export function show(box, message, isError = false) {
  box.hidden = !message;
  box.textContent = message || "";
  box.classList.toggle("error", isError);
}

export const initials = (name) => name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join("").toUpperCase() || "?";
const when = (iso) => (iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "Never");

// ---------------------------------------------------------------- sign in / out

function setSignedOut(message = "") {
  session.user = null;
  document.body.dataset.auth = "out";
  show($("login-error"), message, true);
  $("login-password").value = "";
  setTimeout(() => ($("login-email").value ? $("login-password") : $("login-email")).focus(), 0);
}

/** Permissions and projects for the signed-in account; picks the remembered project if still allowed. */
async function loadSession(me = null) {
  const data = me || await api("/api/auth/me");
  session.permissions = new Set(data.permissions || []);
  session.projects = data.projects || [];
  session.roleNames = data.role_names || [];
  session.uploads = Boolean(data.uploads);
  let remembered = null;
  try { remembered = localStorage.getItem(PROJECT_KEY); } catch { /* storage blocked */ }
  session.project = session.projects.some((p) => p.id === remembered) ? remembered : (data.project || session.projects[0]?.id || null);
  setStorageProject(session.project);
  return data;
}

async function setSignedIn(user, onReady, me = null) {
  if (started && session.lastId && session.lastId !== user.id) {
    location.reload(); // someone else signed in after a session ended: don't show them the last account's screens
    return;
  }
  session.user = user;
  session.lastId = user.id;
  try { await loadSession(me); } catch { /* the pages show their own errors */ }
  document.body.dataset.auth = "in";
  renderUser();
  renderSwitcher();
  applyPermissions();
  fillProjectText();
  if (!session.projects.length) {
    document.body.dataset.noProject = "true";
  }
  if (!started) {
    started = true;
    onReady();
  }
}

function renderUser() {
  const user = session.user;
  $("user-name").textContent = user.name;
  $("user-email").textContent = user.email;
  $("user-avatar").replaceWith(Object.assign(avatar({ name: user.name, image: user.image, cls: "avatar" }), { id: "user-avatar" }));
  $("rq-signed").hidden = false;
  $("rq-signed").textContent = `Approvals and posts are recorded as ${user.name}.`;
  $("rq-reviewer-row").hidden = true;
}

/** Show what the account may use: hide links and buttons it can't, disable run buttons it can't press. */
export function applyPermissions(root = document) {
  for (const node of root.querySelectorAll("[data-perm]")) node.hidden = !can(node.dataset.perm);
  for (const node of root.querySelectorAll("[data-perm-disable]")) {
    const ok = can(node.dataset.permDisable);
    node.disabled = !ok;
    node.title = ok ? "" : "Your role doesn't allow this. Ask an admin.";
  }
  // a sidebar section label disappears when none of its links are left
  const items = [...document.querySelectorAll("#sidebar .modes > *")];
  items.forEach((node, i) => {
    if (!node.classList.contains("nav-group")) return;
    let any = false;
    for (let j = i + 1; j < items.length && !items[j].classList.contains("nav-group"); j++) any ||= !items[j].hidden;
    node.hidden = !any;
  });
}

/** Every API call carries the current project; a 401 (session ended) returns to the sign-in screen. */
function wrapFetch() {
  const original = window.fetch.bind(window);
  window.fetch = async (input, init = {}) => {
    const url = typeof input === "string" ? input : input.url;
    if (session.project && url.startsWith("/api/")) {
      const headers = new Headers(init.headers || {});
      if (!headers.has("X-Project")) headers.set("X-Project", session.project);
      init = { ...init, headers };
    }
    const res = await original(input, init);
    if (res.status === 401 && session.user && url.startsWith("/api/") && url !== "/api/auth/login") {
      setSignedOut("Your session has ended. Sign in again to continue.");
    }
    return res;
  };
}

async function signOut() {
  $("user-menu").open = false;
  try { await api("/api/auth/logout", "POST"); } catch { /* already gone */ }
  location.hash = "";
  location.reload(); // drop everything the previous account had loaded
}

function initLogin(onReady) {
  $("login-toggle").addEventListener("click", () => {
    const input = $("login-password");
    const showing = input.type === "text";
    input.type = showing ? "password" : "text";
    $("login-toggle").setAttribute("aria-pressed", String(!showing));
    $("login-toggle").setAttribute("aria-label", showing ? "Show password" : "Hide password");
  });
  $("login-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const email = $("login-email").value.trim();
    const password = $("login-password").value;
    if (!email) return show($("login-error"), "Email is required.", true);
    if (!password) return show($("login-error"), "Password is required.", true);
    const button = $("login-submit");
    button.disabled = true;
    button.textContent = "Signing in…";
    try {
      const { user } = await api("/api/auth/login", "POST", { email, password });
      show($("login-error"), "");
      $("login-password").value = "";
      await setSignedIn(user, onReady);
    } catch (error) {
      show($("login-error"), error.message, true);
      $("login-password").select();
    } finally {
      button.disabled = false;
      button.textContent = "Sign in";
    }
  });
}

// ---------------------------------------------------------------- project switcher (Meta-style)

const PROJECT_COLORS = ["violet", "orange", "teal", "blue", "pink", "green"];
export const projectAvatar = (p, cls = "ps-avatar") =>
  avatar({ name: p?.name, image: p?.image, cls, color: PROJECT_COLORS.includes(p?.color) ? p.color : "violet" });

export function switchProject(id) {
  if (id === session.project) return;
  try { localStorage.setItem(PROJECT_KEY, id); } catch { /* storage blocked */ }
  location.reload(); // every page reloads its data for the new project, like switching business in Meta
}

/** A project changed on the Projects page (name, colour, image): refresh the header switcher without a reload. */
export function updateProjectInSession(project) {
  const i = session.projects.findIndex((p) => p.id === project.id);
  if (i >= 0) session.projects[i] = { ...session.projects[i], ...project };
  else session.projects.push(project);
  renderSwitcher();
  fillProjectText();
}

function renderSwitcher() {
  const box = $("project-switcher");
  const current = currentProject();
  box.hidden = !current;
  if (!current) return;
  $("ps-avatar").replaceWith(Object.assign(projectAvatar(current), { id: "ps-avatar" }));
  $("ps-name").textContent = current.name;
  const search = $("ps-search");
  search.hidden = session.projects.length < 7;
  const draw = () => {
    const q = search.value.trim().toLowerCase();
    const rows = session.projects.filter((p) => !q || `${p.name} ${p.brand_name || ""}`.toLowerCase().includes(q));
    $("ps-list").replaceChildren(...rows.map((p) => el("button", {
      type: "button", class: `ps-item${p.id === session.project ? " is-current" : ""}`, role: "menuitemradio",
      "aria-checked": String(p.id === session.project), onclick: () => switchProject(p.id),
    }, projectAvatar(p), el("span", { class: "ps-item-text" }, el("b", {}, p.name),
      el("small", {}, p.website ? p.website.replace(/^https?:\/\/(www\.)?/, "").replace(/\/$/, "") : (p.brand_name || ""))),
    p.id === session.project ? el("span", { class: "ps-check", "aria-hidden": "true" }, "✓") : null)),
    ...(rows.length ? [] : [el("p", { class: "muted small ps-empty" }, "No project matches.")]));
  };
  search.oninput = draw;
  draw();
}

// ---------------------------------------------------------------- header menus

function initMenu() {
  const menu = $("user-menu");
  const switcher = $("project-switcher");
  document.addEventListener("click", (e) => {
    if (menu.open && !menu.contains(e.target)) menu.open = false;
    if (switcher.open && !switcher.contains(e.target)) switcher.open = false;
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { menu.open = false; switcher.open = false; } });
  window.addEventListener("hashchange", () => { menu.open = false; switcher.open = false; });
  switcher.addEventListener("toggle", () => { if (switcher.open && !$("ps-search").hidden) $("ps-search").focus(); });
  menu.querySelector(".menu").addEventListener("click", (e) => { if (e.target.closest("a")) menu.open = false; });
  $("menu-signout").addEventListener("click", signOut);
  $("nav-signout").addEventListener("click", signOut);
  initNavDrawer();
}

/** Below 1000px the sidebar is a drawer opened from the header's menu button. */
function initNavDrawer() {
  const toggle = $("nav-toggle");
  const backdrop = $("nav-backdrop");
  const setOpen = (open) => {
    document.body.classList.toggle("nav-open", open);
    backdrop.hidden = !open;
    toggle.setAttribute("aria-expanded", String(open));
    toggle.setAttribute("aria-label", open ? "Close menu" : "Open menu");
    if (open) $("sidebar").querySelector(".modes a:not([hidden])")?.focus();
  };
  toggle.addEventListener("click", () => setOpen(!document.body.classList.contains("nav-open")));
  backdrop.addEventListener("click", () => setOpen(false));
  $("sidebar").addEventListener("click", (e) => { if (e.target.closest("a")) setOpen(false); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && document.body.classList.contains("nav-open")) { setOpen(false); toggle.focus(); }
  });
  window.matchMedia("(min-width: 1000px)").addEventListener("change", (e) => { if (e.matches) setOpen(false); });
}

// ---------------------------------------------------------------- my account

function renderPhoto() {
  const user = session.user;
  $("photo-preview").replaceChildren(avatar({ name: user.name, image: user.image, cls: "avatar avatar-xl" }));
  $("photo-upload").textContent = user.image ? "Change photo" : "Upload photo";
  $("photo-remove").hidden = !user.image;
  $("photo-upload").disabled = !session.uploads;
  if (!session.uploads) show($("photo-msg"), "Photo uploads aren't set up on the server yet (AWS S3 settings).", true);
}

async function changePhoto() {
  const box = $("photo-msg");
  try {
    const image = await pickImage();
    if (!image) return;
    $("photo-preview").replaceChildren(avatar({ name: session.user.name, image, cls: "avatar avatar-xl is-uploading" })); // instant preview
    show(box, "");
    $("photo-upload").disabled = true;
    $("photo-upload").textContent = "Uploading…";
    const { user } = await api("/api/auth/me/avatar", "POST", { image });
    session.user = user;
    renderUser();
    renderPhoto();
    show(box, "Profile photo updated.");
  } catch (error) {
    show(box, error.message, true);
    renderPhoto();
  }
}

async function removePhoto() {
  try {
    const { user } = await api("/api/auth/me/avatar", "DELETE");
    session.user = user;
    renderUser();
    renderPhoto();
    show($("photo-msg"), "Profile photo removed.");
  } catch (error) {
    show($("photo-msg"), error.message, true);
  }
}

// ---------------------------------------------------------------- Claude access (personal tokens for MCP)

const tokens = { items: [], url: "" };

function setupLines(url, token = "<your token>") {
  const desktop = JSON.stringify({ mcpServers: { "seo-connect": { command: "npx",
    args: ["-y", "mcp-remote", url, "--header", `Authorization: Bearer ${token}`] } } }, null, 2);
  return {
    code: `claude mcp add --transport http seo-connect ${url} --header "Authorization: Bearer ${token}"`,
    desktop,
  };
}

function copyButton(text, label = "Copy") {
  return el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: async (e) => {
    const b = e.currentTarget;
    try { await navigator.clipboard.writeText(text); b.textContent = "Copied"; } catch { b.textContent = "Select and copy"; }
    setTimeout(() => { b.textContent = label; }, 1500);
  } }, label);
}

function renderTokenHelp() {
  const { code, desktop } = setupLines(tokens.url);
  $("token-help-body").replaceChildren(
    el("p", { class: "small" }, "Server address: ", el("code", {}, tokens.url)),
    el("p", { class: "small" }, el("b", {}, "Claude Code"), ": run this in a terminal (put your token in place of <your token>):"),
    el("pre", { class: "token-pre" }, code),
    el("p", { class: "small" }, el("b", {}, "Claude Desktop"),
      ": Settings → Developer → Edit config, add this to claude_desktop_config.json (needs Node.js), then restart Claude:"),
    el("pre", { class: "token-pre" }, desktop),
    el("p", { class: "muted small" }, "Then ask Claude, for example: “List my saved blog plans in SEO Connect and summarise the BOFU topics.” ",
      "The address must be reachable from the computer running Claude: 127.0.0.1 only works on this server itself; "
      + "teammates use the HTTPS address your admin puts in front of it."));
}

function renderTokens() {
  $("token-rows").replaceChildren(...(tokens.items.length ? tokens.items.map((t) => el("tr", {},
    el("td", {}, t.name), el("td", {}, el("code", {}, `…${t.hint}`)), el("td", {}, when(t.created_at)),
    el("td", {}, when(t.last_used_at)),
    el("td", {}, el("div", { class: "row-actions" },
      el("button", { type: "button", class: "btn btn-ghost btn-sm danger", onclick: () => revokeToken(t) }, "Revoke"))))) :
    [el("tr", {}, el("td", { colspan: "5", class: "muted center empty-row" }, "No tokens yet."))]));
  renderTokenHelp();
}

async function loadTokens() {
  try {
    const data = await api("/api/tokens");
    tokens.items = data.items || [];
    tokens.url = data.mcp_url || `${location.origin}/mcp`;
  } catch (error) {
    tokens.items = [];
    tokens.url = `${location.origin}/mcp`;
    show($("token-msg"), error.message, true);
  }
  renderTokens();
}

async function createToken(event) {
  event.preventDefault();
  const name = $("token-name").value.trim();
  if (!name) return show($("token-msg"), "Give the token a name, e.g. “Claude Desktop”.", true);
  try {
    const data = await api("/api/tokens", "POST", { name });
    $("token-name").value = "";
    show($("token-msg"), "");
    const { code, desktop } = setupLines(data.mcp_url, data.token);
    const box = $("token-new");
    box.hidden = false;
    box.replaceChildren(
      el("p", {}, el("b", {}, "Copy your token now. "), "It won't be shown again."),
      el("div", { class: "token-value" }, el("code", {}, data.token), copyButton(data.token)),
      el("p", { class: "small" }, el("b", {}, "Claude Code:")), el("pre", { class: "token-pre" }, code), copyButton(code, "Copy command"),
      el("p", { class: "small" }, el("b", {}, "Claude Desktop (claude_desktop_config.json):")), el("pre", { class: "token-pre" }, desktop),
      copyButton(desktop, "Copy config"));
    await loadTokens();
  } catch (error) {
    show($("token-msg"), error.message, true);
  }
}

async function revokeToken(t) {
  if (!await confirmDialog({ title: `Revoke “${t.name}”?`, message: "Claude stops being able to read SEO Connect with this token at once.",
    confirmText: "Revoke", danger: true })) return;
  try {
    await api("/api/tokens/revoke", "POST", { id: t.id });
    $("token-new").hidden = true;
    await loadTokens();
  } catch (error) {
    show($("token-msg"), error.message, true);
  }
}

export function showAccount() {
  const user = session.user;
  if (!user) return;
  $("token-new").hidden = true;
  show($("token-msg"), "");
  void loadTokens();
  show($("photo-msg"), "");
  renderPhoto();
  $("profile-name").value = user.name;
  $("profile-email").value = user.email;
  $("profile-role").value = session.roleNames.join(", ") || "No role";
  show($("profile-msg"), "");
  show($("password-msg"), "");
}

function initAccount() {
  $("token-form").addEventListener("submit", createToken);
  $("photo-upload").addEventListener("click", changePhoto);
  $("photo-remove").addEventListener("click", removePhoto);
  $("profile-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    try {
      const { user } = await api("/api/auth/me", "PUT", { name: $("profile-name").value.trim() });
      session.user = user;
      renderUser();
      show($("profile-msg"), "Profile saved.");
    } catch (error) {
      show($("profile-msg"), error.message, true);
    }
  });
  $("password-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const box = $("password-msg");
    if ($("pw-new").value !== $("pw-repeat").value) return show(box, "The new passwords don't match.", true);
    try {
      await api("/api/auth/password", "POST", { current_password: $("pw-current").value, new_password: $("pw-new").value });
      event.target.reset();
      show(box, "Password changed. Other browsers have been signed out.");
    } catch (error) {
      show(box, error.message, true);
    }
  });
}

// ---------------------------------------------------------------- users (admin)

const users = { items: [], editing: null, roles: [], projects: [] };

/** Opening the page clears old messages; reloading after a change (keepMessage) keeps the confirmation. */
export async function showUsers(keepMessage = false) {
  if (!keepMessage) show($("users-msg"), "");
  try {
    const [list, catalog, projects] = await Promise.all([api("/api/users"), api("/api/rbac"), api("/api/projects")]);
    users.items = list.items;
    users.roles = catalog.roles;
    users.projects = projects.items;
  } catch (error) {
    show($("users-msg"), error.message, true);
  }
  renderUsers();
}

const roleName = (id) => users.roles.find((r) => r.id === id)?.name || `Role ${id}`;
const isSuperRole = (id) => users.roles.find((r) => r.id === id)?.type === "SUPER_ADMIN";
const projectName = (id) => users.projects.find((p) => p.id === id)?.name || id;

function renderUsers() {
  const filter = $("users-filter").value.trim().toLowerCase();
  const rows = users.items.filter((u) => !filter || `${u.name} ${u.email}`.toLowerCase().includes(filter));
  $("users-count").textContent = `(${users.items.length})`;
  const mayEdit = can("USERS_USERS_UPDATE");
  const mayDelete = can("USERS_USERS_DELETE");
  $("users-rows").replaceChildren(...rows.map((u) => {
    const self = u.id === session.user.id;
    const all = (u.projects || []).includes("*");
    return el("tr", {},
      el("td", { class: "kw-cell" },
        el("div", { class: "user-cell" }, avatar({ name: u.name, image: u.image, cls: "avatar avatar-sm" }),
          el("span", {}, el("b", {}, u.name, self ? " (you)" : ""), el("span", { class: "muted small block" }, u.email)))),
      el("td", {}, el("span", { class: "pill-row" }, ...(u.roles || []).map((r) =>
        el("span", { class: `pill ${isSuperRole(r) ? "pill-brand" : "pill-slate"}` }, roleName(r))))),
      el("td", { class: "muted small" }, all ? "All projects" : (u.projects || []).map(projectName).join(", ") || "None"),
      el("td", {}, el("span", { class: `pill ${u.active ? "pill-green" : "pill-slate"}` }, u.active ? "Active" : "Disabled")),
      el("td", { class: "muted" }, when(u.last_login_at)),
      el("td", {}, el("div", { class: "row-actions" },
        mayEdit ? el("button", { class: "btn btn-ghost btn-sm", type: "button", onclick: () => openDialog(u) }, "Edit") : null,
        mayEdit || mayDelete ? userMenu(u, self, mayEdit, mayDelete) : null)));
  }));
  if (!rows.length) {
    $("users-rows").append(el("tr", {}, el("td", { colspan: "6", class: "muted center" }, "No accounts match.")));
  }
}

/** Less common account actions live in a ⋯ menu so each row stays one line. */
function userMenu(u, self, mayEdit, mayDelete) {
  const menu = el("details", { class: "rq-more" }, el("summary", { "aria-label": `More actions for ${u.name}`, title: "More actions" }, "⋯"));
  const item = (label, fn, cls = "") => el("button", { type: "button", class: cls, onclick: () => { menu.open = false; fn(); } }, label);
  menu.append(el("div", { class: "menu" }, ...[
    mayEdit ? item("Reset password", () => resetPassword(u)) : null,
    mayEdit && !self ? item(u.active ? "Disable account" : "Enable account", () => toggleActive(u)) : null,
    mayDelete && !self ? el("hr") : null,
    mayDelete && !self ? item("Delete account", () => removeUser(u), "danger") : null,
  ].filter(Boolean)));
  return menu;
}

function checkbox(name, value, checked, label, sub, disabled = false) {
  return el("label", { class: `check-item${disabled ? " is-disabled" : ""}` },
    el("input", { type: "checkbox", name, value, checked: checked || null, disabled: disabled || null }),
    el("span", {}, el("b", {}, label), sub ? el("small", {}, sub) : null));
}

function openDialog(user = null) {
  users.editing = user;
  const self = user?.id === session.user.id;
  $("user-dialog-title").textContent = user ? `Edit ${user.name}` : "Add account";
  $("uf-name").value = user?.name || "";
  $("uf-email").value = user?.email || "";
  $("uf-email").disabled = Boolean(user);
  const defaultRole = users.roles.find((r) => r.type === "MARKETER")?.id;
  const mine = user?.roles || (defaultRole ? [defaultRole] : []);
  $("uf-roles").replaceChildren(...users.roles.filter((r) => r.status !== false || mine.includes(r.id)).map((r) =>
    checkbox("role", r.id, mine.includes(r.id), r.name, r.status === false ? `${r.description || ""} (inactive)` : r.description,
      self && r.type === "SUPER_ADMIN" && mine.includes(r.id))));
  const projects = user?.projects || ["*"];
  const all = projects.includes("*");
  const allBox = checkbox("project", "*", all, "All projects", "including projects created later");
  const items = users.projects.map((p) => checkbox("project", p.id, all || projects.includes(p.id), p.name, p.brand_name, all));
  allBox.querySelector("input").addEventListener("change", (e) => {
    for (const item of items) {
      const box = item.querySelector("input");
      box.disabled = e.target.checked;
      box.checked = e.target.checked || box.checked;
      item.classList.toggle("is-disabled", e.target.checked);
    }
  });
  $("uf-projects").replaceChildren(allBox, ...items);
  // Super Admin always has every project: lock the project boxes on "All projects" while that role is ticked
  const note = el("p", { class: "muted small uf-note", hidden: true }, "Super Admin always has access to every project.");
  $("uf-projects").append(note);
  const allInput = allBox.querySelector("input");
  let before = null;
  const syncSuper = () => {
    const isSuper = [...$("uf-roles").querySelectorAll("input:checked")].some((i) => isSuperRole(Number(i.value)));
    if (isSuper && before === null) before = allInput.checked;
    if (isSuper) { allInput.checked = true; allInput.dispatchEvent(new Event("change")); }
    else if (before !== null) { allInput.checked = before; allInput.dispatchEvent(new Event("change")); before = null; }
    allInput.disabled = isSuper;
    allBox.classList.toggle("is-disabled", isSuper);
    note.hidden = !isSuper;
  };
  $("uf-roles").onchange = syncSuper;
  syncSuper();
  $("uf-password-row").hidden = Boolean(user);
  $("uf-password").value = "";
  show($("uf-msg"), "", true);
  $("user-dialog").showModal();
  $("uf-name").focus();
}

async function saveUser(event) {
  event.preventDefault();
  const name = $("uf-name").value.trim();
  const roles = [...$("uf-roles").querySelectorAll("input:checked")].map((i) => Number(i.value));
  const all = $("uf-projects").querySelector('input[value="*"]').checked;
  const projects = all ? ["*"] : [...$("uf-projects").querySelectorAll("input:checked")].map((i) => i.value).filter((v) => v !== "*");
  if (!roles.length) return show($("uf-msg"), "Pick at least one role.", true);
  if (!projects.length) return show($("uf-msg"), "Give access to at least one project.", true);
  try {
    if (users.editing) {
      await api(`/api/users/${users.editing.id}`, "PATCH", { name, roles, projects });
      if (users.editing.id === session.user.id) session.user = { ...session.user, name };
      show($("users-msg"), `Saved ${name}.`);
    } else {
      const email = $("uf-email").value.trim();
      await api("/api/users", "POST", { name, email, roles, projects, password: $("uf-password").value });
      show($("users-msg"), `Account created for ${email}. Share the temporary password with them privately.`);
    }
    $("user-dialog").close();
    renderUser();
    showUsers(true);
  } catch (error) {
    show($("uf-msg"), error.message, true);
  }
}

async function act(fn, done) {
  try {
    await fn();
    show($("users-msg"), done);
  } catch (error) {
    show($("users-msg"), error.message, true);
  }
  showUsers(true);
}

async function toggleActive(user) {
  const verb = user.active ? "Disable" : "Enable";
  if (user.active && !await confirmDialog({ title: `Disable ${user.name}?`, message: "They are signed out at once and can't sign in until the account is enabled again.",
    confirmText: "Disable account", danger: true })) return;
  act(() => api(`/api/users/${user.id}`, "PATCH", { active: !user.active }), `${verb}d ${user.name}.`);
}

async function resetPassword(user) {
  const password = await promptDialog({ title: `Reset ${user.name}'s password`, message: "They'll be signed out everywhere. Share the new password with them privately.",
    label: "Temporary password", type: "text", hint: "At least 8 characters, with a letter and a number.", confirmText: "Reset password",
    validate: (v) => (v.length < 8 || !/[A-Za-z]/.test(v) || !/\d/.test(v) ? "Use 8+ characters with a letter and a number." : "") });
  if (!password) return;
  act(() => api(`/api/users/${user.id}/password`, "POST", { password }), `Password reset for ${user.name}. Share it with them privately.`);
}

async function removeUser(user) {
  if (!await confirmDialog({ title: `Delete ${user.name}'s account?`, message: `${user.email} will no longer be able to sign in. This can't be undone.`,
    confirmText: "Delete account", danger: true })) return;
  act(() => api(`/api/users/${user.id}`, "DELETE"), `Deleted ${user.name}.`);
}

function initUsers() {
  $("user-add").addEventListener("click", () => openDialog());
  $("user-form").addEventListener("submit", saveUser);
  $("uf-cancel").addEventListener("click", () => $("user-dialog").close());
  $("users-filter").addEventListener("input", renderUsers);
}

// ---------------------------------------------------------------- first run (no accounts yet)

function showSetup(here) {
  $("login-form").hidden = true;
  $("login-title").textContent = here ? "Set up SEO Connect" : "Almost ready";
  $("login-lead").textContent = here
    ? "No accounts exist yet. Create the first admin account; you'll be signed in straight away."
    : "SEO Connect is installed but has no accounts yet.";
  $("setup-form").hidden = !here;
  $("setup-remote").hidden = here;
  setTimeout(() => (here ? $("setup-name") : null)?.focus(), 0);
}

function initSetup(onReady) {
  $("setup-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const box = $("setup-error");
    const name = $("setup-name").value.trim();
    const email = $("setup-email").value.trim();
    const password = $("setup-password").value;
    if (!name || !email || !password) return show(box, "Fill in your name, email and a password.", true);
    if (password !== $("setup-repeat").value) return show(box, "The passwords don't match.", true);
    const button = $("setup-submit");
    button.disabled = true;
    button.textContent = "Creating account…";
    try {
      const { user } = await api("/api/auth/setup", "POST", { name, email, password });
      event.target.reset();
      await setSignedIn(user, onReady);
    } catch (error) {
      show(box, error.message, true);
      if (error.status === 409) location.reload(); // someone finished setup first: show the sign-in form
    } finally {
      button.disabled = false;
      button.textContent = "Create admin account";
    }
  });
}

// ---------------------------------------------------------------- boot

/** Shows the sign-in screen until someone is signed in, then calls onReady() once. */
export async function bootAuth(onReady) {
  wrapFetch();
  initLogin(onReady);
  initSetup(onReady);
  initMenu();
  initAccount();
  initUsers();
  try {
    const res = await fetch("/api/auth/me");
    const data = await res.json().catch(() => ({}));
    if (data.user) return setSignedIn(data.user, onReady, data);
    if (res.ok && data.login_required === false) {
      document.body.dataset.auth = "open"; // login turned off (development)
      await loadSession(data);
      renderSwitcher();
      started = true;
      return onReady();
    }
    setSignedOut();
    if (data.setup_needed) showSetup(Boolean(data.setup_here));
  } catch {
    setSignedOut("Can't reach the server. Start it with: python server.py");
  }
}
