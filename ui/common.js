// Shared helpers. All external text goes through el(), which only ever uses textContent.

export const LABELS = {
  google: "Google", reddit: "Reddit", quora: "Quora",
  youtube: "YouTube", instagram: "Instagram", facebook: "Facebook",
};

export const $ = (id) => document.getElementById(id);

export function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value == null || value === false) continue;
    if (key === "class") node.className = value;
    // style="" attributes are blocked by the Content-Security-Policy; the CSSOM (node.style) is not.
    else if (key === "style") node.style.cssText = String(value);
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : String(value));
  }
  for (const child of children.flat()) {
    if (child == null || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

/** Only http(s) links are rendered as links. Anything else (javascript:, data:) is dropped. */
export function safeUrl(value) {
  try {
    const url = new URL(value);
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : null;
  } catch {
    return null;
  }
}

export function link(href, text) {
  const url = safeUrl(href);
  return url ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, text) : el("span", {}, text);
}

export const dot = (platform) => el("span", { class: `dot p-${platform}`, "aria-hidden": "true" });
export const label = (platform) => LABELS[platform] || platform;

export function download(name, type, content) {
  const url = URL.createObjectURL(new Blob([content], { type }));
  const a = el("a", { href: url, download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function csvCell(value) {
  let text = value == null ? "" : String(value);
  if (/^[=+\-@\t\r]/.test(text)) text = `'${text}`; // stop spreadsheets executing scraped text as formulas
  return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

export function toCsv(rows, cols) {
  const lines = [cols.join(","), ...rows.map((r) => cols.map((c) => csvCell(r[c])).join(","))];
  return "﻿" + lines.join("\r\n"); // BOM so Excel reads UTF-8
}

export function slug(text) {
  return text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40) || "results";
}

export function describeError(detail) {
  if (!detail) return null;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((d) => d.msg?.replace(/^Value error, /, "")).filter(Boolean).join("; ");
  return null;
}

function wait(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(new DOMException("Cancelled", "AbortError"));
    const t = setTimeout(resolve, ms);
    signal?.addEventListener("abort", () => { clearTimeout(t); reject(new DOMException("Cancelled", "AbortError")); },
      { once: true });
  });
}

/**
 * A long action (audit, blog plan, campaign, social scan) as a server background job: start it, poll until it
 * is done, and return its result like a normal POST would. Aborting `signal` cancels the job on the server, so
 * no further API calls are made and nothing is saved. onTick(seconds) reports progress.
 */
export async function runJob(url, body, { signal, onTick } = {}) {
  const res = await fetch(`${url}${url.includes("?") ? "&" : "?"}job=1`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(describeError(data.detail) || `Server error ${res.status}`);
  if (res.status !== 202 || !data.id) return data; // the server answered directly
  const jobUrl = `/api/jobs/${data.id}`;
  const cancel = () => { fetch(jobUrl, { method: "DELETE" }).catch(() => {}); };
  signal?.addEventListener("abort", cancel, { once: true });
  try {
    for (let n = 0; ; n++) {
      await wait(n < 5 ? 1000 : 2500, signal);
      const r = await fetch(jobUrl, { signal });
      const job = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(describeError(job.detail) || `Server error ${r.status}`);
      onTick?.(job.seconds);
      if (job.status === "done") return job.result;
      if (job.status === "failed") throw new Error(job.error || "This failed on the server. Try again later.");
      if (job.status === "cancelled") throw new DOMException("Cancelled", "AbortError");
    }
  } finally {
    signal?.removeEventListener("abort", cancel);
  }
}

// Browser storage that belongs to a project (last searches, campaign territory, schema form…) gets the project
// as a suffix, so switching projects never shows another brand's leftovers. Set once the project is known.
let storageProject = "";
export function setStorageProject(id) { storageProject = id || ""; }
export const pkey = (key) => (storageProject ? `${key}@${storageProject}` : key);

/** True when the server runs with --dummy-data (local demo): pages open pre-filled and run once. */
let dummyAsked;
export const dummyMode = () => (dummyAsked ||= fetch("/api/platforms").then((r) => r.json())
  .then((d) => Boolean(d.dummy_data)).catch(() => false));
