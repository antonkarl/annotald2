// Annotald 2 — tree model: nodes, labels, coindices, serialization.
// Copyright (c) 2026 Anton Karl Ingason.  GPL-3.0-or-later.
//
// The document is a list of tokens.  A token is the unlabeled outermost
// bracket of a tree, "( (IP-MAT ...) (ID ...))".  Its daughters are the
// "roots" the annotator works with, plus an optional ID leaf, which is
// never shown as an editable node and always stays last.
//
// A node is {uid, label, text, children, parent, collapsed}.  Leaves have
// text !== null and no children.

"use strict";

const Model = (() => {
    let nextUid = 1;

    function node(label, children, text) {
        const n = {
            uid: nextUid++,
            label: label,
            text: text === undefined ? null : text,
            children: children || [],
            parent: null,
            collapsed: false,
        };
        n.children.forEach((c) => (c.parent = n));
        return n;
    }

    function token(children) {
        const t = node("", children);
        t.isToken = true;
        return t;
    }

    // Server JSON: a leaf is [label, "text"], a phrase is [label, [kids]].
    function fromJSON(j) {
        if (typeof j[1] === "string") return node(j[0], [], j[1]);
        return node(j[0], j[1].map(fromJSON));
    }

    function tokensFromJSON(list) {
        return list.map((j) => {
            const t = fromJSON(j);
            t.isToken = true;
            return t;
        });
    }

    // Deep copy that keeps uids, so a restored snapshot is the "same" tree.
    function clone(n) {
        const c = {
            uid: n.uid,
            label: n.label,
            text: n.text,
            children: n.children.map(clone),
            parent: null,
            collapsed: n.collapsed,
        };
        if (n.isToken) c.isToken = true;
        if (n.group !== undefined) c.group = n.group;
        if (n.wrapped) c.wrapped = true;
        if (n.newId) c.newId = n.newId;
        c.children.forEach((k) => (k.parent = c));
        return c;
    }

    // Make `t` take on the content of snapshot `snap` (in place).
    function restoreInto(t, snap) {
        const c = clone(snap);
        t.label = c.label;
        t.text = c.text;
        t.collapsed = c.collapsed;
        t.wrapped = !!c.wrapped; // format check: gets the outer bracket when saved
        t.newId = c.newId || null; // format check: what was chosen for its ID, {kind, like}
        t.children = c.children;
        t.children.forEach((k) => (k.parent = t));
    }

    // ------------------------------------------------------------------
    // kinds of nodes

    const isLeaf = (n) => n.text !== null;
    const isIdNode = (n) => isLeaf(n) && n.label === "ID";

    // Empty categories and comments: not part of the text of the corpus.
    function isEmptyLeaf(n) {
        if (!isLeaf(n)) return false;
        const t = n.text;
        return (
            t.startsWith("*") ||
            t === "0" ||
            t.startsWith("{") ||
            n.label.startsWith("CODE")
        );
    }

    const isTextLeaf = (n) => isLeaf(n) && !isEmptyLeaf(n) && !isIdNode(n);

    function tokenOf(n) {
        while (n.parent) n = n.parent;
        return n;
    }

    // Daughters other than the ID node.
    const contentChildren = (n) => n.children.filter((c) => !isIdNode(c));

    function isAncestor(a, b) {
        // is a a proper ancestor of b?
        for (let p = b.parent; p; p = p.parent) if (p === a) return true;
        return false;
    }

    function walk(n, f) {
        f(n);
        n.children.forEach((c) => walk(c, f));
    }

    function leaves(n) {
        const out = [];
        walk(n, (k) => isLeaf(k) && out.push(k));
        return out;
    }

    // The words of the corpus text under n (no empty categories, no IDs).
    function words(n) {
        return leaves(n)
            .filter(isTextLeaf)
            .map((l) => l.text);
    }

    // Lemmata are written word-lemma (IcePaHC) or word=lemma (IPCHG); the
    // server says which, "" for a file without lemmata.
    let lemmaSep = "-";
    const setLemmaSep = (sep) => (lemmaSep = sep);
    const joinLemma = (word, lemma) => word + lemmaSep + lemma;

    function splitLemma(text) {
        if (!lemmaSep) return null;
        const i = text.lastIndexOf(lemmaSep);
        if (i <= 0 || i === text.length - 1) return null;
        return { word: text.slice(0, i), lemma: text.slice(i + 1) };
    }

    // ------------------------------------------------------------------
    // labels: BASE(-DASH)*([-=]INDEX)?

    const LABEL_INDEX = /^(.*[^-=])([-=])(\d+)$/;
    const LETTER_INDEX = /[^-=][-=](o+)$/;
    const TEXT_INDEX = /^(\*[^-]*\*?|\*)-(\d+)$/;

    // An index has a text (as in the file) and a value (for comparing), as in
    // Treebank Studio (errors.index_value). Two series, sometimes in one tree:
    // 1, 2, 3, ... are 1, 2, 3; 0, 00, 000, ... (k zeros) are 0, -100, -1000
    // (-10^k), so 0 and 00 are different indexes. Anything else with a
    // leading zero ("001") is malformed: kept as its text (a string), never
    // a number, so that it is written back as it was. 0 is an index: test
    // for null, not for truth.
    function indexValue(text) {
        if (!/^\d+$/.test(text)) return null;
        if (text.length > 18) return text; // more than an index holds: kept as written
        if (text[0] !== "0") return parseInt(text, 10);
        if (/[^0]/.test(text)) return text;
        return text.length === 1 ? 0 : -Math.pow(10, text.length);
    }

    function indexText(value) {
        if (typeof value === "string") return value;
        if (value >= 0) return String(value);
        return "0".repeat(String(-value).length - 1);
    }

    const isPlain = (value) => typeof value === "number" && value > 0;
    const isZero = (value) => typeof value === "number" && value <= 0;
    const isMalformed = (value) => typeof value === "string";
    // 0 -> 1, -100 -> 2, -1000 -> 3; and back
    const zeroCount = (value) => (value === 0 ? 1 : String(-value).length - 1);
    const zeroValue = (count) => (count === 1 ? 0 : -Math.pow(10, count));

    function splitIndex(label) {
        const m = LABEL_INDEX.exec(label);
        if (!m || label === "ID") return { core: label, sep: "", index: null };
        return { core: m[1], sep: m[2], index: indexValue(m[3]) };
    }

    const coreLabel = (label) => splitIndex(label).core;
    const baseCat = (label) => coreLabel(label).split("-")[0];
    const dashTags = (label) => coreLabel(label).split("-").slice(1);

    function withIndex(core, sep, index) {
        return index === null || index === undefined ? core : core + sep + indexText(index);
    }

    // Index of a node: on its label, or on the text of a trace (*T*-1).
    function getIndex(n) {
        const s = splitIndex(n.label);
        if (s.index !== null) return { index: s.index, sep: s.sep, onText: false };
        if (isLeaf(n)) {
            const m = TEXT_INDEX.exec(n.text);
            if (m) return { index: indexValue(m[2]), sep: "-", onText: true };
        }
        return null;
    }

    function removeIndex(n) {
        const s = splitIndex(n.label);
        if (s.index !== null) {
            n.label = s.core;
        } else if (isLeaf(n)) {
            const m = TEXT_INDEX.exec(n.text);
            if (m) n.text = m[1];
        }
    }

    function setIndex(n, index, sep) {
        removeIndex(n);
        // Traces carry ordinary indices in their text; gapping (=) and all
        // other nodes carry them on the label. An expletive subject's index
        // goes on the label too, as the annotation guidelines say:
        // (NP-SBJ-1 *exp*), not (NP-SBJ *exp*-1).
        if (sep === "-" && isLeaf(n) && n.text.startsWith("*") && n.text !== "*exp*") {
            n.text = n.text + "-" + indexText(index);
        } else {
            n.label = n.label + sep + indexText(index);
        }
    }

    // Give n, whose index stands alone, is malformed or is missing, the index
    // of `other`; if that has none, n's own, or a new one for both. So other
    // links stay as they are. `onText`: on the trace's text, not the label.
    function linkTo(n, other, onText) {
        const usable = (i) => (i && !isMalformed(i.index) ? i.index : null);
        const m = onText ? /^(\*[^-]*)(?:-(\d+))?$/.exec(n.text) : null;
        const s = onText ? null : splitIndex(n.label);
        const own = usable({ index: onText ? (m && m[2] ? indexValue(m[2]) : null) : s.index });
        let index = usable(getIndex(other));
        if (index === null) {
            index = own === null ? maxIndex(tokenOf(n)) + 1 : own;
            setIndex(other, index, "-");
        }
        if (onText) n.text = (m ? m[1] : n.text) + "-" + indexText(index);
        else n.label = s.core + (s.sep || "-") + indexText(index);
    }

    // The indexes a node has: on its label, and on the text of a trace.
    // (NP-2 *T*-1) has both.
    function indicesOf(n) {
        const out = [];
        const s = splitIndex(n.label);
        if (s.index !== null) out.push(s.index);
        const m = isLeaf(n) && TEXT_INDEX.exec(n.text);
        if (m) out.push(indexValue(m[2]));
        return out;
    }

    // After `gone`, an empty category, was deleted from the tree t: if only
    // one node there still has its index, on its label, take it off. An index
    // on a trace's text stays, since a trace without an antecedent is a
    // mistake that should be seen; so does a malformed index, which is kept as
    // written. Returns the nodes changed.
    function dropLoneIndices(t, gone) {
        const changed = [];
        for (const index of indicesOf(gone)) {
            if (isMalformed(index)) continue;
            const left = [];
            walk(t, (k) => {
                if (!isIdNode(k) && indicesOf(k).includes(index)) left.push(k);
            });
            if (left.length !== 1) continue;
            const s = splitIndex(left[0].label);
            if (s.index !== index) continue;
            left[0].label = s.core;
            changed.push(left[0]);
        }
        return changed;
    }

    // The largest index of the 1, 2, 3 series under n (0 if none): a new
    // link takes the next one.
    function maxIndex(n) {
        let max = 0;
        walk(n, (k) => {
            if (isIdNode(k)) return;
            const i = getIndex(k);
            if (i && isPlain(i.index)) max = Math.max(max, i.index);
        });
        return max;
    }

    // The most zeros in an index of the 0, 00, 000 series under n (0 if none).
    function maxZeros(n) {
        let max = 0;
        walk(n, (k) => {
            if (isIdNode(k)) return;
            const i = getIndex(k);
            if (i && isZero(i.index)) max = Math.max(max, zeroCount(i.index));
        });
        return max;
    }

    const SEVERAL_INDEXES = /^\*[^-]*-(\d+(?:-\d+)+)$/;

    // What to mark in the tree t when it is drawn, found in one walk:
    // malformed: the malformed indexes ("001"), as written, and "2-3" for a
    // trace with two, *T*-2-3 (what it is linked to is not lone);
    // lone: the nodes with an index that is nowhere else in the tree, and
    // where they have it: a Map from node to { label, text }. Besides 1, 2, 3
    // and 0, 00, 000, IPCHG's letters o, oo, ooo count here (IP-MAT-o with
    // IPX-MAT=o); everywhere else they are a part of the label.
    function indexProblems(t) {
        const malformed = [];
        const seen = new Map(); // index as written -> its only place, or null
        const note = (index, node, where) => {
            if (index[0] !== "o" && isMalformed(indexValue(index))) malformed.push(index);
            else seen.set(index, seen.has(index) ? null : { node, where });
        };
        walk(t, (k) => {
            if (isIdNode(k)) return;
            const last = k.label[k.label.length - 1];
            if (last >= "0" && last <= "9") {
                const m = LABEL_INDEX.exec(k.label);
                if (m) note(m[3], k, "label");
            } else if (last === "o") {
                const m = LETTER_INDEX.exec(k.label);
                if (m) note(m[1], k, "label");
            }
            if (isLeaf(k) && k.text[0] === "*") {
                const m = TEXT_INDEX.exec(k.text);
                if (m) note(m[2], k, "text");
                const several = SEVERAL_INDEXES.exec(k.text);
                if (several) {
                    malformed.push(several[1]);
                    several[1].split("-").forEach((i) => seen.set(i, null));
                }
            }
        });
        const lone = new Map();
        for (const place of seen.values()) {
            if (place) lone.set(place.node, Object.assign(lone.get(place.node) || {}, { [place.where]: true }));
        }
        return { malformed, lone };
    }

    // Is a node with this label punctuation? The labels that the corpus's
    // reading settings name (setPunctuation), PUNC, and labels without a
    // letter or digit, such as "." and ",", but not $, the possessive of the
    // Penn corpora ('s). LB is a line break.
    let punctuationLabels = new Set();
    const setPunctuation = (labels) => (punctuationLabels = new Set(labels));
    const isPunctuation = (n) => isLeaf(n) && n.label !== "LB" &&
        (n.label === "PUNC" || punctuationLabels.has(n.label) || (n.label !== "$" && !/[\p{L}\p{N}]/u.test(n.label)));

    // The punctuation in the tree t that is attached lower than it could be:
    // at the edge of a phrase (several marks in a row count together) that is
    // not the top one. With anything between it and the edge, even an empty
    // category, it is not. Left alone: META, where the mark may belong to a
    // speaker's name, and phrases with nothing but punctuation.
    function lowPunctuation(t) {
        const low = new Set();
        const look = (n, top) => {
            const kids = n.children;
            if (!top && baseCat(n.label) !== "META") {
                let i = 0;
                while (i < kids.length && isPunctuation(kids[i])) i++;
                if (i < kids.length) {
                    let j = kids.length - 1;
                    while (isPunctuation(kids[j])) j--;
                    for (let k = 0; k < i; k++) low.add(kids[k]);
                    for (let k = j + 1; k < kids.length; k++) low.add(kids[k]);
                }
            }
            for (const c of kids) if (!isLeaf(c)) look(c, false);
        };
        for (const c of t.children) if (!isLeaf(c)) look(c, true);
        return low;
    }

    // Move the sisters a..b (in order) as high as they go in their tree
    // without passing a word or any other node: out of each phrase they are
    // at the edge of, but never out of the top one. Returns why not, or null
    // after moving. `inMeta`: not out of a META phrase, as the format check has it.
    function pushHigh(a, b, inMeta) {
        const inTree = (p) => !p.isToken && !p.parent.isToken;
        let p = a.parent;
        if (!inTree(p)) return "This is as high as it goes in this tree.";
        const first = p.children[0] === a;
        const last = p.children[p.children.length - 1] === b;
        if (first && last) {
            return a === b ? "Cannot move an only daughter; move its mother instead."
                : "Cannot move all the daughters; move their mother instead.";
        }
        if (!first && !last) return "Only a first or last daughter can be moved out.";
        const span = p.children.slice(p.children.indexOf(a), p.children.indexOf(b) + 1);
        // the highest phrase that they are at the edge of
        let out = p;
        while (inTree(out.parent)) {
            const sisters = out.parent.children;
            if (inMeta && baseCat(out.parent.label) === "META") break;
            if (sisters[first ? 0 : sisters.length - 1] !== out) break;
            out = out.parent;
        }
        span.forEach(detach);
        for (const n of first ? span : span.reverse()) {
            if (first) insertBefore(out, n);
            else insertAfter(out, n);
        }
        return null;
    }

    // Move a mark that lowPunctuation finds as high as it goes by that rule,
    // together with the marks between it and the edge of its phrase.
    function raisePunctuation(n) {
        for (let moved = true; moved && lowPunctuation(tokenOf(n)).has(n);) {
            const kids = n.parent.children;
            const k = kids.indexOf(n);
            const last = kids.slice(k).every(isPunctuation);
            moved = pushHigh(last ? n : kids[0], last ? kids[kids.length - 1] : n, true) === null;
        }
    }

    // Move the indices under n (a node being merged into the tree `into`)
    // clear of those of `into`, each series on its own: 1, 2, 3 go up by
    // into's largest; 0, 00, 000 get as many more zeros as into's longest
    // has (into with 0, 00: 0 -> 000, 00 -> 0000). Malformed ones stay.
    function shiftIndices(n, into) {
        const plain = maxIndex(into);
        const zeros = maxZeros(into);
        const moved = (v) => (isPlain(v) ? v + plain : isZero(v) ? zeroValue(zeroCount(v) + zeros) : v);
        walk(n, (k) => {
            if (isIdNode(k)) return;
            const s = splitIndex(k.label);
            if (s.index !== null) k.label = withIndex(s.core, s.sep, moved(s.index));
            if (isLeaf(k)) {
                const m = TEXT_INDEX.exec(k.text);
                if (m) k.text = m[1] + "-" + indexText(moved(indexValue(m[2])));
            }
        });
    }

    // ------------------------------------------------------------------
    // order

    function path(n) {
        const p = [];
        while (n.parent) {
            p.unshift(n.parent.children.indexOf(n));
            n = n.parent;
        }
        return p;
    }

    // Does a come before b in the document?  (tokenIndex: token -> number)
    function precedes(a, b, tokenIndex) {
        const pa = [tokenIndex(tokenOf(a))].concat(path(a));
        const pb = [tokenIndex(tokenOf(b))].concat(path(b));
        for (let i = 0; i < Math.min(pa.length, pb.length); i++) {
            if (pa[i] !== pb[i]) return pa[i] < pb[i];
        }
        return pa.length < pb.length;
    }

    // ------------------------------------------------------------------
    // structure editing primitives (no checks; callers check)

    function detach(n) {
        const p = n.parent;
        p.children.splice(p.children.indexOf(n), 1);
        n.parent = null;
        return p;
    }

    function insertAt(parent, i, n) {
        parent.children.splice(i, 0, n);
        n.parent = parent;
    }

    function insertBefore(ref, n) {
        insertAt(ref.parent, ref.parent.children.indexOf(ref), n);
    }

    function insertAfter(ref, n) {
        insertAt(ref.parent, ref.parent.children.indexOf(ref) + 1, n);
    }

    // Append as last daughter, but keep a token's ID node last.
    function appendChild(parent, n) {
        let i = parent.children.length;
        while (i > 0 && isIdNode(parent.children[i - 1])) i--;
        insertAt(parent, i, n);
    }

    // Wrap the sisters a..b (inclusive, in order) in a new node.
    function wrap(a, b, label) {
        const p = a.parent;
        const i = p.children.indexOf(a);
        const j = p.children.indexOf(b);
        const kids = p.children.splice(i, j - i + 1);
        const w = node(label, kids);
        insertAt(p, i, w);
        return w;
    }

    // Replace n by its daughters.
    function unwrap(n) {
        const p = n.parent;
        const i = p.children.indexOf(n);
        p.children.splice(i, 1, ...n.children);
        n.children.forEach((c) => (c.parent = p));
        return n.children;
    }

    // ------------------------------------------------------------------
    // serialization (the server re-indents)

    function toBrackets(n) {
        if (isLeaf(n)) return "(" + n.label + " " + n.text + ")";
        const inner = n.children.map(toBrackets).join(" ");
        return n.isToken || n.label === "" ? "( " + inner + ")" : "(" + n.label + " " + inner + ")";
    }

    return {
        node, token, fromJSON, tokensFromJSON, clone, restoreInto,
        isLeaf, isIdNode, isEmptyLeaf, isTextLeaf, tokenOf, contentChildren,
        isAncestor, walk, leaves, words, splitLemma, joinLemma, setLemmaSep,
        splitIndex, coreLabel, baseCat, dashTags, withIndex,
        getIndex, removeIndex, setIndex, linkTo, dropLoneIndices, maxIndex, maxZeros, shiftIndices, indexProblems,
        setPunctuation, lowPunctuation, pushHigh, raisePunctuation,
        indexValue, indexText,
        precedes, detach, insertAt, insertBefore, insertAfter, appendChild,
        wrap, unwrap, toBrackets,
    };
})();
