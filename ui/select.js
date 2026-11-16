// Themed dropdowns. Every native <select> stays in the page as the source of truth (code keeps reading and
// setting .value, swapping options and toggling .disabled, and listening for "change"); a button + listbox drawn
// in the theme sits in its place and mirrors it both ways. Long lists (districts, tehsils, states) get a filter box.
// Option text is inserted with textContent only.

const enhanced = new WeakMap();
const SEARCH_MIN = 9; // lists longer than this get a filter box
let current = null;   // the open dropdown: { select, menu, list, search, items, active, cleanup }
let uid = 0;

const CHEVRON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>';
const CHECK = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>';
const proto = HTMLSelectElement.prototype;
const nativeValue = Object.getOwnPropertyDescriptor(proto, "value");
const nativeIndex = Object.getOwnPropertyDescriptor(proto, "selectedIndex");

/** Upgrade every <select> under root, and any added later. */
export function initSelects(root = document) {
  root.querySelectorAll("select").forEach(enhance);
  new MutationObserver((records) => {
    for (const record of records) {
      for (const node of record.addedNodes) {
        if (node.nodeType !== 1) continue;
        if (node.matches("select")) enhance(node);
        else node.querySelectorAll?.("select").forEach(enhance);
      }
    }
  }).observe(document.body, { childList: true, subtree: true });
}

function labelText(select) {
  if (select.getAttribute("aria-label")) return select.getAttribute("aria-label");
  const wrapping = select.closest("label");
  if (!wrapping) return "";
  const copy = wrapping.cloneNode(true);
  copy.querySelectorAll("select, .cs, .hint").forEach((n) => n.remove());
  return copy.textContent.replace(/\s+/g, " ").trim();
}

function enhance(select) {
  if (enhanced.has(select) || select.multiple || select.closest(".cs")) return;
  const id = select.id || `cs-${++uid}`;
  const wrap = document.createElement("div");
  wrap.className = `cs ${select.className}`.trim();
  const trigger = document.createElement("button");
  trigger.type = "button";
  trigger.className = "cs-trigger";
  trigger.id = `${id}-cs`;
  trigger.setAttribute("role", "combobox");
  trigger.setAttribute("aria-haspopup", "listbox");
  trigger.setAttribute("aria-expanded", "false");
  const value = document.createElement("span");
  value.className = "cs-value";
  const chevron = document.createElement("span");
  chevron.className = "cs-chevron";
  chevron.innerHTML = CHEVRON; // static markup, no user data
  trigger.append(value, chevron);

  select.before(wrap);
  wrap.append(select, trigger);
  select.classList.add("cs-native");
  select.tabIndex = -1;
  select.setAttribute("aria-hidden", "true");

  // Labels: <label for=id> now points at the button; a wrapping label names it.
  document.querySelectorAll(`label[for="${CSS.escape(select.id)}"]`).forEach((l) => { if (select.id) l.htmlFor = trigger.id; });
  const name = labelText(select);
  if (name) trigger.setAttribute("aria-label", name);
  select.addEventListener("focus", () => trigger.focus()); // clicking a wrapping label focuses the hidden select

  const sync = () => {
    const option = select.options[nativeIndex.get.call(select)];
    value.textContent = option ? option.text : "";
    trigger.disabled = select.disabled;
    wrap.hidden = select.hidden;
    wrap.classList.toggle("is-empty", !option || option.value === "");
    if (current?.select === select) renderOptions();
  };
  // Code sets .value / .selectedIndex directly (no "change" event): mirror those too.
  Object.defineProperty(select, "value", {
    configurable: true,
    get() { return nativeValue.get.call(this); },
    set(v) { nativeValue.set.call(this, v); sync(); },
  });
  Object.defineProperty(select, "selectedIndex", {
    configurable: true,
    get() { return nativeIndex.get.call(this); },
    set(v) { nativeIndex.set.call(this, v); sync(); },
  });
  select.addEventListener("change", sync);
  new MutationObserver(sync).observe(select, {
    childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["disabled", "hidden", "selected", "label"],
  });

  trigger.addEventListener("click", () => (current?.select === select ? close(true) : open(select)));
  trigger.addEventListener("keydown", (e) => onTriggerKey(e, select));
  enhanced.set(select, { trigger, wrap, sync });
  sync();
}

// ---------------------------------------------------------------- open / close

function open(select) {
  close(false);
  const { trigger, wrap } = enhanced.get(select);
  if (trigger.disabled) return;
  const menu = document.createElement("div");
  menu.className = "cs-menu";
  const listId = `${trigger.id}-list`;
  let search = null;
  if (select.options.length > SEARCH_MIN) {
    search = document.createElement("input");
    search.type = "search";
    search.className = "cs-search";
    search.placeholder = "Search…";
    search.setAttribute("aria-label", "Filter options");
    search.setAttribute("aria-controls", listId);
    search.setAttribute("autocomplete", "off");
    menu.append(search);
  }
  const list = document.createElement("ul");
  list.className = "cs-list";
  list.id = listId;
  list.setAttribute("role", "listbox");
  if (trigger.getAttribute("aria-label")) list.setAttribute("aria-label", trigger.getAttribute("aria-label"));
  menu.append(list);
  (trigger.closest("dialog") || document.body).append(menu); // inside a modal dialog, stay in its top layer

  current = { select, menu, list, search, items: [], active: -1 };
  trigger.setAttribute("aria-expanded", "true");
  trigger.setAttribute("aria-controls", listId);
  wrap.classList.add("open");
  renderOptions();
  setActive(nativeIndex.get.call(select));
  place();

  const onDown = (e) => { if (!menu.contains(e.target) && !wrap.contains(e.target)) close(false); };
  const onMove = () => place();
  document.addEventListener("pointerdown", onDown, true);
  window.addEventListener("resize", onMove);
  window.addEventListener("scroll", onMove, true);
  current.cleanup = () => {
    document.removeEventListener("pointerdown", onDown, true);
    window.removeEventListener("resize", onMove);
    window.removeEventListener("scroll", onMove, true);
  };
  list.addEventListener("pointermove", (e) => {
    const li = e.target.closest(".cs-option");
    if (li && !li.hidden) setActive(Number(li.dataset.index), false);
  });
  list.addEventListener("pointerdown", (e) => e.preventDefault()); // keep focus where it is
  list.addEventListener("click", (e) => {
    const li = e.target.closest(".cs-option");
    if (li && li.getAttribute("aria-disabled") !== "true") choose(Number(li.dataset.index));
  });
  if (search) {
    search.addEventListener("input", filter);
    search.addEventListener("keydown", (e) => onMenuKey(e));
    search.focus();
  }
}

function close(refocus) {
  if (!current) return;
  const { select, menu, cleanup } = current;
  const { trigger, wrap } = enhanced.get(select);
  cleanup?.();
  menu.remove();
  trigger.setAttribute("aria-expanded", "false");
  trigger.removeAttribute("aria-activedescendant");
  trigger.removeAttribute("aria-controls");
  wrap.classList.remove("open");
  current = null;
  if (refocus) trigger.focus();
}

/** Below the field, or above it when there isn't room; never wider than the screen. */
function place() {
  if (!current) return;
  const { select, menu } = current;
  const rect = enhanced.get(select).trigger.getBoundingClientRect();
  const gap = 6;
  const below = window.innerHeight - rect.bottom - gap - 8;
  const above = rect.top - gap - 8;
  const up = below < 220 && above > below;
  const width = Math.min(Math.max(rect.width, 200), window.innerWidth - 16);
  menu.style.width = `${width}px`;
  menu.style.left = `${Math.min(Math.max(8, rect.left), window.innerWidth - width - 8)}px`;
  menu.style.maxHeight = `${Math.min(340, up ? above : below)}px`;
  menu.style.top = up ? "" : `${rect.bottom + gap}px`;
  menu.style.bottom = up ? `${window.innerHeight - rect.top + gap}px` : "";
  menu.classList.toggle("up", up);
}

// ---------------------------------------------------------------- options

function renderOptions() {
  const { select, list } = current;
  const selected = nativeIndex.get.call(select);
  current.items = [...select.options].map((option, index) => {
    const li = document.createElement("li");
    li.className = "cs-option";
    li.id = `${list.id}-${index}`;
    li.dataset.index = String(index);
    li.setAttribute("role", "option");
    li.setAttribute("aria-selected", String(index === selected));
    if (option.disabled) li.setAttribute("aria-disabled", "true");
    const text = document.createElement("span");
    text.className = "cs-option-text";
    text.textContent = option.text;
    const tick = document.createElement("span");
    tick.className = "cs-check";
    tick.innerHTML = CHECK; // static markup
    li.append(text, tick);
    return li;
  });
  list.replaceChildren(...current.items);
  if (current.search?.value) filter();
}

function filter() {
  const query = current.search.value.trim().toLowerCase();
  let first = -1;
  for (const li of current.items) {
    li.hidden = Boolean(query) && !li.textContent.toLowerCase().includes(query);
    if (!li.hidden && first < 0) first = Number(li.dataset.index);
  }
  current.list.querySelector(".cs-empty")?.remove();
  if (first < 0) {
    const none = document.createElement("li");
    none.className = "cs-empty";
    none.textContent = "No matches";
    current.list.append(none);
  }
  setActive(first);
}

function visible() {
  return current.items.filter((li) => !li.hidden && li.getAttribute("aria-disabled") !== "true").map((li) => Number(li.dataset.index));
}

function setActive(index, scroll = true) {
  if (!current) return;
  current.items.forEach((li) => li.classList.toggle("active", Number(li.dataset.index) === index));
  current.active = index;
  const holder = current.search || enhanced.get(current.select).trigger;
  const li = current.items[index];
  if (li) holder.setAttribute("aria-activedescendant", li.id);
  else holder.removeAttribute("aria-activedescendant");
  if (li && scroll) li.scrollIntoView({ block: "nearest" });
}

function choose(index) {
  const { select } = current;
  const changed = index !== nativeIndex.get.call(select);
  nativeIndex.set.call(select, index);
  close(true);
  enhanced.get(select).sync();
  if (changed) {
    select.dispatchEvent(new Event("input", { bubbles: true }));
    select.dispatchEvent(new Event("change", { bubbles: true }));
  }
}

// ---------------------------------------------------------------- keyboard

function move(step) {
  const order = visible();
  if (!order.length) return;
  const at = order.indexOf(current.active);
  const next = at < 0 ? (step > 0 ? 0 : order.length - 1) : Math.min(order.length - 1, Math.max(0, at + step));
  setActive(order[next]);
}

function onMenuKey(e) {
  const order = visible();
  switch (e.key) {
    case "ArrowDown": e.preventDefault(); move(1); break;
    case "ArrowUp": e.preventDefault(); move(-1); break;
    case "PageDown": e.preventDefault(); move(8); break;
    case "PageUp": e.preventDefault(); move(-8); break;
    case "Home": if (!current.search) { e.preventDefault(); setActive(order[0]); } break;
    case "End": if (!current.search) { e.preventDefault(); setActive(order[order.length - 1]); } break;
    case "Enter": e.preventDefault(); if (current.active >= 0) choose(current.active); break;
    case "Escape": e.preventDefault(); e.stopPropagation(); close(true); break;
    case "Tab": close(false); break;
    default: return false;
  }
  return true;
}

let typed = "";
let typedAt = 0;
function typeahead(select, key) {
  const now = Date.now();
  typed = now - typedAt > 700 ? key : typed + key;
  typedAt = now;
  const options = [...select.options];
  const start = (current ? current.active : nativeIndex.get.call(select)) + (typed.length === 1 ? 1 : 0);
  for (let i = 0; i < options.length; i++) {
    const index = (start + i) % options.length;
    if (!options[index].disabled && options[index].text.toLowerCase().startsWith(typed.toLowerCase())) return index;
  }
  return -1;
}

function onTriggerKey(e, select) {
  if (current?.select === select && !current.search) {
    if (onMenuKey(e)) return;
    if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      const hit = typeahead(select, e.key);
      if (hit >= 0) setActive(hit);
    }
    return;
  }
  if (["ArrowDown", "ArrowUp", "Enter", " "].includes(e.key) || (e.altKey && e.key === "ArrowDown")) {
    e.preventDefault();
    open(select);
  } else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
    const hit = typeahead(select, e.key); // closed: jump to the first option starting with that letter, like a native select
    if (hit >= 0 && hit !== nativeIndex.get.call(select)) {
      nativeIndex.set.call(select, hit);
      enhanced.get(select).sync();
      select.dispatchEvent(new Event("change", { bubbles: true }));
    }
  }
}
