// The Corpora page of the user's own Treebank Studio: each corpus with the
// state of its index, and Rebuild. Only on local servers (/corpora does not
// exist on treebankstudio.org). The list is read again every 10 seconds,
// which also keeps the server from stopping as unused while the page is
// open.
const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = String(text);
  return e;
};
const fmt = (n) => (n === null || n === undefined ? "" : Number(n).toLocaleString("en-US"));
const when = (iso) => (iso ? iso.replace("T", " ").slice(0, 16) : "");
const busy = new Set();          // corpora being rebuilt from this page

const STATES = {
  current: ["up to date", "ok"],
  old: ["built by an older version: rebuild it", "bad"],
  damaged: ["its index is damaged: rebuild it", "bad"],
  newer: ["built by a newer version: update Treebank Studio, or rebuild it", "bad"],
  unreadable: ["no permission to read its index", "bad"],
  busy: ["its index is being written by another program", "bad"],
  missing: ["no index: rebuild it", "bad"],
  gone: ["its folder is gone", "bad"],
  fixed: ["fixed (no folder of files behind it)", "muted"],
};

async function post(path, body) {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body) });
  const data = await r.json().catch(() => ({}));
  if (!r.ok || data.error) throw new Error(data.error || `${r.status} ${r.statusText}`);
  return data;
}

function card(c) {
  const box = el("section", "corpus-row");
  const head = el("div", "corpus-row-head");
  head.append(el("h2", null, c.name), el("code", "hint", c.id));
  const [text, tone] = STATES[c.state] || [c.state, "muted"];
  const badge = el("span", `state ${tone}`, busy.has(c.id) ? "working ..." : text);
  head.append(badge);
  box.append(head);
  const lines = el("dl", "corpus-facts");
  const fact = (k, v) => { if (v) { lines.append(el("dt", null, k), el("dd", null, v)); } };
  fact("Folder", c.folder);
  if (c.trees !== undefined) fact("Size", `${fmt(c.files)} files, ${fmt(c.trees)} trees; index ${c.megabytes} MB`);
  fact("Built", when(c.built));
  box.append(lines);
  if (c.state === "gone") {
    // moved, renamed or deleted: what to do (local.folder_gone says the same)
    box.append(el("p", "hint", `The folder above is no longer there. If it moved, remove the corpus `
      + `and add it again from its new place: treebankstudio corpus remove ${c.id}, then `
      + `treebankstudio corpus add <new folder>. If you no longer want it: treebankstudio corpus remove ${c.id}.`));
    return box;
  }
  if (c.folder) {
    const actions = el("div", "corpus-actions");
    const rebuild = el("button", null, "Rebuild");
    rebuild.title = "Make the index again from all the files (the old one is searched until then)";
    rebuild.disabled = busy.has(c.id);
    rebuild.onclick = () => act(c.id, "/api/local/reindex", { corpus: c.id });
    actions.append(rebuild);
    box.append(actions);
  }
  return box;
}

async function act(id, path, body) {
  busy.add(id);
  await load();
  try {
    await post(path, body);
    $("error").hidden = true;
  } catch (e) {
    $("error").textContent = `${id}: ${e.message}`;
    $("error").hidden = false;
  } finally {
    busy.delete(id);
    await load();
  }
}

async function load() {
  try {
    const r = await fetch("/api/local/corpora");
    if (!r.ok) throw new Error(`${r.status} ${r.statusText}`);
    const { corpora } = await r.json();
    const list = $("list");
    list.replaceChildren();
    if (!corpora.length) {
      list.append(el("p", "empty", "No corpora yet. Add a folder of .psd files (or .txt files with trees) with: treebankstudio corpus add /path/to/folder"));
    }
    for (const c of corpora) list.append(card(c));
  } catch (e) {
    $("error").textContent = `Could not read the list of corpora: ${e.message}`;
    $("error").hidden = false;
  }
}

load();
setInterval(load, 10_000);
