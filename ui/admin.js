// Administration > Roles (same structure as the marketing agent: roles table, role dialog, permissions dialog
// grouped by module) and Projects (Meta-style workspaces with an image). User-entered text via textContent only.

import { $, el } from "./common.js";
import { api, applyPermissions, can, currentProject, projectAvatar, show, switchProject, updateProjectInSession } from "./auth.js";
import { confirmDialog } from "./dialog.js";
import { pickImage } from "./images.js";

const ICON = {
  shield: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6z"/></svg>',
  key: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M17 6l3 3M14 9l2 2"/></svg>',
  edit: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/></svg>',
  trash: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/></svg>',
  chevron: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M9 6l6 6-6 6"/></svg>',
};
const iconNode = (name, cls = "icon") => { const s = el("span", { class: cls, "aria-hidden": "true" }); s.innerHTML = ICON[name]; return s; };
const TYPE_LABEL = { SUPER_ADMIN: "Super admin", ADMIN: "Admin", MARKETER: "Marketer", REVIEWER: "Reviewer", VIEWER: "Viewer" };

// ================================================================ roles

const rs = { roles: [], types: [], editing: null, perm: null };

export async function showRoles(keepMessage = false) {
  if (keepMessage !== true) show($("roles-msg"), "");
  try {
    const data = await api("/api/rbac");
    rs.roles = data.roles;
    rs.types = data.types;
  } catch (error) {
    show($("roles-msg"), error.message, true);
    return;
  }
  renderRoles();
}

function renderRoles() {
  const q = $("roles-search").value.trim().toLowerCase();
  const rows = rs.roles.filter((r) => !q || `${r.name} ${r.description || ""}`.toLowerCase().includes(q));
  $("roles-count").textContent = rs.roles.length;
  $("roles-rows").replaceChildren(...rows.map((r, i) => el("tr", {},
    el("td", { class: "num muted" }, i + 1),
    el("td", {}, el("div", { class: "role-cell" }, iconNode("shield", `role-icon${r.type === "SUPER_ADMIN" ? " is-super" : ""}`),
      el("div", { class: "role-text" }, el("b", {}, r.name, r.builtin ? el("span", { class: "role-tag" }, "Built-in") : ""),
        r.description ? el("span", { class: "muted small block" }, r.description) : ""))),
    el("td", {}, r.type ? el("span", { class: "pill pill-info" }, TYPE_LABEL[r.type] || r.type) : el("span", { class: "muted" }, "—")),
    el("td", { class: "num" }, r.users),
    el("td", {}, el("span", { class: `pill ${r.status !== false ? "pill-green" : "pill-slate"}` }, r.status !== false ? "Active" : "Inactive")),
    el("td", {}, el("div", { class: "row-actions" }, ...[
      can("USERS_ROLES_UPDATE") && !r.locked ? el("button", { type: "button", class: "btn btn-ghost btn-sm icon-only", title: "Edit role",
        "aria-label": `Edit ${r.name}`, onclick: () => openRole(r) }, iconNode("edit")) : null,
      el("button", { type: "button", class: "btn btn-ghost btn-sm icon-only", title: "Permissions",
        "aria-label": `Permissions for ${r.name}`, onclick: () => openPermissions(r) }, iconNode("key")),
      can("USERS_ROLES_DELETE") && !r.builtin ? el("button", { type: "button", class: "btn btn-ghost btn-sm icon-only danger", title: "Delete role",
        "aria-label": `Delete ${r.name}`, onclick: () => deleteRole(r) }, iconNode("trash")) : null,
    ].filter(Boolean))))));
  if (!rows.length) $("roles-rows").append(el("tr", {}, el("td", { colspan: "6", class: "muted center empty-row" }, "No roles match your search.")));
}

function openRole(role = null) {
  rs.editing = role;
  $("role-dialog-title").textContent = role ? "Edit role" : "Add role";
  $("rf-name").value = role?.name || "";
  $("rf-desc").value = role?.description || "";
  $("rf-type").replaceChildren(el("option", { value: "" }, "No type"),
    ...rs.types.filter((t) => t !== "SUPER_ADMIN" || role?.type === "SUPER_ADMIN").map((t) => el("option", { value: t }, TYPE_LABEL[t] || t)));
  $("rf-type").value = role?.type || "";
  $("rf-status").checked = role ? role.status !== false : true;
  show($("rf-msg"), "", true);
  $("role-dialog").showModal();
  $("rf-name").focus();
}

async function saveRole(event) {
  event.preventDefault();
  const body = { name: $("rf-name").value.trim(), description: $("rf-desc").value.trim(),
    type: $("rf-type").value || null, status: $("rf-status").checked };
  if (body.name.length < 2) { show($("rf-msg"), "Give the role a name (2 characters or more).", true); $("rf-name").focus(); return; }
  const button = event.target.querySelector("button[type=submit]");
  button.disabled = true;
  try {
    const saved = rs.editing ? await api(`/api/roles/${rs.editing.id}`, "PATCH", body) : await api("/api/roles", "POST", body);
    $("role-dialog").close();
    show($("roles-msg"), rs.editing ? `Saved “${saved.name}”.` : `Role “${saved.name}” created. Now choose its permissions.`);
    await showRoles(true);
    if (!rs.editing && can("USERS_ROLES_ASSIGN_PERMISSION")) openPermissions(saved);
  } catch (error) {
    show($("rf-msg"), error.message, true);
  } finally {
    button.disabled = false;
  }
}

async function deleteRole(role) {
  if (role.users) {
    await confirmDialog({ title: `“${role.name}” is in use`, confirmText: "OK", cancelText: "Close",
      message: `${role.users} ${role.users === 1 ? "person has" : "people have"} this role. Change their roles on the Users page first.` });
    return;
  }
  if (!await confirmDialog({ title: `Delete role “${role.name}”?`, message: "Its permissions are removed too. This can't be undone.",
    confirmText: "Delete role", danger: true })) return;
  try {
    await api(`/api/roles/${role.id}`, "DELETE");
    show($("roles-msg"), `Deleted “${role.name}”.`);
    showRoles(true);
  } catch (error) {
    show($("roles-msg"), error.message, true);
  }
}

// ---------------------------------------------------------------- permissions dialog (modules -> pages -> actions)

async function openPermissions(role) {
  rs.perm = null;
  show($("perm-msg"), "", true);
  $("perm-role").textContent = role.name;
  $("perm-summary").textContent = "";
  $("perm-note").hidden = true;
  $("perm-save").hidden = true;
  $("perm-modules").replaceChildren(el("p", { class: "muted small perm-loading" }, "Loading permissions…"));
  $("perm-dialog").showModal();
  try {
    const data = await api(`/api/roles/${role.id}/permissions`);
    const locked = data.role.locked;
    const everything = data.pages.flatMap((p) => p.page_actions.map((a) => a.id));
    rs.perm = { role: data.role, pages: data.pages, selected: new Set(locked ? everything : data.granted),
      original: new Set(locked ? everything : data.granted), locked,
      editable: !locked && can("USERS_ROLES_ASSIGN_PERMISSION"), open: new Set(data.pages.map((p) => p.module)) };
    $("perm-note").hidden = rs.perm.editable;
    $("perm-note").textContent = locked ? "Super Admin always has every permission, so it can't be changed."
      : "You can look at these permissions but not change them.";
    $("perm-save").hidden = !rs.perm.editable;
    renderPermissions();
  } catch (error) {
    $("perm-modules").replaceChildren();
    show($("perm-msg"), error.message, true);
  }
}

function setMany(ids, on) {
  const sel = rs.perm.selected;
  for (const id of ids) on ? sel.add(id) : sel.delete(id);
  if (on) { // granting anything on a page also grants seeing it
    for (const page of rs.perm.pages) {
      const view = page.page_actions.find((a) => a.action.action_code === "VIEW");
      if (view && page.page_actions.some((a) => sel.has(a.id))) sel.add(view.id);
    }
  }
  renderPermissions();
}

function toggleAction(page, pa) {
  const sel = rs.perm.selected;
  const view = page.page_actions.find((a) => a.action.action_code === "VIEW");
  if (sel.has(pa.id)) {
    sel.delete(pa.id);
    if (pa.action.action_code === "VIEW") page.page_actions.forEach((a) => sel.delete(a.id)); // can't act on a page you can't see
  } else {
    sel.add(pa.id);
    if (view) sel.add(view.id);
  }
  renderPermissions();
}

function renderPermissions() {
  const p = rs.perm;
  if (!p) return;
  const all = p.pages.flatMap((pg) => pg.page_actions.map((a) => a.id));
  $("perm-summary").textContent = `${all.filter((id) => p.selected.has(id)).length} of ${all.length} permissions granted`;
  const modules = [];
  for (const page of p.pages) {
    let m = modules.find((x) => x.key === page.module);
    if (!m) modules.push(m = { key: page.module, title: page.module_name, pages: [] });
    m.pages.push(page);
  }
  const allNone = (ids, label) => (p.editable ? el("span", { class: "all-none" },
    el("button", { type: "button", class: "link-btn", "aria-label": `Select all ${label}`, disabled: ids.every((id) => p.selected.has(id)),
      onclick: () => setMany(ids, true) }, "All"),
    el("button", { type: "button", class: "link-btn", "aria-label": `Clear all ${label}`, disabled: ids.every((id) => !p.selected.has(id)),
      onclick: () => setMany(ids, false) }, "None")) : "");
  $("perm-modules").replaceChildren(...modules.map((m) => {
    const ids = m.pages.flatMap((pg) => pg.page_actions.map((a) => a.id));
    const granted = ids.filter((id) => p.selected.has(id)).length;
    const open = p.open.has(m.key);
    const head = el("div", { class: "perm-module-head" },
      el("button", { type: "button", class: "perm-module-toggle", "aria-expanded": String(open),
        onclick: () => { open ? p.open.delete(m.key) : p.open.add(m.key); renderPermissions(); } },
      iconNode("chevron", `chev${open ? " is-open" : ""}`),
      el("b", {}, m.title),
      el("span", { class: `perm-count${granted === ids.length ? " is-full" : granted ? " is-some" : ""}` }, `${granted} / ${ids.length}`)),
      allNone(ids, m.title));
    const body = open ? el("div", { class: "perm-module-body" }, ...m.pages.map((page) => {
      const pids = page.page_actions.map((a) => a.id);
      return el("div", { class: "perm-page" },
        el("div", { class: "perm-page-name" }, el("span", {}, page.name), el("code", {}, page.page_code)),
        el("div", { class: "perm-chips" }, ...page.page_actions.map((pa) => {
          const on = p.selected.has(pa.id);
          return el("button", { type: "button", class: `perm-chip${on ? " is-on" : ""}`, title: pa.tag, "aria-pressed": String(on),
            disabled: !p.editable, onclick: () => toggleAction(page, pa) },
          el("span", { class: "perm-box", "aria-hidden": "true" }), pa.action.name);
        })),
        allNone(pids, page.name));
    })) : "";
    return el("section", { class: `perm-module${open ? " is-open" : ""}` }, head, body);
  }));
}

function permChanged() {
  const p = rs.perm;
  return Boolean(p && p.editable && (p.selected.size !== p.original.size || [...p.selected].some((id) => !p.original.has(id))));
}

async function savePermissions() {
  const p = rs.perm;
  if (!p) return;
  $("perm-save").disabled = true;
  try {
    const saved = await api(`/api/roles/${p.role.id}/permissions`, "PUT", { page_action_ids: [...p.selected] });
    rs.perm = null;
    $("perm-dialog").close();
    show($("roles-msg"), `Permissions saved for “${saved.name}”.`);
    showRoles(true);
  } catch (error) {
    show($("perm-msg"), error.message, true);
  } finally {
    $("perm-save").disabled = false;
  }
}

async function closePermissions() {
  if (permChanged() && !await confirmDialog({ title: "Discard your changes?", message: "The permissions you changed won't be saved.",
    confirmText: "Discard changes", cancelText: "Keep editing", danger: true })) return;
  rs.perm = null;
  $("perm-dialog").close();
}

// ================================================================ projects

const ps = { items: [], current: null, editing: null };
const COLORS = ["violet", "orange", "teal", "blue", "pink", "green"];

export async function showProjects(keepMessage = false) {
  if (keepMessage !== true) show($("projects-msg"), "");
  const params = new URLSearchParams(location.search);
  if (params.get("youtube")) { // back from Google: say how the YouTube connection went
    const ok = params.get("youtube") === "connected";
    show($("projects-msg"), ok ? "YouTube connected for this project." : "YouTube wasn't connected. Try again.", !ok);
    history.replaceState(null, "", `${location.pathname}#projects`);
  }
  try {
    const data = await api("/api/projects");
    ps.items = data.items;
    ps.current = data.current;
  } catch (error) {
    show($("projects-msg"), error.message, true);
    return;
  }
  renderProjects();
}

function postingChips(p) {
  const meta = p.posting?.facebook?.auto || p.posting?.instagram?.auto;
  return [el("span", { class: `pill ${p.youtube?.connected ? "pill-green" : "pill-slate"}` }, p.youtube?.connected ? "YouTube connected" : "YouTube not connected"),
    el("span", { class: `pill ${meta ? "pill-green" : "pill-slate"}` }, meta ? "Facebook & Instagram connected" : "Facebook & Instagram not connected")];
}

function renderProjects() {
  const current = currentProject()?.id || ps.current;
  $("projects-grid").replaceChildren(...ps.items.map((p) => el("article", { class: `card project-card${p.id === current ? " is-current" : ""}` },
    el("div", { class: "project-top" }, projectAvatar(p, "ps-avatar ps-avatar-lg"),
      el("div", { class: "project-title" }, el("h2", {}, p.name),
        el("p", { class: "muted small" }, p.brand_name || p.name, p.website ? " · " : "",
          p.website ? el("a", { href: p.website, target: "_blank", rel: "noopener noreferrer" }, p.website.replace(/^https?:\/\/(www\.)?/, "").replace(/\/$/, "")) : "")),
      p.id === current ? el("span", { class: "pill pill-brand" }, "Current") : "",
      p.default ? el("span", { class: "pill pill-slate" }, "Default") : ""),
    el("div", { class: "project-chips" }, ...postingChips(p)),
    (p.own_brand_terms?.length || p.competitor_terms?.length) ? el("p", { class: "muted small" },
      p.own_brand_terms?.length ? `Brand terms: ${p.own_brand_terms.join(", ")}` : "",
      p.own_brand_terms?.length && p.competitor_terms?.length ? " · " : "",
      p.competitor_terms?.length ? `Competitors: ${p.competitor_terms.join(", ")}` : "") : "",
    el("div", { class: "project-actions" }, ...[
      p.id !== current ? el("button", { type: "button", class: "btn btn-primary btn-sm", onclick: () => switchProject(p.id) }, "Switch to this project") : null,
      can("USERS_PROJECTS_UPDATE") ? el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => openProject(p) }, "Edit") : null,
      can("USERS_PROJECTS_DELETE") && !p.default ? el("button", { type: "button", class: "btn btn-ghost btn-sm danger", onclick: () => deleteProject(p) }, "Delete") : null,
    ].filter(Boolean)))));
}

function field(label, control, hint = "") {
  return el("label", { class: "sf-field" }, el("span", { class: "sf-label" }, label, hint ? el("span", { class: "hint" }, ` ${hint}`) : ""), control);
}

function imageField(p, msg) {
  const preview = projectAvatar(p || { name: "New project", color: "violet" }, "ps-avatar ps-avatar-xl");
  if (!p) return el("div", { class: "image-field" }, preview, el("div", { class: "image-field-text" }, el("b", {}, "Project image"),
    el("span", { class: "muted small block" }, "You can add an image after creating the project.")));
  const upload = el("button", { type: "button", class: "btn btn-ghost btn-sm" }, p.image ? "Change image" : "Upload image");
  const remove = p.image ? el("button", { type: "button", class: "btn btn-ghost btn-sm danger" }, "Remove") : null;
  const status = el("p", { class: "image-status", role: "status", hidden: true });
  const say = (text, isError = false) => { status.hidden = !text; status.textContent = text; status.classList.toggle("is-error", isError); };
  const setPreview = (image) => preview.replaceChildren(...projectAvatar({ ...p, image }, "ps-avatar ps-avatar-xl").childNodes);
  const wrap = el("div", { class: "image-field" }, preview, el("div", { class: "image-field-text" }, el("b", {}, "Project image"),
    el("span", { class: "muted small block" }, "JPEG, PNG or WebP, up to 5 MB. Shown on the project card and in the switcher."),
    el("div", { class: "ex-actions" }, ...[upload, remove].filter(Boolean)), status));
  upload.addEventListener("click", async () => {
    let image = null;
    try {
      image = await pickImage();
      if (!image) return;
    } catch (error) { say(error.message, true); return; }
    // show the chosen picture at once; it stays only if the upload succeeds
    preview.classList.add("has-image", "is-uploading");
    setPreview(image);
    upload.disabled = true; if (remove) remove.disabled = true;
    upload.textContent = "Uploading…"; say("");
    try {
      Object.assign(p, await api(`/api/projects/${p.id}/image`, "POST", { image }));
      wrap.replaceWith(imageField(p, msg)); // keeps whatever was typed in the rest of the form
      updateProjectInSession(p);
      showProjects(true);
    } catch (error) {
      preview.classList.remove("is-uploading");
      preview.classList.toggle("has-image", Boolean(p.image));
      setPreview(p.image);
      say(error.message, true);
      upload.disabled = false; if (remove) remove.disabled = false;
      upload.textContent = p.image ? "Change image" : "Upload image";
    }
  });
  remove?.addEventListener("click", async () => {
    remove.disabled = true;
    try {
      Object.assign(p, await api(`/api/projects/${p.id}/image`, "DELETE"));
      wrap.replaceWith(imageField(p, msg)); // keeps whatever was typed in the rest of the form
      updateProjectInSession(p);
      showProjects(true);
    } catch (error) { say(error.message, true); remove.disabled = false; }
  });
  return wrap;
}

function openProject(p = null, keepOpen = false) {
  ps.editing = p;
  const v = p || { color: COLORS[ps.items.length % COLORS.length] };
  const input = (key, attrs = {}) => el("input", { type: "text", name: key, value: Array.isArray(v[key]) ? v[key].join(", ") : (v[key] || ""), ...attrs });
  const colors = el("div", { class: "color-pick", role: "radiogroup", "aria-label": "Colour" }, ...COLORS.map((c) =>
    el("label", { class: `color-dot c-${c}`, title: c }, el("input", { type: "radio", name: "color", value: c, checked: v.color === c }), el("span", { class: "visually-hidden" }, c))));
  const token = el("input", { type: "password", name: "meta_page_access_token", autocomplete: "off",
    placeholder: p?.meta_page_access_token_set ? `Saved (${p.meta_page_access_token_hint || "hidden"}) · paste a new one to replace` : "Paste the page access token" });
  const clearToken = p?.meta_page_access_token_set
    ? el("label", { class: "check" }, el("input", { type: "checkbox", name: "clear_token" }), el("span", {}, "Remove the saved token")) : null;
  const yt = p ? el("div", { class: "rq-yt" }, el("span", { class: "rq-yt-name" }, "YouTube"),
    el("span", { class: "rq-yt-state" }, p.youtube?.connected ? `Connected${p.youtube.email ? ` as ${p.youtube.email}` : ""}` : "Not connected"),
    el("span", { class: "rq-yt-actions" }, el("a", { class: "btn btn-ghost btn-sm", href: `/api/youtube/connect?project=${encodeURIComponent(p.id)}&back=projects` },
      p.youtube?.connected ? "Switch account" : "Connect YouTube"))) : el("p", { class: "muted small" }, "Connect YouTube after creating the project.");
  const msg = el("p", { class: "form-error", hidden: true });
  $("project-form").replaceChildren(...[
    el("h3", {}, p ? `Edit ${p.name}` : "New project"),
    imageField(p, msg),
    el("fieldset", { class: "sf-group" }, el("legend", {}, "Brand"),
      el("div", { class: "sf-grid" },
        field("Project name *", input("name", { maxlength: "60", required: true, placeholder: "e.g. Abha Surgy" })),
        field("Brand name", input("brand_name", { maxlength: "80", placeholder: "e.g. Abha Surgy Centre" }), "used in replies"),
        el("div", { class: "wide" }, field("Website", input("website", { maxlength: "200", placeholder: "https://www.example.com" }))),
        field("Own brand terms", input("own_brand_terms", { placeholder: "e.g. abha, abha surgy" }), "comma separated"),
        field("Competitor names", input("competitor_terms", { placeholder: "Hospitals people compare you with" }), "comma separated"),
        el("div", { class: "wide" }, field("Specialty", input("specialty", { maxlength: "80", placeholder: "e.g. IVF and fertility care" }),
          "what the brand treats; AI writing and examples follow it")),
        field("Specialist to consult", input("specialist", { maxlength: "60", placeholder: "e.g. fertility specialist" }), "used in replies"),
        field("Example keywords", input("sample_keywords", { placeholder: "e.g. ivf, iui, pcos" }), "comma separated"),
        el("div", { class: "wide" }, field("Clinic facts for content",
          el("textarea", { name: "clinic_facts", rows: "10", maxlength: "6000", class: "facts-box",
            placeholder: "Centres and addresses, phone numbers, email, hours, doctors (name, role, qualifications)…" }, v.clinic_facts || ""),
          "blogs and the Claude skill use these instead of placeholders; keep them exactly right")),
        el("div", { class: "wide sf-field" }, el("span", { class: "sf-label" }, "Colour"), colors))),
    el("fieldset", { class: "sf-group" }, el("legend", {}, "Posting accounts"),
      el("p", { class: "muted small" }, "Replies from this project are posted only through these accounts, never another project's."),
      field("Facebook / Instagram page access token", token), clearToken, yt),
    msg,
    el("div", { class: "step-actions" },
      el("button", { type: "button", class: "btn btn-ghost", onclick: () => $("project-dialog").close() }, "Cancel"),
      el("button", { type: "submit", class: "btn btn-primary" }, p ? "Save project" : "Create project"))].filter(Boolean));
  $("project-form").onsubmit = (e) => saveProject(e, msg);
  if (!$("project-dialog").open) $("project-dialog").showModal();
  if (!keepOpen) $("project-form").querySelector("input[name=name]").focus();
}

async function saveProject(event, msg) {
  event.preventDefault();
  const form = new FormData(event.target);
  const body = {};
  for (const key of ["name", "brand_name", "website", "own_brand_terms", "competitor_terms", "color", "specialty", "specialist", "sample_keywords", "clinic_facts"]) {
    body[key] = (form.get(key) || "").trim();
  }
  if (body.name.length < 2) { msg.hidden = false; msg.textContent = "Give the project a name."; return; }
  const token = (form.get("meta_page_access_token") || "").trim();
  if (token) body.meta_page_access_token = token;
  if (form.get("clear_token")) body.meta_page_access_token = "";
  try {
    const saved = ps.editing ? await api(`/api/projects/${ps.editing.id}`, "PATCH", body) : await api("/api/projects", "POST", body);
    $("project-dialog").close();
    if (ps.editing) updateProjectInSession(saved);
    show($("projects-msg"), ps.editing ? `Saved ${saved.name}.` : `Created ${saved.name}. Give people access on the Users page, then switch to it from the header.`);
    showProjects(true);
  } catch (error) {
    msg.hidden = false;
    msg.textContent = error.message;
  }
}

async function deleteProject(p) {
  if (!await confirmDialog({ title: `Delete the project “${p.name}”?`, message: "Only empty projects can be deleted. People lose access to it at once.",
    confirmText: "Delete project", danger: true })) return;
  try {
    await api(`/api/projects/${p.id}`, "DELETE");
    show($("projects-msg"), `Deleted ${p.name}.`);
    showProjects(true);
  } catch (error) {
    show($("projects-msg"), error.message, true);
  }
}

export function initAdmin() {
  $("role-add").addEventListener("click", () => openRole());
  $("roles-refresh").addEventListener("click", () => showRoles());
  $("roles-search").addEventListener("input", renderRoles);
  $("role-form").addEventListener("submit", saveRole);
  $("rf-cancel").addEventListener("click", () => $("role-dialog").close());
  $("perm-save").addEventListener("click", savePermissions);
  $("perm-cancel").addEventListener("click", closePermissions);
  $("perm-dialog").addEventListener("cancel", (e) => { e.preventDefault(); closePermissions(); });
  $("project-add").addEventListener("click", () => openProject());
  applyPermissions();
}
