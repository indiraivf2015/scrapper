// Themed place autocomplete for every input that used the browser's <datalist id="region-list"> (Keyword research,
// Keyword calendar, Social listening, Blog planner). The input stays a normal text box: people can still type any
// place; the list only suggests. Suggestions come from the same <datalist> (filled by keywords.js), as text only.

const MAX = 40;
let open = null; // { input, menu, list, items, active, cleanup }

export function initPlaceCombos() {
  for (const input of document.querySelectorAll('input[list="region-list"]')) enhance(input);
}

function options() {
  return [...document.querySelectorAll("#region-list option")].map((o) => ({ value: o.value, label: o.label || "",
    popular: o.dataset.popular === "1" }));
}

function matches(query) {
  const all = options();
  const q = query.trim().toLowerCase();
  if (!q) {
    const popular = all.filter((o) => o.popular);
    return (popular.length ? popular : all).slice(0, 12);
  }
  const starts = [];
  const words = [];
  const contains = [];
  for (const o of all) {
    const v = o.value.toLowerCase();
    if (v.startsWith(q)) starts.push(o);
    else if (v.split(/\s+/).some((w) => w.startsWith(q))) words.push(o);
    else if (v.includes(q) || o.label.toLowerCase().startsWith(q)) contains.push(o);
    if (starts.length >= MAX) break;
  }
  return [...starts, ...words, ...contains].slice(0, MAX);
}

function enhance(input) {
  input.removeAttribute("list"); // the browser's own list can't be styled
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-expanded", "false");
  input.setAttribute("autocomplete", "off");
  input.addEventListener("focus", () => show(input));
  input.addEventListener("click", () => { if (!open || open.input !== input) show(input); });
  input.addEventListener("input", (e) => { if (!e.detail?.fromCombo) show(input); });
  input.addEventListener("keydown", (e) => onKey(e, input));
  input.addEventListener("blur", () => setTimeout(() => { if (open?.input === input && document.activeElement !== input) close(); }, 120));
}

function show(input) {
  const found = matches(input.value);
  if (!open || open.input !== input) {
    close();
    const menu = document.createElement("div");
    menu.className = "cs-menu combo-menu";
    const list = document.createElement("ul");
    list.className = "cs-list";
    list.id = `${input.id}-combo`;
    list.setAttribute("role", "listbox");
    menu.append(list);
    (input.closest("dialog") || document.body).append(menu);
    list.addEventListener("pointerdown", (e) => e.preventDefault()); // keep focus in the input
    list.addEventListener("click", (e) => {
      const li = e.target.closest(".cs-option");
      if (li) choose(Number(li.dataset.index));
    });
    const onMove = () => place();
    const onDown = (e) => { if (!menu.contains(e.target) && e.target !== input) close(); };
    window.addEventListener("resize", onMove);
    window.addEventListener("scroll", onMove, true);
    document.addEventListener("pointerdown", onDown, true);
    open = { input, menu, list, items: [], active: -1, cleanup: () => {
      window.removeEventListener("resize", onMove);
      window.removeEventListener("scroll", onMove, true);
      document.removeEventListener("pointerdown", onDown, true);
    } };
    input.setAttribute("aria-expanded", "true");
    input.setAttribute("aria-controls", list.id);
  }
  open.items = found;
  open.active = -1;
  const lis = found.map((o, i) => {
    const li = document.createElement("li");
    li.className = "cs-option combo-option";
    li.id = `${open.list.id}-${i}`;
    li.dataset.index = String(i);
    li.setAttribute("role", "option");
    const name = document.createElement("span");
    name.className = "cs-option-text";
    name.textContent = o.value;
    li.append(name);
    if (o.label) {
      const sub = document.createElement("span");
      sub.className = "combo-sub";
      sub.textContent = o.label;
      li.append(sub);
    }
    return li;
  });
  if (!lis.length) {
    const none = document.createElement("li");
    none.className = "cs-empty";
    none.textContent = input.value.trim() ? "No match in the list. You can still use what you typed." : "Start typing a city, district or state.";
    lis.push(none);
  } else if (!input.value.trim()) {
    const head = document.createElement("li");
    head.className = "combo-head";
    head.textContent = "Popular places · type to search every city, district, area and state";
    lis.unshift(head);
  }
  open.list.replaceChildren(...lis);
  place();
}

function place() {
  if (!open) return;
  const r = open.input.getBoundingClientRect();
  const gap = 6;
  const below = window.innerHeight - r.bottom - gap - 8;
  const above = r.top - gap - 8;
  const up = below < 220 && above > below;
  const width = Math.min(Math.max(r.width, 260), window.innerWidth - 16);
  const m = open.menu.style;
  m.width = `${width}px`;
  m.left = `${Math.min(Math.max(8, r.left), window.innerWidth - width - 8)}px`;
  m.maxHeight = `${Math.min(320, up ? above : below)}px`;
  m.top = up ? "" : `${r.bottom + gap}px`;
  m.bottom = up ? `${window.innerHeight - r.top + gap}px` : "";
  open.menu.classList.toggle("up", up);
}

function setActive(i) {
  if (!open || !open.items.length) return;
  open.active = (i + open.items.length) % open.items.length;
  for (const li of open.list.querySelectorAll(".cs-option")) li.classList.toggle("active", Number(li.dataset.index) === open.active);
  const li = open.list.querySelector(`[data-index="${open.active}"]`);
  li?.scrollIntoView({ block: "nearest" });
  if (li) open.input.setAttribute("aria-activedescendant", li.id);
}

function choose(i) {
  if (!open) return;
  const o = open.items[i];
  const input = open.input;
  close();
  if (!o) return;
  input.value = o.value;
  input.dispatchEvent(new CustomEvent("input", { bubbles: true, detail: { fromCombo: true } }));
  input.dispatchEvent(new Event("change", { bubbles: true }));
}

function onKey(e, input) {
  if (e.key === "ArrowDown") { e.preventDefault(); if (!open) show(input); else setActive(open.active + 1); }
  else if (e.key === "ArrowUp") { if (open) { e.preventDefault(); setActive(open.active - 1); } }
  else if (e.key === "Enter" && open && open.active >= 0) { e.preventDefault(); choose(open.active); }
  else if (e.key === "Escape" && open) { e.preventDefault(); e.stopPropagation(); close(); }
  else if (e.key === "Tab") close();
}

function close() {
  if (!open) return;
  open.cleanup();
  open.menu.remove();
  open.input.setAttribute("aria-expanded", "false");
  open.input.removeAttribute("aria-activedescendant");
  open = null;
}
