"""Build a search index for a corpus.

The index is a single DuckDB file with one row per node (not one row per
*pair* of nodes, as in the 2015 engine). Structural relations are computed at
query time from a few numbers per node:

    pre       pre-order number of the node within its tree (root = 0)
    last      pre-order number of the last node in its subtree
              (b is dominated by a  <=>  a.pre < b.pre <= a.last)
    parent    pre of the parent (-1 for the root)
    rank      position among the parent's children
    nchildren number of children (terminals included)
    leaf_start, leaf_end
              first and last terminal under the node, counting every
              terminal (words, traces, empty categories) from 0
    cleaf_before, cleaf_count
              positions in the tree with ignored nodes (punctuation, CODE)
              removed, as CorpusSearch sees it: how many come before the
              node and how many it spans (for iprecedes). A position is a
              terminal not under an ignored label, or a node with nothing
              left under it after the removal (e.g. (P (CODE {a}))): it is
              still there, empty, and takes one position
    wbefore, wcount
              words (as in the text column: no punctuation, CODE, traces or
              empty categories; the parts of a split word counted apart)
              before the node and under it, for the string relations
    wpos      for a node whose first child is a word: that word's position
              (counted as for wbefore); NULL otherwise

The table ``tokens`` has the words of the text column (split words
rejoined: ``mál$ $inu`` is one, ``málinu``), one row each: tree, position
in the tree's text (tpos), the token (token_id; ``textwords`` has the
strings), and the first and last of its parts (wfirst, wlast, counted as
for wbefore). domsstring and spansstring match on it.

For IcePaHC this is ~2M rows instead of ~53M pair rows.

What counts as a word (nodewords, treewords, text statistics, nodestring,
the text column): a terminal that is not an empty category (``*T*-1``,
``*pro*``, ``0``), not markup (``{...}``, ``<...>``) and not under a
punctuation or code label from the manifest. Words split by the annotation
(``mál$ $inu``) are rejoined into one. The 2015 definitions are stored
alongside (``*_legacy`` columns, ``texts_legacy``) for ``--legacy``: there a
word was anything not in a fixed list of punctuation strings (so ``?`` and
``!`` counted, and so did ``CODE`` contents), split words counted twice in
the text totals, and text statistics came from a separate sentence reader
that disagreed slightly with the indexed trees.
"""
from __future__ import annotations

import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

import duckdb
import pyarrow as pa

from . import psd
from .errors import index_value, malformed_index, whole_number
from .manifest import Manifest
from .metadata import MetadataSources

SCHEMA_VERSION = 10    # 7: idx_label_cs, idx_leaf_cs; 8: wbefore, wcount, wpos,
                       # tokens, textwords (string relations);
                       # 9: trees.position (place in the file, every tree
                       # counted); 10: idx_*_cs are index values (0 and 00
                       # apart; errors.index_value), malformed ones NULL

# --- What is a word ----------------------------------------------------------

def is_word_terminal(term: str, label: str, excluded_labels: frozenset) -> bool:
    """True if a terminal under a node labeled ``label`` is an orthographic word."""
    if label in excluded_labels or not term or term == "0":
        return False
    return term[0] not in "*{<"


def join_words(words, marker: str = "$") -> list[str]:
    """Rejoin words the annotation split (``mál$ $inu`` -> ``málinu``;
    IPCHG writes ``zu@ @m`` -> ``zum``, ``marker`` = ``@``)."""
    return " ".join(words).replace(f"{marker} {marker}", "").split()


# --- The 2015 definitions (for --legacy) ----------------------------------------

# The 2015 code's string literal '.,:;\'"–\-' ; membership is tested with
# `word not in PUNCT`, i.e. as a substring test. Kept exactly.
LEGACY_PUNCT = '.,:;\'"–\\-'
NON_WORD_START = ("0", "*", "{", "<")


def legacy_words(words: list[str]) -> list[str]:
    """Orthographic words as the 2015 engine counted them for nodes and trees:
    drop terminals starting with 0 * { <, drop punctuation from a fixed list
    (so '?' and '!' count as words: Q10), then rejoin split words."""
    kept = [w for w in words if w and w[0] not in NON_WORD_START]
    kept = [w for w in kept if w not in LEGACY_PUNCT]
    return join_words(kept)


def legacy_text(words: list[str]) -> str:
    return " ".join(legacy_words(words))


def token_spans(words: list[str], marker: str = "$") -> list[tuple[str, int, int]]:
    """The words of ``join_words`` with the parts each was made of:
    (word, first part, last part), counting the given words from 0. Two
    words are glued where str.replace in join_words removes the
    'marker space marker' between them (scanning left to right, as it
    does); a word that comes out empty is left out, as split() drops it."""
    s = " ".join(words)
    ends, pos = [], 0
    for w in words:
        pos += len(w)
        ends.append(pos)          # the space after word i is at ends[i]
        pos += 1
    glued = set()
    pair = f"{marker} {marker}"
    i = s.find(pair)
    while i != -1:
        glued.add(i + 1)
        i = s.find(pair, i + len(pair))
    out, start = [], 0
    for k in range(len(words)):
        if k + 1 < len(words) and ends[k] in glued:
            continue
        text = " ".join(words[start:k + 1]).replace(pair, "")
        if text:
            out.append((text, start, k))
        start = k + 1
    return out


def plain_words(words, mask, marker: str = "$") -> list[str]:
    """Words under the current definition; ``mask`` marks word terminals."""
    return join_words((w for w, m in zip(words, mask) if m), marker)


def plain_text(words, mask, marker: str = "$") -> str:
    return " ".join(plain_words(words, mask, marker))


def strip_index(label: str) -> tuple[str, int | None]:
    """``NP-SBJ-1`` -> (``NP-SBJ``, 1). Only a trailing ``-digits`` counts
    (errors.whole_number: not ``-¹``, nor a number too long for an index)."""
    if "-" in label:
        head, _, tail = label.rpartition("-")
        n = whole_number(tail)
        if n is not None:
            return head, n
    return label, None


LABEL_DEX = re.compile(r"[-=](\d+)$")


def cs_index(s: str) -> int | None:
    """CorpusSearch's index of a label (Node.getLabelDex): the digits after
    the last '-' or '=', as a value (errors.index_value). ``NP-SBJ-1`` -> 1,
    ``IP-MAT=4`` (gapping) -> 4, ``IP-0`` -> 0, ``IP-00`` -> -100;
    ``IP-001`` (malformed) -> None."""
    m = LABEL_DEX.search(s)
    return index_value(m.group(1)) if m else None


def bad_index(s: str) -> bool:
    """Does the label or word end in a malformed index ('-001', '=07')?"""
    m = LABEL_DEX.search(s)
    return m is not None and malformed_index(m.group(1))


def trace_index(word: str) -> int | None:
    """The index on a word, for the default dialect: only on an empty
    category (``*T*-1``, ``*ICH*-2``, ``*=1``), read as CorpusSearch reads
    a label. A word such as ``vii-7`` (an unsplit numeral and its lemma)
    has none."""
    return cs_index(word) if word.startswith("*") else None


# --- Index building -------------------------------------------------------------

class _Interner:
    def __init__(self):
        self.ids: dict[str, int] = {}

    def __call__(self, s: str) -> int:
        i = self.ids.get(s)
        if i is None:
            i = self.ids[s] = len(self.ids)
        return i

    def table(self, name: str) -> pa.Table:
        return pa.table({f"{name}_id": list(self.ids.values()), name: list(self.ids.keys())})


def _text_stats(tree_words: list[list[str]]) -> dict[str, str]:
    """Per-text statistics from the words of each tree."""
    counts = [len(w) for w in tree_words]
    allwords = [w for ws in tree_words for w in ws]
    total = len(allwords)
    n = len(tree_words)
    return {
        "texttrees": str(n),
        "totalwords": str(total),
        "meantreewords": str(round(total / n, 2)) if n else "",
        "mediantreewords": str(statistics.median(counts)) if counts else "",
        "meanwordletters": str(round(sum(map(len, allwords)) / total, 2)) if total else "",
        "lexicaldiversity": str(round(len(set(allwords)) / total, 2)) if total else "",
    }


class Checks:
    """Problems found while indexing (stored in the index, shown by tbs index/info)."""
    DESCRIPTIONS = {
        "malformed_tree": "trees left out because their brackets do not balance, or are too deep",
        "license_file_missing": "license_file in the corpus description names a file that is not there",
        "no_id": "trees without an ID node (cannot be cited or compared by ID)",
        "duplicate_id": "ID used by more than one tree",
        "nested_id": "ID node inside a tree, not at its top level (misplaced bracket?)",
        "several_constituents": "trees with several top-level constituents "
                                "(CorpusSearch's $ROOT search sees only the first)",
        "empty_node": "nodes with no children, e.g. '(, )'",
        "unlabeled_node": "unlabeled nodes inside a tree",
        "malformed_index": "indexes that are neither 1, 2, 3, ... nor 0, 00, 000, ... (e.g. -001); "
                           "read as no index",
        "skipped_trees": "trees left out because their root is a skip_root_labels label (e.g. CODE)",
        "info_missing": "texts without an info page",
        "table_missing": "texts without a row in a metadata table",
        "tree_table_missing": "trees whose key (e.g. letter) has no row in a metadata table",
        "tree_node_missing": "trees without the metadata node (e.g. METADATA in PCEEC)",
    }

    def __init__(self, limit=5):
        self.counts, self.examples, self.limit = {}, {}, limit

    def add(self, kind, example=None, n=1):
        self.counts[kind] = self.counts.get(kind, 0) + n
        if example is not None and len(self.examples.setdefault(kind, [])) < self.limit:
            self.examples[kind].append(example)

    def report(self) -> dict:
        return {k: {"count": n, "description": self.DESCRIPTIONS.get(k, k),
                    "examples": self.examples.get(k, [])} for k, n in self.counts.items()}


def build_index(manifest: Manifest, out: Path, progress=True, more_labels=(), places=None) -> dict:
    """``more_labels``: labels that the index should know although its trees
    may not have them: for an index of some of the trees of a text (check.py),
    the labels of all of them, since what a pattern means can depend on that
    (engine.Corpus.label_ids).

    ``places``: for an index of copies of other files, perhaps with only
    some of their trees (filesearch.py): {copy: (name, numbers)}, the name of
    the file it is a copy of, and for its n-th tree (from 1) the tree's
    (ordinal, position) in that file, or None if it has all the trees."""
    t0 = time.perf_counter()
    labels, words_i, lemmas_i, tokens_i = _Interner(), _Interner(), _Interner(), _Interner()
    excluded = frozenset(manifest.punctuation_labels) | frozenset(manifest.code_labels)
    ignored = frozenset(manifest.ignore_labels)
    N = {k: [] for k in ("tree_id", "pre", "last", "parent", "rank", "nchildren",
                         "depth", "label_id", "idx_label", "idx_leaf", "word_id",
                         "lemma_id", "leaf_start", "leaf_end", "pos",
                         "nodewords", "nodewords_legacy",
                         "ignored", "crank", "nchildren_c", "cleaf_before", "cleaf_count",
                         "idx_label_cs", "idx_leaf_cs", "wbefore", "wcount", "wpos")}
    K = {k: [] for k in ("tree_id", "tpos", "token_id", "wfirst", "wlast")}
    T = {k: [] for k in ("tree_id", "text_no", "ordinal", "position", "tree_ref", "text", "treewords",
                         "text_legacy", "treewords_legacy", "words", "wordmask", "penn")}
    texts, texts_legacy = [], []
    sources = MetadataSources(manifest)
    checks = Checks()
    lic = manifest.license_path()
    if lic is not None and not lic.is_file():
        checks.add("license_file_missing", str(lic))
    TA = {k: [] for k in ["tree_id"] + sources.tree_names} if sources.has_tree_level else None
    seen_ids: dict[str, str] = {}
    top_skip = set(manifest.code_labels) | {manifest.id_label}
    if sources.tree_node:
        top_skip.add(sources.tree_node.label)
    tree_id = 0
    sep = manifest.lemma_separator
    files = manifest.files()
    marker = manifest.split_marker()
    # a file is called by its name; with its folder if names occur twice
    unique = len({p.name for p in files}) == len(files)
    row_keys = ("pre", "last", "parent", "rank", "nchildren", "depth", "label_id",
                "idx_label", "idx_leaf", "word_id", "lemma_id", "leaf_start", "leaf_end", "pos",
                "ignored", "crank", "nchildren_c", "cleaf_before", "cleaf_count",
                # the index as CorpusSearch reads it ('-' or '='; on a word only
                # an empty category's), for the default dialect; idx_label and
                # idx_leaf ('-' only, any word) stay for --legacy (S6)
                "idx_label_cs", "idx_leaf_cs",
                # word positions for the string relations (domsstring etc.)
                "wbefore", "wcount", "wpos")

    for text_no, path in enumerate(files, 1):
        file = path.name if unique else manifest.relative(path)
        numbers = None
        if places and path in places:
            file, numbers = places[path]
        attrs = sources.text_attrs(manifest.filename_attributes(path.name), path.stem, path.name,
                                   manifest.relative(path))
        bad: list[str] = []
        trees = psd.read_file(path, manifest.id_label, errors=bad)
        for msg in bad:
            checks.add("malformed_tree", msg)
        if sources.code_markers:
            sources.code_markers.reset()
        if manifest.skip_root_labels:
            kept = []
            for t in trees:
                if strip_index(t.root[0])[0] in manifest.skip_root_labels:
                    checks.add("skipped_trees")
                    if sources.code_markers:      # markers in skipped trees still count
                        sources.code_markers.process(t.root)
                else:
                    kept.append(t)
            trees = kept
        new_words_per_tree, legacy_terms_per_tree = [], []
        for ordinal, pt in enumerate(trees, 1):
            tree_id += 1
            position = pt.extra.get("position", ordinal)
            if numbers:
                ordinal, position = numbers[position - 1]
            where = f"{file}:{ordinal}" + (f" {pt.tree_ref}" if pt.tree_ref else "")
            if pt.tree_ref is None:
                checks.add("no_id", where)
            elif pt.tree_ref in seen_ids:
                checks.add("duplicate_id", f"{where} (also {seen_ids[pt.tree_ref]})")
            else:
                seen_ids[pt.tree_ref] = f"{file}:{ordinal}"
            if pt.root[0] == "" and sum(1 for c in pt.root[1:] if isinstance(c, list)
                                        and c[0] not in top_skip) >= 2:
                checks.add("several_constituents", where)
            if TA is not None:
                TA["tree_id"].append(tree_id)
                for k, v in sources.tree_attrs(pt.root, pt.root, attrs, where).items():
                    TA[k].append(v)
            words: list[str] = []
            mask: list[bool] = []
            units = [0]               # positions so far (see cleaf_before)
            wn = [0]                  # words so far (see wbefore)

            nodes: list[list] = []   # rows for this tree, filled in by walk()

            def walk(node, parent_pre, rank, crank, depth, pos, excl=False, ign=False):
                pre = len(nodes)
                label, idx_label = strip_index(node[0])
                if depth > 0:
                    if node[0] == manifest.id_label:
                        checks.add("nested_id", where)
                    elif node[0] == "":
                        checks.add("unlabeled_node", where)
                if len(node) == 1:
                    checks.add("empty_node", f"{where} ({node[0] or 'unlabeled'})")
                if bad_index(node[0]) and node[0] != manifest.id_label:
                    checks.add("malformed_index", f"{where} ({node[0]})")
                row = [pre, None, parent_pre, rank, len(node) - 1, depth,
                       labels(label), idx_label, None, None, None,
                       len(words), None, ".".join(map(str, pos)),
                       label in ignored, crank, 0, None, None, cs_index(node[0]), None,
                       wn[0], None, None]
                nodes.append(row)
                # inside a punctuation/code node (e.g. METADATA (AUTHOR ...)) nothing is a word
                excl = excl or label in excluded
                ign = ign or (depth > 0 and label in ignored)
                row[17] = units[0]
                if ign:                            # removed with an ignored node: no position
                    row[18] = 0
                elif not any(isinstance(c, str) or strip_index(c[0])[0] not in ignored for c in node[1:]):
                    # nothing is left under it once ignored nodes are removed,
                    # e.g. (P (CODE {a})): it is still there, and takes one
                    # position. Nodes inside its ignored children come after
                    # it: in (IP-INF (, (NEG not))) (CONJP ..), NEG iprecedes
                    # CONJP (as in CorpusSearch)
                    units[0] += 1
                # crank: rank among the children that are not ignored
                # (CorpusSearch's ignore_nodes); terminals are never ignored
                c = 0
                for i, child in enumerate(node[1:]):
                    if isinstance(child, list):
                        skip = strip_index(child[0])[0] in ignored
                        walk(child, pre, i, None if skip else c, depth + 1, pos + (i,), excl, ign)
                        c += not skip
                    else:
                        c += 1
                        word, lemma = psd.split_leaf(child, sep)
                        is_word = not excl and is_word_terminal(word, label, excluded)
                        if i == 0:    # preterminal: its (first) terminal child.
                            # lemma_id stays NULL unless word-lemma split; the
                            # 2015 idomsleaf/idomslemma only saw split words
                            row[9] = words_i(word)
                            row[10] = lemmas_i(lemma) if lemma is not None else None
                            row[8] = strip_index(child)[1]  # '-n' on the leaf as written (2015: never a lemma)
                            row[20] = trace_index(word)
                            if word.startswith("*") and bad_index(word):
                                checks.add("malformed_index", f"{where} ({word})")
                            row[23] = wn[0] if is_word else None      # wpos
                        words.append(word)
                        if not ign:
                            units[0] += 1
                        mask.append(is_word)
                        wn[0] += is_word
                row[16] = c                      # nchildren_c
                if row[18] is None:
                    row[18] = units[0] - row[17]   # cleaf_count
                row[22] = wn[0] - row[21]        # wcount
                row[1] = len(nodes) - 1          # last
                row[12] = len(words) - 1         # leaf_end (start-1 if no terminals)

            walk(pt.root, -1, 0, 0, 0, ())
            for r in nodes:
                N["tree_id"].append(tree_id)
                for k, v in zip(row_keys, r):
                    N[k].append(v)
                span = slice(r[11], r[12] + 1)
                N["nodewords"].append(len(plain_words(words[span], mask[span], marker)))
                N["nodewords_legacy"].append(len(legacy_words(words[span])))

            new_words = plain_words(words, mask, marker)
            spans = token_spans([w for w, m in zip(words, mask) if m], marker)
            assert [t for t, _, _ in spans] == new_words, where
            for tpos, (tok, first, last) in enumerate(spans):
                K["tree_id"].append(tree_id)
                K["tpos"].append(tpos)
                K["token_id"].append(tokens_i(tok))
                K["wfirst"].append(first)
                K["wlast"].append(last)
            text_leg = legacy_text(words)
            T["tree_id"].append(tree_id)
            T["text_no"].append(text_no)
            T["ordinal"].append(ordinal)
            # the tree's place in the file, counting every tree, also those
            # left out (skip_root_labels: CODE-only trees; malformed ones),
            # which ordinal does not: how Annotald addresses a tree
            T["position"].append(position)
            T["tree_ref"].append(pt.tree_ref)
            T["text"].append(" ".join(new_words))
            T["treewords"].append(len(new_words))
            T["text_legacy"].append(text_leg)
            T["treewords_legacy"].append(len(text_leg.split()))
            T["words"].append(words)
            T["wordmask"].append(mask)
            T["penn"].append(psd.to_string(pt.root))
            new_words_per_tree.append(new_words)
            # 2015 text statistics: split words NOT rejoined (Q6)
            legacy_terms_per_tree.append(
                [w for w in words if w and w[0] not in NON_WORD_START and w not in LEGACY_PUNCT])

        texts.append({"text_no": text_no, "file": file, **attrs,
                      **_text_stats(new_words_per_tree)})
        texts_legacy.append({"text_no": text_no, **_text_stats(legacy_terms_per_tree)})
        if progress:
            print(f"\r{text_no}/{len(files)} files, {tree_id} trees", end="",
                  file=sys.stderr, flush=True)
    if progress:
        print(file=sys.stderr)

    for label in sources.missing["info"]:
        checks.add("info_missing", label)
    for label in sources.missing["table"]:
        checks.add("table_missing", label)
    for where in sources.missing["tree_node"]:
        checks.add("tree_node_missing", where)
    if sources.missing["tree_table"]:
        checks.add("tree_table_missing", n=sources.missing["tree_table"])
        checks.examples["tree_table_missing"] = sources.missing["tree_table_examples"]
    for label in sorted(more_labels):
        labels(strip_index(label)[0])
    attr_names = [k for k in texts[0] if k not in ("text_no", "file")]
    texts_tbl = pa.table({k: [t.get(k, "") for t in texts] for k in texts[0]})
    texts_legacy_tbl = pa.table({k: [t[k] for t in texts_legacy] for k in texts_legacy[0]})
    info = {
        "schema_version": SCHEMA_VERSION,
        "corpus_id": manifest.id,
        "name": manifest.name,
        "version": manifest.version,
        "license": manifest.license,
        "license_url": manifest.license_url,
        # where the text was when the index was built (to show; not part of a search)
        "license_file": str(lic) if lic is not None and lic.is_file() else "",
        "text_key": manifest.text_key or "",
        "text_attributes": attr_names,
        "lemma_separator": manifest.lemma_separator or "",
        "split_word_marker": marker,
        "ignore_labels": sorted(ignored),
        "tree_attributes": sources.tree_names,
        "checks": checks.report(),
        "manifest": manifest.raw,
        "built": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "trees": tree_id,
        "nodes": len(N["pre"]),
        "files": len(files),
    }

    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.duckdb")
    tmp.unlink(missing_ok=True)
    con = duckdb.connect(str(tmp))
    nodes_tbl = pa.table(N)
    trees_tbl = pa.table(T)
    labels_tbl, words_tbl, lemmas_tbl = labels.table("label"), words_i.table("word"), lemmas_i.table("lemma")
    tokens_tbl, textwords_tbl = pa.table(K), tokens_i.table("token")
    # ORDER BY makes the physical order (tree, pre): range scans per tree stay local
    con.execute("CREATE TABLE nodes AS SELECT * FROM nodes_tbl ORDER BY tree_id, pre")
    con.execute("CREATE TABLE trees AS SELECT * FROM trees_tbl ORDER BY tree_id")
    con.execute("CREATE TABLE texts AS SELECT * FROM texts_tbl")
    con.execute("CREATE TABLE texts_legacy AS SELECT * FROM texts_legacy_tbl")
    if TA is not None:
        tree_attrs_tbl = pa.table(TA)
        con.execute("CREATE TABLE tree_attrs AS SELECT * FROM tree_attrs_tbl ORDER BY tree_id")
    con.execute("CREATE TABLE labels AS SELECT * FROM labels_tbl")
    con.execute("CREATE TABLE words AS SELECT * FROM words_tbl")
    con.execute("CREATE TABLE lemmas AS SELECT * FROM lemmas_tbl")
    con.execute("CREATE TABLE tokens AS SELECT * FROM tokens_tbl ORDER BY tree_id, tpos")
    con.execute("CREATE TABLE textwords AS SELECT * FROM textwords_tbl")
    con.execute("CREATE TABLE info (key VARCHAR, value VARCHAR)")
    con.executemany("INSERT INTO info VALUES (?, ?)",
                    [(k, json.dumps(v, ensure_ascii=False)) for k, v in info.items()])
    con.execute("CHECKPOINT")
    con.close()
    os.replace(tmp, out)
    info["seconds"] = round(time.perf_counter() - t0, 1)
    info["bytes"] = out.stat().st_size
    return info
