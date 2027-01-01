"use strict";
// Treebank Studio web interface. All corpus text (labels, words, metadata) is
// inserted with textContent, never innerHTML.

const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = String(text);
  return e;
};
const fmt = (n) => (n === null || n === undefined ? "" : Number(n).toLocaleString("en-US"));
const store = {
  get(k) { try { return localStorage.getItem("tbs:" + k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem("tbs:" + k, v); } catch { /* private mode */ } },
};

// A random key for this browser, sent with every request: the server's
// limits per visitor go by it, so that a class behind one address is not
// one visitor (web/jobs.py). It identifies nothing else and is not logged.
const clientKey = (() => {
  let k = store.get("client");
  if (!k || !/^[0-9a-f]{32}$/.test(k)) {
    const b = new Uint8Array(16);
    crypto.getRandomValues(b);
    k = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
    store.set("client", k);
  }
  return k;
})();

const state = { corpora: [], job: null, offset: 0, total: 0, polling: null, summary: null };
const PAGE = 20;
const MAX_PAGE = 200;     // the server's largest page

async function api(path, opts = {}) {
  const res = await fetch(path, { ...opts, headers: { ...(opts.headers || {}), "X-TBS-Client": clientKey } });
  let body = null;
  try { body = await res.json(); } catch { /* not json */ }
  if (!res.ok) throw new Error((body && body.error) || res.statusText);
  return body;
}

// ---------------------------------------------------------------- setup
// On the user's own server (treebankstudio on their computer), an open page
// keeps the server from stopping as unused
function keepAlive() {
  setInterval(() => { fetch("/api/local/heartbeat", { method: "POST" }).catch(() => {}); }, 60_000);
}

async function init() {
  const { corpora, relations, local } = await api("/api/corpora");
  if (local) {
    keepAlive();
    $("corpora-link").hidden = false;      // the user's own corpora (corpora.html)
  }
  state.corpora = corpora;
  const sel = $("corpus");
  // corpora marked listed = "older" in their manifest go into a group at the
  // end (IcePaHC 0.1-0.5: kept for old results, rarely searched)
  const older = el("optgroup");
  older.label = "Older versions";
  for (const c of corpora) {
    (c.listed === "older" ? older : sel).append(new Option(`${c.name} ${c.version}`, c.id));
  }
  if (older.children.length) sel.append(older);
  // the user's own corpora that cannot be searched: built by an older version, say
  const mine = local ? await api("/api/local/corpora").catch(() => null) : null;
  const unusable = (mine ? mine.corpora : []).filter((c) => !corpora.some((x) => x.id === c.id));
  if (unusable.length) {
    const ids = unusable.map((c) => c.id).join(", ");
    showError(`Cannot be searched now: ${ids}. The Corpora page (link at the top) says why, and can rebuild `
      + `${unusable.length === 1 ? "its index" : "their indexes"}.`);
  } else if (!corpora.length) {
    showError("No corpora are available on this server at the moment.");
  }
  // a link from the documentation can say which corpus and query to load
  const params = new URLSearchParams(location.search);
  const wanted = params.get("corpus") || store.get("corpus");
  if (wanted && corpora.some((c) => c.id === wanted)) sel.value = wanted;
  else {
    const ice = corpora.find((c) => c.id.startsWith("icepahc-v2024"));
    if (ice) sel.value = ice.id;
  }
  setupHighlighting(relations);
  await loadExamples();
  if (params.get("q")) {
    $("query").value = params.get("q");
    history.replaceState(null, "", location.pathname);   // a reload keeps the user's edits
  } else {
    // the last query that was run, if it was run on the corpus now selected;
    // else an example for this corpus (a query for another corpus may use
    // labels and text attributes that this one does not have; it is still
    // under Recent). Queries stored before the corpus was stored with them:
    // not if they are an example for other corpora only.
    let last = store.get("query") || "";
    const lastCorpus = store.get("query-corpus");
    if (lastCorpus ? lastCorpus !== sel.value : last && await exampleOfOtherCorpora(last)) last = "";
    $("query").value = last || defaultExample()?.query || "";
  }
  highlight();

  $("examples").addEventListener("change", () => {
    const e = state.examples.find((x) => x.id === $("examples").value);
    if (e) { $("query").value = e.query; highlight(); }
    $("query").focus();
  });
  $("query").addEventListener("input", syncExampleMenu);
  syncExampleMenu();
  sel.addEventListener("change", async () => {
    store.set("corpus", sel.value);
    // an untouched example from the previous corpus is replaced by one that
    // works for the new corpus; a query the user wrote is kept
    const wasExample = state.examples.some((e) => e.query === $("query").value) || !$("query").value.trim();
    await loadExamples();
    if (wasExample && state.examples.length) { $("query").value = defaultExample().query; highlight(); }
    syncExampleMenu();
    corpusCard();
  });
  $("run").addEventListener("click", run);
  $("clear").addEventListener("click", clearQuery);
  $("cancel").addEventListener("click", cancel);
  $("query").addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); run(); }
    if (ev.key === "Tab" && !ev.shiftKey) {       // indent instead of leaving the editor
      ev.preventDefault();
      const t = ev.target, s = t.selectionStart;
      t.setRangeText("    ", s, t.selectionEnd, "end");
      highlight();
    }
  });
  $("more").addEventListener("click", () => loadResults(false));
  setupInfiniteScroll();
  setupResultsPeek();
  $("query").addEventListener("input", fitEditor);
  // the two view options change the results in place, without emptying the
  // list first (which made the page collapse and redraw)
  $("anchor-only").addEventListener("change", refreshResults);
  $("lemmas").addEventListener("change", showLemmas);
  $("download-xlsx").addEventListener("click", downloadXlsx);
  $("download").addEventListener("click", askBeforeLargeTsv);
  showLemmas();
  for (const b of document.querySelectorAll("nav.tabs button")) {
    b.addEventListener("click", () => showTab(b.dataset.tab));
  }
  setupCiteDialog();
  setupRecent();
  $("copy-link").addEventListener("click", copyLink);
  corpusCard();
}

// ---------------------------------------------------------------- sharing and history
// A link that opens the current query on the current corpus (?corpus=&q=).
async function copyLink() {
  const url = `${location.origin}/?corpus=${encodeURIComponent($("corpus").value)}` +
              `&q=${encodeURIComponent($("query").value)}`;
  const note = $("link-note");
  try {
    await navigator.clipboard.writeText(url);
    note.textContent = "Link copied";
  } catch {
    note.textContent = "Copy this link: " + url;
  }
  clearTimeout(state.noteTimer);
  state.noteTimer = setTimeout(() => { note.textContent = "Ctrl+Enter to run"; }, 4000);
}

// Recent queries: the last 20 that finished, kept in this browser only.
const RECENT_MAX = 20;

function readRecent() {
  try { return JSON.parse(store.get("recent") || "[]"); } catch { return []; }
}

function rememberQuery(corpus, query, total) {
  const list = readRecent().filter((r) => !(r.corpus === corpus && r.query === query));
  list.unshift({ corpus, query, total, t: Date.now() });
  store.set("recent", JSON.stringify(list.slice(0, RECENT_MAX)));
  renderRecent();
}

function shortCorpusName(id) {
  const c = state.corpora.find((x) => x.id === id);
  if (!c) return id;
  const m = c.name.match(/\(([^)]+)\)/);
  return `${m ? m[1] : c.name} ${c.version}`;
}

function renderRecent() {
  const sel = $("recent"), list = readRecent();
  sel.replaceChildren(new Option(list.length ? "Choose…" : "None yet", ""));
  list.forEach((r, i) => {
    // label: first line of the query proper (not a comment, not of a
    // define: section); the stored query keeps its comments
    const code = r.query.split("\n").filter((l) => !l.trimStart().startsWith("#")).join("\n");
    const sections = code.split(/\n\s*\n/).map((x) => x.trim()).filter(Boolean);
    const main = sections.find((x) => !x.startsWith("define:")) || code.trim();
    const first = main.split("\n")[0];
    const o = new Option(`${shortCorpusName(r.corpus)} · ${first.trim().slice(0, 48)} (${fmt(r.total)})`, String(i));
    o.title = code.trim();
    sel.append(o);
  });
  if (list.length) sel.append(new Option("Clear recent queries", "clear"));
}

function setupRecent() {
  renderRecent();
  $("recent").addEventListener("change", async () => {
    const v = $("recent").value;
    $("recent").value = "";
    if (v === "clear") { store.set("recent", "[]"); renderRecent(); return; }
    const r = readRecent()[Number(v)];
    if (!r) return;
    if (r.corpus !== $("corpus").value && state.corpora.some((c) => c.id === r.corpus)) {
      $("corpus").value = r.corpus;
      store.set("corpus", r.corpus);
      await loadExamples();
      corpusCard();
    }
    $("query").value = r.query;
    highlight();
    syncExampleMenu();
    $("query").focus();
  });
}

// The example shown when there is no query of the user's: the corpus's
// "default: yes" example (IPCHG: genitives), else OV/VO with modals
// where the corpus has it (IcePaHC, English), else the first.
function defaultExample() {
  return state.examples.find((e) => e.default) || state.examples.find((e) => /ov-modal/.test(e.id))
    || state.examples[0];
}

// Empty the query box; Ctrl+Z brings the query back (execCommand keeps the
// browser's undo history, setting the value does not).
function clearQuery() {
  const t = $("query");
  t.focus();
  t.select();
  if (!document.execCommand || !document.execCommand("delete")) t.value = "";
  highlight();
  syncExampleMenu();
  fitEditor();
}

// The example menu shows the example that is in the query box, if any.
function syncExampleMenu() {
  const e = state.examples.find((x) => x.query === $("query").value);
  $("examples").value = e ? e.id : "";
}

async function loadExamples() {
  // the server prepares the corpus shown, so that the first query on it runs
  // at full speed (web/workers.py, "Warm workers")
  api("/api/warm", { method: "POST", body: JSON.stringify({ corpus: $("corpus").value }) }).catch(() => {});
  const { examples } = await api(`/api/examples?corpus=${encodeURIComponent($("corpus").value)}`);
  state.examples = examples;
  const ex = $("examples");
  ex.replaceChildren(new Option(examples.length ? "Choose…" : "None for this corpus", ""));
  for (const e of examples) ex.append(new Option(e.title, e.id));
}

async function exampleOfOtherCorpora(query) {
  if (state.examples.some((e) => e.query === query)) return false;
  const all = await api("/api/examples").catch(() => ({ examples: [] }));
  return all.examples.some((e) => e.query === query);
}

const currentCorpus = () => state.corpora.find((x) => x.id === $("corpus").value);

// Creative Commons licences, written "CC BY-SA 4.0" or as an SPDX identifier
// "CC-BY-SA-4.0": [the name as people write it, the URL of its text]; null for others
function ccLicence(name) {
  const m = /^CC[ -](BY(?:-NC)?(?:-SA|-ND)?)[ -](\d\.\d)$/.exec(name || "");
  return m ? [`CC ${m[1]} ${m[2]}`, `https://creativecommons.org/licenses/${m[1].toLowerCase()}/${m[2]}/`] : null;
}

// The selected corpus: name, authors, license, size; website and citation.
function corpusCard() {
  const c = currentCorpus();
  $("corpus-card").hidden = !c;
  if (!c) return;
  const cit = c.citation;
  $("cc-title").textContent = `${c.name} ${c.version}`;
  $("cc-by").textContent = cit ? `${cit.authors} (${cit.year})` : "";
  // the licence links to its terms where we know them (license_url, or
  // Creative Commons), but looks like the rest of the line until the mouse is on it
  const written = c.license.replace(/ \(.*\)$/, "");
  const cc = ccLicence(written);
  const licence = cc ? cc[0] : written;
  const deed = c.license_url || (cc && cc[1]);
  const meta = $("cc-meta");
  meta.textContent = "";
  if (licence) {
    meta.append(deed ? Object.assign(el("a", "quiet-link", licence),
      { href: deed, target: "_blank", rel: "noopener", title: `${c.license}: the licence text` }) : licence, " · ");
  }
  meta.append(`${fmt(c.files)} texts, ${fmt(c.trees)} trees, ${fmt(c.words)} words`);
  meta.title = deed ? "" : c.license;
  $("cc-web").hidden = !(cit && cit.website);
  if (cit && cit.website) $("cc-web").href = cit.website;
  $("cc-cite").hidden = !cit;
  // the Lemmas checkbox only for corpora with lemmas
  const lem = $("lemmas");
  lem.disabled = !c.has_lemmas;
  if (!c.has_lemmas) lem.checked = false;
  lem.closest("label").classList.toggle("disabled", !c.has_lemmas);
  // some corpora have lemmas in some texts only (IPCHG: 98 of 145); say so,
  // or a click on Lemmas seems to do nothing on results from the others
  const [withLemmas, texts] = c.lemma_texts || [0, 0];
  state.lemmaTexts = c.has_lemmas && withLemmas < texts ? [withLemmas, texts] : null;
  lem.closest("label").title = !c.has_lemmas ? "This corpus has no lemmas"
    : state.lemmaTexts ? `Lemmas are in ${fmt(withLemmas)} of the ${fmt(texts)} texts of this corpus` : "";
  // on the label itself, not only in the tooltip, which is easy to miss
  $("lemmas-cover").textContent = state.lemmaTexts ? `(${fmt(withLemmas)} of ${fmt(texts)} texts)` : "";
  showLemmas();
}

function setupCiteDialog() {
  const dlg = $("cite-dialog");
  $("cc-cite").addEventListener("click", () => {
    const c = currentCorpus(), cit = c && c.citation;
    if (!cit) return;
    // apa_html is built on the server from the manifest, with names escaped;
    // only <i> for the title
    $("cite-apa").innerHTML = cit.apa_html;
    $("cite-bib").textContent = cit.bibtex;
    const blob = new Blob([cit.bibtex], { type: "application/x-bibtex" });
    $("download-bib").href = URL.createObjectURL(blob);
    $("download-bib").download = `${c.id}.bib`;
    $("copied-apa").textContent = $("copied-bib").textContent = "";
    dlg.showModal();
  });
  $("cite-close").addEventListener("click", () => dlg.close());
  dlg.addEventListener("click", (ev) => { if (ev.target === dlg) dlg.close(); });   // click outside
  const copy = async (text, note) => {
    try { await navigator.clipboard.writeText(text); $(note).textContent = "Copied"; }
    catch { $(note).textContent = "Select the text and copy it"; }
  };
  $("copy-apa").addEventListener("click", () => copy(currentCorpus().citation.apa, "copied-apa"));
  $("copy-bib").addEventListener("click", () => copy(currentCorpus().citation.bibtex, "copied-bib"));
}

function showTab(name) {
  // keep the tab bar where it is on the screen (at the top of the window if
  // it was scrolled past): hiding the long results list would otherwise make
  // the page short and the browser jump to the top
  const nav = document.querySelector("nav.tabs");
  const before = Math.max(0, nav.getBoundingClientRect().top);
  for (const b of document.querySelectorAll("nav.tabs button")) {
    b.setAttribute("aria-selected", String(b.dataset.tab === name));
  }
  for (const t of ["results", "summary"]) $("tab-" + t).hidden = t !== name;
  window.scrollBy(0, nav.getBoundingClientRect().top - before);
  if (name === "summary" && state.job && !state.summary) loadSummary();
}

// ---------------------------------------------------------------- editor
// Relation names are colored when they are spelled correctly and stand in the
// relation slot of an "A relation B" line (as in the 2015 editor), so a typo
// stays plain. The colored copy sits behind a transparent textarea.
let RELATIONS = new Set();
let EXISTS = new Set();      // "X exists": one name before the relation
let ALIASES = {};            // other spellings: "iDoms" -> "idoms" (pacql.ALIASES)
let STRINGS = new Set();     // 'A domsstring "þvert á móti"': words in quotes ('...': case ignored)

// the canonical name of a relation as typed, "!" kept
function canonical(w) {
  const neg = w.startsWith("!");
  const name = ALIASES[neg ? w.slice(1) : w];
  return name ? (neg ? "!" : "") + name : w;
}

function setupHighlighting(relations) {
  ALIASES = relations.aliases || {};
  RELATIONS = new Set([...relations.binary, ...relations.unary,
    ...relations.negatable.map((r) => "!" + r)]);
  const st = relations.string || [];
  STRINGS = new Set([...st, ...st.map((r) => "!" + r)]);
  const ex = relations.exists || [];
  EXISTS = new Set([...ex, ...ex.map((r) => "!" + r)]);
  const t = $("query");
  t.addEventListener("input", highlight);
  t.addEventListener("scroll", syncScroll);
  // keep the layer the textarea's size when the user drags the resize handle
  new ResizeObserver(syncScroll).observe(t);
  setupReading();
  highlight();
}

// The query box fits its content: at least 3 lines, at most 16 (it can still
// be resized by hand), so short queries leave room for the results.
function fitEditor() {
  const t = $("query");
  const lineHeight = parseFloat(getComputedStyle(t).lineHeight) || 21.7;
  const pad = 22;
  const lines = t.value.split("\n").length + 1;
  t.style.height = `${Math.round(Math.min(16, Math.max(3, lines)) * lineHeight + pad)}px`;
  syncScroll();
}

function syncScroll() {
  const t = $("query"), hl = $("query-hl");
  hl.style.height = t.offsetHeight + "px";
  hl.scrollTop = t.scrollTop;
  hl.scrollLeft = t.scrollLeft;
  $("query-lines").scrollTop = t.scrollTop;
}

// Line numbers beside the query, for the "line n:" of
// error messages. The line an error names is marked while the query is
// still the text that gave the error.
const gutter = { errorLine: 0, errorQuery: null };

function renderGutter() {
  const t = $("query"), g = $("query-lines");
  const n = t.value.split("\n").length;
  t.parentElement.style.setProperty("--gutter", `${Math.max(2, String(n).length)}ch`);
  const bad = gutter.errorQuery === t.value ? gutter.errorLine : 0;
  g.replaceChildren();
  for (let i = 1; i <= n; i++) {
    if (i > 1) g.append("\n");
    g.append(i === bad ? el("span", "err", String(i)) : String(i));
  }
  g.append("\n");          // room for the textarea's horizontal scrollbar
  g.scrollTop = t.scrollTop;
}

// Whether the second word of a line (already mapped by canonical()) stands
// in the relation slot: a relation name, on a line not longer than it takes.
function relationSlot(words) {
  const rel = words[1];
  if (words.length < 2) return false;
  if (EXISTS.has(rel)) return words.length === 2;
  if (!RELATIONS.has(rel)) return false;
  // the words in quotes ("..." or '...') may be several; one word may stand without them
  if (STRINGS.has(rel)) return words.length <= 3 || /^["']/.test(words[2]);
  if (/^!?idomsnumber$/.test(rel)) {
    return words.length <= 3 || (words.length === 4 && /^\d+$/.test(words[2]));
  }
  if (/^!?hasindex$/.test(rel)) return words.length === 2;      // "CP-REL hasindex": no argument
  return words.length <= (/^!?(idomsmod|idomsviatrace|domslocal|domswordslocal[<>]?)$/.test(rel) ? 4 : 3);
}

// ------------------------------------------------------- logic lines, marks
// In '?x:y' sections the words and, or, not are
// operators and get their own muted color (not when quoted: then they are
// values). With the cursor on a parenthesis, its partner is shaded; with
// the cursor on a variable (in its header or in a logic line), every place
// it is named. All read from the text here, so it works while typing and
// in a query with errors. The sections are split as the parser splits
// them: an empty line ends one, a line starting with '#' is a comment.
const OPERATORS = new Set(["and", "or", "not"]);
const COMPARISONS = ["==", "!=", "<=", ">=", "<", ">"];

function querySections(lines) {
  const out = [];
  let cur = null;
  lines.forEach((line, i) => {
    if (line.startsWith("#")) return;
    if (line === "") { cur = null; return; }
    if (!cur) { cur = { header: i, body: [] }; out.push(cur); } else cur.body.push(i);
  });
  return out;
}

// a coding or logic header: [is logic, name, start of name, end of name]
function headerVariable(line) {
  const m = /^(\s*)(\?)?([^\s:?]+):\S+\s*$/.exec(line);
  if (!m) return null;
  const start = m[1].length + (m[2] ? 1 : 0);
  return [Boolean(m[2]), m[3], start, start + m[3].length];
}

// the tokens of a logic line, as logic.py reads them: operator words,
// names, comparisons, values (after a comparison, up to a space or a
// closing quote) and parentheses; {s, e, type, w}
function logicTokens(line) {
  const out = [];
  let i = 0, value = false;
  const count = (t, c) => t.split(c).length - 1;
  while (i < line.length) {
    const c = line[i];
    if (/\s/.test(c)) { i++; continue; }
    if (value) {
      value = false;
      let j;
      if (c === "'" || c === '"') {
        j = line.indexOf(c, i + 1);
        j = j < 0 ? line.length : j + 1;
        out.push({ s: i, e: j, type: "value", quoted: true });
      } else {
        j = i;
        while (j < line.length && !/\s/.test(line[j])) j++;
        let tok = line.slice(i, j);
        while (tok.endsWith(")") && count(tok, ")") > count(tok, "(")) { tok = tok.slice(0, -1); j--; }
        if (j > i) out.push({ s: i, e: j, type: "value" });     // 'x == )': no value
      }
      i = j;
      continue;
    }
    if (c === "(" || c === ")") { out.push({ s: i, e: i + 1, type: "paren", w: c }); i++; continue; }
    const op = COMPARISONS.find((o) => line.startsWith(o, i));
    if (op) { out.push({ s: i, e: i + op.length, type: "cmp" }); i += op.length; value = true; continue; }
    if (c === "!") { out.push({ s: i, e: i + 1, type: "other" }); i++; continue; }
    let j = i;
    while (j < line.length && !/[\s()=!<>]/.test(line[j])) j++;
    if (j === i) {
      // a character that starts no word and no comparison, such as a lone
      // '=' ('?=' for '?!', Shift+0 for Shift+1 on an Icelandic keyboard):
      // one token of its own. Without this the loop stood still, the list
      // grew without end and the tab froze, then crashed
      out.push({ s: i, e: i + 1, type: "other" });
      i++;
      continue;
    }
    const w = line.slice(i, j);
    out.push({ s: i, e: j, type: OPERATORS.has(w) ? "op" : "name", w });
    i = j;
  }
  return out;
}

// what the query looks like to the marks: the logic tokens of each line,
// the parenthesis groups (each logic section is one group, across its
// lines) and every place each variable is named
function queryShape(lines) {
  const shape = { tokens: {}, groups: [], vars: {} };
  const named = (name, line, s, e) => (shape.vars[name] ||= []).push([line, s, e]);
  const sections = querySections(lines);
  const names = new Set();
  for (const sec of sections) {
    const h = headerVariable(lines[sec.header]);
    if (h) names.add(h[1]);
  }
  for (const sec of sections) {
    const h = headerVariable(lines[sec.header]);
    if (h) named(h[1], sec.header, h[2], h[3]);
    // a filter, '?!:': logic lines under a header with no name
    const filter = /^\s*\?!:\s*$/.test(lines[sec.header]);
    if (!filter && (!h || !h[0])) continue;
    const group = [];
    for (const i of sec.body) {
      const toks = logicTokens(lines[i]);
      shape.tokens[i] = toks;
      for (const t of toks) {
        if (t.type === "paren") group.push([i, t.s, t.w]);
        if (t.type === "name" && names.has(t.w)) named(t.w, i, t.s, t.e);
      }
    }
    shape.groups.push(group);
  }
  return shape;
}

// the partner of the parenthesis at (line, col) in a list of
// [line, col, "(" or ")"], or null
function partnerIn(list, line, col) {
  const at = list.findIndex((p) => p[0] === line && p[1] === col);
  if (at < 0) return null;
  let depth = 0;
  const step = list[at][2] === "(" ? 1 : -1;
  for (let k = at; k >= 0 && k < list.length; k += step) {
    depth += list[k][2] === "(" ? 1 : -1;
    if (depth === 0) return list[k];
  }
  return null;
}

// parentheses of one word outside logic lines (a pattern such as
// IP-(MAT|SUB)); escaped ones (\() do not count
function wordParens(line, text, col) {
  const re = /\S+/g;
  let m;
  while ((m = re.exec(text))) {
    if (col < m.index || col >= m.index + m[0].length) continue;
    const list = [];
    for (let k = 0; k < m[0].length; k++) {
      const c = m[0][k];
      if (c === "\\") { k++; continue; }
      if (c === "(" || c === ")") list.push([line, m.index + k, c]);
    }
    return list;
  }
  return [];
}

// the marks for the cursor: {spans: [[line, start, end, class]], key};
// variables are shaded as nodes are ('same'), parenthesis partners boxed ('pair')
function caretMarks(lines, shape) {
  const t = $("query");
  const none = { spans: [], key: "" };
  if (document.activeElement !== t || t.selectionStart !== t.selectionEnd) return none;
  const before = t.value.slice(0, t.selectionStart).split("\n");
  const line = before.length - 1, col = before[line].length;
  const text = lines[line] || "";
  // a variable under the cursor, and a parenthesis just before or at it
  // (before first, as after typing ')'): both can be marked at once
  const out = { spans: [], key: "" };
  for (const [name, places] of Object.entries(shape.vars)) {
    if (places.some(([l, s, e]) => l === line && col >= s && col <= e) && places.length > 1) {
      out.spans.push(...places);
      out.key = "v" + name;
      break;
    }
  }
  for (const c of [col - 1, col]) {
    if (text[c] !== "(" && text[c] !== ")") continue;
    const group = shape.tokens[line] ? shape.groups.find((g) => g.some((p) => p[0] === line && p[1] === c))
      : wordParens(line, text, c);
    let list = group || [];
    if (shape.tokens[line] && !group) list = wordParens(line, text, c);   // inside a value
    const other = partnerIn(list, line, c);
    if (other) {
      out.spans.push([line, c, c + 1, "pair"], [other[0], other[1], other[1] + 1, "pair"]);
      out.key += ` p${line}:${c}`;
      break;
    }
  }
  return out;
}

function highlight() {
  const hl = $("query-hl");
  hl.replaceChildren();
  const lines = $("query").value.split("\n");
  const shape = queryShape(lines);
  const marks = caretMarks(lines, shape);
  reading.marksKey = marks.key;
  lines.forEach((line, i) => {
    if (i) hl.append("\n");
    if (line.trimStart().startsWith("#")) { hl.append(el("span", "comment", line)); return; }
    const cls = new Array(line.length).fill("");
    const paint = (s, e, c) => { for (let k = s; k < e; k++) cls[k] = cls[k] ? cls[k] + " " + c : c; };
    const toks = shape.tokens[i];
    if (toks) {
      for (const t of toks) if (t.type === "op") paint(t.s, t.e, "op");
    } else {
      // split into whitespace and non-whitespace runs, keeping both
      const parts = line.split(/(\s+)/);
      const words = parts.filter((x, k) => k % 2 === 0 && x !== "").map((x, k) => k === 1 ? canonical(x) : x);
      // "A relation B", "A idomsnumber 2 B" (a position), "A idomsmod NP|CONJP B",
      // "A domslocal IP-SUB.* B", "A domswordslocal IP-SUB.* 7" (labels not looked into),
      // "A idomsviatrace ICH B" (a kind of trace), or "X exists". The relation is
      // colored as soon as its name is complete, while the rest of the line is
      // still being typed ("A idoms", "A idoms "), and not if more is typed onto
      // it ("A idomsx") or the line has more words than the relation takes.
      // "'í gær' stringexists": the words in quotes may be several, and the
      // relation comes last
      const last = words.length ? canonical(words[words.length - 1]) : "";
      const stringExists = words.length >= 2 && /^!?(lemma)?stringexists$/.test(last) && EXISTS.has(last)
        && (words.length === 2 || /^["']/.test(words[0]));
      // "góður near 2 maður", "'í gær' near 3 kom": the relation stands between
      // the two sides, before a number
      let nearAt = -1;
      for (let k = 1; k < words.length && !stringExists; k++) {
        if (/^!?(lemma)?near$/.test(canonical(words[k]))
            && (k + 1 >= words.length || /^\d+$/.test(words[k + 1]))) { nearAt = k; break; }
      }
      const isRelationLine = stringExists || nearAt > 0 || relationSlot(words);
      const slot = stringExists ? words.length : nearAt > 0 ? nearAt + 1 : 2;
      let seen = 0, at = 0;
      for (let k = 0; k < parts.length; k++) {
        const x = parts[k];
        const s = at;
        at += x.length;
        if (!x || k % 2 === 1) continue;
        seen++;
        if (isRelationLine && seen === slot) { paint(s, at, "rel"); continue; }
        const r = roleOf(i + 1, seen - 1);
        const c = r ? roleClass(r) : "";
        if (c) paint(s, at, c);
      }
    }
    for (const [l, s, e, c] of marks.spans) if (l === i) paint(s, e, c || "same");
    // runs of characters with the same classes
    let k = 0;
    while (k < line.length) {
      let j = k + 1;
      while (j < line.length && cls[j] === cls[k]) j++;
      const x = line.slice(k, j);
      hl.append(cls[k] ? el("span", cls[k], x) : x);
      k = j;
    }
  });
  hl.append("\n");   // so a trailing empty line has height, as in the textarea
  renderGutter();
  fitEditor();
  scheduleReading();
}

// ---------------------------------------------------------------- reading
// How the query is read (reading.py, /api/read). While the
// user types, the server parses the query and says what each word is: a
// node (numbered; the anchor is node 1), a pattern that is no node (the
// second name of a negated line named nowhere else), a word lookup, or a
// value. The box shades every occurrence of the node under the cursor (as
// editors mark a variable's occurrences, not as an error), shows patterns
// in a muted color and gives each name a hover text; "How it is read"
// opens the query in plain words. Only a reading of the text as it is now
// is used, so a reply that arrives after more typing is ignored.
const reading = { key: null, data: null, timer: 0, caretNode: null, hoverNode: null, marksKey: "" };

const readingKey = () => $("query").value + "\u0000" + $("corpus").value;

function scheduleReading() {
  const key = readingKey();
  if (key === reading.key) return;
  clearTimeout(reading.timer);
  reading.timer = setTimeout(async () => {
    if (readingKey() !== key) return;
    let data = null;
    try {
      data = await api("/api/read", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: $("query").value, corpus: $("corpus").value }),
      });
    } catch { data = null; }
    if (readingKey() !== key) return;        // typed on: a newer request follows
    reading.key = key;
    reading.data = data;
    reading.caretNode = caretNode();
    highlight();
    renderReading();
  }, 300);
}

// the role of the k-th word of a line, if the reading is of the current text
function roleOf(line, k) {
  const d = reading.data;
  if (!d || !d.roles || reading.key !== readingKey()) return null;
  const rs = d.roles[String(line)];
  return rs ? rs.find((r) => r.k === k) || null : null;
}

function roleClass(r) {
  const active = reading.hoverNode ?? reading.caretNode;
  const same = r.node !== null && r.node !== undefined && r.node === active ? " same" : "";
  if (r.role === "node") return "node" + same;
  if (r.role === "pattern") return "pat";
  if (r.role === "lookup") return "lookup" + same;
  return "";
}

// the word of the query at (line, column), as [line, word index], or null
function wordAt(line, col) {
  const text = $("query").value.split("\n")[line - 1];
  if (text === undefined) return null;
  const re = /\S+/g;
  let m, k = 0;
  while ((m = re.exec(text))) {
    if (col >= m.index && col <= m.index + m[0].length) return [line, k];
    k++;
  }
  return null;
}

function caretNode() {
  const t = $("query");
  if (document.activeElement !== t) return null;
  const before = t.value.slice(0, t.selectionStart).split("\n");
  const w = wordAt(before.length, before[before.length - 1].length);
  const r = w && roleOf(w[0], w[1]);
  return r && r.node !== undefined ? r.node : null;
}

function onCaret() {
  const n = caretNode();
  const lines = $("query").value.split("\n");
  const key = caretMarks(lines, queryShape(lines)).key;
  if (n !== reading.caretNode || key !== reading.marksKey) { reading.caretNode = n; highlight(); }
}

// hover texts: the word under the mouse, from the box's metrics (monospace,
// no wrapping)
let charWidth = 0;
function onHover(ev) {
  const t = $("query"), cs = getComputedStyle(t);
  if (!charWidth) {
    const ctx = document.createElement("canvas").getContext("2d");
    ctx.font = cs.font;
    charWidth = ctx.measureText("0000000000").width / 10;
  }
  const lineHeight = parseFloat(cs.lineHeight) || 20;
  const line = Math.floor((ev.offsetY - parseFloat(cs.paddingTop) + t.scrollTop) / lineHeight) + 1;
  const col = Math.floor((ev.offsetX - parseFloat(cs.paddingLeft) + t.scrollLeft) / charWidth);
  const w = col >= 0 ? wordAt(line, col) : null;
  const r = w && roleOf(w[0], w[1]);
  const title = (r && r.title) || "";
  if (t.title !== title) t.title = title;
}

function setupReading() {
  const t = $("query");
  document.addEventListener("selectionchange", () => { if (document.activeElement === t) onCaret(); });
  t.addEventListener("blur", () => {
    if (reading.caretNode !== null || reading.marksKey) { reading.caretNode = null; highlight(); }
  });
  t.addEventListener("mousemove", onHover);
  $("corpus").addEventListener("change", scheduleReading);
  const open = store.get("reading") === "1";
  $("reading").hidden = !open;
  $("reading-toggle").setAttribute("aria-expanded", String(open));
  $("reading-toggle").addEventListener("click", () => {
    const show = $("reading").hidden;
    $("reading").hidden = !show;
    $("reading-toggle").setAttribute("aria-expanded", String(show));
    store.set("reading", show ? "1" : "0");
    renderReading();
  });
}

function renderReading() {
  const box = $("reading");
  if (box.hidden) return;
  const d = reading.data;
  box.replaceChildren();
  if (!$("query").value.trim() || !d || d.empty) {
    box.append(el("p", "hint", "Type a query to see how it is read."));
    return;
  }
  if (d.error) {
    box.append(el("p", "hint", "This query cannot be read yet: " + d.error.replace(/^line \d+: /, "")
      + (d.error_line ? ` (line ${d.error_line})` : "")));
    return;
  }
  // segments: text, a node (a chip; pointing at it shades the node in the
  // box), a pattern, a value
  const fill = (into, segments) => {
    for (const s of segments) {
      if (s.t !== undefined) into.append(s.t);
      else if (s.node !== undefined) {
        const chip = el("span", "chip", `node ${s.node}`);
        if (s.name) chip.append(" ", el("code", null, s.name));
        chip.addEventListener("mouseenter", () => { reading.hoverNode = s.node; highlight(); });
        chip.addEventListener("mouseleave", () => { reading.hoverNode = null; highlight(); });
        into.append(chip);
      } else if (s.pat !== undefined) into.append(el("code", "pat", s.pat));
      else if (s.val !== undefined) into.append(el("code", "val", s.val));
    }
    return into;
  };
  for (const b of d.reading) {
    if (b.title) box.append(el("h3", null, b.title));
    if (b.intro) box.append(fill(el("p"), b.intro));
    if (!b.items.length) continue;
    const ul = el("ul");
    for (const item of b.items) ul.append(fill(el("li"), item));
    box.append(ul);
  }
}

// Many results: ask before a very large file. The server measures some rows.
async function askBeforeLargeTsv(ev) {
  const job = state.job;
  if (!job || job.total < 100_000) return;          // the link does it
  ev.preventDefault();
  const url = `/api/jobs/${job.id}/tsv`, b = $("download");
  if (b.dataset.busy) return;
  b.dataset.busy = "1";
  b.textContent = "Preparing…";
  try {
    const res = await fetch(`${url}/size`, { headers: { "X-TBS-Client": clientKey } });
    const size = await res.json();
    if (!res.ok) throw new Error(size.error || res.statusText);
    if (size.ask && !confirm(`${fmt(size.results)} results. The file will be about ${size.text}. ` +
        "The Summary tab has the counts. Download it?")) return;
    const a = el("a");
    a.href = url;
    a.download = "";
    a.click();
  } catch (e) {
    showError(e.message);
  } finally {
    delete b.dataset.busy;
    b.textContent = "Download TSV";
  }
}

// ---------------------------------------------------------------- running
// The Excel file has the trees as they are shown now (the two view options).
// Fetched here rather than by a link: a large one takes some seconds to make,
// and the server may refuse one that is too large.
async function downloadXlsx() {
  const b = $("download-xlsx"), id = state.job && state.job.id;
  if (!id || b.disabled) return;
  b.disabled = true;
  b.textContent = "Preparing…";
  showError("");
  try {
    const res = await fetch(`/api/jobs/${id}/xlsx?anchor_only=${anchorOnly()}&lemmas=${$("lemmas").checked ? 1 : 0}`,
                            { headers: { "X-TBS-Client": clientKey } });
    if (!res.ok) {
      const body = await res.json().catch(() => null);
      throw new Error((body && body.error) || res.statusText);
    }
    const name = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") || "");
    const a = el("a");
    a.href = URL.createObjectURL(await res.blob());
    a.download = name ? name[1] : "results.xlsx";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 60_000);
  } catch (e) {
    showError(e.message);
  } finally {
    b.disabled = false;
    b.textContent = "XLSX";
  }
}

function showError(msg) {
  $("error").hidden = !msg;
  $("error").textContent = msg || "";
  const m = /^line (\d+):/.exec(msg || "");
  gutter.errorLine = m ? Number(m[1]) : 0;
  gutter.errorQuery = m ? $("query").value : null;
  if ($("query-lines")) renderGutter();
}

// Busy signs (spinner on Run, progress bar, dimmed results with a note) only
// appear once a query has taken BUSY_DELAY ms, so fast queries do not flash.
const BUSY_DELAY = 300;

function setRunning(on) {
  $("run").disabled = on;
  $("cancel").hidden = !on;
  clearTimeout(state.busyTimer);
  if (on) state.busyTimer = setTimeout(() => showBusy(true), BUSY_DELAY);
  else showBusy(false);
}

function showBusy(on) {
  $("run").replaceChildren(...(on ? [el("span", "spinner"), "Running…"] : ["Run"]));
  $("progress").classList.toggle("on", on);
  $("status").classList.toggle("busy", on);
  if (on) resultsLoading(state.loadingText || "Running the query…", true);
}

// The note above the results while a query runs and its first results load
// (shown at once if signs of work are already up, else after BUSY_DELAY).
function resultsLoading(text, now = false) {
  state.loadingText = text;
  clearTimeout(state.loadingTimer);
  const show = () => {
    $("results-loading").hidden = false;
    $("results-loading-text").textContent = state.loadingText;
    $("results").classList.add("stale");
  };
  if (!text) {
    $("results-loading").hidden = true;
    $("results").classList.remove("stale");
  } else if (now || !$("results-loading").hidden) show();
  else state.loadingTimer = setTimeout(show, BUSY_DELAY);
}

async function run() {
  const query = $("query").value;
  store.set("query", query);
  store.set("query-corpus", $("corpus").value);
  state.runQuery = { corpus: $("corpus").value, query };
  showError("");
  $("query-note").hidden = true;
  clearTimeout(state.polling);
  state.job = null; state.summary = null;
  setRunning(true);
  $("status").textContent = "Starting…";
  try {
    // the server answers when the query is finished, with the first results,
    // or after half a second with its progress (then poll() asks again)
    state.pendingId = null; state.cancelWanted = false;
    const st = await api("/api/jobs", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ corpus: $("corpus").value, query, wait: 0.5, count: PAGE, anchor_only: anchorOnly() }),
    });
    state.pendingId = st.id;
    if (state.cancelWanted && (st.state === "queued" || st.state === "running")) cancel();
    onStatus(st);
  } catch (e) {
    setRunning(false); resultsLoading(""); $("status").textContent = ""; showError(e.message);
  }
}

async function cancel() {
  if (state.pendingId) await api(`/api/jobs/${state.pendingId}/cancel`, { method: "POST" }).catch(() => {});
  else state.cancelWanted = true;      // the job's id is not known yet: see run()
}

const anchorOnly = () => ($("anchor-only").checked ? 1 : 0);

async function poll(id) {
  let st;
  try { st = await api(`/api/jobs/${id}?wait=0.5&count=${PAGE}&anchor_only=${anchorOnly()}`); }
  catch (e) { setRunning(false); resultsLoading(""); showError(e.message); return; }
  if (state.pendingId !== id) return;          // a newer query was started
  onStatus(st);
}

function aboutTime(s) {
  return s < 90 ? `${Math.max(1, Math.round(s / 10)) * 10} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`;
}

function aboutCount(n) {
  const two = x => Number(x.toPrecision(2)).toLocaleString("en-US");
  return n >= 1e6 ? `${two(n / 1e6)} million` : two(n);
}

async function onStatus(st) {
  const id = st.id;
  const bar = $("progress");
  if (st.state === "queued" || st.state === "running") {
    // the engine runs a query slice by slice of the corpus and reports the
    // share done; until the first slice is done the bar just moves
    const p = st.progress || 0;
    // a query still running after a few seconds is a "large query" and
    // runs in the server's heavy lane (web/jobs.py), possibly after waiting
    const heavy = st.lane === "heavy";
    let text = "Waiting for a free worker…";
    if (st.state === "queued" && heavy) {
      text = st.position > 1 ? `Large query: waiting for the server (${st.position - 1} large ${st.position === 2 ? "query" : "queries"} ahead)…`
        : "Large query: waiting for the server…";
    }
    else if (st.state === "running" && p >= 100) text = "Preparing the results…";
    else if (st.state === "running" && p > 0) text = `${heavy ? "Large query: running" : "Running"}… ${Math.floor(p)}% · ${st.seconds.toFixed(0)} s`;
    else if (st.state === "running") text = `${heavy ? "Large query: running" : "Running"}… ${st.seconds.toFixed(1)} s`;
    // of a long query, from a trial on a small part of the corpus (engine.Estimate)
    if (st.left != null && p < 100) text += ` · about ${aboutTime(st.left)} left, about ${aboutCount(st.expected)} results`;
    bar.classList.toggle("indeterminate", !(p > 0 && p < 100));
    bar.firstElementChild.style.width = p > 0 && p < 100 ? `${p}%` : "";
    $("status").textContent = text;
    resultsLoading(st.state === "queued" ? (heavy ? text : "Waiting for a free worker…")
      : p >= 100 ? "Preparing the results…" : heavy ? "Running a large query (this can take a few minutes)…"
      : "Running the query…");
    state.polling = setTimeout(() => poll(id), 0);     // the server waits (?wait)
    return;
  }
  setRunning(false);
  // a notice from the server about the query, e.g. lemmas in some texts only
  $("query-note").hidden = !(st.state === "done" && st.notice);
  $("query-note").textContent = st.state === "done" && st.notice ? st.notice : "";
  if (st.state === "done") {
    state.job = st;
    $("status").textContent = `${fmt(st.total)} results in ${st.seconds.toFixed(2)} s`;
    if (state.runQuery) rememberQuery(state.runQuery.corpus, state.runQuery.query, st.total);
    $("download").href = `/api/jobs/${id}/tsv`;
    // new results always open on the Results tab (the summary of the new
    // query is computed when its tab is opened)
    showTab("results");
    $("summary").replaceChildren(el("p", "empty", "Open this tab to compute the summary."));
    // the first results came with the status: the old list is replaced by
    // the new one in one step
    if (st.page) showPage(st.page, true);
    else await loadResults(true);
    resultsLoading("");
    showResultsPeek(st);
  } else {
    resultsLoading("");
    $("status").textContent = st.state === "cancelled" ? "Stopped" : "";
    showError(st.error || st.state);
    if (st.error_line) selectLine(st.error_line);
  }
}

function selectLine(n) {
  // error line numbers count all query lines, as written
  const t = $("query"), lines = t.value.split("\n");
  if (n < 1 || n > lines.length) return;
  const start = lines.slice(0, n - 1).join("\n").length + (n > 1 ? 1 : 0);
  t.focus();
  t.setSelectionRange(start, start + lines[n - 1].length);
}

// ---------------------------------------------------------------- results
// Load the next page when the end of the list comes into view.
function setupInfiniteScroll() {
  new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting) && !$("more").hidden && !state.loading) loadResults(false);
  }, { rootMargin: "600px 0px" }).observe($("more"));
}

// After a query, if the first result is not (substantially) on screen, a
// strip at the bottom of the window shows that the results are there: their
// number, and the first result's sentence with its match marked. A click
// scrolls down to the results; it disappears once they are in view. What
// counts is the first result's sentence, not the tab row above it: on a tall
// window the tabs and the result count can sit at the bottom edge with every
// result still below it.
function firstResultInView() {
  // the first result's sentence is on screen (or, without results, the note)
  const first = document.querySelector("#results .result .text") || $("results").firstElementChild || $("results");
  const r = first.getBoundingClientRect();
  return r.bottom <= window.innerHeight && r.bottom > 0;
}

function setupResultsPeek() {
  const peek = $("results-peek");
  const onMove = () => { if (!peek.hidden && firstResultInView()) peek.hidden = true; else placePeek(); };
  window.addEventListener("scroll", onMove, { passive: true });
  window.addEventListener("resize", onMove);
  peek.addEventListener("click", () => {
    document.querySelector("nav.tabs").scrollIntoView({ behavior: "smooth", block: "start" });
    peek.hidden = true;
  });
  // out of the way of the next query (on a small window it can cover Run)
  $("query").addEventListener("input", () => { peek.hidden = true; });
}

function showResultsPeek(st) {
  const peek = $("results-peek"), first = st.page && st.page.items[0];
  const head = el("span", "peek-head");
  head.append(el("b", null, `↓ ${fmt(st.total)} result${st.total === 1 ? "" : "s"}`),
              el("span", null, `in ${st.seconds.toFixed(2)} s`));
  peek.replaceChildren(head);
  if (first) {
    const line = el("span", "peek-first");
    line.append(el("span", "peek-where", `#1 · ${first.file}`), resultText(first, "span"));
    peek.append(line);
  }
  peek.hidden = true;
  // measure after the new results are laid out
  requestAnimationFrame(() => { peek.hidden = firstResultInView(); placePeek(); });
}

// The strip never hides the Run button: where it would lie over it (a long
// query on a low window), it starts to the right of the button instead.
function placePeek() {
  const peek = $("results-peek");
  if (peek.hidden) return;
  peek.classList.remove("beside");
  peek.style.left = peek.style.width = "";
  const run = $("run").getBoundingClientRect(), p = peek.getBoundingClientRect();
  if (run.bottom <= p.top || run.top >= window.innerHeight) return;      // not under it
  const left = run.right + 12;
  if (p.right - left < 280) return;          // no room beside it (a phone): cover it
  peek.classList.add("beside");
  peek.style.left = `${left}px`;
  peek.style.width = `${p.right - left}px`;
}

async function loadResults(reset) {
  if (!state.job || state.loading) return;
  state.loading = true;
  try { await loadResultsPage(reset); } finally { state.loading = false; }
}

async function loadResultsPage(reset) {
  const job = state.job.id, offset = reset ? 0 : state.offset;
  const data = await api(`/api/jobs/${job}/results?offset=${offset}&count=${PAGE}&anchor_only=${anchorOnly()}`)
    .catch((e) => { showError(e.message); return null; });
  // not into the list of a newer query, or twice into this one
  if (!data || !state.job || state.job.id !== job || (!reset && state.offset !== offset)) return;
  showPage(data, reset);
}

// A page of results from the server into the list (reset: as its beginning).
function showPage(data, reset) {
  if (reset) { state.offset = 0; $("results").replaceChildren(); }
  state.total = data.total;
  $("results-toolbar").hidden = false;
  $("count").textContent = `${fmt(data.total)} result${data.total === 1 ? "" : "s"}`;
  if (!data.total) {
    $("results").replaceChildren(el("p", "empty", "No results."));
  }
  for (const item of data.items) $("results").append(renderResult(item, data.corpus));
  state.offset += data.items.length;
  $("more").hidden = state.offset >= data.total;
  $("more").textContent = `Show more (${fmt(data.total - state.offset)} left)`;   // fallback; scrolling loads them
  lemmasNote();
}

// Lemmas are always in the trees; the checkbox only shows or hides them.
function showLemmas() {
  $("results").classList.toggle("no-lemmas", !$("lemmas").checked);
  lemmasNote();
}

function lemmasNote() {
  // With Lemmas on, say so when most words in the trees shown have none:
  // texts without lemmas (IPCHG) often still have a stray one or two
  // (dich=ding), so "none at all" is not the test
  const note = $("lemmas-note"), box = $("results");
  const words = box.querySelectorAll("pre.tree .w").length;
  const lems = box.querySelectorAll("pre.tree .lem").length;
  const few = $("lemmas").checked && words > 0 && lems < words / 2;
  note.hidden = !few;
  if (!few) return;
  const lt = state.lemmaTexts;
  note.textContent = (lems ? "Most words shown have no lemma" : "The trees shown have no lemmas")
    + (lt ? `: ${fmt(lt[0])} of the ${fmt(lt[1])} texts in this corpus are lemmatized.` : ".");
}

// Reload the results that are shown (as many as are loaded now) with the
// current view options, and swap them in at once.
async function refreshResults() {
  if (!state.job || state.loading) return;
  state.loading = true;
  const box = $("results");
  const timer = setTimeout(() => box.classList.add("stale"), BUSY_DELAY);
  try {
    const want = Math.max(PAGE, state.offset);
    const frag = document.createDocumentFragment();
    let got = 0, total = 0;
    while (got < want) {
      const data = await api(`/api/jobs/${state.job.id}/results?offset=${got}` +
                             `&count=${Math.min(MAX_PAGE, want - got)}&anchor_only=${anchorOnly()}`);
      total = data.total;
      for (const item of data.items) frag.append(renderResult(item, data.corpus));
      got += data.items.length;
      if (!data.items.length || got >= total) break;
    }
    // keep the result at the top of the screen where it is: find it (by its
    // position in the list) and its distance from the top before the swap
    const cards = [...box.querySelectorAll(".result")];
    const top = cards.findIndex((c) => c.getBoundingClientRect().bottom > 0);
    const offset = top >= 0 ? cards[top].getBoundingClientRect().top : 0;
    if (total) box.replaceChildren(frag);
    else box.replaceChildren(el("p", "empty", "No results."));
    lemmasNote();
    const again = box.querySelectorAll(".result")[top];
    if (top >= 0 && again) window.scrollBy(0, again.getBoundingClientRect().top - offset);
    state.offset = got;
    state.total = total;
    $("more").hidden = state.offset >= total;
    $("more").textContent = `Show more (${fmt(total - state.offset)} left)`;
  } catch (e) {
    showError(e.message);
  } finally {
    clearTimeout(timer);
    box.classList.remove("stale");
    state.loading = false;
  }
}

function renderResult(item, corpus) {
  const card = el("article", "result");
  const where = el("div", "where");
  const text = resultText(item, "div");
  const file = corpus && item.about ? aboutButton(corpus, item.file, text) : el("span", null, item.file);
  // the tree's place in its file, counting every tree there (also CODE-only
  // trees that some corpora leave out of the search)
  where.append(el("b", null, `#${fmt(item.n)}`), file, el("span", null, `tree ${item.position ?? item.tree}`));
  if (item.ref) where.append(el("span", null, item.ref));
  if (corpus && item.tid !== undefined) where.append(contextToggle(corpus, item.tid, text));
  if (corpus && item.ms) where.append(manuscriptButton(corpus, item.ref, text));
  if (item.ed) where.append(editionLink(item.ed));
  card.append(where, text);

  const metaKeys = Object.keys(item.meta).filter((k) => k !== "treeid");
  if (metaKeys.length) {
    const meta = el("div", "meta");
    for (const k of metaKeys) {
      const s = el("span");
      s.append(`${k} `, el("b", null, item.meta[k]));
      meta.append(s);
    }
    card.append(meta);
  }
  const pre = el("pre", "tree");
  renderTree(pre, item.parse, new Set(item.matched), item.anchor, true, 0);
  card.append(pre);
  return card;
}

// "More context": the sentences of the three trees before and after a
// result, around its own sentence, which stays as it is. Fetched on the
// first click only (a few rows from the index), so results load as fast as
// before; the button stays in place in the header line while the text grows.
const ICON_MORE = "M7 9l5-5 5 5M7 15l5 5 5-5";     // chevrons apart: unfold
const ICON_LESS = "M7 4l5 5 5-5M7 20l5-5 5 5";     // chevrons together: fold
function contextIcon(d) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", d);
  svg.append(path);
  return svg;
}
function contextToggle(corpus, tid, text) {
  const b = el("button", "context");
  b.type = "button";
  const label = el("span");
  let ctx = null;         // {before, after}: blocks (or null) once fetched
  const show = (open) => {
    b.setAttribute("aria-expanded", String(open));
    b.replaceChildren(contextIcon(open ? ICON_LESS : ICON_MORE), label);
    label.textContent = open ? "Less context" : "More context";
    b.title = open ? "Show this sentence only" : "Show the three sentences before and after this one";
  };
  const block = (rows, cls) => {
    if (!rows.length) return null;
    const d = el("div", `ctx ${cls}`);
    rows.forEach(([ref, words], i) => {
      const s = el("span", null, words);
      if (ref) s.title = ref;
      if (i) d.append(" ");
      d.append(s);
    });
    return d;
  };
  show(false);
  b.addEventListener("click", async () => {
    if (b.getAttribute("aria-expanded") === "true") {
      ctx.before?.remove();
      ctx.after?.remove();
      text.classList.remove("in-context");
      show(false);
      return;
    }
    if (!ctx) {
      b.disabled = true;
      b.classList.add("busy");
      try {
        // from the index the query ran on (the corpus may have been rebuilt since)
        const job = state.job && state.job.id ? `&job=${state.job.id}` : "";
        const c = await api(`/api/context?corpus=${encodeURIComponent(corpus)}&tree=${tid}${job}`);
        ctx = { before: block(c.before, "before"), after: block(c.after, "after") };
        if (!ctx.before && !ctx.after) {      // a text of one sentence
          b.replaceChildren(label);
          label.textContent = "No context";
          b.title = "This text has no other sentences";
          b.classList.add("none");
          ctx = null;
          return;
        }
      } catch (e) {
        showError(e.message);
        return;
      } finally {
        b.disabled = b.classList.contains("none");
        b.classList.remove("busy");
      }
    }
    if (ctx.before) text.before(ctx.before);
    if (ctx.after) {     // after the manuscript panel, if open: it stays with its sentence
      const nx = text.nextElementSibling;
      (nx && nx.classList.contains("ms-panel") ? nx : text).after(ctx.after);
    }
    text.classList.add("in-context");
    show(true);
  });
  return b;
}

// "Edition p. 88": for texts whose edition is online page by page
// (web/editions.py), a link to the page the sentence is on, in a new tab.
// Nothing of the edition is shown here: the pages may not be copied.
const ICON_BOOK = "M4 5.5C4 4.7 4.7 4 5.5 4H11v15H5.5c-.8 0-1.5.5-1.5 1.2zM20 5.5c0-.8-.7-1.5-1.5-1.5H13v15h5.5c.8 0 1.5.5 1.5 1.2z";
function editionLink(ed) {
  const a = el("a", "context ed");
  a.href = ed.pages[0].url;
  a.target = "_blank";
  a.rel = "noopener";
  a.title = ed.title;
  a.append(contextIcon(ICON_BOOK), el("span", null, ed.label));
  return a;
}

// "About this text": where the corpus has a checked entry for the text
// (editions/*-texts.toml), its file name in the result's
// header opens a small panel under the sentence: the text, the edition it
// was taken from and how, and what of it is in the corpus. No button of its
// own, so the header does not grow.
const aboutCache = new Map();
function aboutButton(corpus, file, text) {
  const b = el("button", "about", file);
  b.type = "button";
  b.title = "About this text and its edition";
  b.setAttribute("aria-expanded", "false");
  let panel = null;
  b.addEventListener("click", async () => {
    if (panel && panel.isConnected) {
      panel.remove();
      b.setAttribute("aria-expanded", "false");
      return;
    }
    if (!panel) {
      const key = `${corpus}\n${file}`;
      try {
        if (!aboutCache.has(key)) {
          aboutCache.set(key, await api(`/api/text?corpus=${encodeURIComponent(corpus)}&file=${encodeURIComponent(file)}`));
        }
      } catch (e) {
        showError(e.message);
        return;
      }
      panel = aboutPanel(aboutCache.get(key));
    }
    text.after(panel);
    b.setAttribute("aria-expanded", "true");
  });
  return b;
}

// "*title*" in a citation is set in italics; everything else is text
function citation(s) {
  const out = document.createDocumentFragment();
  s.split(/\*([^*]+)\*/).forEach((part, k) => out.append(k % 2 ? el("i", null, part) : part));
  return out;
}

function aboutPanel(t) {
  const box = el("div", "about-panel");
  const head = el("p", "about-head");
  head.append(el("b", null, t.title || ""));
  for (const x of [t.author, t.date]) if (x) head.append(el("span", "sep", " · "), x);
  box.append(head);
  const row = (label, content) => {
    const p = el("p", "about-row");
    p.append(el("span", "about-k", label), content);
    box.append(p);
  };
  if (t.edition) row("Edition", citation(t.edition));
  for (const a of t.also || []) row("Also used", citation(a));
  if ((t.notes || []).length) {
    const ul = el("ul", "about-notes");
    for (const n of t.notes) ul.append(el("li", null, n));
    box.append(ul);
  }
  if (t.sample) row("In the corpus", t.sample);
  if ((t.links || []).length) {
    const span = el("span");
    t.links.forEach((l, k) => {
      const a = el("a", null, l.label);
      a.href = l.url; a.target = "_blank"; a.rel = "noopener";
      if (k) span.append(" · ");
      span.append(a);
    });
    row("Online", span);
  }
  return box;
}

// "Manuscript": for texts with aligned photos (web/manuscripts.py), a panel
// right under the result's sentence with the manuscript page, the same
// sentence shaded from its start to where the next one starts, so that the
// corpus text and the manuscript can be read side by side. Both pages when
// it runs over a page break. The panel is as tall as the shaded lines plus a
// line or two around them (its lower edge can be dragged), scrolled to them.
const ICON_PAGE = "M6 3h9l4 4v14H6zM15 3v4h4M9 11h7M9 15h7";
function manuscriptButton(corpus, ref, text) {
  const b = el("button", "context ms");
  b.type = "button";
  b.setAttribute("aria-expanded", "false");
  const label = el("span", null, "Manuscript");
  b.append(contextIcon(ICON_PAGE), label);
  b.title = "Show this sentence in the manuscript, below it";
  let panel = null;
  b.addEventListener("click", async () => {
    if (panel && panel.isConnected) {
      panel.remove();
      b.setAttribute("aria-expanded", "false");
      label.textContent = "Manuscript";
      return;
    }
    if (!panel) {
      b.disabled = true; b.classList.add("busy");
      try {
        const view = await api(`/api/manuscript?corpus=${encodeURIComponent(corpus)}&ref=${encodeURIComponent(ref)}`);
        panel = manuscriptPanel(view, ref);
      } catch (e) {
        showError(e.message);
        return;
      } finally {
        b.disabled = false; b.classList.remove("busy");
      }
    }
    text.after(panel);        // right under the sentence, before any context after it
    b.setAttribute("aria-expanded", "true");
    label.textContent = "Hide manuscript";
    panel.show();
  });
  return b;
}

function manuscriptPanel(view, ref) {
  const st = { page: 0, zoom: 0 };          // zoom 0 = fit the width
  const box = el("div", "ms-panel");
  const head = el("div", "ms-head");
  const title = el("span", "ms-title", view.name ? `${view.name} (${view.manuscript})` : view.manuscript);
  const tabs = el("span", "ms-pages");
  const tools = el("span", "ms-tools");
  const btn = (t, title, f) => { const x = el("button", null, t); x.type = "button"; x.title = title; x.addEventListener("click", f); return x; };
  tools.append(btn("−", "Zoom out", () => zoomBy(1 / 1.3)), btn("Fit", "Fit the width", () => { st.zoom = 0; layout(); toMark(); }),
               btn("+", "Zoom in", () => zoomBy(1.3)));
  head.append(title, tabs, tools);
  const note = el("p", "ms-note", "Where this sentence starts on the page is not certain.");
  note.hidden = view.status !== "unsure";
  const scroll = el("div", "ms-scroll");
  const stage = el("div", "ms-stage");
  const img = el("img");
  const ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg");
  svg.setAttribute("aria-hidden", "true");
  stage.append(img, svg);
  scroll.append(stage);
  // credit: the collection that holds the manuscript, and the record the
  // photos come from (handrit.is asks for links to the record page)
  const credit = el("p", "ms-credit");
  if (view.holder) credit.append(`${view.manuscript}, ${view.holder}. `);
  if (view.source) {
    credit.append("Photos: ");
    if (view.link && /^https:\/\//.test(view.link)) {
      const a = el("a", null, view.source);
      a.href = view.link; a.target = "_blank"; a.rel = "noopener";
      credit.append(a);
    } else credit.append(view.source);
    credit.append(".");
  }
  box.append(head, note, scroll, credit);

  const P = () => view.pages[st.page];
  // clientWidth leaves out the vertical scroll bar, whose room is kept
  // whether or not it shows (scrollbar-gutter), so fitting the width never
  // leaves a sideways scroll bar
  const fit = () => Math.max(scroll.clientWidth / P().width, 0.2);
  const scale = () => st.zoom || Math.max(fit(), 0.4);   // readable on a phone
  function layout() { stage.style.width = Math.floor(P().width * scale()) + "px"; }
  function zoomBy(f) {
    const z0 = scale();
    const cx = (scroll.scrollLeft + scroll.clientWidth / 2) / z0, cy = (scroll.scrollTop + scroll.clientHeight / 2) / z0;
    st.zoom = Math.max(fit() * 0.6, Math.min(fit() * 4, z0 * f));
    layout();
    const z = scale();
    scroll.scrollLeft = cx * z - scroll.clientWidth / 2; scroll.scrollTop = cy * z - scroll.clientHeight / 2;
  }
  function span() {
    const p = P(), from = p.lines[p.from[0]][0], to = p.lines[p.to[0]][0];
    return [from - p.pitch * 1.5, to + p.pitch * 1.3];       // the lines plus a little around them
  }
  function sizeToLines() {
    const [a, b] = span(), z = scale();
    scroll.style.height = Math.round(Math.max(150, Math.min(window.innerHeight * 0.5, (b - a) * z))) + "px";
  }
  function toMark() {
    const p = P(), z = scale(), [a, b] = span();
    scroll.scrollTop = Math.max(0, ((a + b) / 2) * z - scroll.clientHeight / 2);
    const x = (st.page === 0 ? p.from[1] : p.lines[0][1]) * z;
    scroll.scrollLeft = x < scroll.clientWidth * 0.7 ? 0 : x - scroll.clientWidth / 3;
  }
  function draw() {
    const p = P();
    tabs.replaceChildren();
    if (view.pages.length > 1) {
      view.pages.forEach((q, i) => {
        const t = btn(`fol. ${q.page}`, i === 0 ? "Where the sentence starts" : "Where it goes on", () => { st.page = i; draw(); });
        t.classList.toggle("on", i === st.page);
        t.setAttribute("aria-pressed", String(i === st.page));
        tabs.append(t);
      });
    } else {
      tabs.append(el("span", null, `fol. ${p.page}`));
    }
    img.alt = `${view.manuscript}, fol. ${p.page}`;
    svg.setAttribute("viewBox", `0 0 ${p.width} ${p.height}`);
    svg.replaceChildren();
    const h = p.pitch / 2, [l0, x0] = p.from, [l1, x1] = p.to;
    for (let li = l0; li <= l1; li++) {
      const [y, a0, a1] = p.lines[li];
      const a = li === l0 ? x0 : a0 - 6, b = li === l1 ? x1 : a1 + 6;
      if (b <= a) continue;
      const r = document.createElementNS(ns, "rect");
      r.setAttribute("class", "band");
      r.setAttribute("x", a); r.setAttribute("y", y - h * 0.95);
      r.setAttribute("width", b - a); r.setAttribute("height", h * 1.75);
      r.setAttribute("rx", 6);
      svg.append(r);
    }
    if (st.page === 0) {
      const y = p.lines[l0][0], m = document.createElementNS(ns, "line");
      m.setAttribute("class", "start");
      m.setAttribute("x1", x0); m.setAttribute("x2", x0);
      m.setAttribute("y1", y - h * 1.15); m.setAttribute("y2", y + h * 0.95);
      svg.append(m);
    }
    layout(); sizeToLines();
    if (img.getAttribute("src") !== p.image) { img.onload = toMark; img.src = p.image; } else toMark();
  }
  box.show = () => { draw(); };
  box.addEventListener("keydown", (ev) => {
    if (ev.key === "+" || ev.key === "=") { zoomBy(1.3); ev.preventDefault(); }
    else if (ev.key === "-") { zoomBy(1 / 1.3); ev.preventDefault(); }
  });
  return box;
}

// The sentence of a result, with the words of its anchor marked and, as on
// the 2015 site, a small label at the left edge of every matched node
// (item.edges: [token, label, kind]; kind a = anchor, m = matched, e = a
// node without words, such as an empty subject, shown before the next word).
function resultText(item, tag) {
  const text = el(tag, "text");
  const edges = new Map();
  for (const [t, label, kind] of item.edges || []) {
    if (!edges.has(t)) edges.set(t, []);
    edges.get(t).push([label, kind]);
  }
  const labels = (t) => (edges.get(t) || []).map(([label, kind]) => {
    const e = el("span", `edge ${kind}`, label);
    e.title = kind === "a" ? `${label} (anchor)` : kind === "e" ? `${label} (no words)` : label;
    return e;
  });
  // tokens: [text, inAnchor, glue]; glue "l" = a mark after the word before
  // (comma, stop), "r" = before the next word (opening quote)
  let open = null;
  item.tokens.forEach(([w, inAnchor, glue], i) => {
    const space = i > 0 && glue !== "l" && item.tokens[i - 1][2] !== "r" ? " " : "";
    if (inAnchor) {
      if (!open) {
        if (space) text.append(space);       // the space before the highlight
        open = el("mark"); text.append(open);
      } else if (space) open.append(space);
      open.append(...labels(i), w);
    } else {
      if (space) text.append(space);
      open = null;
      text.append(...labels(i), w);
    }
  });
  const rest = labels(item.tokens.length);      // empty nodes after the last word
  if (rest.length) text.append(" ", ...rest);
  return text;
}

function isPreterminal(n) { return n.c.length > 0 && n.c.every((c) => "w" in c); }

function renderTree(out, node, matched, anchor, lemmas, depth) {
  out.append("(");
  const lab = el("span", "lab", node.l || "");
  if (matched.has(node.p)) lab.classList.add("m");
  if (node.p === anchor) lab.classList.add("a");
  out.append(lab);
  for (const c of node.c) {
    if ("w" in c) {
      out.append(" ");
      const empty = /^[*0{<]/.test(c.w) || c.w === "0";
      out.append(el("span", empty ? "ec" : "w", c.w));
      if (lemmas && c.m) out.append(el("span", "lem", "-" + c.m));
    } else if (isPreterminal(c) && isPreterminal(node)) {
      out.append(" ");
      renderTree(out, c, matched, anchor, lemmas, depth + 1);
    } else {
      out.append("\n" + "  ".repeat(depth + 1));
      renderTree(out, c, matched, anchor, lemmas, depth + 1);
    }
  }
  out.append(")");
}

// ---------------------------------------------------------------- summary
async function loadSummary() {
  if (!state.job) return;
  $("summary").replaceChildren(el("p", "empty", "Computing…"));
  try {
    // grouped by century, as on the 2015 site (the API can group by any attribute)
    state.summary = await api(`/api/jobs/${state.job.id}/summary`);
  } catch (e) { $("summary").replaceChildren(el("p", "error", e.message)); return; }
  renderSummary();
}

// As on the 2015 site: the dependent variable is the first coding variable
// whose values are exactly 0 and 1; without one, the summary shows rates.
function dependentVariable(s) {
  return Object.keys(s.coding).find((v) => {
    const vals = s.coding[v];
    return vals.length === 2 && vals.includes("0") && vals.includes("1");
  }) || null;
}

function renderSummary() {
  const s = state.summary, box = $("summary");
  const dep = dependentVariable(s);
  // results without a value for the grouping attribute (e.g. no century)
  // stay in the tables but are left out of the plot, where a "(none)" point
  // at the end would look like part of the trend
  const valued = s.groups.filter((g) => g.group !== "");
  const unvalued = s.groups.length - valued.length && valued.length
    ? s.groups.filter((g) => g.group === "").reduce((n, g) => n + g.results, 0) : 0;
  const card = chartCard(unvalued ? { ...s, groups: valued } : s, dep);
  if (unvalued) {
    card.querySelector(".sub").textContent +=
      ` · ${fmt(unvalued)} result${unvalued === 1 ? "" : "s"} without a ${s.group_by || "value"} not plotted`;
  }
  box.replaceChildren(card);
  const label = s.group_by || "group";
  box.append(el("h3", "table-title", `By ${label}`), groupTable(s, dep));
  box.append(el("h3", "table-title", "By text"), textTable(s, dep));
}

function shareSeries(s, dep) {
  const groups = s.groups;
  const by = s.group_by || "corpus";
  if (!dep) {
    return {
      title: "Results per 1,000 words", subtitle: `by ${by} · ${fmt(s.total)} results`,
      series: [{ name: "results per 1,000 words", values: groups.map((g) => g.per1000) }],
      n: groups.map((g) => g.results), percent: false,
    };
  }
  return {
    title: `Share of ${dep} = 1`, subtitle: `by ${by} · percent of results`,
    series: [{ name: `${dep} = 1`,
      values: groups.map((g) => (g.results ? (100 * (g.codes[dep]["1"] || 0)) / g.results : null)) }],
    n: groups.map((g) => g.results), percent: true,
  };
}

const SERIES = ["--series-1", "--series-2", "--series-3", "--series-4"];
const NS = "http://www.w3.org/2000/svg";
const svgEl = (tag, attrs) => {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, v);
  return e;
};

function chartCard(s, variable) {
  const data = shareSeries(s, variable);
  const card = el("div", "chart-card");
  card.append(el("h3", null, data.title), el("div", "sub", data.subtitle));
  const groups = s.groups.map((g) => g.group === "" ? "(none)" : g.group);
  if (data.series.length > 1) {
    const legend = el("div", "legend");
    data.series.forEach((ser, i) => {
      const item = el("span"); const key = el("i");
      key.style.background = `var(${SERIES[i]})`;
      item.append(key, ser.name); legend.append(item);
    });
    card.append(legend);
  }
  const wrap = el("div", "chart");
  const multi = data.series.length > 1;
  const W = 760, H = 300, m = { l: 44, r: multi ? 110 : 16, t: 12, b: 34 };
  const svg = svgEl("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": data.title });
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const all = data.series.flatMap((x) => x.values).filter((v) => v !== null);
  let ymax = data.percent ? 100 : Math.max(1, ...all) * 1.1;
  const nice = (v) => { const p = 10 ** Math.floor(Math.log10(v)); return Math.ceil(v / p) * p; };
  if (!data.percent) ymax = nice(ymax);
  const x = (i) => m.l + (groups.length === 1 ? iw / 2 : (i * iw) / (groups.length - 1));
  const y = (v) => m.t + ih - (v / ymax) * ih;
  const grid = svgEl("g", { class: "grid" });
  for (let k = 0; k <= 4; k++) {
    const v = (ymax * k) / 4, yy = y(v);
    grid.append(svgEl("line", { x1: m.l, x2: m.l + iw, y1: yy, y2: yy }));
    const t = svgEl("text", { x: m.l - 8, y: yy + 4, "text-anchor": "end" });
    t.textContent = data.percent ? `${Math.round(v)}%` : fmt(Math.round(v * 10) / 10);
    svg.append(t);
  }
  svg.prepend(grid);
  const axis = svgEl("g", { class: "axis" });
  axis.append(svgEl("line", { x1: m.l, x2: m.l + iw, y1: m.t + ih, y2: m.t + ih }));
  svg.append(axis);
  const step = Math.ceil(groups.length / 12);
  groups.forEach((g, i) => {
    if (i % step) return;
    const t = svgEl("text", { x: x(i), y: H - 12, "text-anchor": "middle" });
    t.textContent = g; svg.append(t);
  });
  data.series.forEach((ser, si) => {
    const color = `var(${SERIES[si]})`;
    let d = "", pen = false;
    ser.values.forEach((v, i) => {
      if (v === null) { pen = false; return; }
      d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`; pen = true;
    });
    svg.append(svgEl("path", { d, fill: "none", stroke: color, "stroke-width": 2,
      "stroke-linejoin": "round", "stroke-linecap": "round" }));
    ser.values.forEach((v, i) => {
      if (v === null) return;
      svg.append(svgEl("circle", { cx: x(i), cy: y(v), r: 4, fill: color,
        stroke: "var(--surface)", "stroke-width": 2 }));
    });
    // direct label at the last point (identity is never color alone)
    const last = ser.values.map((v, i) => [v, i]).filter(([v]) => v !== null).pop();
    if (last && data.series.length > 1) {
      const t = svgEl("text", { x: x(last[1]) + 10, y: y(last[0]) + 4, class: "dl" });
      t.textContent = ser.name; svg.append(t);
    }
  });
  // crosshair + tooltip: snaps to the nearest group, lists every series and N
  const xh = svgEl("line", { class: "xhair", y1: m.t, y2: m.t + ih, visibility: "hidden" });
  svg.append(xh);
  const hit = svgEl("rect", { x: m.l - 10, y: m.t, width: iw + 20, height: ih, fill: "transparent" });
  svg.append(hit);
  const tip = el("div", "tip");
  const move = (ev) => {
    const r = svg.getBoundingClientRect(), sx = ((ev.clientX - r.left) / r.width) * W;
    let i = groups.length === 1 ? 0 : Math.round(((sx - m.l) / iw) * (groups.length - 1));
    i = Math.max(0, Math.min(groups.length - 1, i));
    xh.setAttribute("x1", x(i)); xh.setAttribute("x2", x(i)); xh.setAttribute("visibility", "visible");
    tip.replaceChildren(el("div", "h", `${s.group_by || "group"} ${groups[i]} · N = ${fmt(data.n[i])}`));
    data.series.forEach((ser, si) => {
      const row = el("div", "row"), key = el("i");
      key.style.background = `var(${SERIES[si]})`;
      const v = ser.values[i];
      row.append(key, el("b", null, v === null ? "–" : data.percent ? `${v.toFixed(1)}%` : fmt(Math.round(v * 100) / 100)),
        el("span", null, ser.name));
      tip.append(row);
    });
    tip.style.display = "block";
    const px = (x(i) / W) * r.width;
    tip.style.left = `${Math.min(px + 12, r.width - tip.offsetWidth - 4)}px`;
    tip.style.top = "8px";
  };
  hit.addEventListener("pointermove", move);
  hit.addEventListener("pointerleave", () => { tip.style.display = "none"; xh.setAttribute("visibility", "hidden"); });
  wrap.append(svg, tip);
  card.append(wrap);
  return card;
}

function table(headers, rows, cls) {
  const wrap = el("div", "table-wrap"), t = el("table", "data" + (cls ? " " + cls : ""));
  const tr = el("tr");
  for (const h of headers) tr.append(el("th", null, h));
  const thead = el("thead"); thead.append(tr); t.append(thead);
  const tbody = el("tbody");
  for (const r of rows) {
    const row = el("tr");
    for (const c of r) row.append(el("td", null, c));
    tbody.append(row);
  }
  t.append(tbody); wrap.append(t);
  return wrap;
}

function depCols(dep, codes, results) {
  if (!dep) return [];
  const n = codes[dep]["1"] || 0;
  return [results ? `${((100 * n) / results).toFixed(1)}%` : "–", fmt(n)];
}

const depHeads = (dep) => (dep ? [`% ${dep}=1`, `${dep}=1`] : []);

// columns as on the 2015 site: (dependent %, count), results, result trees,
// total trees, results per 1,000 words
function groupTable(s, dep) {
  const heads = [s.group_by || "group", ...depHeads(dep), "results", "result trees", "trees", "per 1,000 words"];
  const rows = s.groups.map((g) => [g.group === "" ? "(none)" : g.group, ...depCols(dep, g.codes, g.results),
    fmt(g.results), fmt(g.result_trees), fmt(g.trees), g.per1000 ?? "–"]);
  return table(heads, rows);
}

function textTable(s, dep) {
  const heads = ["year", "text", ...depHeads(dep), "results", "result trees", "trees", "per 1,000 words"];
  const rows = s.texts.map((t) => [t.year, t.text, ...depCols(dep, t.codes, t.results),
    fmt(t.results), fmt(t.result_trees), fmt(t.trees), t.per1000 ?? "–"]);
  return table(heads, rows, "by-text");
}

init().catch((e) => showError(e.message));
