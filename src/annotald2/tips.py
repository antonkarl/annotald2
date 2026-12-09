"""Corpus tips: how a reference corpus analyses what is selected.

Experimental, and not available yet: tips wait for a way to search the
indexes Treebank Studio already has. A Tipper takes any source with the
search() and places() calls described there.

With words selected (one node, or a span of sisters), ask Treebank
Studio's index of the tips corpus for
`.* spansstring 'the words'`, keep the lowest matching node of each
occurrence (a node above it with the same words plus only empty categories
matches too), and group those nodes into analyses, the most common first,
with examples. docs/corpus-tips.md has the design and the plan beyond this.

The analysis of a node is its structure to depth 3: the labels below it,
without words, empty categories, indices or -SPE; its own label as a
category (PP, NP, IP-MAT, CP-REL: the function tag comes from the context).
Analyses that differ only in case (N-A, N-D) are grouped, with the cased
versions listed under them.
"""

from __future__ import annotations

import collections
import glob
import json
import os
import re
import sys
import threading
import time
import tomllib
from pathlib import Path

from .files import file_order
from .psd import Tree, format_tree, is_word_leaf, parse

INDEX = re.compile(r"(?<=[^-=])[-=]\d+$")  # NP-1, NP-OB1-1, IP-MAT=2
DEPTH = 3
MAX_GROUPED = 3000  # results looked at for the analyses (counted all the same)
EXAMPLES = 3  # shown per analysis
EXAMPLES_KEPT = 4  # collected, so that the selected tree can go last


class TipsError(RuntimeError):
    pass


# --- Treebank Studio's list of corpora (read without starting anything) ---

def tbs_data_dir() -> Path:
    """Where Treebank Studio keeps its indexes and list of corpora (the same
    rule as its local.data_dir)."""
    if os.environ.get("TBS_HOME"):
        return Path(os.environ["TBS_HOME"])
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "TreebankStudio"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "TreebankStudio"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "treebankstudio"


def corpus_files(config: Path) -> list[Path]:
    """The files of a corpus, from its manifest: [corpus] files (a glob
    relative to the manifest) minus [corpus] exclude."""
    c = tomllib.loads(config.read_text(encoding="utf-8")).get("corpus", {})

    def matches(pattern: str) -> set[Path]:
        if not Path(pattern).is_absolute():
            pattern = str(config.parent / pattern)
        return {Path(p).resolve() for p in glob.glob(pattern)}

    found = matches(c.get("files", "*.psd"))
    for ex in c.get("exclude", []):
        found -= matches(ex)
    return sorted(found, key=file_order)


def registered_corpora() -> dict[str, list[Path]]:
    """{corpus id: its files} for every corpus in Treebank Studio's list
    whose manifest can be read."""
    reg_path = tbs_data_dir() / "corpora.json"
    try:
        reg = json.loads(reg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    out = {}
    for cid, entry in reg.items():
        try:
            out[cid] = corpus_files(Path(entry["config"]))
        except (OSError, KeyError, ValueError, TypeError):
            continue
    return out


def annotald_path(tree, path: list[int], id_label: str = "ID") -> list[int] | None:
    """A path from Treebank Studio's /places (child numbers from the tree's
    top as the index reads it: the outermost bracket without its ID node,
    or the one constituent left in it) as Annotald's path from the
    outermost bracket. None if it leads nowhere."""
    kids = [k for k, c in enumerate(tree.children) if c.label != id_label]
    if len(kids) == 1:
        out = [kids[0]] + list(path)
    elif path:
        if not 0 <= path[0] < len(kids):
            return None
        out = [kids[path[0]]] + list(path[1:])
    else:
        out = []
    node = tree
    for k in out:
        if node.children is None or not 0 <= k < len(node.children):
            return None
        node = node.children[k]
    return out


# --- analyses --------------------------------------------------------------

def label(t: Tree) -> str:
    """The label without its index and without -SPE (direct speech, which
    depends on the context, not on the string)."""
    return re.sub(r"-SPE(?=-|$)", "", INDEX.sub("", t.label))


def category(t: Tree) -> str:
    """The top node's category: IP-MAT, CP-REL ... keep their type; other
    labels lose their function tags (PP-LOC, NP-SBJ: the context's)."""
    parts = label(t).split("-")
    return "-".join(parts[:2]) if parts[0] in ("IP", "CP") and len(parts) > 1 else parts[0]


def _punct(t: Tree) -> bool:
    return t.is_leaf and not re.search(r"[A-Za-z]", t.label)


def shape(t: Tree, depth: int = DEPTH, top: bool = True, case: bool = True,
          function_tags: bool = False) -> str:
    """The node's analysis to `depth`. case=False: parts of speech without
    their case (N-A, N-D: N), which the context decides. The top node is
    reduced to its category unless function_tags (the tips keep ADVP-LOC
    apart from ADVP; the variation report does not)."""
    kids = [c for c in t.children if not (c.is_leaf and not is_word_leaf(c) and not _punct(c))]
    name = (label(t) if function_tags else category(t)) if top else label(t)
    if t.is_leaf and not case:
        name = re.sub(r"-[NADG]$", "", name)
    if t.is_leaf or depth == 0 or not kids:
        return name
    return "(" + name + " " + " ".join(shape(c, depth - 1, False, case) for c in kids) + ")"


def word_of(text: str, lemmas: bool) -> str:
    """A leaf's word: without its lemma (word-lemma) if the corpus has
    lemmas."""
    if lemmas:
        i = text.rfind("-")
        if i > 0 and i < len(text) - 1:
            return text[:i]
    return text


def sentence(tree: Tree, lemmas: bool):
    """The tree's words (split words as written) and, for every node, the
    (first, last) word numbers it covers, or None; nothing under a CODE
    node or a punctuation phrase is text."""
    words: list[str] = []
    span: dict[int, tuple[int, int] | None] = {}

    def walk(t: Tree, skip: bool):
        skip = skip or t.label.startswith("CODE") or (
            t is not tree and not t.is_leaf and not re.search(r"[A-Za-z]", t.label))
        if t.is_leaf:
            if not skip and is_word_leaf(t):
                words.append(word_of(t.text, lemmas))
                span[id(t)] = (len(words) - 1, len(words) - 1)
            else:
                span[id(t)] = None
            return
        lo = hi = None
        for c in t.children:
            walk(c, skip)
            s = span[id(c)]
            if s:
                lo = s[0] if lo is None else lo
                hi = s[1]
        span[id(t)] = (lo, hi) if lo is not None else None

    walk(tree, False)
    return words, span


def has_lemmas(trees: list[Tree]) -> bool:
    """Whether a file writes its words word-lemma (IcePaHC): most word
    leaves have a '-' inside."""
    n = with_dash = 0
    for t in trees:
        stack = [t]
        while stack and n < 2000:
            k = stack.pop()
            if k.is_leaf:
                if is_word_leaf(k):
                    n += 1
                    i = k.text.rfind("-")
                    with_dash += 0 < i < len(k.text) - 1
            else:
                stack.extend(k.children)
        if n >= 2000:
            break
    return n > 0 and with_dash / n > 0.8


# --- the selection's words as a query ---------------------------------------

SPLIT_END, SPLIT_START = "$@>", "$@<"
FEW = 5  # fewer exact occurrences than this: try an open slot too
CASES = {"N": "nominative", "A": "accusative", "D": "dative", "G": "genitive"}


def join_split_tokens(toks: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """(word, tag) pairs with words split by the annotation rejoined, as
    Treebank Studio matches them (mál$ $inu -> málinu, word@ @word, word>
    <word); a rejoined word keeps the tag of its first part."""
    out: list[tuple[str, str]] = []
    for w, t in toks:
        if out and out[-1][0] and out[-1][0][-1] in SPLIT_END and w and w[0] in SPLIT_START:
            out[-1] = (out[-1][0][:-1] + w[1:], out[-1][1])
        else:
            out.append((w, t))
    strip = SPLIT_END + SPLIT_START
    return [(w.strip(strip), t) for w, t in out if w.strip(strip)]


def join_split(words: list[str]) -> list[str]:
    return [w for w, _ in join_split_tokens([(w, "") for w in words])]


def string_query(words: list[str], slots=()) -> str:
    """`.* spansstring '...'`: single quotes ignore case; every word is a
    pattern for one word, so characters with a meaning in a pattern match
    any character here. Words at `slots` are open: '.*', exactly one word."""
    safe = [".*" if i in slots else re.sub(r"[.*+?()\[\]{}|\\^$']", ".", w) for i, w in enumerate(words)]
    return ".* spansstring '" + " ".join(safe) + "'"


def tag_pattern(tag: str, any_case: bool) -> str:
    """A label pattern for a word's tag: as it is, or with its case optional
    (N-A -> N(-[NADG])?, which also finds an untagged case: ADJR)."""
    def esc(x: str) -> str:  # only what means something in a pattern ('-' does not)
        return re.sub(r"([.^$*+?{}\[\]|()\\])", r"\\\1", x)
    if not any_case:
        return esc(tag)
    return esc(re.sub(r"-[NADG]$", "", tag)) + "(-[NADG])?"


def tag_query(tags: list[str], any_case: bool = False, extra: int = 0) -> str:
    """Nodes over these tags, in this order and next to each other, with
    exactly as many words (or `extra` more, e.g. a modifier):

        .* doms [1]N-A
        .* doms [2]ADJR
        .* domswords 2
        [1]N-A iprec [2]ADJR
    """
    pats = [f"[{i + 1}]{tag_pattern(t, any_case)}" for i, t in enumerate(tags)]
    lines = [f".* doms {p}" for p in pats] + [f".* domswords {len(tags) + extra}"]
    lines += [f"{a} iprec {b}" for a, b in zip(pats, pats[1:])]
    return "\n".join(lines)


def daughters_query(labels: list[str], any_case: bool = False) -> str:
    """Nodes with exactly these daughters, in this order (punctuation and
    CODE do not count, as in CorpusSearch), for the label of a new XP:

        .* idoms [1]NP-SBJ
        .* idoms [2]VBDI
        .* idoms [3]NP-OB1
        .* idomstotal 3
        [1]NP-SBJ isprec [2]VBDI
        [2]VBDI isprec [3]NP-OB1
    """
    pats = [f"[{i + 1}]{tag_pattern(INDEX.sub('', t), any_case)}" for i, t in enumerate(labels)]
    lines = [f".* idoms {p}" for p in pats] + [f".* idomstotal {len(labels)}"]
    lines += [f"{a} isprec {b}" for a, b in zip(pats, pats[1:])]
    return "\n".join(lines)


def selection_tokens(leaves: list[tuple[str, str]], lemmas: bool) -> list[tuple[str, str]]:
    """(word, tag) of the selected leaves ([label, text] pairs from the
    browser): word leaves only (no punctuation, empty categories, CODE or
    IDs), lemmas taken off, split words rejoined."""
    toks = []
    for lab, text in leaves:
        if is_word_leaf(Tree(lab, [], text)):
            toks.append((word_of(text, lemmas), lab))
    return join_split_tokens(toks)


def selection_words(leaves: list[tuple[str, str]], lemmas: bool) -> list[str]:
    return [w for w, _ in selection_tokens(leaves, lemmas)]


def case_of(tag: str) -> str | None:
    m = re.search(r"-([NADG])$", tag)
    return m.group(1) if m else None


def node_tokens(t: Tree, lemmas: bool) -> list[tuple[str, str]]:
    """(word, tag) of a subtree's words, split words rejoined."""
    words, span = sentence(t, lemmas)
    leaves = []

    def walk(n):
        if n.is_leaf:
            if span.get(id(n)):
                leaves.append(n.label)
        else:
            for c in n.children:
                walk(c)
    walk(t)
    return join_split_tokens(list(zip(words, leaves)))


def without_lemmas(t: Tree, lemmas: bool) -> Tree:
    """A copy of a subtree with its words' lemmas taken off."""
    if t.is_leaf:
        return Tree(t.label, [], word_of(t.text, lemmas) if is_word_leaf(t) else t.text)
    return Tree(t.label, [without_lemmas(c, lemmas) for c in t.children])


def display(t: Tree, lemmas: bool) -> str:
    """A subtree on one line, words without their lemmas."""
    if t.is_leaf:
        return f"({t.label} {word_of(t.text, lemmas) if is_word_leaf(t) else t.text})"
    return "(" + t.label + " " + " ".join(display(c, lemmas) for c in t.children) + ")"


# --- looking up --------------------------------------------------------------

def mark_same(result: dict, where: dict | None) -> dict:
    """A copy of a corpus's result (the cached one stays as it is) with the
    examples from the selected tree marked ("same") and put last, and each
    analysis whose only occurrence is that tree marked ("onlySame")."""
    if "levels" not in result:
        return result
    file, tree = (where or {}).get("file"), (where or {}).get("tree")

    def is_same(ex):
        return file is not None and ex["file"] == file and ex["tree"] == tree

    levels = []
    for lv in result["levels"]:
        analyses = []
        for a in lv["analyses"]:
            exs = [dict(ex, same=is_same(ex)) for ex in a["examples"]]
            exs.sort(key=lambda ex: ex["same"])  # the selected tree last
            analyses.append(dict(a, examples=exs[:EXAMPLES] if not exs[-1]["same"] or len(exs) <= EXAMPLES
                                 else exs[:EXAMPLES - 1] + exs[-1:],
                                 onlySame=a["count"] == 1 and bool(exs) and exs[0]["same"]))
        levels.append(dict(lv, analyses=analyses, onlySame=lv["occurrences"] == 1 and
                           bool(analyses) and analyses[0]["onlySame"]))
    out = dict(result, levels=levels)
    out["analyses"] = levels[0]["analyses"]
    return out


class Tipper:
    """Looks up tips in the indexes of the tips corpora. `source` answers
    search(corpus, query, freshness) -> (places, status) and
    places(status["id"], "label,penn", count) -> rows with each matched
    node's label and subtree, so no corpus file is read; it raises
    TipsError when it cannot."""

    def __init__(self, source, corpora: list[str], lemmas: bool):
        self.source = source
        self.corpora = corpora
        self.lemmas = lemmas  # the file being annotated writes word-lemma
        self.corpus_lemmas: dict[str, bool] = {}
        self.files: dict[str, dict[str, Path]] = {}  # corpus -> file name -> path (for context)
        self.trees: dict[Path, tuple[float, list[Tree], bool]] = {}
        self.cache: dict[tuple, tuple[float, dict]] = {}
        self.lock = threading.Lock()

    # --- an example in its tree ------------------------------------------

    def _file(self, cid: str, name: str) -> Path | None:
        if cid not in self.files:
            self.files[cid] = {p.name: p for p in registered_corpora().get(cid, [])}
        return self.files[cid].get(name)

    def _trees(self, path: Path) -> tuple[list[Tree], bool]:
        mtime = path.stat().st_mtime
        hit = self.trees.get(path)
        if hit and hit[0] == mtime:
            return hit[1], hit[2]
        trees = parse(path.read_text(encoding="utf-8"))
        lem = has_lemmas(trees)
        with self.lock:
            self.trees[path] = (mtime, trees, lem)
        return trees, lem

    def context(self, cid: str, fname: str, pos: int, tbs_path: list[int]) -> dict:
        """An example's whole tree (read from the corpus file), laid out as
        in the files, with where the matched node starts and ends in that
        text, and the sentence with the matched words marked."""
        if cid not in self.corpora:
            return {"error": f"no tips corpus {cid}"}
        path = self._file(cid, fname)
        if path is None:
            return {"error": f"{fname} is not in {cid}"}
        trees, lem = self._trees(path)
        if not 0 < pos <= len(trees):
            return {"error": f"{fname} has no tree {pos}"}
        tree = trees[pos - 1]
        ap = annotald_path(tree, tbs_path)
        if ap is None:
            return {"error": "the tree has changed since it was indexed"}
        node = tree
        for k in ap:
            node = node.children[k]
        words, span = sentence(tree, lem)
        s = span.get(id(node))
        # mark the node with a character that cannot occur, format, find it
        bare = without_lemmas(tree, lem)
        target = bare
        for k in ap:
            target = target.children[k]
        text = format_tree(bare)
        target.label = "\x01" + target.label
        # the marker shifts only what lies inside the node, so the node starts
        # at the same place in both layouts
        start = format_tree(bare).index("(\x01")
        depth, end = 0, start
        for i in range(start, len(text)):
            if text[i] == "(":
                depth += 1
            elif text[i] == ")":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        return {"file": fname, "tree": pos, "text": text, "start": start, "end": end,
                "before": " ".join(join_split(words[:s[0]])) if s else "",
                "match": " ".join(join_split(words[s[0]:s[1] + 1])) if s else "",
                "after": " ".join(join_split(words[s[1] + 1:])) if s else " ".join(join_split(words))}

    def lookup(self, leaves: list[tuple[str, str]], where: dict | None = None,
               node: dict | None = None) -> dict:
        """`where`: the selected tree, {"file": name, "tree": position}, so
        that examples from that very tree can be told apart ("this tree").
        `node`: one selected phrase, {"label", "daughters": [labels]}: its
        daughters are looked up too, for the label of a new XP first."""
        toks = selection_tokens(leaves, self.lemmas)
        daughters = [str(d) for d in (node or {}).get("daughters") or []]
        if not toks and not daughters:
            return {"words": [], "results": [], "note": "no words selected"}
        is_xp = str((node or {}).get("label", "")).split("-")[0] == "XP"
        results = [self._corpus(cid, toks, daughters, is_xp) for cid in self.corpora]
        return {"words": [w for w, _ in toks], "query": string_query([w for w, _ in toks]),
                "results": [mark_same(r, where) for r in results]}

    def _daughter_levels(self, cid: str, toks, daughters: list[str]) -> list[dict]:
        """The labels of nodes with these daughters: as they are, then with
        the daughters' case optional, if that finds more."""
        out = []
        for any_case, desc in ((False, "same daughters: " + " ".join(daughters)),
                               (True, "same daughters, any case")):
            lvl = self._query_level(cid, toks, daughters_query(daughters, any_case), desc, "daughters")
            if lvl["occurrences"] > (out[-1]["occurrences"] if out else 0):
                out.append(lvl)
        return out

    def _corpus(self, cid: str, toks: list[tuple[str, str]], daughters: list[str] | None = None,
                is_xp: bool = False) -> dict:
        t0 = time.monotonic()
        try:
            d_levels = (self._daughter_levels(cid, toks, daughters)
                        if daughters and len(daughters) <= 8 else [])
            if not toks:
                levels = d_levels or [self._empty(daughters)]
                return {"corpus": cid, "levels": levels, "seconds": round(time.monotonic() - t0, 2),
                        "occurrences": levels[0]["occurrences"], "analyses": levels[0]["analyses"]}
            levels = [self._level(cid, toks, ())]
            if levels[0]["occurrences"] < FEW and len(toks) >= 2:
                # an open slot at an edge, keeping the selected word's case
                for slot in (len(toks) - 1, 0):
                    lvl = self._level(cid, toks, (slot,))
                    if lvl["occurrences"] > levels[0]["occurrences"]:  # it adds something
                        levels.append(lvl)
                        break
                # the words' tags instead of the words, from the most specific:
                # the tags as they are, any case, one more word; a level is
                # shown when it finds more than the one before it
                if len(toks) <= 6:
                    tags = [t for _, t in toks]
                    shown = max(lv["occurrences"] for lv in levels)
                    for any_case, extra, desc in (
                            (False, 0, "same tags: " + " ".join(tags)),
                            (True, 0, "same tags, any case"),
                            (True, 1, "same tags, any case, one more word")):
                        lvl = self._query_level(cid, toks, tag_query(tags, any_case, extra), desc, "tags")
                        if lvl["occurrences"] > shown:
                            levels.append(lvl)
                            shown = lvl["occurrences"]
        except TipsError as e:
            return {"corpus": cid, "error": str(e)}
        # a new XP: what nodes with its daughters are called comes first;
        # otherwise the daughters help where the words found little
        if is_xp:
            levels = d_levels + levels
        elif sum(lv["occurrences"] for lv in levels) < FEW:
            levels = levels + d_levels
        first = levels[0]
        return {"corpus": cid, "levels": levels, "seconds": round(time.monotonic() - t0, 2),
                # for the status line and older pages: the exact level
                "occurrences": first["occurrences"], "analyses": first["analyses"]}

    @staticmethod
    def _empty(daughters) -> dict:
        return {"occurrences": 0, "analyses": [], "labels": [], "tags": [], "total": 0, "looked": 0,
                "description": "same daughters: " + " ".join(daughters or []), "level": "daughters"}

    def _query_level(self, cid: str, toks, query: str, description: str, kind: str) -> dict:
        """A level from any query whose first node is the matched phrase."""
        key = (cid, query, ())
        with self.lock:
            hit = self.cache.get(key)
        if hit and time.monotonic() - hit[0] < 120:
            return hit[1]
        places, status = self.source.search(cid, query, freshness="any")
        rows = self.source.places(status["id"], "label,penn", count=MAX_GROUPED) if places else []
        if cid not in self.corpus_lemmas and rows:
            self.corpus_lemmas[cid] = has_lemmas([parse(r["penn"])[0] for r in rows[:300]])
        out = self._group(rows, toks, {}, self.corpus_lemmas.get(cid, False))
        out.update(description=description, level=kind, query=query, total=len(places), looked=len(rows),
                   indexAsOf=(status.get("index") or {}).get("index_as_of"))
        with self.lock:
            self.cache[key] = (time.monotonic(), out)
        return out

    def _level(self, cid: str, toks: list[tuple[str, str]], slots: tuple) -> dict:
        words = [w for w, _ in toks]
        query = string_query(words, slots)
        want = {i: toks[i][1] for i in slots}  # the tags the open words must agree with
        key = (cid, query, tuple(sorted(want.items())))
        with self.lock:
            hit = self.cache.get(key)
        if hit and time.monotonic() - hit[0] < 120:
            return hit[1]
        places, status = self.source.search(cid, query, freshness="any")
        rows = self.source.places(status["id"], "label,penn", count=MAX_GROUPED) if places else []
        if cid not in self.corpus_lemmas and rows:
            self.corpus_lemmas[cid] = has_lemmas([parse(r["penn"])[0] for r in rows[:300]])
        lem = self.corpus_lemmas.get(cid, False)
        out = self._group(rows, toks, want, lem)
        if slots:
            parts = []
            for i, (w, t) in enumerate(toks):
                c = case_of(t)
                parts.append((f"[a {CASES[c]} word]" if c else f"[a word tagged {t}]") if i in slots else w)
            out["description"] = " ".join(parts)
            out["level"] = "slot"
        else:
            out["description"] = " ".join(words)
            out["level"] = "exact"
        out["total"] = len(places)
        out["looked"] = len(rows)
        out["indexAsOf"] = (status.get("index") or {}).get("index_as_of")
        with self.lock:
            self.cache[key] = (time.monotonic(), out)
        return out

    def _group(self, rows: list[dict], toks, want: dict, lem: bool) -> dict:
        """Each occurrence anchored at its lowest phrase (a node above it with
        the same words plus only empty categories matches too), or at the
        word itself where no phrase covers just it. Counted three ways: the
        word's tag (one word), the anchor's label with its function tag, and
        its structure."""
        by_tree: dict[tuple[str, int], list[tuple[list[int], Tree, str]]] = collections.defaultdict(list)
        for r in rows:
            try:
                node = parse(r["penn"])[0]
            except Exception:
                continue
            by_tree[(r["file"], int(r["position"]))].append((list(r.get("path") or []), node, r.get("label", "")))
        tags: collections.Counter = collections.Counter()
        labels: collections.Counter = collections.Counter()
        groups: dict[str, dict] = {}
        occurrences = 0

        def below(a, b):  # is path b inside (or at) a?
            return len(b) >= len(a) and b[:len(a)] == a

        for (fname, pos), found in by_tree.items():
            words_ = [x for x in found if x[1].is_leaf]
            phrases = [x for x in found if not x[1].is_leaf]
            anchors = []
            for w in words_:
                over = [p for p in phrases if below(p[0], w[0])]
                anchors.append((max(over, key=lambda p: len(p[0])) if over else None, w))
            covered = {id(a[0]) for a in anchors if a[0] is not None}
            for p in phrases:  # phrases with no word node of their own (split words, several words)
                if id(p) in covered or any(below(p[0], q[0]) and q is not p for q in phrases):
                    continue
                anchors.append((p, None))
            for phrase, word in anchors:
                node = phrase[1] if phrase else word[1]
                if want:
                    nt = node_tokens(node, lem)
                    if len(nt) != len(toks) or not all(
                            (case_of(nt[i][1]) == case_of(t) if case_of(t) else
                             nt[i][1].split("-")[0] == t.split("-")[0]) for i, t in want.items()):
                        continue
                occurrences += 1
                if word is not None:
                    tags[word[1].label] += 1
                if phrase is None:
                    labels["(no phrase of its own)"] += 1
                    continue
                labels[label(phrase[1])] += 1
                # the top label with its function tag: ADVP-LOC is the point for þar
                plain, cased = shape(node, case=False, function_tags=True), shape(node, function_tags=True)
                g = groups.setdefault(plain, {"shape": plain, "count": 0, "cased": collections.Counter(),
                                              "examples": []})
                g["count"] += 1
                g["cased"][cased] += 1
                if len(g["examples"]) < EXAMPLES_KEPT:
                    g["examples"].append({"file": fname, "tree": pos, "penn": display(node, lem),
                                          "path": phrase[0] if phrase else word[0],  # for its context
                                          # laid out as in the files (CorpusSearch layout)
                                          "pretty": format_tree(without_lemmas(node, lem)),
                                          "words": " ".join(w for w, _ in node_tokens(node, lem))})
        analyses = sorted(groups.values(), key=lambda g: -g["count"])
        for g in analyses:
            g["cased"] = [[c, n] for c, n in g["cased"].most_common()] if len(g["cased"]) > 1 else []
        return {"occurrences": occurrences, "analyses": analyses,
                "labels": [[k, n] for k, n in labels.most_common()],
                "tags": [[k, n] for k, n in tags.most_common()] if len(toks) == 1 else []}
