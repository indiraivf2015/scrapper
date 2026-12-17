// Campaign planner > Blog articles: writes every blog slot in full (two at a time), shows each article inside
// its slot, and downloads them as Markdown or HTML. Article text is model output: rendered with textContent only.

import { $, describeError, download, el, slug } from "./common.js";
import { can } from "./auth.js";
import { confirmDialog } from "./dialog.js";

const bs = { plan: null, items: [], state: [], ctrl: null, running: false, onChange: null };

/** Called after a plan is rendered. Starts writing straight away when `auto` (blog channel). */
export function setupBlogs(result, { auto = false } = {}) {
  stopBlogs();
  const isBlog = result?.channel === "blog";
  $("cp-blogs").hidden = !isBlog;
  if (!isBlog) return;
  bs.plan = result;
  bs.items = result.plan.items;
  // articles written earlier are saved with the campaign: shown as ready, never paid for twice
  bs.state = bs.items.map((it) => (it.blog_article ? { status: "ready", data: it.blog_article, error: "" }
    : { status: "waiting", data: null, error: "" }));
  bs.items.forEach((_, i) => renderBlog(i));
  progress();
  const todo = bs.state.filter((s) => s.status !== "ready").length;
  if (auto && todo && can("CAMPAIGNS_PLANNER_RUN")) {
    void confirmDialog({ title: `Write all ${todo} blog articles now?`,
      message: "Each article is a paid Claude API request (about 1–3 minutes each, two at a time). You can also write them one by one from each slot, or later with “Write all blogs”.",
      confirmText: "Write them" }).then((ok) => { if (ok) void writeAll(); });
  }
}

/** Keep a written article with its slot in the saved campaign. */
async function saveArticle(i, article) {
  if (!bs.plan?.id) return;
  try {
    const res = await fetch(`/api/campaigns/${encodeURIComponent(bs.plan.id)}/items/${i}/article`, {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ article }) });
    if (res.ok) bs.items[i].blog_article = article;
  } catch { /* the article stays on screen; it just isn't kept */ }
}

export function initBlogs() {
  $("cp-blog-all").addEventListener("click", () => writeAll());
  $("cp-blog-stop").addEventListener("click", stopBlogs);
  $("cp-blog-md").addEventListener("click", () => downloadAll("md"));
  $("cp-blog-html").addEventListener("click", () => downloadAll("html"));
}

/** The slot card asks for its blog box (only on blog plans). */
export function blogBox(i) {
  return el("div", { class: "blog-box", id: `blog-${i}` });
}

function stopBlogs() {
  bs.ctrl?.abort();
  bs.running = false;
  bs.state.forEach((s) => { if (s.status === "writing") s.status = "waiting"; });
  bs.state.forEach((_, i) => renderBlog(i));
  progress();
}

async function writeAll() {
  if (bs.running) return;
  bs.running = true;
  bs.ctrl = new AbortController();
  progress();
  const queue = bs.state.map((s, i) => i).filter((i) => bs.state[i].status !== "ready");
  const worker = async () => {
    while (bs.running && queue.length) await writeOne(queue.shift());
  };
  await Promise.all([worker(), worker()]); // two at a time (the server allows two per user)
  bs.running = false;
  progress();
}

async function writeOne(i, refresh = false) {
  const s = bs.state[i];
  s.status = "writing";
  s.error = "";
  renderBlog(i);
  progress();
  const p = bs.plan.plan;
  try {
    s.data = await requestBlog(bs.items[i], { month: bs.plan.month, territory: bs.plan.territory.label,
      tone: p.strategy.tone, language_plan: p.strategy.language_plan, regional_hook: p.strategy.regional_hook }, bs.ctrl?.signal, refresh);
    s.status = "ready";
    void saveArticle(i, s.data);
  } catch (err) {
    if (err.name === "AbortError") { s.status = "waiting"; } else { s.status = "failed"; s.error = err.message; }
  }
  renderBlog(i);
  progress();
}

/** Ask the server to write one article. `slot` = a plan slot or calendar item; `ctx` = month, territory, tone… */
export async function requestBlog(slot, ctx, signal, refresh = false) {
  const res = await fetch("/api/campaign/blog", {
    method: "POST", headers: { "Content-Type": "application/json" }, signal,
    body: JSON.stringify({ slot, ...ctx, refresh }),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(describeError(body.detail) || `Server error ${res.status}`);
  return body;
}

function progress() {
  const total = bs.state.length;
  const ready = bs.state.filter((s) => s.status === "ready").length;
  const writing = bs.state.filter((s) => s.status === "writing").length;
  const failed = bs.state.filter((s) => s.status === "failed").length;
  const words = bs.state.reduce((n, s) => n + (s.data?.word_count || 0), 0);
  $("cp-blog-progress").textContent = !total ? "" : [
    `${ready} of ${total} written`, writing ? `${writing} being written (about 1–3 minutes each)` : "",
    failed ? `${failed} failed` : "", words ? `${words.toLocaleString()} words` : ""].filter(Boolean).join(" · ");
  $("cp-blog-all").hidden = bs.running;
  $("cp-blog-all").textContent = ready && ready < total ? "Write the rest" : ready === total && total ? "All written" : "Write all blogs";
  $("cp-blog-all").disabled = (ready === total && total > 0) || !can("CAMPAIGNS_PLANNER_RUN");
  $("cp-blog-stop").hidden = !bs.running;
  $("cp-blog-md").disabled = $("cp-blog-html").disabled = !ready;
}

// ---------------------------------------------------------------- one article in its slot

function renderBlog(i) {
  const box = document.getElementById(`blog-${i}`);
  if (!box) return;
  const s = bs.state[i];
  if (s.status === "waiting") {
    box.replaceChildren(el("div", { class: "blog-status" }, el("span", { class: "muted" }, "Blog not written yet."),
      can("CAMPAIGNS_PLANNER_RUN") ? el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => { bs.ctrl ||= new AbortController(); void writeOne(i); } }, "Write this blog") : null));
    return;
  }
  if (s.status === "writing") {
    box.replaceChildren(el("div", { class: "blog-status" }, el("span", { class: "spinner", "aria-hidden": "true" }),
      el("span", {}, "Writing the full article in a natural voice, then checking it for AI-sounding phrases and NMC claims…")));
    return;
  }
  if (s.status === "failed") {
    box.replaceChildren(el("div", { class: "blog-status is-error" }, el("span", {}, `Couldn't write this blog: ${s.error}`),
      el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => { bs.ctrl ||= new AbortController(); void writeOne(i); } }, "Try again")));
    return;
  }
  box.replaceChildren(...articleView(s.data, can("CAMPAIGNS_PLANNER_RUN")
    ? () => { bs.ctrl ||= new AbortController(); void writeOne(i, true); } : null));
}

/** The finished article: meta, checks, the article itself and copy / download / rewrite buttons. */
export function articleView(a, onRewrite = null) {
  const flags = [...(a.nmc_check || []).map((h) => `NMC: “${h.match}” ${h.issue}`),
                 ...(a.style_check || []).map((t) => `Sounds machine-written: ${t}`)];
  return [
    el("div", { class: "blog-head" },
      el("div", {}, el("h5", {}, "Full blog article"),
        el("p", { class: "muted small" }, `${a.word_count.toLocaleString()} words · ${a.format}`, a.revised ? " · rewritten once to sound more natural" : "",
          a.cached ? " · saved copy" : "")),
      el("div", { class: "blog-pills" },
        el("span", { class: `pill ${a.compliance.verdict === "GREEN" ? "pill-green" : "pill-amber"}` }, a.compliance.verdict === "GREEN" ? "NMC: ready for review" : "NMC: needs checks"),
        el("span", { class: `pill ${a.style_check?.length ? "pill-amber" : "pill-green"}` }, a.style_check?.length ? "Some AI phrasing left" : "Reads human"))),
    el("dl", { class: "brief blog-meta" },
      el("dt", {}, "Meta title"), el("dd", {}, a.meta_title, el("span", { class: "muted small" }, ` ${a.meta_title.length}/60`)),
      el("dt", {}, "Meta description"), el("dd", {}, a.meta_description, el("span", { class: "muted small" }, ` ${a.meta_description.length}/155`)),
      el("dt", {}, "URL"), el("dd", {}, el("code", {}, `/${a.slug}`)),
      el("dt", {}, "Featured image"), el("dd", {}, a.image.direction, el("span", { class: "muted small block" }, `Alt text: ${a.image.alt_text}`))),
    flags.length ? el("div", { class: "nmc-warn" }, el("strong", {}, "Check before publishing:"), el("ul", {}, ...flags.map((f) => el("li", {}, f)))) : "",
    a.placeholders?.length ? el("p", { class: "small" }, el("strong", {}, "Fill in: "), a.placeholders.join(" · ")) : "",
    el("details", { class: "blog-article-wrap", open: true },
      el("summary", {}, "Read the article"),
      el("article", { class: "blog-article" }, el("h1", {}, a.h1), ...markdownNodes(a.body_markdown))),
    a.compliance.notes ? el("p", { class: "muted small" }, el("strong", {}, "Compliance notes: "), a.compliance.notes) : "",
    el("div", { class: "ex-actions blog-actions" },
      el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: (e) => copy(e.currentTarget, toMarkdown(a)) }, "Copy (Markdown)"),
      el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => download(`${a.slug || slug(a.h1)}.md`, "text/markdown", toMarkdown(a)) }, "Download .md"),
      el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: () => download(`${a.slug || slug(a.h1)}.html`, "text/html", toHtmlDoc([a])) }, "Download .html"),
      onRewrite ? el("button", { type: "button", class: "btn btn-ghost btn-sm", onclick: onRewrite }, "Rewrite") : null)];
}

async function copy(button, text) {
  try {
    await navigator.clipboard.writeText(text);
    const label = button.textContent;
    button.textContent = "Copied";
    setTimeout(() => { button.textContent = label; }, 1500);
  } catch { /* clipboard blocked: the download buttons still work */ }
}

// ---------------------------------------------------------------- Markdown (safe: DOM nodes, textContent only)

function inline(text) {
  const out = [];
  const re = /\*\*([^*]+)\*\*|_([^_]+)_|\*([^*]+)\*/g;
  let last = 0;
  let m;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    out.push(m[1] ? el("strong", {}, m[1]) : el("em", {}, m[2] || m[3]));
    last = re.lastIndex;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

function markdownNodes(md) {
  const nodes = [];
  let list = null;
  let para = [];
  const flushPara = () => { if (para.length) { nodes.push(el("p", {}, ...inline(para.join(" ")))); para = []; } };
  const flushList = () => { if (list) { nodes.push(list); list = null; } };
  for (const raw of (md || "").split(/\r?\n/)) {
    const line = raw.trim();
    const h = line.match(/^(#{1,4})\s+(.*)$/);
    const ul = line.match(/^[-*]\s+(.*)$/);
    const ol = line.match(/^\d+[.)]\s+(.*)$/);
    if (!line) { flushPara(); flushList(); continue; }
    if (h) { flushPara(); flushList(); nodes.push(el(`h${Math.min(6, h[1].length + 1)}`, {}, ...inline(h[2]))); continue; }
    if (ul || ol) {
      flushPara();
      const tag = ul ? "ul" : "ol";
      if (!list || list.tagName.toLowerCase() !== tag) { flushList(); list = el(tag, {}); }
      list.append(el("li", {}, ...inline((ul || ol)[1])));
      continue;
    }
    flushList();
    para.push(line);
  }
  flushPara();
  flushList();
  return nodes;
}

// ---------------------------------------------------------------- downloads

const toMarkdown = (a) => [
  "---", `title: "${a.meta_title.replace(/"/g, "'")}"`, `description: "${a.meta_description.replace(/"/g, "'")}"`,
  `slug: ${a.slug}`, a.date ? `date: ${a.date}` : "", `image_alt: "${a.image.alt_text.replace(/"/g, "'")}"`, "---", "",
  `# ${a.h1}`, "", a.body_markdown.trim(), ""].filter((x) => x !== "").join("\n").replace("---\n#", "---\n\n#") + "\n";

const esc = (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

function mdToHtml(md) {
  const holder = document.createElement("div");
  holder.append(...markdownNodes(md));
  return holder.innerHTML; // built from text nodes above, so already escaped
}

function toHtmlDoc(articles) {
  const parts = articles.map((a) => {
    const faq = a.faq?.length ? `<script type="application/ld+json">${esc(JSON.stringify({ "@context": "https://schema.org", "@type": "FAQPage",
      mainEntity: a.faq.map((f) => ({ "@type": "Question", name: f.question, acceptedAnswer: { "@type": "Answer", text: f.answer } })) })).replace(/&quot;/g, '"')}</script>` : "";
    return `<article>
<!-- meta title: ${esc(a.meta_title)} | meta description: ${esc(a.meta_description)} | url: /${esc(a.slug)} -->
<h1>${esc(a.h1)}</h1>
${mdToHtml(a.body_markdown)}
${faq}
</article>`;
  });
  return `<!doctype html><html lang="en-IN"><head><meta charset="utf-8"><title>${esc(articles.length === 1 ? articles[0].meta_title : "Blog articles")}</title>
${articles.length === 1 ? `<meta name="description" content="${esc(articles[0].meta_description)}">` : ""}
<style>body{font-family:system-ui,sans-serif;max-width:760px;margin:40px auto;padding:0 16px;line-height:1.65;color:#1d2433}
h1{font-size:30px;line-height:1.25}h2{margin-top:32px}article+article{margin-top:64px;padding-top:32px;border-top:1px solid #ddd}</style>
</head><body>
${parts.join("\n")}
</body></html>
`;
}

/** Several articles in one file: Markdown (separated by ---) or one HTML page. */
export function downloadArticles(articles, stem, kind) {
  if (!articles.length) return;
  if (kind === "md") download(`${stem}.md`, "text/markdown", articles.map(toMarkdown).join("\n\n---\n\n"));
  else download(`${stem}.html`, "text/html", toHtmlDoc(articles));
}

function downloadAll(kind) {
  const ready = bs.state.filter((s) => s.status === "ready").map((s) => s.data);
  downloadArticles(ready, `blogs-${slug(bs.plan.territory.label)}-${bs.plan.month}`, kind);
}
