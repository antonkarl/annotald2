// Annotald 2 — editor UI, commands and the settings.js API.
// Copyright (c) 2026 Anton Karl Ingason.  GPL-3.0-or-later.
//
// Loaded before the project's settings.js, so that settings can call
// addCommand, styleTag, ... and refer to command functions by name.
// Settings files written for Annotald 1.x (addCommand({keycode: 65},
// leafAfter)) and for the IcePaHC version (addCommand(65, "leafafter"))
// both work.

"use strict";

// ----------------------------------------------------------------------
// Settings variables.  settings.js may redefine any of these with `var`.

var logDetail = false;
var displayCaseMenu = false;
var caseTags = [];
var casePhrases = [];
var caseMarkers = ["N", "A", "D", "G"];
var caseBarriers = ["IP", "CP", "NP"];
var testValidPhraseLabel = undefined;
var testValidLeafLabel = undefined;
var extensions = [];
var clause_extensions = undefined;
var leaf_extensions = undefined;
var ipnodes = ["IP-SUB", "IP-MAT", "IP-IMP", "IP-INF", "IP-PPL", "RRC"];
var commentTypes = ["COM", "TODO", "MAN"];
var defaultConMenuGroup = [];
var defaultLeafLabel = undefined; // leafBefore/leafAfter with one node
var defaultLeafText = undefined;

// ----------------------------------------------------------------------
// Editor state (internal).

const A2 = {
    settingsErrors: [], // {message, line}: found while the settings files ran
    tokens: [], // the document
    elOfUid: new Map(), // uid -> DOM element of a node
    elOfToken: new Map(), // token -> DOM element
    nodeOfUid: new Map(),
    start: null, // first selected node
    end: null, // second selected node
    undoStack: [],
    redoStack: [],
    dirty: false,
    commands: new Map(), // "ctrl|shift|alt|keycode" -> {fn, args}
    conMenuGroups: new Map(), // label -> [labels]
    conLeafs: [], // {before, label, text}
    styleSheet: null,
    legacySettings: false, // IcePaHC-style addCommand(65, "leafafter")
    searchHits: [],
    searchPos: -1,
    file: "",
    useIds: false,
    sources: [], // query mode: where each result tree comes from
    loneIndices: new Map(), // the tree being drawn: nodes whose index nothing else in it has
    lowPunctuation: new Set(), // the tree being drawn: punctuation that could be attached higher
    formatChecks: new Set(), // what is marked red in the trees: "indexes", "punctuation"
    matchSet: new Set(), // query mode: the nodes the query found
    matchPos: -1,
    contexts: new Map(), // query mode: result -> its context on display, {before, after} elements
    cursor: null, // the node last clicked or jumped to
    checksOn: false, // the project has checks and Treebank Studio
    checksShown: true, // the user wants to see them (the checkbox)
    flags: new Map(), // node -> [check names], from the last check run
    flagText: new Map(), // format check: node -> what is wrong with it
    fixMenu: null, // the open menu of a Fix button: {onKey}
    linking: null, // a node waiting for a click on the one to link it to: {n, node, onText}
    fixes: new Map(), // format check: node -> [{fix, node}], what its Fix button does
    formatMode: false, // the trees with format problems, flagged by the server (formatsession.py)
    checkInfo: new Map(), // check name -> description
    checkSeq: 0,
    checkTimer: null,
    reportedCheckErrors: new Set(),
    newIds: new Map(), // format check: token -> the ID it gets when saved
    idProblems: new Map(), // token -> problem with its ID, from the server
    tipsOn: false, // the server has a tips corpus (tips.py)
    tipsShown: true, // the user wants them (the checkbox)
    tipTimer: null,
    tipSeq: 0,
    tipKey: "", // the words of the last lookup
    tipLabels: [], // the card's labels, most common first: what Tab applies
    tipCycle: -1, // which of them Tab gave last (-1: none yet for this card)
    currentProblem: null, // the flagged node being reviewed (Next problem, the list, a click)
};

// startnode / endnode as DOM elements, for custom functions in settings
// files written for older versions.
Object.defineProperty(window, "startnode", {
    get: () => (A2.start ? A2.elOfUid.get(A2.start.uid) || null : null),
    configurable: true,
});
Object.defineProperty(window, "endnode", {
    get: () => (A2.end ? A2.elOfUid.get(A2.end.uid) || null : null),
    configurable: true,
});

// ----------------------------------------------------------------------
// Settings API

function addCommand(spec, fn, ...args) {
    if (typeof spec === "number") {
        // IcePaHC style: addCommand(keycode, "type", argument)
        A2.legacySettings = true;
        legacyCommand(spec, fn, args[0]);
        return;
    }
    if (typeof fn !== "function") {
        A2.settingsErrors.push({ message: "addCommand for key " + (spec && spec.keycode) + ": " + JSON.stringify(fn) +
                                          " is not a function" });
        return;
    }
    A2.commands.set(keyId(spec.keycode, !!spec.ctrl, !!spec.shift, !!spec.alt), { fn, args });
}

function legacyCommand(keycode, type, arg) {
    const set = (shift, fn, args) => A2.commands.set(keyId(keycode, false, shift, false), { fn, args });
    switch (type) {
        case "leafafter": return set(false, leafAfter, []);
        case "leafbefore": return set(false, leafBefore, []);
        case "setlabel": return set(false, setLabel, [arg]);
        case "makenode":
            set(false, makeNode, [arg]);
            return set(true, setLabel, [[arg]]);
        case "toggleextension": return set(false, toggleExtension, [arg]);
        case "undo": return set(false, undo, []);
        case "redo": return set(false, redo, []);
        case "prunenode": return set(false, pruneNode, []);
        case "coindex": return set(false, coIndex, []);
        case "clearselection": return set(false, clearSelection, []);
        case "rename": return set(false, editNode, []);
        default: A2.settingsErrors.push({ message: "addCommand for key " + keycode + ": unknown command " + JSON.stringify(type) });
    }
}

function keyId(code, ctrl, shift, alt) {
    return (ctrl ? "C" : "") + (shift ? "S" : "") + (alt ? "A" : "") + code;
}

function addConMenuGroup(group) {
    group.forEach((label) => A2.conMenuGroups.set(label, group));
}

function addConMenu(label, suggestions) {
    A2.conMenuGroups.set(label, suggestions);
}

function addConLeafBefore(label, text) {
    A2.conLeafs.push({ before: true, label, text });
}

function addConLeafAfter(label, text) {
    A2.conLeafs.push({ before: false, label, text });
}

function addStyle(css) {
    if (!A2.styleSheet) {
        const el = document.createElement("style");
        document.head.appendChild(el);
        A2.styleSheet = el;
    }
    A2.styleSheet.appendChild(document.createTextNode(css + "\n"));
}

function cssString(s) {
    return '"' + String(s).replace(/["\\]/g, "\\$&") + '"';
}

// Style nodes whose category is `tag`: NP matches NP, NP-SBJ, NP-1, not NPR.
function styleTag(tag, css) {
    addStyle(".snode[data-cat=" + cssString(tag) + "] { " + css + " }");
}

// Style nodes that carry the dash tag `tag` (e.g. "FLAG").
function styleDashTag(tag, css) {
    addStyle(".snode[data-dash~=" + cssString(tag) + "] { " + css + " }");
}

function styleTags(tags, css) {
    tags.forEach((t) => styleTag(t, css));
}

// A label validator for testValidLeafLabel / testValidPhraseLabel.
function basesAndDashes(bases, dashes) {
    return (label) => {
        const parts = Model.coreLabel(label).split("-");
        return bases.includes(parts[0]) && parts.slice(1).every((d) => dashes.includes(d));
    };
}

// ----------------------------------------------------------------------
// Messages

function message(text, kind) {
    const pane = document.getElementById("messages");
    if (!pane) return;
    const div = document.createElement("div");
    div.className = "msg" + (kind ? " msg-" + kind : "");
    div.textContent = text;
    pane.prepend(div);
    while (pane.children.length > 30) pane.lastChild.remove();
}

function refuse(text) {
    message(text, "warn");
    return false;
}

// ----------------------------------------------------------------------
// Rendering

function isIpLabel(label) {
    const core = Model.coreLabel(label);
    return ipnodes.some((ip) => core === ip || core.startsWith(ip + "-") || core.startsWith(ip + "="));
}

const LOW_PUNCTUATION = "this punctuation can be attached higher in the tree";
const LONE_INDEX = "nothing else in this tree has this index";

function renderNode(n, isRoot) {
    const el = document.createElement("div");
    el.className = "snode";
    if (isRoot) el.classList.add("root");
    el.dataset.uid = n.uid;
    el.dataset.cat = Model.baseCat(n.label);
    el.dataset.dash = " " + Model.dashTags(n.label).join(" ") + " ";
    A2.elOfUid.set(n.uid, el);
    A2.nodeOfUid.set(n.uid, n);

    const lab = document.createElement("span");
    lab.className = "label";
    const lone = A2.loneIndices.get(n);
    if (lone && lone.label) markIndex(lab, n.label);
    else lab.textContent = n.label;
    el.appendChild(lab);
    const low = A2.lowPunctuation.has(n);
    if (low) {
        el.classList.add("lowpunct");
        el.title = LOW_PUNCTUATION;
    }
    if (A2.matchSet.has(n)) el.classList.add("querymatch");
    const flags = A2.flags.get(n);
    if (flags) {
        el.classList.add("flagged");
        if (n === A2.currentProblem) el.classList.add("currentproblem");
        const f = document.createElement("span");
        f.className = A2.formatMode ? "formatnote" : "flagnote";
        f.textContent = flags.join(", ");
        f.title = A2.flagText.get(n) || flags.map((c) => A2.checkInfo.get(c) || c).join("\n");
        el.appendChild(f);
        const fixes = A2.fixes.get(n);
        if (fixes) {
            const b = document.createElement("button");
            b.type = "button";
            b.className = "fixbutton";
            // … : it asks first
            b.textContent = ["choose", "link", "lemma", "ids"].includes(fixes[0].fix.do) || fixes[0].fix.ask ? "Fix…" : "Fix";
            b.title = "Fix: " + fixes[0].fix.say + " (Shift-F for the current problem)";
            b.addEventListener("click", () => fixProblem(n));
            el.appendChild(b);
        }
    }
    if ((lone || low) && !A2.formatMode) {
        // the format checks' own flag, like a check's but paler
        const f = document.createElement("span");
        f.className = "formatnote";
        f.textContent = [lone && "lone-index", low && "low-punctuation"].filter(Boolean).join(", ");
        f.title = [lone && LONE_INDEX, low && LOW_PUNCTUATION].filter(Boolean).join("\n");
        el.appendChild(f);
    }

    if (Model.isLeaf(n)) {
        el.classList.add("leaf");
        el.appendChild(renderWord(n));
    } else if (n.collapsed) {
        el.classList.add("collapsed");
        const w = document.createElement("span");
        w.className = "wnode";
        w.dir = "auto";
        w.textContent = Model.leaves(n).map((l) => l.text).join(" ");
        el.appendChild(w);
    } else {
        if (isIpLabel(n.label)) el.classList.add("ipnode");
        n.children.forEach((c) => el.appendChild(renderNode(c, false)));
    }
    return el;
}

// Show a label or a trace with its index in red: nothing else in the tree has it.
function markIndex(el, text) {
    const at = Math.max(text.lastIndexOf("-"), text.lastIndexOf("="));
    const ix = document.createElement("span");
    ix.className = "loneindex";
    ix.textContent = text.slice(at);
    ix.title = "nothing else in this tree has the index " + text.slice(at + 1);
    el.append(text.slice(0, at), ix);
}

function renderWord(n) {
    const w = document.createElement("span");
    w.className = "wnode";
    if (Model.isEmptyLeaf(n)) {
        w.classList.add("empty");
        const lone = A2.loneIndices.get(n);
        if (lone && lone.text) markIndex(w, n.text);
        else w.textContent = n.text;
        return w;
    }
    const lem = Model.splitLemma(n.text);
    if (lem) {
        w.appendChild(document.createTextNode(lem.word));
        const l = document.createElement("span");
        l.className = "lemma";
        l.textContent = Model.joinLemma("", lem.lemma);
        w.appendChild(l);
    } else {
        w.textContent = n.text;
    }
    return w;
}

// Trees get IDs (in files that use them) unless all they hold is a
// word-level node such as (CODE ...); same rule as the server (ids.py).
function wantsId(t) {
    return !!idMode(t) && t.children.some((c) => !Model.isLeaf(c));
}

// What saving does with the IDs of this tree's file: "positional" (renumbered),
// "kept", or null (it has none).
function idMode(t) {
    return t.group !== undefined ? A2.sources[t.group].idMode : A2.useIds;
}

// What marks the parts of a word split in this tree: zu@ @m or mál$ $inu.
function splitMarker(t) {
    return t.group !== undefined ? A2.sources[t.group].splitMarker : A2.splitMarker;
}

function renderToken(t) {
    const el = document.createElement("div");
    el.className = "token";
    let hasId = false;
    const indices = Model.indexProblems(t);
    // for the nodes drawn below
    A2.loneIndices = A2.formatChecks.has("indexes") ? indices.lone : new Map();
    A2.lowPunctuation = A2.formatChecks.has("punctuation") ? Model.lowPunctuation(t) : new Set();
    if (t.group !== undefined) {
        // query mode: where this tree is
        const src = A2.sources[t.group];
        const head = document.createElement("div");
        head.className = "tokhead";
        const first = A2.tokens.findIndex((x) => x.group === t.group) === A2.tokens.indexOf(t);
        head.textContent = src.file + " · tree " + src.tree + (first ? "" : " (split off)");
        const line = document.createElement("div");
        line.className = "tokline";
        line.appendChild(head);
        el.appendChild(line);
    }
    for (const c of t.children) {
        if (Model.isIdNode(c)) {
            hasId = true;
            const id = document.createElement("div");
            id.className = "tokid";
            id.textContent = c.text;
            const problem = A2.idProblems.get(t);
            if (A2.newIds.has(t)) {
                id.classList.add("idpending");
                id.textContent += " → " + A2.newIds.get(t) + " when saved";
            } else if (problem) {
                id.classList.add("idproblem");
                id.textContent += " — " + problem;
            }
            el.appendChild(id);
        } else {
            el.appendChild(renderNode(c, true));
        }
    }
    const bad = indices.malformed;
    if (bad.length && !A2.formatMode) {
        // shown, not changed: saving writes them as they are
        const note = document.createElement("div");
        note.className = "tokid idproblem indexproblem";
        note.textContent = "malformed index " + [...new Set(bad)].join(", ") +
            ": indexes are 1, 2, 3, ... or 0, 00, 000, ...";
        el.appendChild(note);
    }
    if (!hasId && wantsId(t)) {
        const id = document.createElement("div");
        id.className = "tokid idpending";
        id.textContent = A2.newIds.has(t)
            ? "gets the ID " + A2.newIds.get(t) + " when saved"
            : idMode(t) === "positional" && A2.formatMode
            ? "no ID: the tree gets one when an edit to this file is saved"
            : idMode(t) === "positional"
            ? "new tree: gets an ID when saved"
            : "no ID (this file's IDs are kept as they are, not renumbered)";
        el.appendChild(id);
    }
    t.parent = null;
    t.children.forEach((c) => (c.parent = t));
    const old = A2.elOfToken.get(t);
    if (old) old.replaceWith(el);
    A2.elOfToken.set(t, el);
    return el;
}

// Re-render the given tokens and put the token elements in document order.
function refresh(tokens) {
    // redrawing the tree whose label is being edited removes the editor:
    // the edit is given up, as with Esc (otherwise, when the checks redraw a
    // tree while its root's label is being edited, every key and click
    // would be ignored after that)
    if (A2.editing && A2.editingNode && tokens.includes(Model.tokenOf(A2.editingNode))) {
        A2.editing = false;
        A2.editingNode = null;
    }
    tokens.forEach(renderToken);
    const pane = document.getElementById("sn0");
    let cur = pane.firstElementChild;
    for (const t of A2.tokens) {
        let el = A2.elOfToken.get(t);
        if (!el) el = renderToken(t);
        if (el !== cur) pane.insertBefore(el, cur);
        else cur = cur.nextElementSibling;
    }
    // drop elements of tokens that are gone
    const live = new Set(A2.tokens);
    for (const [t, el] of A2.elOfToken) {
        if (!live.has(t)) {
            el.remove();
            A2.elOfToken.delete(t);
        }
    }
    placeContexts();
    updateSelection();
}

function renderAll() {
    const pane = document.getElementById("sn0");
    pane.textContent = "";
    A2.elOfToken.clear();
    A2.elOfUid.clear();
    A2.nodeOfUid.clear();
    const frag = document.createDocumentFragment();
    A2.tokens.forEach((t) => frag.appendChild(renderToken(t)));
    pane.appendChild(frag);
    placeContexts();
}

// ----------------------------------------------------------------------
// Selection

function nodeAlive(n) {
    return n && A2.tokens.includes(Model.tokenOf(n));
}

function updateSelection() {
    document.querySelectorAll(".snodesel").forEach((e) => e.classList.remove("snodesel"));
    if (A2.start && !nodeAlive(A2.start)) A2.start = null;
    if (A2.end && !nodeAlive(A2.end)) A2.end = null;
    if (!A2.start && A2.end) [A2.start, A2.end] = [A2.end, null];
    for (const n of [A2.start, A2.end]) {
        const el = n && A2.elOfUid.get(n.uid);
        if (el) el.classList.add("snodesel");
    }
    scheduleTips();
    positionTips();
    updateUrtext();
}

// The text of the selected tree, at the bottom of the window, as in
// Annotald 1.x ("urtext"): its ID in bold, then the words without lemmas,
// empty categories or CODE, split words joined. It can be selected and
// copied (to look words up, and to read the context without the tree).
// Shown while something is selected.
function sentenceText(tok) {
    const out = [];
    for (const l of Model.leaves(tok)) {
        if (!Model.isTextLeaf(l)) continue;
        const lem = Model.splitLemma(l.text);
        let w = lem ? lem.word : l.text;
        const punct = l.label === "PUNC" || !/[\p{L}\p{N}]/u.test(l.label);
        const joinPrev = /^[$@<]/.test(w) && out.length && /[$@>]$/.test(out[out.length - 1]);
        if (joinPrev && out.length) {
            out[out.length - 1] = out[out.length - 1].replace(/[$@>]$/, "") + w.replace(/^[$@<]/, "");
        } else if (punct && out.length && /^[.,:;!?)\]»”’]+$/.test(w)) {
            out[out.length - 1] += w;
        } else {
            out.push(w);
        }
    }
    return out.map((w) => w.replace(/^[$@<]|[$@>]$/g, "")).join(" ");
}

function updateUrtext() {
    const bar = document.getElementById("urtext");
    if (!bar) return;
    const n = A2.start;
    if (!n || !nodeAlive(n)) {
        bar.style.display = "none";
        return;
    }
    const tok = Model.tokenOf(n);
    bar.textContent = "";
    const idLeaf = tok.children.find((c) => c.label === "ID");
    if (idLeaf) {
        const b = document.createElement("b");
        b.textContent = idLeaf.text + ": ";
        b.dir = "ltr";
        bar.appendChild(b);
    }
    const text = document.createElement("span");
    text.dir = "auto"; // text in Hebrew script (e.g. Yiddish) runs right to left
    text.textContent = sentenceText(tok);
    bar.appendChild(text);
    bar.style.display = "";
}

function selectNode(n) {
    if (A2.start === n) {
        A2.start = A2.end;
        A2.end = null;
    } else if (!A2.start) {
        A2.start = n;
    } else if (A2.end === n) {
        A2.end = null;
    } else {
        A2.end = n;
    }
    updateSelection();
}

function select(n) {
    A2.start = n;
    A2.end = null;
    updateSelection();
}

function clearSelection() {
    A2.start = A2.end = null;
    hideContextMenu();
    updateSelection();
}

// ----------------------------------------------------------------------
// Changes and undo
//
// Every edit runs inside change(): the affected tokens are snapshotted,
// the edit is applied, and if it fails or changes the text of the corpus it
// is rolled back.  An undo step remembers the token list and snapshots of
// the touched tokens before and after.

function tokenIndex(t) {
    return A2.tokens.indexOf(t);
}

// The words of the given trees, in order.  (Trees without words, such as
// CODE-only trees, contribute nothing, so merging them away is allowed.)
// The words that an edit must not change; without their lemmas if the edit
// is to a lemma.
function corpusText(tokens, lemmaEdit) {
    const words = tokens.flatMap((t) => Model.words(t));
    return (lemmaEdit ? words.map((w) => (Model.splitLemma(w) || { word: w }).word) : words).join(" ");
}

function change(involved, fn, opts) {
    opts = opts || {};
    hideContextMenu();
    // the touched tokens: a contiguous stretch of the document
    const idx = involved.map((n) => tokenIndex(Model.tokenOf(n))).filter((i) => i >= 0);
    if (!idx.length) return false;
    const lo = Math.min(...idx);
    const hi = Math.max(...idx);
    const touched = A2.tokens.slice(lo, hi + 1);
    const beforeList = A2.tokens.slice();
    const beforeSet = new Set(beforeList);
    const snaps = new Map(touched.map((t) => [t, Model.clone(t)]));
    const textBefore = corpusText(touched, opts.lemmaEdit);

    let ok;
    try {
        ok = fn() !== false;
    } catch (e) {
        console.error(e);
        ok = refuse("Internal error: " + e.message);
    }
    const after = A2.tokens.filter((t) => snaps.has(t) || !beforeSet.has(t));
    if (ok && opts.checkText !== false && corpusText(after, opts.lemmaEdit) !== textBefore) {
        ok = refuse("Not done: that would change the text.");
    }
    if (!ok) {
        A2.tokens = beforeList;
        for (const [t, s] of snaps) Model.restoreInto(t, s);
        refresh(touched);
        return false;
    }
    A2.undoStack.push({
        before: { list: beforeList, snaps },
        after: { list: A2.tokens.slice(), snaps: new Map(after.map((t) => [t, Model.clone(t)])) },
    });
    if (A2.undoStack.length > 500) A2.undoStack.shift();
    A2.redoStack = [];
    setDirty(true);
    A2.pageDirty = true;
    refresh(after);
    scheduleChecks();
    return true;
}

function applyState(state) {
    A2.tokens = state.list.slice();
    const touched = [];
    for (const [t, s] of state.snaps) {
        Model.restoreInto(t, s);
        if (A2.tokens.includes(t)) touched.push(t);
    }
    A2.start = A2.end = null;
    refresh(touched);
    setDirty(true);
    A2.pageDirty = true;
    scheduleChecks();
}

function undo() {
    const step = A2.undoStack.pop();
    if (!step) return refuse("Nothing to undo.");
    applyState(step.before);
    A2.redoStack.push(step);
}

function redo() {
    const step = A2.redoStack.pop();
    if (!step) return refuse("Nothing to redo.");
    applyState(step.after);
    A2.undoStack.push(step);
}

function setDirty(d) {
    A2.dirty = d;
    if (d === false) A2.pageDirty = false;
    document.title = (d ? "* " : "") + A2.file + " – Annotald";
    const b = document.getElementById("butsave");
    if (b) b.classList.toggle("dirty", d);
}

// ----------------------------------------------------------------------
// Labels

function extensionsFor(n) {
    if (Model.isLeaf(n)) return leaf_extensions || [];
    const base = Model.baseCat(n.label);
    if (base.startsWith("IP") || base.startsWith("CP")) return clause_extensions || extensions;
    return extensions;
}

// The next label in `list` after n's label (without its index); if the
// label is not in the list, the list's first label. Only the index is kept,
// as in Annotald 1.x and the IcePaHC version: NP-SBJ with the NP key gives
// NP. (Keeping "extensions" such as -SBJ while cycling would give
// NP-MSR-SBJ.)
function cycleLabel(label, list) {
    const s = Model.splitIndex(label);
    const i = list.indexOf(s.core);
    const next = i >= 0 ? list[(i + 1) % list.length] : list[0];
    return Model.withIndex(next, s.sep, s.index);
}

function toggledLabel(label, ext, list) {
    const s = Model.splitIndex(label);
    const parts = s.core.split("-");
    const at = parts.lastIndexOf(ext);
    if (at > 0) {
        parts.splice(at, 1);
    } else {
        // insert so that the extensions at the end follow `list` order
        let pos = parts.length;
        const rank = list.indexOf(ext);
        while (pos > 1 && list.includes(parts[pos - 1]) && rank >= 0 && list.indexOf(parts[pos - 1]) > rank) pos--;
        parts.splice(pos, 0, ext);
    }
    return Model.withIndex(parts.join("-"), s.sep, s.index);
}

function relabel(n, label) {
    return change([n], () => {
        n.label = label;
    });
}

// ----------------------------------------------------------------------
// Commands (these names are the settings.js API)

function setLabel(labels) {
    const n = A2.start;
    if (!n) return;
    if (Model.isTextLeaf(n)) return refuse("Use the context menu or L to change a word's tag.");
    if (!Array.isArray(labels)) {
        labels = labels[Model.baseCat(n.label)] || Object.values(labels)[0];
    }
    if (!labels || !labels.length) return;
    relabel(n, cycleLabel(n.label, labels));
}

function toggleExtension(ext, list) {
    const n = A2.start;
    if (!n || A2.end) return;
    ext = String(ext).replace(/^-/, "");
    list = (list || extensionsFor(n)).map((e) => e.replace(/^-/, ""));
    if (Model.isTextLeaf(n) && !(leaf_extensions || []).map((e) => e.replace(/^-/, "")).includes(ext)) {
        return refuse("-" + ext + " is not a word-level extension.");
    }
    relabel(n, toggledLabel(n.label, ext, list));
}

function orderedSisters() {
    let a = A2.start;
    let b = A2.end;
    if (a.parent !== b.parent) return null;
    if (a.parent.children.indexOf(a) > a.parent.children.indexOf(b)) [a, b] = [b, a];
    return [a, b];
}

function makeNode(label) {
    label = label || "XP";
    if (!A2.start) return;
    let a = A2.start;
    let b = A2.start;
    if (A2.end) {
        const s = orderedSisters();
        if (!s) return refuse("Select two sisters to make a node over them.");
        [a, b] = s;
    }
    let made = null;
    if (change([a], () => {
        made = Model.wrap(a, b, label);
    })) select(made);
}

function pruneNode() {
    const n = A2.start;
    if (!n || A2.end) return;
    const parent = n.parent;
    if (Model.isLeaf(n)) {
        if (!Model.isEmptyLeaf(n)) return refuse("Only empty categories and comments can be deleted.");
        if (!parent.isToken && parent.children.length === 1) {
            return refuse("This is the only daughter; delete its mother instead.");
        }
        const tree = Model.tokenOf(n);
        let freed = [];
        const ok = change([n], () => {
            Model.detach(n);
            freed = Model.dropLoneIndices(tree, n);
            if (parent.isToken && !Model.contentChildren(parent).length) {
                A2.tokens.splice(tokenIndex(parent), 1);
            }
        });
        if (ok) for (const k of freed) message("Took the index off " + k.label + ": nothing else has it now.");
        clearSelection();
        return;
    }
    const first = n.children[0];
    if (parent.isToken && n.children.length > 1) {
        // the top node of a tree: each daughter becomes a tree of its own,
        // as if split off (the first keeps the tree's place and ID; the
        // others get IDs when saved)
        if (change([n], () => {
            const kids = n.children.slice();
            Model.unwrap(n);
            let at = tokenIndex(parent);
            for (const k of kids.slice(1)) {
                Model.detach(k);
                const t = Model.token([k]);
                if (parent.group !== undefined) t.group = parent.group; // stays in its file
                A2.tokens.splice(++at, 0, t);
            }
        })) select(first);
        return;
    }
    if (change([n], () => {
        Model.unwrap(n);
    })) select(first);
}

// The trace an antecedent leaves behind (leafBefore/After with 2 nodes).
function traceFor(ante) {
    const core = Model.coreLabel(ante.label);
    if (core.startsWith("W")) return { label: core.slice(1), text: "*T*" };
    const parts = core.split("-");
    if (parts.includes("CL")) {
        let label = parts.filter((p) => p !== "CL").join("-");
        if (Model.baseCat(label) === "PRO") label = "NP" + label.slice(3);
        return { label, text: "*CL*" };
    }
    return { label: core, text: "*ICH*" };
}

function makeLeaf(before, label, text, target) {
    target = target || A2.start;
    if (!target) return;
    const ante = !label && A2.end ? A2.end : null;
    if (ante && Model.tokenOf(ante) !== Model.tokenOf(target)) {
        return refuse("The trace and its antecedent must be in the same tree.");
    }
    let leaf = null;
    const ok = change([target], () => {
        if (ante) {
            const tr = traceFor(ante);
            let idx = Model.getIndex(ante);
            let index;
            if (idx) {
                index = idx.index;
            } else {
                index = Model.maxIndex(Model.tokenOf(ante)) + 1;
                Model.setIndex(ante, index, "-");
            }
            leaf = Model.node(tr.label, [], tr.text + "-" + Model.indexText(index));
        } else {
            const legacy = A2.legacySettings;
            label = label || defaultLeafLabel || (legacy ? "WADVP" : "NP-SBJ");
            text = text || defaultLeafText || (legacy ? "0" : "*con*");
            leaf = Model.node(label, [], text);
        }
        if (before) Model.insertBefore(target, leaf);
        else Model.insertAfter(target, leaf);
    });
    if (ok) select(leaf);
}

function leafBefore() {
    makeLeaf(true);
}

function leafAfter() {
    makeLeaf(false);
}

function coIndex() {
    const a = A2.start;
    const b = A2.end;
    if (!a) return;
    if (!b) {
        if (Model.getIndex(a)) change([a], () => Model.removeIndex(a));
        return;
    }
    if (Model.tokenOf(a) !== Model.tokenOf(b)) return refuse("Coindexed nodes must be in the same tree.");
    const ia = Model.getIndex(a);
    const ib = Model.getIndex(b);
    change([a], () => {
        if (ia && ib && ia.index === ib.index) {
            // pressed again on a coindexed pair, whichever was clicked first:
            // -- → -= (gapping: "=" on the later or more deeply embedded node,
            // the usual case, so the second press)
            // → =- → == → none
            const [early, late] = Model.precedes(a, b, tokenIndex) ? [a, b] : [b, a];
            const types = Model.getIndex(early).sep + Model.getIndex(late).sep;
            const next = { "--": "-=", "-=": "=-", "=-": "==" }[types];
            if (next) {
                Model.setIndex(early, ia.index, next[0]);
                Model.setIndex(late, ia.index, next[1]);
            } else {
                Model.removeIndex(a);
                Model.removeIndex(b);
            }
        } else if (ia && !ib) {
            Model.setIndex(b, ia.index, "-");
        } else if (ib && !ia) {
            Model.setIndex(a, ib.index, "-");
        } else {
            const index = Model.maxIndex(Model.tokenOf(a)) + 1;
            Model.setIndex(a, index, "-");
            Model.setIndex(b, index, "-");
        }
    });
}

function toggleCollapsed() {
    const n = A2.start;
    if (!n || Model.isLeaf(n)) return;
    n.collapsed = !n.collapsed;
    refresh([Model.tokenOf(n)]);
}

// Lemmas shown or not: the checkbox in the side panel, or a key bound to
// toggleLemmata; remembered in this browser.
function setLemmas(show, keep) {
    document.body.classList.toggle("hidelemmata", !show);
    const box = document.getElementById("chklemmas");
    if (box) box.checked = show;
    if (keep !== false) remember("lemmas", show);
}

function toggleLemmata() {
    setLemmas(document.body.classList.contains("hidelemmata"));
}

// Live checks on or off (the checkbox in front of "Checks"): off stops
// running them and takes their marks away; remembered in this browser.
// The checkbox is remembered apart for the format check.
function checksKey() {
    return A2.formatMode ? "formatflags" : "checks";
}

function setChecksShown(show) {
    A2.checksShown = show;
    const box = document.getElementById("chkchecks");
    if (box) box.checked = show;
    document.getElementById("checkbody").style.display = show ? "" : "none";
    remember(checksKey(), show);
    if (show) {
        runChecks();
    } else {
        clearTimeout(A2.checkTimer);
        A2.checkSeq++; // a run still under way is ignored
        const touched = new Set([...A2.flags.keys()].filter(nodeAlive).map(Model.tokenOf));
        A2.flags = new Map();
        A2.fixes = new Map();
        refresh([...touched]);
        document.getElementById("problemcount").textContent = "off";
        document.getElementById("problemcount").classList.remove("bad");
    }
}

function remember(key, value) {
    try {
        localStorage.setItem("annotald2." + key, JSON.stringify(value));
    } catch (e) {
        /* private window etc.: not remembered */
    }
}

function recall(key, fallback) {
    try {
        const v = localStorage.getItem("annotald2." + key);
        return v === null ? fallback : JSON.parse(v);
    } catch (e) {
        return fallback;
    }
}

// --- moving -------------------------------------------------------------

const FILE = { file: true }; // right-click target: the file itself

function moveTarget(node, target) {
    // Returns an error message, or null after moving.
    if (target !== FILE) {
        if (target === node) return "";
        if (Model.isLeaf(target)) return "Cannot move a node into a leaf.";
        if (Model.isAncestor(node, target)) return "Cannot move a node into itself.";
    }
    const parent = node.parent;
    const sisters = Model.contentChildren(parent);
    // (the only root of a tree may move into another tree: that merges them)
    if (sisters.length === 1 && !(parent.isToken && target !== FILE)) {
        return "Cannot move an only daughter; move its mother instead.";
    }
    const fromToken = Model.tokenOf(node);

    if (target === FILE || Model.isAncestor(target, node)) {
        // move out to the edge of an ancestor: only first/last daughters
        const first = sisters[0] === node;
        const last = sisters[sisters.length - 1] === node;
        if (!first && !last) return "Only a first or last daughter can be moved out.";
        if (target === FILE) {
            Model.detach(node);
            const t = Model.token([node]);
            if (fromToken.group !== undefined) t.group = fromToken.group; // stays in its file
            A2.tokens.splice(tokenIndex(fromToken) + (first ? 0 : 1), 0, t);
        } else {
            let holder = node;
            while (holder.parent !== target) holder = holder.parent;
            Model.detach(node);
            if (first) Model.insertBefore(holder, node);
            else Model.insertAfter(holder, node);
        }
        return null;
    }

    const toToken = Model.tokenOf(target);
    if (toToken.group !== fromToken.group) {
        return "These trees come from different places in the files; they cannot be merged here.";
    }
    const forward = Model.precedes(node, target, tokenIndex);
    Model.detach(node);
    if (toToken !== fromToken) {
        // merging trees: keep the moved indices from clashing, each series
        // (1, 2, 3 and 0, 00, 000) on its own
        Model.shiftIndices(node, toToken);
    }
    if (forward) Model.insertAt(target, 0, node);
    else Model.appendChild(target, node);
    if (toToken !== fromToken && !Model.contentChildren(fromToken).length) {
        const id = fromToken.children.find(Model.isIdNode);
        A2.tokens.splice(tokenIndex(fromToken), 1);
        if (id && !toToken.children.some(Model.isIdNode)) {
            // into a tree without an ID, such as one that was split off
            Model.detach(id);
            Model.appendChild(toToken, id);
        } else if (id && idMode(toToken) === "positional") {
            message("Trees merged; IDs are renumbered when you save.");
        } else if (id) {
            message("Trees merged; the ID " + id.text + " is gone, the other tree's is kept.");
        }
    }
    return null;
}

function moveNode(target) {
    const node = A2.start;
    if (Model.isEmptyLeaf(node) && !node.parent.isToken) {
        return refuse("Empty categories can't be moved alone; wrap them in an XP first.");
    }
    const involved = target === FILE ? [node] : [node, target];
    let err = null;
    change(involved, () => {
        err = moveTarget(node, target);
        return err === null;
    });
    if (err) refuse(err);
    clearSelection();
}

// The top nodes of two different trees selected: those trees and the ones
// between them, as a list of tokens in order (null otherwise).
function selectedTrees() {
    const a = A2.start, b = A2.end;
    if (!a || !b || !a.parent || !b.parent || !a.parent.isToken || !b.parent.isToken) return null;
    let i = tokenIndex(Model.tokenOf(a)), j = tokenIndex(Model.tokenOf(b));
    if (i === j) return null;
    if (i > j) [i, j] = [j, i];
    return A2.tokens.slice(i, j + 1);
}

// Several whole trees into another tree (for example two IP-MATs that are
// trees of their own, moved together into another IP-MAT). Each
// tree's top node goes in as a single tree would (moveTarget: indices kept
// apart, the emptied tree removed): at the start of a later tree, at the
// end of an earlier one, in order. Anything else would reorder the words
// and is refused by change().
function moveTrees(tokens, target) {
    if (target === FILE) return refuse("These are trees already.");
    if (tokens.includes(Model.tokenOf(target))) return refuse("Cannot move trees into themselves.");
    const nodes = tokens.flatMap((t) => Model.contentChildren(t));
    const forward = tokenIndex(Model.tokenOf(target)) > tokenIndex(tokens[tokens.length - 1]);
    let err = null;
    change([...nodes, target], () => {
        for (const n of forward ? [...nodes].reverse() : nodes) {
            err = moveTarget(n, target);
            if (err !== null) return false;
        }
        return true;
    });
    if (err) refuse(err);
    clearSelection();
}

function moveNodes(target) {
    const trees = selectedTrees();
    if (trees) return moveTrees(trees, target);
    const s = orderedSisters();
    if (!s) {
        clearSelection();
        return refuse("To move several nodes, select the first and last of a row of sisters.");
    }
    const [a, b] = s;
    const involved = target === FILE ? [a] : [a, target];
    let err = null;
    change(involved, () => {
        const tmp = Model.wrap(a, b, "XP");
        if (target !== FILE && (target === tmp || Model.isAncestor(tmp, target))) {
            err = "Cannot move nodes into themselves.";
            return false;
        }
        err = moveTarget(tmp, target);
        if (err !== null) return false;
        if (target === FILE) {
            // out to the file: each moved node becomes a tree of its own
            // (not one wrapper around them all), as when a tree's top node
            // is deleted
            const t = Model.tokenOf(tmp);
            const nodes = Model.unwrap(tmp);
            let at = tokenIndex(t);
            t.children = [];
            Model.appendChild(t, nodes[0]);
            for (const n of nodes.slice(1)) {
                const u = Model.token([]);
                Model.appendChild(u, n);
                if (t.group !== undefined) u.group = t.group; // stays in its file
                A2.tokens.splice(++at, 0, u);
            }
            return true;
        }
        Model.unwrap(tmp);
        return true;
    });
    if (err) refuse(err);
    clearSelection();
}

// Push high: the selected node, or the sisters from one selected node to the
// other, as high as they go within their tree. Made for punctuation, but for
// any node. Nothing passes anything else, so the order of the leaves stays.
function pushHigh() {
    if (!A2.start) return;
    const s = A2.end ? orderedSisters() : [A2.start, A2.start];
    if (!s) return refuse("To move several nodes, select the first and last of a row of sisters.");
    let err = null;
    change([s[0]], () => {
        err = Model.pushHigh(s[0], s[1]);
        return err === null;
    });
    if (err) return refuse(err);
    clearSelection();
}

// --- editing labels and text --------------------------------------------

const COMMENT = /^\{([A-Za-z_]+):(.*)\}$/;

function isComment(n) {
    if (!Model.isLeaf(n) || !n.label.startsWith("CODE")) return null;
    const m = COMMENT.exec(n.text);
    return m && commentTypes.includes(m[1]) ? { type: m[1], body: m[2] } : null;
}

function validLabel(n, label) {
    const test = Model.isLeaf(n) ? testValidLeafLabel : testValidPhraseLabel;
    return typeof test !== "function" || test(label);
}

function editNode() {
    const n = A2.start;
    if (!n || A2.end) return;
    const c = isComment(n);
    if (c) return editComment(n, c);
    const el = A2.elOfUid.get(n.uid);
    if (!el) return;

    const box = document.createElement("span");
    box.className = "editor";
    const inputs = [];
    const field = (value, enabled, cls) => {
        const i = document.createElement("input");
        i.type = "text";
        i.value = value;
        i.className = "labeledit " + cls;
        i.disabled = !enabled;
        i.size = Math.max(4, value.length + 2);
        box.appendChild(i);
        inputs.push(i);
        return i;
    };
    const labelIn = field(n.label, true, "edit-label");
    let textIn = null;
    let lemmaIn = null;
    let word = null;
    if (Model.isLeaf(n)) {
        const lem = Model.isTextLeaf(n) ? Model.splitLemma(n.text) : null;
        if (lem) {
            word = lem.word;
            field(lem.word, false, "edit-text");
            lemmaIn = field(lem.lemma, true, "edit-lemma");
        } else {
            textIn = field(n.text, Model.isEmptyLeaf(n), "edit-text");
        }
    }
    const target = Model.isLeaf(n) ? el : el.querySelector(":scope > .label");
    if (Model.isLeaf(n)) {
        el.textContent = "";
        el.appendChild(box);
    } else {
        target.textContent = "";
        target.appendChild(box);
    }
    A2.editing = true;
    A2.editingNode = n;

    const finish = (commit) => {
        if (!A2.editing) return; // already closed (its tree was redrawn)
        A2.editing = false;
        A2.editingNode = null;
        if (!commit) {
            refresh([Model.tokenOf(n)]);
            return;
        }
        const label = typedLabel(labelIn.value.trim(), n.label);
        let text = n.text;
        if (textIn && !textIn.disabled) text = textIn.value.trim();
        if (lemmaIn) text = Model.joinLemma(word, lemmaIn.value.trim());
        if (!label || /[\s()]/.test(label)) {
            refresh([Model.tokenOf(n)]);
            return refuse("Not a valid label: " + label);
        }
        if (text !== null && (!text || /[\s()]/.test(text))) {
            refresh([Model.tokenOf(n)]);
            return refuse("Words cannot be empty or contain spaces or parentheses.");
        }
        const bad = badIndex(label, n.label) || (Model.isLeaf(n) && text !== null && badIndex(text, n.text, true));
        if (bad) {
            refresh([Model.tokenOf(n)]);
            return refuse("Not an index: " + bad + ". Indexes are 1, 2, 3, ... or 0, 00, 000, ...");
        }
        if (!validLabel(n, label)) {
            refresh([Model.tokenOf(n)]);
            return refuse("Label not allowed by the settings: " + label);
        }
        if (label === n.label && text === n.text) {
            refresh([Model.tokenOf(n)]);
            return;
        }
        change([n], () => {
            n.label = label;
            if (Model.isLeaf(n)) n.text = text;
        }, { lemmaEdit: !!lemmaIn });
        select(n);
    };
    inputs.forEach((i) =>
        i.addEventListener("keydown", (e) => {
            e.stopPropagation();
            if (e.key === "Enter") finish(true);
            else if (e.key === "Escape") finish(false);
            else if (e.key === " ") e.preventDefault();
        })
    );
    box.addEventListener("mousedown", (e) => e.stopPropagation());
    setTimeout(() => labelIn.focus(), 0);
}

// A malformed index ("001") typed into a label (or a trace's text): the
// index as typed, or null. One that was already there is let be.
function badIndex(value, old, onText) {
    const indexOf = (v) => {
        const i = onText ? Model.getIndex(Model.node("X", [], v)) : Model.splitIndex(v);
        return i ? i.index : null;
    };
    const index = indexOf(value);
    if (typeof index !== "string" || index.length > 18) return null;
    if (old !== null && old !== undefined && indexOf(old) === index) return null;
    return index;
}

// displayRename is the older name of editNode.
function displayRename() {
    editNode();
}

// A label as typed, in capitals, except for parts that the trees write in
// small letters (IPCHG: IP-MAT-o, IPX-MAT=o).
function typedLabel(value, old) {
    if (value === old) return old;
    const small = new Set();
    const collect = (label) => {
        for (const part of label.match(/[^-=^]+/g) || []) if (part !== part.toUpperCase()) small.add(part);
    };
    A2.tokens.forEach((t) => Model.walk(t, (n) => Model.isIdNode(n) || collect(n.label)));
    return value.replace(/[^-=^]+/g, (part) => (small.has(part) ? part : part.toUpperCase()));
}

function editComment(n, c) {
    const body = document.createElement("div");
    const sel = document.createElement("select");
    commentTypes.forEach((t) => {
        const o = document.createElement("option");
        o.value = o.textContent = t;
        if (t === c.type) o.selected = true;
        sel.appendChild(o);
    });
    const ta = document.createElement("textarea");
    ta.rows = 5;
    ta.cols = 50;
    ta.value = c.body.replace(/_/g, " ");
    body.append("Type: ", sel, document.createElement("br"), ta);
    dialog("Edit comment", body, [
        ["OK", () => {
            const words = ta.value.trim().replace(/[()]/g, "").split(/\s+/).join("_");
            change([n], () => {
                n.text = "{" + sel.value + ":" + words + "}";
            });
            return true;
        }],
        ["Cancel", () => true],
    ]);
    setTimeout(() => ta.focus(), 0);
}

// A lemma as typed in a dialog: not empty, and not such that it would be
// read as part of the word.
function validLemma(x) {
    return !!x && !/[\s()]/.test(x) && Model.splitLemma(Model.joinLemma("w", x)).word === "w";
}

// With one word selected, split it; with the two parts of a split word, join them.
function splitWord() {
    const n = A2.start;
    if (n && A2.end) return joinWord();
    if (!n || !Model.isTextLeaf(n)) return refuse("Select one word to split, or the two parts of a split word to join.");
    const lem = Model.splitLemma(n.text);
    const mark = splitMarker(Model.tokenOf(n)); // the @ typed only says where
    // A part of a word split before (zu@, @m, @u@) is split again without its
    // marks, which go back on the outer ends: zu@ -> z@ @u@
    let word = lem ? lem.word : n.text;
    const pre = word.length > 1 && word.startsWith(mark) ? mark : "";
    if (pre) word = word.slice(1);
    const post = word.length > 1 && word.endsWith(mark) ? mark : "";
    if (post) word = word.slice(0, -1);
    const field = (value) => {
        const i = document.createElement("input");
        i.type = "text";
        i.value = value;
        i.size = Math.max(20, value.length + 4);
        i.dir = "auto";
        return i;
    };
    const input = field(word);
    const body = document.createElement("div");
    body.append("Put an @ where the word should be split:", document.createElement("br"), input);
    // each part has its own lemma: zum=zu becomes zu@=zu and @m=der
    const lemmas = lem ? [field(lem.lemma), field(lem.lemma)] : [];
    lemmas.forEach((i, k) => {
        i.className = "split-lemma";
        body.append(document.createElement("br"), k ? "Lemma of the second part: " : "Lemma of the first part: ", i);
    });
    dialog("Split word", body, [
        ["Split", () => {
            const v = input.value;
            const at = v.indexOf("@");
            const left = v.slice(0, at);
            const right = v.slice(at + 1);
            if (at <= 0 || at === v.length - 1 || right.includes("@") || left + right !== word) {
                refuse("Insert exactly one @ inside the word, without changing it.");
                return false;
            }
            const [a, b] = lemmas.map((i) => i.value.trim());
            if (lem && ![a, b].every(validLemma)) {
                refuse("Give each part a lemma, without spaces or parentheses.");
                return false;
            }
            let first = null;
            change([n], () => {
                first = Model.node(n.label, [], lem ? Model.joinLemma(pre + left + mark, a) : pre + left + mark);
                const second = Model.node(n.label, [], lem ? Model.joinLemma(mark + right + post, b) : mark + right + post);
                Model.insertBefore(n, first);
                Model.insertBefore(n, second);
                Model.detach(n);
            }, { checkText: false });
            if (first) select(first);
            return true;
        }],
        ["Cancel", () => true],
    ]);
    setTimeout(() => {
        input.focus();
        input.setSelectionRange(1, 1);
    }, 0);
}

// The two selected parts of a split word, mál$ $inu, become one word again:
// where the first part is, with its label. Nothing else may change.
function joinWord() {
    const [a, b] = Model.precedes(A2.start, A2.end, tokenIndex) ? [A2.start, A2.end] : [A2.end, A2.start];
    const tok = Model.tokenOf(a);
    if (!Model.isTextLeaf(a) || !Model.isTextLeaf(b)) return refuse("Select the two parts of a split word to join them.");
    if (Model.tokenOf(b) !== tok) return refuse("The two parts are in different trees; merge the trees first.");
    const mark = splitMarker(tok);
    const [la, lb] = [a, b].map((n) => Model.splitLemma(n.text));
    const wa = la ? la.word : a.text;
    const wb = lb ? lb.word : b.text;
    if (wa.length < 2 || wb.length < 2 || !wa.endsWith(mark) || !wb.startsWith(mark)) {
        return refuse("These are not the two parts of a split word, marked as in this file: one" + mark + " " + mark + "two.");
    }
    const leaves = Model.leaves(tok);
    if (leaves.indexOf(b) !== leaves.indexOf(a) + 1) return refuse("There is something between the two parts; they cannot be joined.");
    if (Model.contentChildren(b.parent).length === 1) {
        return refuse("The second part is an only daughter: joining would leave " + (b.parent.label || "the tree") + " empty.");
    }
    if (Model.getIndex(b)) return refuse("The second part has an index, which would be lost; remove it first.");
    // the joined word has the first part's label: it must stay a word (or not)
    const punct = (n) => n.label === "PUNC" || n.label === "LB" || !/\p{L}/u.test(n.label);
    if (punct(a) && !punct(b)) return refuse("The first part has a punctuation label, which a word cannot have.");
    const word = wa.slice(0, -1) + wb.slice(1);

    const join = (lemma) => change([a], () => {
        const sentence = sentenceText(tok);
        const words = Model.words(tok);
        const text = lemma === null ? word : Model.joinLemma(word, lemma);
        words.splice(leaves.filter(Model.isTextLeaf).indexOf(a), 2, text);
        a.text = text;
        Model.detach(b);
        const lem = Model.splitLemma(text);
        if (Model.words(tok).join(" ") !== words.join(" ") || sentenceText(tok) !== sentence ||
            (lem ? lem.word : text) !== word) {
            return refuse("Not done: that would change the text.");
        }
    }, { checkText: false }) && select(a);

    if (!la && !lb) return join(null);
    const input = document.createElement("input");
    input.type = "text";
    input.value = (la || lb).lemma;
    input.size = Math.max(20, input.value.length + 4);
    input.dir = "auto";
    input.className = "split-lemma";
    const shown = document.createElement("bdi");
    shown.textContent = word;
    const body = document.createElement("div");
    body.append("The joined word: ", shown, document.createElement("br"), "Its lemma: ", input);
    dialog("Join split word", body, [
        ["Join", () => {
            const lemma = input.value.trim();
            if (!validLemma(lemma)) {
                refuse("Give the word a lemma, without spaces or parentheses.");
                return false;
            }
            join(lemma);
            return true;
        }],
        ["Cancel", () => true],
    ]);
    setTimeout(() => input.select(), 0);
}

// --- case ---------------------------------------------------------------

function caseOf(n) {
    const tags = Model.dashTags(n.label);
    for (let i = tags.length - 1; i >= 0; i--) if (caseMarkers.includes(tags[i])) return tags[i];
    return null;
}

function setCaseOn(n, c) {
    const s = Model.splitIndex(n.label);
    const parts = s.core.split("-");
    for (let i = parts.length - 1; i > 0; i--) {
        if (caseMarkers.includes(parts[i])) {
            parts[i] = c;
            n.label = Model.withIndex(parts.join("-"), s.sep, s.index);
            return;
        }
    }
}

function setPhraseCase(n, c) {
    const rec = (k) => {
        for (const d of k.children) {
            if (Model.isLeaf(d)) {
                if (caseTags.includes(Model.baseCat(d.label)) && caseOf(d)) setCaseOn(d, c);
            } else if (!caseBarriers.includes(Model.baseCat(d.label))) {
                rec(d);
            }
        }
    };
    rec(n);
}

// --- search -------------------------------------------------------------

function search() {
    const input = document.createElement("input");
    input.type = "text";
    input.size = 30;
    input.dir = "auto";
    input.value = A2.lastSearch || "";
    const where = document.createElement("select");
    ["label", "text", "lemma"].forEach((w) => {
        const o = document.createElement("option");
        o.value = o.textContent = w;
        if (w === (A2.lastSearchWhere || "label")) o.selected = true;
        where.appendChild(o);
    });
    const body = document.createElement("div");
    body.append("Regular expression, matched from the start: ", document.createElement("br"), input, " in ", where);
    dialog("Search", body, [
        ["Search", () => {
            let re;
            try {
                re = new RegExp("^(?:" + input.value + ")", "i");
            } catch (e) {
                refuse("Bad regular expression: " + e.message);
                return false;
            }
            A2.lastSearch = input.value;
            A2.lastSearchWhere = where.value;
            runSearch(re, where.value);
            return true;
        }],
        ["Cancel", () => true],
    ]);
    setTimeout(() => input.select(), 0);
}

function runSearch(re, where) {
    clearSearch();
    for (const t of A2.tokens) {
        Model.walk(t, (n) => {
            if (n.isToken || Model.isIdNode(n)) return;
            let s = null;
            if (where === "label") s = n.label;
            else if (Model.isLeaf(n)) {
                const lem = Model.isTextLeaf(n) ? Model.splitLemma(n.text) : null;
                s = where === "lemma" ? lem && lem.lemma : lem ? lem.word : n.text;
            }
            if (s !== null && re.test(s)) A2.searchHits.push(n);
        });
    }
    A2.searchHits.forEach((n) => {
        const el = A2.elOfUid.get(n.uid);
        if (el) el.classList.add("searchmatch");
    });
    message(A2.searchHits.length + " matches");
    document.getElementById("searchnav").style.display = A2.searchHits.length ? "" : "none";
    nextSearchMatch();
}

function nextSearchMatch() {
    const hits = A2.searchHits.filter(nodeAlive);
    if (!hits.length) return;
    A2.searchPos = (A2.searchPos + 1) % hits.length;
    const el = A2.elOfUid.get(hits[A2.searchPos].uid);
    if (el) el.scrollIntoView({ block: "center" });
}

function clearSearch() {
    document.querySelectorAll(".searchmatch").forEach((e) => e.classList.remove("searchmatch"));
    A2.searchHits = [];
    A2.searchPos = -1;
    const nav = document.getElementById("searchnav");
    if (nav) nav.style.display = "none";
}

// ----------------------------------------------------------------------
// Corpus tips: how the tips corpus analyses the selected words (tips.py).
// One node, or two sisters and everything between them; looked up 300 ms
// after the selection settles, never blocking the editor.

function selectedNodes() {
    if (!A2.start) return [];
    if (!A2.end) return A2.start.isToken ? Model.contentChildren(A2.start) : [A2.start];
    if (A2.start.parent !== A2.end.parent || !A2.start.parent) return [];
    const kids = A2.start.parent.children;
    let i = kids.indexOf(A2.start), j = kids.indexOf(A2.end);
    if (i > j) [i, j] = [j, i];
    return kids.slice(i, j + 1);
}

function selectedLeaves() {
    const out = [];
    for (const n of selectedNodes()) {
        for (const l of Model.leaves(n)) {
            if (l.label !== "ID") out.push([l.label, l.text]);
        }
    }
    return out;
}

function scheduleTips() {
    if (!A2.tipsOn || !A2.tipsShown) return;
    clearTimeout(A2.tipTimer);
    A2.tipTimer = setTimeout(runTips, 300);
}

async function runTips() {
    if (!A2.tipsOn || !A2.tipsShown) return;
    const leaves = selectedLeaves();
    const node = selectedPhrase();
    // the label is not part of the key: applying a tip does not look up again
    const key = JSON.stringify([leaves, node && node.daughters]);
    if (key === A2.tipKey) return;
    A2.tipKey = key;
    A2.tipLabels = []; // until the new answer: Tab must not apply the old selection's labels
    A2.tipCycle = -1;
    const seq = ++A2.tipSeq;
    const status = document.getElementById("tipstatus");
    const body = document.getElementById("tipbody");
    if (!leaves.length && !(node && node.daughters.length)) {
        status.textContent = "select words";
        body.textContent = "";
        hideTips();
        return;
    }
    status.textContent = "looking…";
    document.getElementById("tipfloat").classList.add("busy");
    let res;
    try {
        const resp = await fetch("tips", {
            method: "POST",
            headers: { "Content-Type": "application/x-www-form-urlencoded; charset=utf-8" },
            body: new URLSearchParams({ leaves: JSON.stringify(leaves), where: JSON.stringify(selectedTree()),
                                        node: JSON.stringify(node) }),
        });
        res = await resp.json();
    } catch (e) {
        if (seq === A2.tipSeq) status.textContent = "unavailable";
        return;
    }
    if (seq !== A2.tipSeq) return; // the selection changed meanwhile
    document.getElementById("tipfloat").classList.remove("busy");
    showTips(res);
}

// One selected phrase: its label and its daughters' labels, without
// punctuation and CODE (as Treebank Studio counts daughters), for the label
// of a new XP.
function selectedPhrase() {
    const n = A2.start;
    if (!n || A2.end || n.isToken || Model.isLeaf(n)) return null;
    const daughters = n.children
        .filter((c) => c.label !== "ID" && !c.label.startsWith("CODE") && /[A-Za-z]/.test(c.label))
        .map((c) => c.label);
    return { label: n.label, daughters };
}

// Tab (acceptTip, also for settings files): give the selected phrase the
// card's most common label; again, the next one. The coindex stays.
function acceptTip() {
    const n = A2.start;
    if (!n || A2.end || n.isToken || Model.isLeaf(n)) return refuse("Select one phrase to give it a tip's label.");
    if (!A2.tipLabels.length) return refuse("No label to apply: no tips for this selection.");
    applyTipLabel(nextTipLabel());
}

// What Tab gives next: first the most common label (or the next, if the
// node has it already); then on through the list.
function nextTipLabel() {
    const n = A2.start;
    if (!n || A2.end || n.isToken || Model.isLeaf(n) || !A2.tipLabels.length) return null;
    const core = Model.splitIndex(n.label).core;
    let i = A2.tipCycle < 0 ? 0 : (A2.tipCycle + 1) % A2.tipLabels.length;
    if (A2.tipCycle < 0 && A2.tipLabels[0] === core && A2.tipLabels.length > 1) i = 1;
    return A2.tipLabels[i];
}

function applyTipLabel(label) {
    const n = A2.start;
    if (!n || A2.end || n.isToken || Model.isLeaf(n)) return refuse("Select one phrase to give it a tip's label.");
    const s = Model.splitIndex(n.label);
    if (s.core === label) return;
    if (relabel(n, Model.withIndex(label, s.sep, s.index))) {
        const k = A2.tipLabels.indexOf(label);
        A2.tipCycle = k;
        message("Label " + label + (k >= 0 ? " (tip " + (k + 1) + " of " + A2.tipLabels.length + ")" : ""));
        markAppliedLabel();
    }
}

function markAppliedLabel() {
    const core = A2.start ? Model.splitIndex(A2.start.label).core : null;
    const next = nextTipLabel();
    document.querySelectorAll("#tipbody .tiplabel").forEach((e) => {
        e.classList.toggle("on", e.dataset.label === core);
        e.classList.toggle("next", e.dataset.label === next && next !== core);
    });
    // the line at the top of the card: what Tab does, green when it changes the label
    const bar = document.getElementById("tipsuggest");
    if (!bar) return;
    bar.textContent = "";
    if (!next) {
        bar.style.display = "none";
        return;
    }
    bar.style.display = "";
    const top = A2.tipLabels[0];
    const key = () => Object.assign(document.createElement("kbd"), { textContent: "Tab" });
    const lab = (t) => Object.assign(document.createElement("span"), { className: "tipnext", textContent: t });
    bar.title = "";
    if (core === top) {
        // the node has the most common label already: say so, quietly
        bar.className = "tipsuggest same";
        bar.appendChild(document.createTextNode("\u2713 "));
        bar.appendChild(lab(top));
        bar.appendChild(document.createTextNode(" is the most common"));
        if (next !== core) {
            bar.appendChild(document.createTextNode(" \u00b7 "));
            bar.appendChild(key());
            bar.appendChild(document.createTextNode(" \u2192 " + next));
        }
    } else if (next === top) {
        // a different label is the most common: the suggestion, on green
        bar.className = "tipsuggest change";
        bar.appendChild(key());
        bar.appendChild(document.createTextNode(" \u2192 "));
        bar.appendChild(lab(next));
        bar.title = core + " \u2192 " + next + " (the most common)";
    } else {
        // going on through the labels with Tab
        bar.className = "tipsuggest same";
        bar.appendChild(key());
        bar.appendChild(document.createTextNode(" \u2192 "));
        bar.appendChild(lab(next));
    }
    document.querySelectorAll("#tipbody .tiplabel").forEach((e) => {
        e.classList.toggle("next", e.dataset.label === next && next === top && next !== core);
    });
}

// The selected tree as the index knows it: its file and position, so that
// examples from this very tree can be marked ("The same tree").
function selectedTree() {
    const n = A2.start;
    if (!n) return null;
    const tok = Model.tokenOf(n);
    const i = A2.tokens.indexOf(tok);
    if (i < 0) return null;
    if (tok.group !== undefined && A2.sources[tok.group]) {
        const src = A2.sources[tok.group];
        let k = 0;
        for (let j = i - 1; j >= 0 && A2.tokens[j].group === tok.group; j--) k++;
        return { file: src.file, tree: src.tree + k };
    }
    return { file: A2.file, tree: (A2.page ? A2.page.first : 1) + i };
}

function hideTips() {
    const box = document.getElementById("tipfloat");
    if (box) box.style.display = "none";
}

function clearTipLabels() {
    A2.tipLabels = [];
}

// The tips card goes to the right of the words it would otherwise cover:
// the rightmost word of the selection and of every line beside the card
// (the sentence below the selection must stay readable). Where the window
// leaves too little room, against its right edge; below the selection only
// when the selection itself reaches the edge.
function textRight(el, bandTop, bandBottom) {
    let right = -Infinity;
    const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    for (let t = walk.nextNode(); t; t = walk.nextNode()) {
        if (!t.textContent.trim()) continue;
        range.selectNodeContents(t);
        for (const q of range.getClientRects()) {
            if (q.width > 0 && q.bottom > bandTop && q.top < bandBottom) right = Math.max(right, q.right);
        }
    }
    return right;
}

function positionTips() {
    const box = document.getElementById("tipfloat");
    if (!box || box.style.display === "none") return;
    const els = selectedNodes().map((n) => A2.elOfUid.get(n.uid)).filter(Boolean);
    if (!els.length) return hideTips();
    let top = Infinity, bottom = -Infinity, left = Infinity, selRight = -Infinity;
    for (const el of els) {
        const r = el.getBoundingClientRect();
        top = Math.min(top, r.top);
        bottom = Math.max(bottom, r.bottom);
        left = Math.min(left, r.left);
        selRight = Math.max(selRight, textRight(el, -Infinity, Infinity));
    }
    if (selRight === -Infinity) selRight = left + 100;
    const vw = document.documentElement.clientWidth;
    const GAP = 18, MARGIN = 12, MIN = 300;
    // the words on the lines the card will stand beside
    box.style.maxWidth = Math.max(MIN, vw - selRight - GAP - MARGIN) + "px";
    const h = box.offsetHeight;
    let right = selRight;
    for (const tok of document.querySelectorAll("#sn0 > .token")) {
        const r = tok.getBoundingClientRect();
        if (r.bottom < top || r.top > top + h) continue;
        right = Math.max(right, textRight(tok, top, top + h));
    }
    let x, y, where;
    if (vw - (right + GAP) - MARGIN >= MIN) {
        x = right + GAP; y = top; where = "beside";
    } else if (vw - MIN - MARGIN > selRight + GAP) {
        x = vw - MIN - MARGIN; y = top; where = "edge";   // covers only the ends of long lines
    } else {
        x = Math.max(left + 24, MARGIN); y = bottom + 6; where = "below";
    }
    box.classList.toggle("below", where === "below");
    box.classList.toggle("edge", where === "edge");
    box.dataset.place = where;
    box.style.maxWidth = Math.max(MIN, vw - x - MARGIN) + "px";
    box.style.left = x + window.scrollX + "px";
    box.style.top = y + window.scrollY + "px";
}

function showTips(res) {
    const status = document.getElementById("tipstatus");
    const body = document.getElementById("tipbody");
    body.textContent = "";
    clearTipLabels();
    if (res.disabled || res.error) {
        status.textContent = res.disabled ? "off" : "error";
        if (res.error) message("Tips: " + res.error, "warn");
        return hideTips();
    }
    if (res.note) {
        status.textContent = res.note;
        return hideTips();
    }
    const el = (tag, cls, text) => {
        const e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text !== undefined) e.textContent = text;
        return e;
    };
    const num = (n) => n.toLocaleString("en-US");
    const counts = (pairs, limit) => pairs.slice(0, limit).map(([k, n]) => k + " " + num(n)).join(" · ") +
        (pairs.length > limit ? " · …" : "");
    const where = (ex) => ex.file.replace(/\.psd$/, "") + ", tree " + ex.tree;
    const labels = []; // for Tab, in the order shown
    const bar = el("div", "tipsuggest");
    bar.id = "tipsuggest";
    bar.style.display = "none";
    body.appendChild(bar);
    let total = 0;
    for (const r of res.results || []) {
        if (res.results.length > 1 || r.error) {
            body.appendChild(el("div", "tipcorpus", r.corpus + (r.error ? ": " + r.error : "")));
        }
        if (r.error) continue;
        const levels = r.levels || [{ level: "exact", description: (res.words || []).join(" "),
                                      occurrences: r.occurrences, analyses: r.analyses, labels: [], tags: [] }];
        total += levels[0].occurrences || 0;
        levels.forEach((lv, li) => {
            if (li > 0 || lv.level !== "exact") {
                body.appendChild(el("div", "tiplevel", lv.description + ": " + num(lv.occurrences)));
            }
            if (!lv.occurrences) {
                body.appendChild(el("div", "tipnone", "not a constituent anywhere in " + r.corpus));
                return;
            }
            if (lv.total > lv.looked) {
                body.appendChild(el("div", "tipnone", "from the first " + num(lv.looked) + " of " +
                                    num(lv.total) + " matches"));
            }
            if (lv.tags && lv.tags.length) body.appendChild(el("div", "tiplabels", "tag: " + counts(lv.tags, 4)));
            if (lv.labels && lv.labels.length && !lv.onlySame) {
                const line = el("div", "tiplabels", "label: ");
                lv.labels.slice(0, 5).forEach(([lab, n], k) => {
                    if (k) line.appendChild(document.createTextNode(" · "));
                    if (lab.startsWith("(")) {
                        line.appendChild(document.createTextNode(lab + " " + num(n)));
                        return;
                    }
                    if (!labels.includes(lab)) labels.push(lab);
                    const chip = el("span", "tiplabel", lab);
                    chip.dataset.label = lab;
                    chip.title = "Click to give the selected phrase this label" +
                        (labels.length === 1 ? " (or Tab)" : "");
                    chip.addEventListener("click", () => applyTipLabel(lab));
                    line.appendChild(chip);
                    line.appendChild(document.createTextNode(" " + num(n)));
                });
                if (lv.labels.length > 5) line.appendChild(document.createTextNode(" · …"));
                body.appendChild(line);
            }
            (lv.analyses || []).slice(0, 8).forEach((a) => {
                const item = el("div", "tipitem");
                if (a.onlySame) {
                    // its only occurrence is the tree being annotated
                    item.classList.add("same");
                    item.appendChild(el("div", "tipsame", "The same tree"));
                }
                const tip = el("div", "tip");
                tip.appendChild(el("span", "tipcount", num(a.count)));
                tip.appendChild(el("span", "tipshape", a.shape));
                item.appendChild(tip);
                for (const [c, n] of a.cased || []) item.appendChild(el("div", "tipcased", num(n) + "  " + c));
                const exs = a.examples || [];
                if (exs.length) {
                    // one line, then (click) the examples as trees, laid out as in the files
                    const line = el("div", "tipex", exs[0].penn !== undefined ? exs[0].penn
                        : exs[0].before + " [" + exs[0].match + "] " + exs[0].after);
                    line.title = where(exs[0]) + (exs[0].same ? " (this tree)" : "");
                    item.appendChild(line);
                    const trees = el("div", "tiptrees");
                    trees.style.display = "none";
                    for (const ex of exs) {
                        const cap = el("div", "tipwhere", where(ex));
                        if (ex.same) cap.appendChild(el("span", "tipthis", "this tree"));
                        const pre = el("pre", "tiptree", ex.pretty || ex.penn || "");
                        if (ex.path) cap.appendChild(contextButton(r.corpus, ex, pre));
                        trees.appendChild(cap);
                        trees.appendChild(pre);
                    }
                    item.appendChild(trees);
                    tip.classList.add("more");
                    tip.title = "click to see " + (exs.length > 1 ? "the examples" : "the example") + " as trees";
                    tip.addEventListener("click", () => {
                        const open = trees.style.display === "none";
                        trees.style.display = open ? "" : "none";
                        line.style.display = open ? "none" : "";
                        tip.classList.toggle("open", open);
                        positionTips();
                    });
                }
                body.appendChild(item);
            });
        });
    }
    const corpora = (res.results || []).map((r) => r.corpus).join(", ");
    const words = "\u201c" + (res.words || []).join(" ") + "\u201d";
    status.textContent = words + ": " + num(total) + " in " + corpora;
    document.getElementById("tiptitle").textContent = words + " \u00b7 " + num(total) + " in " + corpora;
    A2.tipLabels = labels;
    const box = document.getElementById("tipfloat");
    box.style.display = "";
    box.classList.remove("busy");
    // the two most common analyses come with their examples open
    [...body.querySelectorAll(".tip.more")].slice(0, 2).forEach((t) => t.click());
    markAppliedLabel();
    positionTips();
}

// A small icon by an example: its whole tree, with the matched part set
// apart and scrolled into the middle, and the sentence above it; again to
// go back to the matched part alone.
function contextButton(corpus, ex, pre) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tipctx";
    btn.textContent = "\u2922";
    btn.title = "Show the whole tree";
    let box = null;
    btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        btn.blur();
        if (box) {
            const open = box.style.display === "none";
            box.style.display = open ? "" : "none";
            pre.style.display = open ? "none" : "";
            btn.classList.toggle("on", open);
            btn.title = open ? "Show the matched part only" : "Show the whole tree";
            if (open) centerMatch(box);
            positionTips();
            return;
        }
        btn.classList.add("busy");
        let c;
        try {
            const resp = await fetch("tipcontext", {
                method: "POST",
                headers: { "Content-Type": "application/x-www-form-urlencoded; charset=utf-8" },
                body: new URLSearchParams({ corpus, file: ex.file, tree: String(ex.tree), path: JSON.stringify(ex.path) }),
            });
            c = await resp.json();
        } catch (err) {
            c = { error: String(err) };
        }
        btn.classList.remove("busy");
        box = document.createElement("div");
        box.className = "tipcontext";
        if (c.error) {
            box.appendChild(Object.assign(document.createElement("div"), { className: "tipnone", textContent: c.error }));
        } else {
            const sent = document.createElement("div");
            sent.className = "tipsentence";
            sent.appendChild(document.createTextNode(c.before ? c.before + " " : ""));
            sent.appendChild(Object.assign(document.createElement("b"), { textContent: c.match }));
            sent.appendChild(document.createTextNode(c.after ? " " + c.after : ""));
            box.appendChild(sent);
            const whole = document.createElement("pre");
            whole.className = "tiptree tipwhole";
            whole.appendChild(document.createTextNode(c.text.slice(0, c.start)));
            whole.appendChild(Object.assign(document.createElement("mark"), { className: "tipmatch",
                                                                              textContent: c.text.slice(c.start, c.end) }));
            whole.appendChild(document.createTextNode(c.text.slice(c.end)));
            box.appendChild(whole);
        }
        pre.after(box);
        pre.style.display = "none";
        btn.classList.add("on");
        btn.title = "Show the matched part only";
        centerMatch(box);
        positionTips();
    });
    return btn;
}

function centerMatch(box) {
    const whole = box.querySelector(".tipwhole");
    const mark = box.querySelector(".tipmatch");
    if (!whole || !mark) return;
    whole.scrollTop = Math.max(0, mark.offsetTop - whole.offsetTop - (whole.clientHeight - mark.offsetHeight) / 2);
}

function setTipsShown(show) {
    A2.tipsShown = show;
    const box = document.getElementById("chktips");
    if (box) box.checked = show;
    document.getElementById("tipbody").style.display = show ? "" : "none";
    remember("tips", show);
    A2.tipKey = "";
    if (show) runTips();
    else {
        document.getElementById("tipstatus").textContent = "off";
        hideTips();
    }
}

// ----------------------------------------------------------------------
// Checks: the project's PaCQL queries, run by Treebank Studio on the trees
// as they are now (unsaved), after every edit.

function scheduleChecks() {
    if (!A2.checksOn || !A2.checksShown) return;
    clearTimeout(A2.checkTimer);
    A2.checkTimer = setTimeout(runChecks, 500);
}

async function runChecks() {
    if (!A2.checksShown) return;
    const seq = ++A2.checkSeq;
    const status = document.getElementById("problemcount");
    if (status) status.textContent = "checking…";
    let res;
    try {
        const resp = await fetch("check", {
            method: "POST",
            headers: { "Content-Type": "application/x-www-form-urlencoded; charset=utf-8" },
            body: pageForm(), // the format check must know which file each tree is from
        });
        res = await resp.json();
    } catch (e) {
        if (status) status.textContent = "checks unavailable";
        return;
    }
    if (seq !== A2.checkSeq) return; // the trees changed meanwhile
    showCheckResult(res);
}

function showCheckResult(res) {
    const status = document.getElementById("problemcount");
    if (res.disabled || res.error) {
        if (status) status.textContent = "checks off";
        message("Checks off: " + (res.disabled || res.error), "warn");
        A2.checksOn = !res.disabled;
        return;
    }
    (res.checks || []).forEach((c) => A2.checkInfo.set(c.name, c.description));
    for (const [name, err] of Object.entries(res.errors || {})) {
        const key = name + err;
        if (!A2.reportedCheckErrors.has(key)) {
            A2.reportedCheckErrors.add(key);
            message("Check " + name + " has an error: " + err, "error");
        }
    }
    // what Treebank Studio says about a check's query itself, such as a
    // pattern written with CorpusSearch's *: once, like the errors
    for (const [name, notes] of Object.entries(res.notes || {})) {
        for (const note of notes) {
            const key = name + "\n" + note;
            if (!A2.reportedCheckErrors.has(key)) {
                A2.reportedCheckErrors.add(key);
                message("Check " + name + ": " + note, "warn");
            }
        }
    }
    const flags = new Map();
    const texts = new Map();
    const fixes = new Map();
    for (const h of res.hits || []) {
        let n = A2.tokens[h.tree];
        for (const i of h.path) n = n && n.children[i];
        const at = n;
        // a problem of the tree or its ID is shown on its top node
        if (!n || n.isToken || (Model.isIdNode(n) && n.parent.isToken)) n = A2.tokens[h.tree] && Model.contentChildren(A2.tokens[h.tree])[0];
        if (!n) continue;
        const list = flags.get(n) || [];
        if (!list.includes(h.check)) list.push(h.check);
        flags.set(n, list);
        if (h.text) texts.set(n, (texts.has(n) ? texts.get(n) + "\n" : "") + h.check + ": " + h.text +
                              (h.note ? " (" + h.note + ")" : ""));
        if (h.fix) fixes.set(n, (fixes.get(n) || []).concat({ fix: h.fix, node: at }));
    }
    const touched = new Set();
    if (A2.formatMode) {
        const ids = new Map(Object.entries(res.newIds || {}).map(([i, id]) => [A2.tokens[i], id]));
        for (const t of A2.tokens) if (ids.get(t) !== A2.newIds.get(t)) touched.add(t);
        A2.newIds = ids;
    }
    for (const n of new Set([...A2.flags.keys(), ...flags.keys()])) {
        const a = (A2.flags.get(n) || []).join();
        const b = (flags.get(n) || []).join();
        const says = (m) => (m.get(n) || []).map((f) => f.fix.say).join();
        if ((a !== b || A2.flagText.get(n) !== texts.get(n) || says(A2.fixes) !== says(fixes)) && nodeAlive(n)) touched.add(Model.tokenOf(n));
    }
    A2.flags = flags;
    A2.flagText = texts;
    A2.fixes = fixes;
    if (touched.size) refresh([...touched]);
    showProblems();
}

function problemNodes() {
    const order = [];
    A2.tokens.forEach((t) => Model.walk(t, (n) => A2.flags.has(n) && order.push(n)));
    return order;
}

function showProblems() {
    const list = document.getElementById("problemlist");
    const count = document.getElementById("problemcount");
    if (!list) return;
    const nodes = problemNodes();
    const k = nodes.indexOf(A2.currentProblem);
    count.textContent = !nodes.length ? "no problems"
        : (k >= 0 ? (k + 1) + " of " : "") + nodes.length + (nodes.length === 1 ? " problem" : " problems");
    if (A2.formatMode && A2.page.count > 1) count.textContent += " on this page";
    count.classList.toggle("bad", nodes.length > 0);
    list.textContent = "";
    const LIMIT = 500;
    for (const n of nodes.slice(0, LIMIT)) {
        const item = document.createElement("div");
        item.className = "problem";
        const tok = Model.tokenOf(n);
        const where = tok.group !== undefined
            ? A2.sources[tok.group].file.replace(/\.psd$/, "") + " " + A2.sources[tok.group].tree
            : "tree " + (A2.tokens.indexOf(tok) + 1);
        item.textContent = where + ": " +
            (A2.flagText.get(n) || A2.flags.get(n).map((c) => A2.checkInfo.get(c) || c).join("\n")).replace(/\n/g, "; ");
        item.title = n.label;
        item.addEventListener("click", () => {
            setCurrentProblem(n);
            goToNode(n);
        });
        if (n === A2.currentProblem) item.classList.add("current");
        list.appendChild(item);
    }
    // the current line in view, scrolling the list only (not the page)
    const cur = list.querySelector(".problem.current");
    if (cur) {
        if (cur.offsetTop < list.scrollTop) list.scrollTop = cur.offsetTop;
        else if (cur.offsetTop + cur.offsetHeight > list.scrollTop + list.clientHeight) {
            list.scrollTop = cur.offsetTop + cur.offsetHeight - list.clientHeight;
        }
    }
    if (nodes.length > LIMIT) {
        const more = document.createElement("div");
        more.className = "problem more";
        more.textContent = "… and " + (nodes.length - LIMIT) + " more (Next problem goes through all)";
        list.appendChild(more);
    }
}

// The next of `nodes` (in document order) after where the user is: the
// node last clicked or jumped to; without one, after what is on screen.
// After the last, the first.
function nodesAfterCursor(nodes) {
    const c = A2.cursor && nodeAlive(A2.cursor) ? A2.cursor : null;
    // after the clicked node and everything in it: clicking a tree's top
    // node means "I am on this tree", and Next goes on to the next tree
    if (c) return nodes.filter((n) => n !== c && !Model.isAncestor(n, c) && !Model.isAncestor(c, n) &&
                                     Model.precedes(c, n, tokenIndex));
    return nodes.filter((n) => {
        const el = A2.elOfUid.get(n.uid);
        return el && el.getBoundingClientRect().top > 60;
    });
}

function nextAfterCursor(nodes) {
    if (!nodes.length) return null;
    return nodesAfterCursor(nodes)[0] || nodes[0];
}

function goToNode(n) {
    if (!nodeAlive(n)) return;
    A2.cursor = n;
    select(n);
    const el = A2.elOfUid.get(n.uid);
    if (!el) return;
    const r = el.getBoundingClientRect();
    if (r.height > window.innerHeight * 0.6) {
        // a node taller than most of the window: its top (label, check
        // note) near the top of the window, not above it
        window.scrollTo({ top: Math.max(0, r.top + window.scrollY - 80) });
    } else {
        el.scrollIntoView({ block: "center" });
    }
}

// Jump to the next problem the checks found (after the selection, or after
// what is on screen); without checks, to the next node with a -FLAG.
function nextValidationError() {
    const nodes = problemNodes();
    if (A2.formatMode && !nodesAfterCursor(nodes).length && A2.page.count > 1) return nextPageWithProblems();
    if (A2.formatMode && !nodes.length) {
        return message(A2.checksShown ? "No format problems left." : "The format problems are hidden: tick the box.");
    }
    if (nodes.length) {
        const n = nextAfterCursor(nodes);
        setCurrentProblem(n);
        goToNode(n);
        return;
    }
    nextFlag();
}

// Format check: correct a problem, as an ordinary edit. Where there is more
// than one answer, a menu asks which.
function fixProblem(n) {
    if (A2.editing || A2.dialogOpen) return;
    const found = n && nodeAlive(n) && A2.fixes.get(n);
    if (!found) {
        return refuse(n && A2.flags.has(n) ? "Annotald has no correction for this: use the ordinary keys."
            : "No problem is being reviewed: use Next problem.");
    }
    const { fix, node } = found[0];
    setCurrentProblem(n);
    A2.cursor = n;
    if (fix.do === "choose") openFixMenu(n, fix.choices, node);
    else startFix(n, fix, node);
}

function startFix(n, fix, node) {
    if (fix.do === "ids" && fix.kind === "file") askForReid(fix, (id) => applyFix(n, { do: "ids", kind: "file", id }, node));
    else if (fix.ask) askForId(fix.id, (id) => applyFix(n, { do: "id", id }, node));
    else if (fix.do === "link") startLinking(n, node, fix.onText);
    else if (fix.do === "lemma") askForLemma(fix, (text) => applyFix(n, { do: "lemma", text, was: fix.was }, node));
    else applyFix(n, fix, node);
}

// The choices, numbered: a click, the number, or the arrows and Enter.
function openFixMenu(n, choices, node) {
    closeFixMenu();
    hideContextMenu();
    const menu = document.createElement("div");
    menu.id = "fixmenu";
    const items = choices.map((c, i) => {
        const e = document.createElement("div");
        e.className = "fixchoice";
        const key = document.createElement("span");
        key.className = "fixkey";
        key.textContent = i + 1;
        const say = document.createElement("span");
        say.dir = "auto";
        say.textContent = c.say;
        e.append(key, say);
        e.addEventListener("click", () => pick(i));
        e.addEventListener("mouseenter", () => mark(i));
        menu.appendChild(e);
        return e;
    });
    let at = 0;
    const mark = (i) => {
        at = (i + items.length) % items.length;
        items.forEach((e, k) => e.classList.toggle("current", k === at));
    };
    const pick = (i) => {
        closeFixMenu();
        if (nodeAlive(n)) startFix(n, choices[i], node);
    };
    mark(0);
    document.body.appendChild(menu);
    const el = A2.elOfUid.get(n.uid);
    const r = (el.querySelector(":scope > .fixbutton") || el).getBoundingClientRect();
    menu.style.left = Math.max(0, Math.min(r.left, window.innerWidth - menu.offsetWidth - 8)) + window.scrollX + "px";
    const below = r.bottom + 2 + menu.offsetHeight <= window.innerHeight;
    menu.style.top = (below ? r.bottom + 2 : Math.max(0, r.top - menu.offsetHeight - 2)) + window.scrollY + "px";
    A2.fixMenu = { onKey: (e) => {
        if (e.key === "ArrowDown") mark(at + 1);
        else if (e.key === "ArrowUp") mark(at - 1);
        else if (e.key === "Enter") pick(at);
        else if (/^[1-9]$/.test(e.key) && choices[e.key - 1]) pick(e.key - 1);
        else if (e.key === "Escape") closeFixMenu();
        else return false;
        return true;
    } };
}

function closeFixMenu() {
    const m = document.getElementById("fixmenu");
    if (m) m.remove();
    A2.fixMenu = null;
}

// The next click on a node links n to it; Esc gives up.
function startLinking(n, node, onText) {
    clearSelection();
    const bar = document.createElement("div");
    bar.id = "linkbar";
    bar.textContent = "Click the node to link " + (onText ? n.label + " " + node.text : n.label) + " to (Esc to cancel)";
    document.body.appendChild(bar);
    document.getElementById("editpane").classList.add("linking");
    A2.linking = { n, node, onText };
}

function stopLinking() {
    const bar = document.getElementById("linkbar");
    if (bar) bar.remove();
    document.getElementById("editpane").classList.remove("linking");
    A2.linking = null;
}

function linkClicked(target) {
    const { n, node, onText } = A2.linking;
    if (!nodeAlive(n) || !nodeAlive(node)) return stopLinking();
    if (!target) return;
    if (target === node) return refuse("That is the node itself: click the one to link it to.");
    if (Model.tokenOf(target) !== Model.tokenOf(n)) return refuse("Linked nodes must be in the same tree.");
    stopLinking();
    applyFix(n, { do: "link", target, onText }, node);
}

// The word may lose or move its separators, or have them as <dash/>, but no
// letter of it may change.
function askForLemma(fix, then) {
    const bare = (x) => x.split("<dash/>").join("").split(fix.sep).join("");
    const parts = fix.was.split(fix.sep);
    const words = new Set(parts.map((_, i) => bare(parts.slice(0, i + 1).join(""))));
    const count = (x) => x.split(fix.sep).length;
    const body = document.createElement("div");
    const p = document.createElement("p");
    p.textContent = "In the file: " + fix.was;
    body.append(p);
    const [word, lemma] = [["Word: ", fix.word], ["Lemma: ", fix.lemma]].map(([name, value]) => {
        const label = document.createElement("label");
        label.className = "lemmafield";
        const i = document.createElement("input");
        i.type = "text";
        i.value = value;
        i.size = Math.max(20, value.length + 4);
        i.dir = "auto";
        label.append(name, i);
        body.append(label);
        return i;
    });
    dialog("Word and lemma", body, [
        ["Use these", () => {
            const [w, l] = [word, lemma].map((i) => i.value.trim());
            const why = !w || !l ? "Give both the word and its lemma."
                : /[\s()]/.test(w + l) ? "No spaces or brackets, please."
                : !words.has(bare(w)) ? "That would change the word: only " + fix.sep + " may be added or taken away."
                : count(w) !== count(l) ? "The word and the lemma need the same number of " + fix.sep +
                    ", or it is not clear where the lemma starts." : null;
            if (why) {
                refuse(why);
                return false;
            }
            then(w + fix.sep + l);
        }],
        ["Cancel", () => {}],
    ]);
    const first = fix.lemma ? word : lemma;
    first.focus();
    first.select();
}

function applyFix(n, fix, node) {
    const t = Model.tokenOf(n);
    A2.fixes.delete(n); // until the next check
    const mark = splitMarker(t);
    change([t], () => {
        if (fix.do === "push") {
            Model.raisePunctuation(node);
        } else if (fix.do === "wrap") {
            t.wrapped = true;
        } else if (fix.do === "ids") {
            t.newId = { kind: fix.kind, like: fix.id || null };
        } else if (fix.do === "lift") {
            Model.detach(node);
            t.children.push(node);
            node.parent = t;
        } else if (fix.do === "link") {
            Model.linkTo(node, fix.target, fix.onText);
        } else if (fix.do === "lemma") {
            if (node.text !== fix.was) return refuse("The word has changed meanwhile: try again.");
            node.text = fix.text;
        } else if (fix.do === "edits") {
            for (const e of fix.edits) {
                let k = t;
                for (const i of e.path) k = k && k.children[i];
                if (!k || k[e.what] !== e.was) return refuse("The tree has changed meanwhile: try again.");
                // a word may only get or lose the mark of a split word
                if (e.what === "text" && Model.isTextLeaf(k) && e.was.split(mark).join("") !== e.new.split(mark).join("")) {
                    return refuse("Not done: that would change the text.");
                }
                k[e.what] = e.new;
            }
        } else if (fix.do === "id") {
            const own = t.children.find(Model.isIdNode);
            if (own) {
                own.text = fix.id;
            } else {
                const id = Model.node("ID", [], fix.id);
                t.children.push(id);
                id.parent = t;
            }
        }
        return true;
    }, { checkText: !["edits", "lemma"].includes(fix.do) }); // those two look at the words themselves
    clearSelection();
    clearTimeout(A2.checkTimer);
    runChecks();
}

// What is around the number (a page, a time, line numbers) is that of the
// tree before, and may be wrong.
function askForId(id, then) {
    const body = document.createElement("div");
    const p = document.createElement("p");
    p.textContent = "Worked out from the IDs of the trees next to it, which differ in more than the number: correct it if needed.";
    const input = document.createElement("input");
    input.type = "text";
    input.value = id;
    input.id = "newid";
    input.size = Math.max(30, id.length + 4);
    body.append(p, input);
    dialog("ID for this tree", body, [
        ["Use this ID", () => {
            const v = input.value.trim();
            if (!v || /[\s()]/.test(v)) {
                message("An ID cannot be empty or have spaces or brackets in it.", "warn");
                return false;
            }
            then(v);
        }],
        ["Cancel", () => {}],
    ]);
    input.focus();
    input.select();
}

// The whole file gets new numbers: say how many, and what that may break.
function askForReid(fix, then) {
    const body = document.createElement("div");
    const say = (text, cls) => {
        const p = document.createElement("p");
        p.textContent = text;
        if (cls) p.className = cls;
        body.append(p);
    };
    say("No number is free for this tree. " + fix.changes.toLocaleString("en") + (fix.changes === 1 ? " other ID" : " other IDs") +
        " in " + fix.file + " will change when you save, such as:");
    say(fix.example[0] + " → " + fix.example[1], "reidexample");
    say("Papers, notes and saved results may refer to the old IDs. Files outside this format check were not looked at.");
    const label = document.createElement("p");
    label.textContent = "ID of this tree: ";
    const input = document.createElement("input");
    input.type = "text";
    input.value = fix.id;
    input.id = "newid";
    input.size = Math.max(30, fix.id.length + 4);
    if (fix.ask) {
        label.append(input);
        body.append(label);
        say("The IDs around it differ in more than the number: correct that part if needed. The number is given when you save.");
    } else {
        label.append(fix.id);
        body.append(label);
    }
    dialog("Reid the whole file", body, [
        ["Reid the file", () => {
            const v = input.value.trim();
            const parts = (x) => x.split(/\d+/).length;
            if (!v || /[\s()]/.test(v) || parts(v) !== parts(fix.id)) {
                message("The ID needs the same numbers as the others, and no spaces or brackets.", "warn");
                return false;
            }
            then(v);
        }],
        ["Cancel", () => {}],
    ]);
    if (fix.ask) {
        input.focus();
        input.select();
    }
}

// Format check: the first problem on a later page (after the last page, the first).
async function nextPageWithProblems() {
    for (let i = 0; i < A2.page.count; i++) {
        if (!await goToPage((A2.page.index + 1) % A2.page.count)) return;
        const nodes = problemNodes();
        if (nodes.length) {
            setCurrentProblem(nodes[0]);
            return goToNode(nodes[0]);
        }
    }
    message("No format problems left.");
}

// The problem being reviewed: marked in the tree and in the list, counted
// ("3 of 12"); the Current button goes back to it.
function setCurrentProblem(n) {
    const old = A2.currentProblem;
    A2.currentProblem = n;
    for (const m of [old, n]) {
        const el = m && A2.elOfUid.get(m.uid);
        if (el) el.classList.toggle("currentproblem", m === n && A2.flags.has(m));
    }
    showProblems();
}

function currentProblem() {
    const n = A2.currentProblem;
    if (!n || !nodeAlive(n) || !A2.flags.has(n)) return refuse("No problem is being reviewed: use Next problem.");
    goToNode(n);
}

function nextFlag() {
    const flagged = [...document.querySelectorAll('.snode[data-dash~="FLAG"]')];
    if (!flagged.length) return message("No flagged nodes.");
    const y = window.scrollY + 5;
    const next = flagged.find((e) => e.getBoundingClientRect().top + window.scrollY > y + 60) || flagged[0];
    next.scrollIntoView({ block: "center" });
}

// ----------------------------------------------------------------------
// Context menu

function hideContextMenu() {
    const m = document.getElementById("conMenu");
    if (m) m.style.display = "none";
}

function menuSuggestions(label) {
    const s = Model.splitIndex(label);
    const group = A2.conMenuGroups.get(s.core) || defaultConMenuGroup;
    const out = [];
    for (const item of group) {
        out.push(item);
        for (const sub of A2.conMenuGroups.get(item) || []) out.push(sub);
    }
    return [...new Set(out)].filter((l) => l !== s.core).map((l) => Model.withIndex(l, s.sep, s.index));
}

function showContextMenu(n, x, y) {
    const menu = document.getElementById("conMenu");
    menu.textContent = "";
    const col = (title) => {
        const c = document.createElement("div");
        c.className = "conMenuColumn";
        menu.appendChild(c);
        if (title) heading(c, title);
        return c;
    };
    const heading = (c, title) => {
        const h = document.createElement("div");
        h.className = "conMenuHeading";
        h.textContent = title;
        c.appendChild(h);
    };
    const item = (c, text, action) => {
        const i = document.createElement("div");
        i.className = "conMenuItem";
        i.textContent = text;
        i.addEventListener("mousedown", (e) => {
            e.stopPropagation();
            if (e.button !== 0) return;
            hideContextMenu();
            action();
        });
        c.appendChild(i);
    };

    // 1. labels
    const c1 = col("Label");
    let labels = menuSuggestions(n.label);
    const cs = caseOf(n);
    if (Model.isLeaf(n) && cs && caseTags.includes(Model.baseCat(n.label))) {
        labels = caseTags.map((t) => t + "-" + cs).filter((l) => l !== n.label).concat(labels);
    }
    [...new Set(labels)].forEach((l) => item(c1, l, () => relabel(n, l)));

    // 2. case, leaves before/after
    const c2 = col(null);
    if (displayCaseMenu) {
        if (Model.isLeaf(n) && cs && caseTags.includes(Model.baseCat(n.label))) {
            heading(c2, "Case");
            caseMarkers.forEach((m) => item(c2, "-" + m, () => change([n], () => setCaseOn(n, m))));
        } else if (!Model.isLeaf(n) && casePhrases.includes(Model.baseCat(n.label))) {
            heading(c2, "Case");
            caseMarkers.forEach((m) => item(c2, "-" + m, () => change([n], () => setPhraseCase(n, m))));
        }
    }
    if (A2.conLeafs.length) {
        heading(c2, "Leaf before/after");
        A2.conLeafs.forEach((l) =>
            item(c2, (l.before ? "< " : "> ") + "(" + l.label + " " + l.text + ")", () =>
                makeLeaf(l.before, l.label, l.text, n)
            )
        );
    }

    // 3. extensions
    const c3 = col("Toggle ext.");
    extensionsFor(n).forEach((e) => {
        const ext = e.replace(/^-/, "");
        item(c3, "-" + ext, () => relabel(n, toggledLabel(n.label, ext, extensionsFor(n).map((x) => x.replace(/^-/, "")))));
    });

    menu.style.display = "flex";
    const w = menu.offsetWidth;
    const h = menu.offsetHeight;
    menu.style.left = Math.max(0, Math.min(x, window.scrollX + window.innerWidth - w - 4)) + "px";
    menu.style.top = Math.max(0, Math.min(y, window.scrollY + window.innerHeight - h - 4)) + "px";
}

// ----------------------------------------------------------------------
// Dialogs

function dialog(title, body, buttons) {
    closeDialog();
    const back = document.createElement("div");
    back.id = "dialogBack";
    const box = document.createElement("div");
    box.id = "dialog";
    const h = document.createElement("div");
    h.className = "dialogTitle";
    h.textContent = title;
    const bar = document.createElement("div");
    bar.className = "dialogButtons";
    const run = (fn) => {
        if (fn() !== false) closeDialog();
    };
    buttons.forEach(([label, fn], i) => {
        const b = document.createElement("button");
        b.textContent = label;
        b.addEventListener("click", () => run(fn));
        bar.appendChild(b);
        if (i === 0) box.defaultAction = () => run(fn);
    });
    box.append(h, body, bar);
    back.appendChild(box);
    document.body.appendChild(back);
    box.addEventListener("keydown", (e) => {
        e.stopPropagation();
        if (e.key === "Escape") closeDialog();
        else if (e.key === "Enter" && e.target.tagName !== "TEXTAREA") {
            e.preventDefault();
            box.defaultAction();
        }
    });
    A2.dialogOpen = true;
}

function closeDialog() {
    const d = document.getElementById("dialogBack");
    if (d) d.remove();
    A2.dialogOpen = false;
}

// ----------------------------------------------------------------------
// Saving

async function save() {
    const text = A2.tokens.map(Model.toBrackets).join("\n\n");
    message("Saving…");
    let resp;
    try {
        resp = await fetch("doSave", {
            method: "POST",
            headers: { "Content-Type": "application/x-www-form-urlencoded; charset=utf-8" },
            body: pageForm(),
        });
    } catch (e) {
        alert("NOT SAVED: cannot reach the Annotald server. Is it still running?");
        return message("Not saved: server not reachable.", "error");
    }
    if (!resp.ok) {
        const msg = await resp.text();
        alert(msg);
        return message(msg, "error");
    }
    const result = await resp.json();
    if (A2.formatMode) idsSaved(result.newids, result.ids);
    updateIds(result.ids, result.idProblems);
    const notSaved = result.notSaved || []; // query mode: files that could not be saved
    // what the server has now is this page: only the files are behind
    setDirty(false);
    if (notSaved.length) setDirty(true);
    message(result.message, "ok");
    for (const why of notSaved) message("Not saved: " + why, "error");
    updateContexts();
    if (A2.formatMode) runChecks(); // IDs may have been given, brackets added
    if (notSaved.length) {
        alert(result.message + ".\n\nNOT SAVED:\n\n" + notSaved.join("\n\n"));
    }
}

// The IDs that were chosen are in the files now, except in one that could
// not be saved. Undo and redo bring back trees, not these choices.
function idsSaved(left, ids) {
    A2.newIds.clear();
    A2.tokens.forEach((t, i) => {
        if (!t.newId || (left && left[i])) return;
        t.newId = null;
        for (const step of A2.undoStack.concat(A2.redoStack)) {
            for (const state of [step.before, step.after]) {
                const snap = state.snaps.get(t);
                if (!snap || !snap.newId) continue;
                snap.newId = null;
                if (ids && ids[i] && !snap.children.some(Model.isIdNode)) {
                    const id = Model.node("ID", [], ids[i]);
                    snap.children.push(id);
                    id.parent = snap;
                }
            }
        }
    });
}

// Take over the IDs the server assigned (positional, like reid).  This is
// not an edit: it changes no structure and is not undone.
function updateIds(ids, problems) {
    if (!ids || ids.length !== A2.tokens.length) return;
    const changed = []; // trees to show again
    let updated = 0; // those whose ID is another one now
    A2.tokens.forEach((t, i) => {
        const leaf = t.children.find(Model.isIdNode);
        if ((leaf ? leaf.text : null) !== ids[i]) updated++;
        const want = ids[i];
        const had = A2.idProblems.has(t);
        if (leaf && want === null) {
            Model.detach(leaf);
        } else if (leaf && leaf.text !== want) {
            leaf.text = want;
        } else if (!leaf && want !== null) {
            const n = Model.node("ID", [], want);
            t.children.push(n);
            n.parent = t;
        } else if (!had) {
            return;
        }
        changed.push(t);
    });
    A2.idProblems.clear();
    for (const [i, p] of Object.entries(problems || {})) {
        const t = A2.tokens[Number(i)];
        if (t) {
            A2.idProblems.set(t, p);
            if (!changed.includes(t)) changed.push(t);
        }
    }
    // keep undo snapshots from bringing back stale IDs
    for (const step of A2.undoStack.concat(A2.redoStack)) {
        for (const state of [step.before, step.after]) {
            for (const [t, snap] of state.snaps) {
                const i = A2.tokens.indexOf(t);
                const leaf = snap.children.find(Model.isIdNode);
                if (i >= 0 && leaf && ids[i]) leaf.text = ids[i];
            }
        }
    }
    if (changed.length) refresh(changed);
    if (updated) message(updated + (updated === 1 ? " tree ID updated." : " tree IDs updated."));
    idProblemsMessage();
}

// Say how many trees have no ID, or one that another tree has.
function idProblemsMessage() {
    const problems = [...A2.idProblems.values()];
    if (!problems.length) return;
    const count = (n, one, many) => n + (n === 1 ? " tree has " + one : " trees have " + many);
    const none = problems.filter((p) => p.startsWith("no ID")).length;
    const twice = problems.filter((p) => p.startsWith("duplicate ID")).length;
    const other = problems.length - none - twice;
    const parts = [];
    if (none) parts.push(count(none, "no ID", "no ID"));
    if (twice) parts.push(count(twice, "a duplicate ID", "duplicate IDs"));
    if (other) parts.push(count(other, "another ID problem", "other ID problems"));
    message(parts.join(", ") + (A2.page.count > 1 ? " on this page" : "") + " (marked)" +
            (A2.useIds === "positional" ? "; saving fixes this." : "."), "warn");
}

// ----------------------------------------------------------------------
// Events

function nodeFromEvent(e) {
    const el = e.target.closest(".snode");
    return el ? A2.nodeOfUid.get(Number(el.dataset.uid)) : null;
}

function onMouseDown(e) {
    editorGone();
    if (A2.editing || A2.dialogOpen) return;
    if (e.target.closest("#conMenu")) return;
    closeFixMenu();
    if (A2.linking && !e.target.closest(".treecontext, .contexttoggle")) {
        e.preventDefault();
        return e.button === 0 ? linkClicked(nodeFromEvent(e)) : stopLinking();
    }
    // the context is for reading: a click there changes neither the
    // selection nor the trees (its text can be selected and copied)
    if (e.target.closest(".treecontext, .contexttoggle, .fixbutton")) return hideContextMenu();
    const n = nodeFromEvent(e);
    if (n) A2.cursor = n; // "next match/problem" continues from here
    if (e.button === 2) {
        e.preventDefault();
        hideContextMenu();
        const target = n || FILE;
        if (A2.start && !A2.end) {
            if (target === A2.start) showContextMenu(n, e.pageX, e.pageY);
            else moveNode(target);
        } else if (A2.start && A2.end) {
            moveNodes(target);
        } else if (n) {
            showContextMenu(n, e.pageX, e.pageY);
        }
        return;
    }
    if (e.button !== 0) return;
    hideContextMenu();
    if (!n) {
        clearSelection();
        return;
    }
    if (e.ctrlKey || e.metaKey) {
        // with one node selected: an XP over it, the clicked node and what
        // is between them (they must be sisters); else an XP over the
        // clicked node
        if (A2.start && !A2.end && n !== A2.start) {
            if (n.parent !== A2.start.parent) {
                return refuse("Ctrl-click a sister of the selected node to make an XP over both.");
            }
            A2.end = n;
            makeNode("XP");
            return;
        }
        select(n);
        makeNode("XP");
        return;
    }
    if (A2.flags.has(n) && n !== A2.currentProblem) setCurrentProblem(n);
    // nodes in two trees can be selected together (two whole trees are
    // moved into another tree that way)
    selectNode(n);
}

// The label editor's flag without an editor on the page: whatever removed
// it, the editing is over (else every key and click would be ignored).
function editorGone() {
    if (A2.editing && !document.querySelector(".editor")) {
        A2.editing = false;
        A2.editingNode = null;
    }
}

function onKeyDown(e) {
    editorGone();
    if (A2.editing && e.key === "Escape" && !(e.target.closest && e.target.closest(".editor"))) {
        // Esc gives up the edit even when the editor's field lost the focus
        const n = A2.editingNode;
        A2.editing = false;
        A2.editingNode = null;
        if (n && nodeAlive(n)) refresh([Model.tokenOf(n)]);
        return;
    }
    if (A2.editing || A2.dialogOpen) return;
    if (A2.fixMenu) {
        // the menu is done with at any other key, which does what it always does
        if (A2.fixMenu.onKey(e)) return e.preventDefault();
        if (!["Shift", "Control", "Alt", "Meta"].includes(e.key)) closeFixMenu();
    }
    if (A2.linking) {
        if (["Shift", "Control", "Alt", "Meta"].includes(e.key)) return;
        stopLinking();
        if (e.key === "Escape") return e.preventDefault();
    }
    const t = e.target;
    const tag = t.tagName;
    // keys typed into a text field are the field's
    if (tag === "TEXTAREA" || tag === "SELECT" ||
        (tag === "INPUT" && !["button", "checkbox", "submit"].includes(t.type))) return;
    // a side-panel button or checkbox that still has the focus does not get
    // the key (Space would press "Next problem" again): the key goes to the
    // tree as usual
    if (tag === "INPUT" || tag === "BUTTON") t.blur();
    if ((e.ctrlKey || e.metaKey) && e.keyCode === 83) {
        e.preventDefault();
        save();
        return;
    }
    if (e.key === "Escape") {
        hideContextMenu();
        hideTips();
        return;
    }
    const cmd = A2.commands.get(keyId(e.keyCode, e.ctrlKey || e.metaKey, e.shiftKey, e.altKey));
    if (!cmd) return;
    e.preventDefault();
    try {
        cmd.fn.apply(null, cmd.args);
    } catch (err) {
        console.error(err);
        message("Error in command: " + err.message, "error");
    }
}

// ----------------------------------------------------------------------
// Query mode: the trees a query found, from several files

function initQuery(data) {
    A2.sources = data.sources;
    A2.tokens.forEach((t, i) => {
        t.group = data.groups[i];
        t.wrapped = !!data.wrapped && data.wrapped.includes(t.group);
        t.newId = (data.newids && data.newids[i]) || null;
        for (const path of data.matches[i] || []) {
            let n = t;
            for (const k of path) n = n && n.children[k];
            if (n && !n.isToken) A2.matchSet.add(n);
        }
    });
}

// The next node the query found (after the selection, or after what is on
// screen).
function nextQueryMatch() {
    const nodes = [];
    A2.tokens.forEach((t) => Model.walk(t, (n) => A2.matchSet.has(n) && nodes.push(n)));
    const after = nodesAfterCursor(nodes);
    if (after.length) return goToNode(after[0]);
    if (A2.page && A2.page.count > 1) {
        // on to the next page (after the last, the first), its first match
        const k = (A2.page.index + 1) % A2.page.count;
        return goToPage(k, () => {
            const first = [];
            A2.tokens.forEach((t) => Model.walk(t, (n) => A2.matchSet.has(n) && first.push(n)));
            if (first.length) goToNode(first[0]);
        });
    }
    if (!nodes.length) return message("No matches.");
    goToNode(nodes[0]);
}

// The context of a result: the trees before and after it in its file, with
// their annotation, as text. They are not in A2.tokens, so nothing edits or
// saves them.

// A tree's bracketing, its labels, words, lemmas and empty categories marked.
function contextTree(text) {
    const pre = document.createElement("pre");
    const add = (cls, s) => {
        const e = document.createElement("span");
        e.className = cls;
        e.textContent = s;
        pre.appendChild(e);
        return e;
    };
    let last = "(";
    let label = "";
    for (const tok of text.match(/[()]|\s+|[^\s()]+/g) || []) {
        if (/^[()\s]/.test(tok)) {
            pre.appendChild(document.createTextNode(tok));
            if (tok === "(" || tok === ")") last = tok;
        } else if (last === "(") {
            add("ctxlabel", tok);
            label = tok;
            last = "label";
        } else if (Model.isEmptyLeaf({ label, text: tok, children: [] })) {
            add("ctxempty", tok);
        } else {
            const lem = label === "ID" ? null : Model.splitLemma(tok); // an ID may have a dash
            const w = add("ctxword", lem ? lem.word : tok);
            if (lem) {
                const l = document.createElement("span");
                l.className = "lemma";
                l.textContent = Model.joinLemma("", lem.lemma);
                w.appendChild(l);
            }
        }
    }
    return pre;
}

function contextBlock(trees, where, atEdge) {
    const box = document.createElement("div");
    box.className = "treecontext " + where;
    const line = (cls, s) => {
        const d = document.createElement("div");
        d.className = cls;
        d.textContent = s;
        return d;
    };
    box.appendChild(line("ctxtitle", "Context " + where + " (read only)"));
    const edge = atEdge && line("ctxedge", where === "before" ? "Start of the file" : "End of the file");
    if (edge && where === "before") box.appendChild(edge);
    for (const t of trees) {
        box.appendChild(line("ctxhead", "tree " + t.tree + (t.split ? " (split off)" : "") +
                                (t.result ? " · also a result, shown as last saved" : "")));
        box.appendChild(contextTree(t.text));
    }
    if (edge && where === "after") box.appendChild(edge);
    return box;
}

async function fetchContext(group) {
    const r = await fetch("context?group=" + group);
    if (!r.ok) throw new Error(await r.text());
    const c = await r.json();
    return { before: contextBlock(c.before, "before", c.start), after: contextBlock(c.after, "after", c.end) };
}

// Put each result's button, and its context if shown, where they belong: a
// result that was split has its context before the first part and after the
// last. The context before stands above the heading, so the button stays by
// the tree.
function placeContexts() {
    if (!A2.queryMode) return;
    const parts = new Map(); // result -> its first and last tree
    for (const t of A2.tokens) {
        const p = parts.get(t.group);
        if (p) p.last = t;
        else parts.set(t.group, { first: t, last: t });
    }
    document.querySelectorAll("#sn0 .treecontext, #sn0 .contexttoggle").forEach((e) => e.remove());
    for (const [group, { first, last }] of parts) {
        const shown = A2.contexts.get(group);
        const b = document.createElement("button");
        b.type = "button";
        b.className = "contexttoggle";
        b.textContent = shown ? "Hide context" : "Show context";
        b.title = shown ? "Show this tree only" : "Show the trees before and after this one in its file";
        b.setAttribute("aria-expanded", String(!!shown));
        b.addEventListener("click", () => {
            if (!A2.editing && !A2.dialogOpen) toggleGroupContext(group);
        });
        const el = A2.elOfToken.get(first);
        el.querySelector(":scope > .tokline").appendChild(b);
        if (shown) {
            el.prepend(shown.before);
            A2.elOfToken.get(last).append(shown.after);
        }
    }
}

// Change the contexts on display; the result's heading stays where it is in
// the window.
function changeContexts(group, change) {
    const top = () => {
        const t = A2.tokens.find((x) => x.group === group);
        return t ? A2.elOfToken.get(t).querySelector(":scope > .tokline").getBoundingClientRect().top : 0;
    };
    const was = top();
    change();
    placeContexts();
    window.scrollBy(0, top() - was);
    if (A2.tipsOn) positionTips();
}

async function toggleGroupContext(group) {
    const contexts = A2.contexts; // another page has its own
    if (contexts.has(group)) return changeContexts(group, () => contexts.delete(group));
    try {
        const c = await fetchContext(group);
        if (A2.contexts === contexts) changeContexts(group, () => contexts.set(group, c));
    } catch (e) {
        message("No context: " + e.message, "error");
    }
}

// The result the user is on: that of the selection or the last click, else
// the first one on screen.
function currentGroup() {
    const n = [A2.start, A2.cursor].find(nodeAlive);
    if (n) return Model.tokenOf(n).group;
    const t = A2.tokens.find((x) => A2.elOfToken.get(x).getBoundingClientRect().bottom > 60);
    return t && t.group;
}

// For a key in the settings file: show or hide the context of the current
// result.
function toggleContext() {
    if (!A2.queryMode) return message("Context is for query mode: here all the trees are shown.");
    const group = currentGroup();
    if (group !== undefined) return toggleGroupContext(group);
}

// After saving: a tree in a context may be a result that was edited.
async function updateContexts() {
    const contexts = A2.contexts;
    if (!contexts.size) return;
    try {
        const fresh = await Promise.all([...contexts.keys()].map(async (g) => [g, await fetchContext(g)]));
        if (A2.contexts !== contexts) return;
        changeContexts(currentGroup(), () => {
            for (const [g, c] of fresh) if (contexts.has(g)) contexts.set(g, c);
        });
    } catch (e) {
        message("The context could not be updated: " + e.message, "error");
    }
}

// ----------------------------------------------------------------------
// Start-up

// The settings files run right after this file: what goes wrong in them is
// kept, and shown once the page is there.
function settingsError(e) {
    A2.settingsErrors.push({ message: e.message.replace(/^Uncaught /, ""), line: e.lineno, stops: true });
}
window.addEventListener("error", settingsError);

function showSettingsErrors(files) {
    for (const err of A2.settingsErrors) {
        const file = err.line && files.filter(([, start]) => start < err.line).pop();
        message("Error in the settings" + (file ? " (" + file[0] + ", line " + (err.line - file[1]) + ")" : "") + ": " +
                err.message + (err.stops ? ". Some or all keys do not work: correct the file and reload the page." : ""),
                "error");
    }
}

function annotaldInit(data) {
    window.removeEventListener("error", settingsError);
    A2.file = data.file;
    Model.setLemmaSep(data.lemmaSep);
    Model.setPunctuation(data.punctuation || []);
    A2.formatChecks = new Set(data.formatChecks);
    // IcePaHC-style settings give extensions with a leading dash
    extensions = (extensions || []).map((x) => String(x).replace(/^-/, ""));
    if (clause_extensions) clause_extensions = clause_extensions.map((x) => String(x).replace(/^-/, ""));
    if (leaf_extensions) leaf_extensions = leaf_extensions.map((x) => String(x).replace(/^-/, ""));

    for (const f of ["customCommands", "customConMenuGroups", "customConLeafBefore"]) {
        if (typeof window[f] === "function") {
            try {
                window[f]();
            } catch (e) {
                console.error(e);
                message("Error in settings (" + f + "): " + e.message, "error");
            }
        }
    }

    // p pushes high, unless the settings use p already
    if (!A2.commands.has(keyId(80, false, false, false))) addCommand({ keycode: 80 }, pushHigh);
    // and in the format check n goes to the next problem
    if (data.mode === "format" && !A2.commands.has(keyId(78, false, false, false))) {
        addCommand({ keycode: 78 }, nextValidationError);
    }
    if (data.mode === "format" && !A2.commands.has(keyId(70, false, true, false))) {
        addCommand({ keycode: 70, shift: true }, () => fixProblem(A2.currentProblem));
    }

    const pane = document.getElementById("editpane");
    pane.addEventListener("mousedown", onMouseDown);
    document.addEventListener("contextmenu", (e) => {
        if (!e.target.closest("input, textarea, .treecontext")) e.preventDefault();
    });
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("mousedown", (e) => {
        if (!e.target.closest("#conMenu, #editpane")) hideContextMenu();
        if (!e.target.closest("#fixmenu, .fixbutton")) closeFixMenu();
        if (A2.linking && !e.target.closest("#editpane")) stopLinking();
    });
    window.addEventListener("beforeunload", (e) => {
        if (A2.dirty) {
            e.preventDefault();
            e.returnValue = "";
        }
    });
    // buttons give up the focus once clicked, so the keys go to the tree
    const on = (id, f) => document.getElementById(id).addEventListener("click", (e) => {
        e.currentTarget.blur();
        f(e);
    });
    on("butsave", save);
    on("butundo", undo);
    on("butredo", redo);
    on("butsearch", search);
    on("butnext", nextSearchMatch);
    on("butclear", clearSearch);
    document.getElementById("chklemmas").addEventListener("change", (e) => {
        e.target.blur();
        setLemmas(e.target.checked);
    });
    document.getElementById("chkchecks").addEventListener("change", (e) => {
        e.target.blur();
        setChecksShown(e.target.checked);
    });
    // The Lemmas checkbox only where a config file asks for it (lemmas =
    // true); otherwise lemmas are shown, as written in the file.
    if (data.lemmaToggle) {
        document.getElementById("lemmatoggle").style.display = "";
        setLemmas(recall("lemmas", true));
    } else {
        setLemmas(true, false);
    }
    A2.formatMode = data.mode === "format";
    A2.checksShown = recall(checksKey(), true);
    document.getElementById("chkchecks").checked = A2.checksShown;
    document.getElementById("checkbody").style.display = A2.checksShown ? "" : "none";
    if (!A2.checksShown) document.getElementById("problemcount").textContent = "off";
    on("butnextproblem", nextValidationError);
    on("butcurproblem", currentProblem);
    on("butnextmatch", nextQueryMatch);
    on("butprevpage", () => goToPage(A2.page.index - 1));
    on("butnextpage", () => goToPage(A2.page.index + 1));
    A2.tipsOn = !!(data.tips && data.tips.length);
    if (A2.tipsOn) {
        document.getElementById("tippane").style.display = "";
        document.getElementById("chktips").addEventListener("change", (e) => {
            e.target.blur();
            setTipsShown(e.target.checked);
        });
        setTipsShown(recall("tips", true));
        // Tab applies a tip's label, unless the settings use Tab already
        if (!A2.commands.has(keyId(9, false, false, false))) {
            A2.commands.set(keyId(9, false, false, false), { fn: acceptTip, args: [] });
        }
        document.getElementById("tipclose").addEventListener("click", (e) => {
            e.currentTarget.blur();
            hideTips();
        });
        window.addEventListener("resize", positionTips);
    }
    A2.checksOn = !!data.checks;
    if (A2.checksOn) {
        document.getElementById("checkpane").style.display = "";
    } else if (data.checksStatus && data.checksStatus !== "no checks folder") {
        message("Checks off: " + data.checksStatus, "warn");
    }
    if (data.mode === "query" || A2.formatMode) {
        A2.queryMode = true;
        if (A2.formatMode) {
            document.getElementById("querytitle").textContent = "Format check";
            document.getElementById("checkstitle").textContent = "Found:";
            document.getElementById("butnextmatch").style.display = "none";
        }
        document.getElementById("querypane").style.display = "";
        document.getElementById("querysummary").textContent = data.summary;
        // what the search says about the query: a pattern that may not mean
        // what was meant
        const notes = document.getElementById("querynotes");
        for (const note of data.notes || []) {
            const d = document.createElement("div");
            d.className = "msg-warn";
            d.textContent = note;
            notes.appendChild(d);
        }
    }
    loadPage(data);
    message("Loaded " + A2.tokens.length + " trees" +
            (A2.page.count > 1 ? " (page 1 of " + A2.page.count + ")." : "."));
    if (data.wordNote) message(data.wordNote);
    if (data.unread && data.unread.length) {
        const more = data.unread.length > 10 ? "; and " + (data.unread.length - 10) + " more" : "";
        message("Not searched, because they cannot be read: " + data.unread.slice(0, 10).join("; ") + more, "warn");
    }
    showSettingsErrors(data.settingsFiles || []);
}

// Show a page of trees (the first, or one fetched from the server).
function loadPage(data) {
    hideContextMenu();
    closeFixMenu();
    stopLinking();
    clearSearch();
    A2.tokens = Model.tokensFromJSON(data.trees);
    A2.splitMarker = data.splitMarker;
    A2.useIds = data.ids; // "positional", "kept" or null
    A2.newIds.clear();
    A2.idProblems.clear();
    A2.matchSet.clear();
    A2.contexts = new Map();
    A2.flags = new Map();
    A2.flagText = new Map();
    A2.fixes = new Map();
    A2.currentProblem = null;
    A2.undoStack = [];
    A2.redoStack = [];
    A2.start = A2.end = null;
    A2.cursor = null;
    if (A2.queryMode) initQuery(data);
    for (const [i, problem] of Object.entries(data.idProblems || {})) {
        A2.idProblems.set(A2.tokens[Number(i)], problem);
    }
    A2.page = data.page || { index: 0, count: 1, first: 1, last: A2.tokens.length, total: A2.tokens.length };
    A2.pageDirty = false;
    renderAll();
    setDirty(!!data.unsaved);
    showPageBar();
    window.scrollTo(0, 0);
    idProblemsMessage();
    if (A2.useIds === "kept" && A2.page.index === 0) {
        message("This file's IDs follow another scheme than reid's; they are kept as they are.");
    }
    if (data.found && A2.checksShown) {
        clearTimeout(A2.checkTimer);
        A2.checkSeq++; // the answer for another page is ignored
        showCheckResult(data.found);
    } else if (A2.checksOn) {
        runChecks();
    }
}

function showPageBar() {
    const pane = document.getElementById("pagepane");
    if (A2.page.count < 2) {
        pane.style.display = "none";
        return;
    }
    pane.style.display = "";
    const unit = A2.page.unit || "trees";
    document.getElementById("pageinfo").textContent =
        "Page " + (A2.page.index + 1) + " of " + A2.page.count + ": " + unit + " " +
        A2.page.first + "–" + A2.page.last + " of " + A2.page.total;
    document.getElementById("butprevpage").disabled = A2.page.index === 0;
    document.getElementById("butnextpage").disabled = A2.page.index === A2.page.count - 1;
}

function pageForm(extra) {
    const text = A2.tokens.map(Model.toBrackets).join("\n\n");
    const form = { trees: text, page: String(A2.page.index) };
    if (A2.queryMode) form.groups = JSON.stringify(A2.tokens.map((t) => t.group));
    if (A2.formatMode) {
        form.wrapped = JSON.stringify(A2.tokens.filter((t) => t.wrapped).map((t) => t.group));
        form.newids = JSON.stringify(A2.tokens.map((t) => t.newId || null));
    }
    return new URLSearchParams(Object.assign(form, extra || {}));
}

// Go to page k: the edits on this page are held by the server (Save writes
// them, from any page), then the new page is shown. Undo starts afresh.
async function goToPage(k, then) {
    if (k < 0 || k >= A2.page.count) return false;
    try {
        if (A2.pageDirty) {
            const r = await fetch("stage", { method: "POST",
                headers: { "Content-Type": "application/x-www-form-urlencoded; charset=utf-8" }, body: pageForm() });
            if (!r.ok) {
                alert(await r.text());
                return false;
            }
        }
        const r = await fetch("page?n=" + k);
        if (!r.ok) throw new Error(await r.text());
        loadPage(await r.json());
    } catch (e) {
        alert("Could not change page: " + e.message);
        return false;
    }
    if (then) then();
    return true;
}
