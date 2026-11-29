"use strict";
// Documentation pages: a "Run this query" link under every query example, and
// the per-corpus tables on the reference page (from /api/corpora).
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
};

const corpus = document.body.dataset.corpus;
for (const pre of document.querySelectorAll("pre.query")) {
  const p = el("p", "run-link");
  const a = el("a", null, "▶ Run this query");
  a.href = `/?corpus=${encodeURIComponent(corpus)}&q=${encodeURIComponent(pre.textContent.trim() + "\n")}`;
  p.append(a);
  pre.after(p);
}

// a count in the text that runs its query: <a class="count" data-query="...">
// (data-corpus on the link for another corpus than the page's)
for (const a of document.querySelectorAll("a[data-query]")) {
  const c = a.dataset.corpus || corpus;
  a.href = `/?corpus=${encodeURIComponent(c)}&q=${encodeURIComponent(a.dataset.query.trim() + "\n")}`;
  a.title = `Run: ${a.dataset.query.trim().replace(/\n+/g, " / ")}`;
}

async function corpusTables() {
  const attrs = document.getElementById("attributes-table");
  const list = document.getElementById("corpora-list");
  if (!attrs && !list) return;
  let corpora;
  try { corpora = (await (await fetch("/api/corpora")).json()).corpora; }
  catch { if (attrs) attrs.textContent = "Could not load the corpus list."; return; }
  if (attrs) {
    // one collapsible section per corpus: attribute, meaning; attributes of
    // single sentences (e.g. the fitt of the Heliand) are marked as such
    attrs.replaceChildren();
    for (const c of corpora) {
      const d = el("details", "attr-corpus");
      if (c.id.startsWith("icepahc-v2024")) d.open = true;
      d.append(el("summary", null, `${c.name} ${c.version}`));
      const t = el("table", "attrs");
      for (const a of c.attributes) {
        const tr = el("tr");
        const name = el("td");
        name.append(el("code", null, a.name));
        if (a.level === "tree") name.append(el("span", "per-tree", "per sentence"));
        tr.append(name, el("td", null, a.description || ""));
        t.append(tr);
      }
      d.append(t);
      attrs.append(d);
    }
  }
  if (list) {
    list.replaceChildren();
    for (const c of corpora) {
      const d = el("div", "corpus-cite");
      d.append(el("b", null, `${c.name} ${c.version}`));
      d.append(el("span", null, c.citation ? c.citation.apa : `No citation recorded (${c.license}).`));
      list.append(d);
    }
  }
}
corpusTables();

// On the user's own server, an open documentation page keeps it from
// stopping as unused; the public site says local: false
(async () => {
  try {
    const r = await (await fetch("/api/corpora")).json();
    if (r.local) setInterval(() => { fetch("/api/local/heartbeat", { method: "POST" }).catch(() => {}); }, 60_000);
  } catch { /* nothing to keep alive */ }
})();
