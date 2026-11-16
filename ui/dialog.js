// Themed in-app dialogs instead of the browser's confirm()/prompt(), plus shared polish for every <dialog>.
// Messages may contain user or scraped text: inserted with textContent only (el()).

import { el } from "./common.js";

const ICONS = {
  danger: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 9v4M12 17h.01"/><path d="M10.3 3.9L1.8 18a2 2 0 001.7 3h17a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z"/></svg>',
  info: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 8h.01M11 12h1v4h1"/></svg>',
  question: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M9.1 9a3 3 0 015.8 1c0 2-3 3-3 3M12 17h.01"/></svg>',
};

function openModal(build) {
  return new Promise((resolve) => {
    const previous = document.activeElement;
    const dialog = el("dialog", { class: "app-modal", "aria-modal": "true" });
    let done = false;
    const finish = (value) => {
      if (done) return;
      done = true;
      dialog.classList.add("is-closing");
      setTimeout(() => { dialog.close(); dialog.remove(); previous?.focus?.(); }, 120);
      resolve(value);
    };
    const { body, focus, cancelValue } = build(finish);
    dialog.append(body);
    dialog.addEventListener("cancel", (e) => { e.preventDefault(); finish(cancelValue); }); // Escape
    dialog.addEventListener("click", (e) => { if (e.target === dialog) finish(cancelValue); }); // backdrop
    document.body.append(dialog);
    dialog.showModal();
    requestAnimationFrame(() => focus?.focus());
  });
}

function head(kind, title, message) {
  const icon = el("span", { class: `app-modal-icon ${kind}` });
  icon.innerHTML = ICONS[kind] || ICONS.info; // static markup, no user data
  return el("div", { class: "app-modal-head" }, icon,
    el("div", { class: "app-modal-text" }, el("h2", { class: "app-modal-title" }, title),
      message ? el("p", { class: "app-modal-message" }, message) : null));
}

/** Ask for a yes/no decision. Resolves true when confirmed. */
export function confirmDialog({ title, message = "", confirmText = "Confirm", cancelText = "Cancel", danger = false } = {}) {
  return openModal((finish) => {
    const ok = el("button", { type: "button", class: `btn ${danger ? "btn-danger" : "btn-primary"}`, onclick: () => finish(true) }, confirmText);
    const cancel = el("button", { type: "button", class: "btn btn-ghost", onclick: () => finish(false) }, cancelText);
    const body = el("div", { class: "app-modal-card", role: "alertdialog" },
      head(danger ? "danger" : "question", title, message),
      el("div", { class: "app-modal-actions" }, cancel, ok));
    return { body, focus: danger ? cancel : ok, cancelValue: false };
  });
}

/** Ask for one value. Resolves the trimmed text, or null when cancelled. `validate` returns an error message or "". */
export function promptDialog({ title, message = "", label = "", placeholder = "", value = "", type = "text",
  confirmText = "Save", cancelText = "Cancel", optional = false, validate = null, hint = "" } = {}) {
  return openModal((finish) => {
    const id = `app-prompt-${Date.now()}`;
    const input = el("input", { id, type, value, placeholder, autocomplete: type === "password" ? "new-password" : "off" });
    const error = el("p", { class: "field-error", role: "alert" });
    const submit = (e) => {
      e.preventDefault();
      const text = input.value.trim();
      let problem = "";
      if (!text && !optional) problem = "This field is required.";
      else if (validate) problem = validate(text);
      if (problem) { error.textContent = problem; input.setAttribute("aria-invalid", "true"); input.focus(); return; }
      finish(text);
    };
    input.addEventListener("input", () => { error.textContent = ""; input.removeAttribute("aria-invalid"); });
    const form = el("form", { class: "app-modal-card", novalidate: true },
      head("info", title, message),
      el("label", { class: "sf-field app-modal-field", for: id }, label ? el("span", { class: "sf-label" }, label) : null, input,
        hint ? el("span", { class: "hint muted small" }, hint) : null, error),
      el("div", { class: "app-modal-actions" },
        el("button", { type: "button", class: "btn btn-ghost", onclick: () => finish(null) }, cancelText),
        el("button", { type: "submit", class: "btn btn-primary" }, confirmText)));
    form.addEventListener("submit", submit);
    return { body: form, focus: input, cancelValue: null };
  });
}

/** Every page dialog (user, project, role, permissions…) gets a close button and the shared look. */
export function enhanceDialogs(root = document) {
  for (const dialog of root.querySelectorAll("dialog:not(.app-modal)")) {
    if (dialog.dataset.enhanced) continue;
    dialog.dataset.enhanced = "1";
    dialog.classList.add("page-modal");
    // Same path as Escape: a page can veto the close (e.g. "discard your changes?") by cancelling the event.
    const close = el("button", { type: "button", class: "modal-close", "aria-label": "Close", title: "Close",
      onclick: () => { if (dialog.dispatchEvent(new Event("cancel", { cancelable: true }))) dialog.close(); } });
    close.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>';
    // Only the middle scrolls: the close button stays put, the title and buttons stick to the top and bottom.
    const scroll = el("div", { class: "page-modal-scroll" });
    scroll.append(...dialog.childNodes);
    dialog.append(close, scroll); // forms don't close on an outside click: typed details would be lost
  }
}
