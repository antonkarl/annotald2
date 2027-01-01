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

import hashlib
import json
import multiprocessing as mp
import os
import re
import shutil
import signal
import statistics
import sys
import threading
import time
from collections import deque
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from itertools import islice
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.compute as pc

from . import psd
from .errors import UserError, index_value, malformed_index, whole_number
from .manifest import Manifest
from .metadata import MetadataSources

def column_name(name: str) -> str:
    """A column's name as SQL writes it. The names of attributes come from a
    corpus's description, which can be somebody else's: never put one into SQL
    without this."""
    return '"' + name.replace('"', '""') + '"'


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

    def merge(self, other: "Checks"):
        """Add those of files that come after these."""
        for kind, n in other.counts.items():
            self.counts[kind] = self.counts.get(kind, 0) + n
        for kind, found in other.examples.items():
            mine = self.examples.setdefault(kind, [])
            mine += found[:self.limit - len(mine)]

    def report(self) -> dict:
        order = list(self.DESCRIPTIONS)
        return {k: {"count": self.counts[k], "description": self.DESCRIPTIONS.get(k, k),
                    "examples": self.examples.get(k, [])}
                for k in sorted(self.counts, key=lambda k: order.index(k) if k in order else len(order))}


# --- Reading the files ------------------------------------------------------------
#
# The files are read in parts, by this process or by several at once
# (_Reading), and written in the order of the corpus (_Writing). A part
# numbers its trees from 1 and its labels, words and lemmas in the order it
# meets them; the writer translates them. Since the parts come in order, all
# numbers are the same as if one process had read the files one by one.

NODE_COLUMNS = ("tree_id", "pre", "last", "parent", "rank", "nchildren",
                "depth", "label_id", "idx_label", "idx_leaf", "word_id",
                "lemma_id", "leaf_start", "leaf_end", "pos",
                "nodewords", "nodewords_legacy",
                "ignored", "crank", "nchildren_c", "cleaf_before", "cleaf_count",
                "idx_label_cs", "idx_leaf_cs", "wbefore", "wcount", "wpos")
TOKEN_COLUMNS = ("tree_id", "tpos", "token_id", "wfirst", "wlast")
TREE_COLUMNS = ("tree_id", "text_no", "ordinal", "position", "tree_ref", "text", "treewords",
                "text_legacy", "treewords_legacy", "words", "wordmask", "penn")

PART_BYTES = 2_000_000        # files read as one part: about this much text (at least one file)
FLUSH_NODES = 50_000          # nodes kept as Python lists at a time
COMMIT_NODES = 5_000_000      # nodes written in one transaction (more, smaller ones make a larger file)
COMMIT_NODES_LARGE = 3_000_000       # the same in a large build, which can go on where it was broken off
# In a large build the nodes of a transaction are sorted by label, then tree: a
# search for some labels then reads little else (DuckDB skips the row groups
# without them), and a slice of trees still has to read only its block.
NODE_ORDER = "label_id, tree_id, pre"


def _schema(columns, **types) -> pa.Schema:
    """32-bit whole numbers (the tables have 64 bits) but for the columns
    named: what a column holds must not depend on the trees of one part."""
    return pa.schema([(c, types.get(c, pa.int32())) for c in columns])


NODE_SCHEMA = _schema(NODE_COLUMNS, pos=pa.string(), ignored=pa.bool_(),
                      # up to 18 digits (errors.whole_number)
                      **{c: pa.int64() for c in ("idx_label", "idx_leaf", "idx_label_cs", "idx_leaf_cs")})
TOKEN_SCHEMA = _schema(TOKEN_COLUMNS)
TREE_SCHEMA = _schema(TREE_COLUMNS, words=pa.list_(pa.string()), wordmask=pa.list_(pa.bool_()),
                      **{c: pa.string() for c in ("tree_ref", "text", "text_legacy", "penn")})


class _Part:
    """What was read from some files: tables, with the part's own numbers,
    and the strings those stand for."""

    def __init__(self, tree_names: list[str] | None):
        self.columns = {"nodes": {k: [] for k in NODE_COLUMNS}, "tokens": {k: [] for k in TOKEN_COLUMNS},
                        "trees": {k: [] for k in TREE_COLUMNS}}
        self.schemas = {"nodes": NODE_SCHEMA, "tokens": TOKEN_SCHEMA, "trees": TREE_SCHEMA}
        if tree_names is not None:
            self.columns["tree_attrs"] = {k: [] for k in ["tree_id"] + tree_names}
            self.schemas["tree_attrs"] = _schema(["tree_id"] + tree_names, **{k: pa.string() for k in tree_names})
        self.tables: dict[str, list[pa.Table]] = {k: [] for k in self.columns}
        self.strings: dict[str, list[str]] = {}       # labels, words, lemmas, textwords
        self.texts, self.texts_legacy = [], []
        self.checks = Checks()
        self.trees = 0

    def flush(self):
        """The lists as Arrow tables, which take a fraction of the memory."""
        for name, columns in self.columns.items():
            self.tables[name].append(pa.table(columns, schema=self.schemas[name]))
            for values in columns.values():
                values.clear()

    def finish(self, **strings):
        self.flush()
        self.columns = None
        self.strings = {k: list(v.ids) for k, v in strings.items()}
        return self


def _read_part(manifest: Manifest, sources: MetadataSources, files: list[tuple[int, Path]], unique: bool,
               places=None) -> _Part:
    """The trees of some files, each with its number in the corpus.
    ``unique``: no two files of the corpus have the same name."""
    labels, words_i, lemmas_i, tokens_i = _Interner(), _Interner(), _Interner(), _Interner()
    excluded = frozenset(manifest.punctuation_labels) | frozenset(manifest.code_labels)
    ignored = frozenset(manifest.ignore_labels)
    part = _Part(sources.tree_names if sources.has_tree_level else None)
    checks = part.checks
    N, K, T, TA = (part.columns.get(k) for k in ("nodes", "tokens", "trees", "tree_attrs"))
    sources.reset_missing()
    top_skip = set(manifest.code_labels) | {manifest.id_label}
    if sources.tree_node:
        top_skip.add(sources.tree_node.label)
    tree_id = 0
    sep = manifest.lemma_separator
    marker = manifest.split_marker()
    row_keys = ("pre", "last", "parent", "rank", "nchildren", "depth", "label_id",
                "idx_label", "idx_leaf", "word_id", "lemma_id", "leaf_start", "leaf_end", "pos",
                "ignored", "crank", "nchildren_c", "cleaf_before", "cleaf_count",
                # the index as CorpusSearch reads it ('-' or '='; on a word only
                # an empty category's), for the default dialect; idx_label and
                # idx_leaf ('-' only, any word) stay for --legacy (S6)
                "idx_label_cs", "idx_leaf_cs",
                # word positions for the string relations (domsstring etc.)
                "wbefore", "wcount", "wpos")

    for text_no, path in files:
        # a file is called by its name; with its folder if names occur twice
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
            if len(N["pre"]) >= FLUSH_NODES:
                part.flush()
            new_words_per_tree.append(new_words)
            # 2015 text statistics: split words NOT rejoined (Q6)
            legacy_terms_per_tree.append(
                [w for w in words if w and w[0] not in NON_WORD_START and w not in LEGACY_PUNCT])

        part.texts.append({"text_no": text_no, "file": file, **attrs,
                      **_text_stats(new_words_per_tree)})
        part.texts_legacy.append({"text_no": text_no, **_text_stats(legacy_terms_per_tree)})

    missing = sources.missing
    for kind in ("info", "table", "tree_node"):
        for where in missing[kind]:
            checks.add(f"{kind}_missing", where)
    if missing["tree_table"]:
        checks.add("tree_table_missing", n=missing["tree_table"])
        checks.examples["tree_table_missing"] = missing["tree_table_examples"]
    part.trees = tree_id
    return part.finish(labels=labels, words=words_i, lemmas=lemmas_i, textwords=tokens_i)


# Reading in several processes: each gets the manifest once and then the
# files of one part at a time.

SPAWN = mp.get_context("spawn")
_reader: tuple | None = None         # in a reading process: (manifest, sources, unique)


def _start_reader(manifest: Manifest, unique: bool):
    global _reader
    signal.signal(signal.SIGINT, signal.SIG_IGN)        # Ctrl+C: the main process ends this one
    parent = mp.parent_process()

    def watch():                                        # not left behind if the main process is killed
        parent.join()
        os._exit(1)
    threading.Thread(target=watch, daemon=True).start()
    _reader = manifest, MetadataSources(manifest), unique


def _read_in_process(files):
    return _read_part(_reader[0], _reader[1], files, _reader[2])


def _count_markers(files) -> list[int]:
    return psd.count_markers(p.read_text(encoding="utf-8-sig", errors="replace") for _, p in files)


def _find_marker(manifest: Manifest, parts, processes: int) -> str:
    """manifest.split_marker(), which reads every file, by several processes."""
    if manifest.split_word_marker or processes <= 1:
        return manifest.split_marker()
    with ProcessPoolExecutor(processes, mp_context=SPAWN, initializer=signal.signal,
                             initargs=(signal.SIGINT, signal.SIG_IGN)) as pool:
        counts = list(pool.map(_count_markers, parts, chunksize=4))
    manifest.split_word_marker = psd.marker_of([sum(c) for c in zip(*counts)])
    return manifest.split_word_marker


def _available_memory() -> int | None:
    """Bytes of memory free for programs, where the system says."""
    try:
        with open("/proc/meminfo", encoding="ascii") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError):
        pass
    return None


def reading_processes(size: int, parts: int, tables: int = 0) -> int:
    """How many processes to read ``size`` bytes of files with, in ``parts``
    parts: one if that takes only seconds (a process needs half a second to
    start), else up to 8, as the computer's cores and free memory allow.
    ``tables``: the size of the metadata tables, which each process loads."""
    if size < 10_000_000:
        return 1
    try:
        cores = len(os.sched_getaffinity(0))
    except AttributeError:
        cores = os.cpu_count() or 1
    # measured: a reader takes 0.3 GB and up to twice the tables' size, the
    # main process 1 GB for 34 MB of files, and for very many files 3 GB, at times 4.5
    each = 400_000_000 + 2 * tables
    main = min(4_500_000_000, 500_000_000 + 20 * size)
    free = _available_memory()
    fits = 4 if free is None else int((free * 0.9 - main) // each)
    return max(1, min(8, cores, parts, fits))


class _Reading:
    """The parts, read in order: by this process, or by several, with a few
    parts read ahead of the one that is next to be written."""

    def __init__(self, manifest, parts, unique, processes: int, places=None):
        self.manifest, self.parts, self.unique, self.places = manifest, parts, unique, places
        self.processes = processes
        self.pool = None

    def __iter__(self):
        if self.processes <= 1:
            sources = MetadataSources(self.manifest)
            for files in self.parts:
                yield _read_part(self.manifest, sources, files, self.unique, self.places)
            return
        self.pool = ProcessPoolExecutor(self.processes, mp_context=SPAWN, initializer=_start_reader,
                                        initargs=(self.manifest, self.unique))
        ahead, rest = deque(), iter(self.parts)
        for files in islice(rest, 3 * self.processes):
            ahead.append(self.pool.submit(_read_in_process, files))
        while ahead:
            part = ahead.popleft().result()
            for files in islice(rest, 1):
                ahead.append(self.pool.submit(_read_in_process, files))
            yield part

    def close(self):
        if self.pool is not None:
            self.pool.shutdown(wait=True, cancel_futures=True)


# --- Writing the index ---------------------------------------------------------------

class _Writing:
    """The index file while it is written. Parts are collected until they
    have COMMIT_NODES nodes and then written in one transaction, so memory does
    not grow with the corpus. With ``fingerprint`` (what the index is made
    from) the file also says how far it is after every transaction, in the table
    _progress, and a build that was broken off goes on from there; and the
    nodes of each transaction are sorted (NODE_ORDER)."""

    STRINGS = {"labels": "label", "words": "word", "lemmas": "lemma", "textwords": "token"}

    def __init__(self, path: Path, tree_names: list[str] | None, fingerprint: str | None = None):
        self.path, self.tree_names, self.fingerprint = path, tree_names, fingerprint
        self.ids = {k: _Interner() for k in self.STRINGS}
        self.written = {k: 0 for k in self.STRINGS}        # how many strings are in the file
        self.checks = Checks()
        self.parts = self.trees = self.nodes = self.texts = 0
        self.done = 0                                      # parts in the file
        self.marker = None                                 # of split words, as an unfinished file has it
        self.attributes: list[str] = []                    # columns of texts, but text_no and file
        self.waiting: list[_Part] = []
        self.waiting_nodes = 0
        self.thread: ThreadPoolExecutor | None = None      # what writes, if not the thread that calls commit()
        self.pending = None
        self.con = None
        if fingerprint and path.exists():
            self._go_on()
        if self.con is None:
            delete_unfinished(path)
            self.con = duckdb.connect(str(path))
        # DuckDB's own share: writing in batches needs little, the last checks may use the disk
        self.con.execute("SET memory_limit = '2GB'")

    def _go_on(self):
        """Open an unfinished file and take up its numbers, if it was made
        from the same files."""
        try:
            con = duckdb.connect(str(self.path))
        except duckdb.Error as e:
            if "lock" in str(e).lower():
                raise UserError(f"another program is building this index ({self.path})") from None
            return
        try:
            state = json.loads(con.execute("SELECT state FROM _progress").fetchall()[0][0])
            if state["fingerprint"] != self.fingerprint:
                con.close()
                return
            for table, column in self.STRINGS.items():
                strings = con.execute(f"SELECT {column} FROM {table} ORDER BY {column}_id").fetchall()
                self.ids[table].ids = {v: i for i, (v,) in enumerate(strings)}
                self.written[table] = len(strings)
        except (duckdb.Error, TypeError, IndexError, KeyError, ValueError):
            con.close()                                     # not a file of this kind, or damaged
            return
        self.checks.counts, self.checks.examples = state["checks"]
        self.parts, self.trees, self.nodes, self.texts = (state[k] for k in ("parts", "trees", "nodes", "texts"))
        self.attributes, self.marker, self.done = state["attributes"], state["marker"], state["parts"]
        self.con = con

    def add(self, part: _Part):
        self.parts += 1
        self.waiting.append(part)
        self.waiting_nodes += sum(t.num_rows for t in part.tables["nodes"])
        if self.waiting_nodes >= (COMMIT_NODES_LARGE if self.fingerprint else COMMIT_NODES):
            self.commit()

    def _create(self):
        """The tables, once the texts' attributes are known."""
        def ddl(name, columns):
            self.con.execute(f"CREATE TABLE {name} ("
                             + ", ".join(f"{column_name(c)} {t}" for c, t in columns) + ")")
        kinds = {pa.int32(): "BIGINT", pa.int64(): "BIGINT", pa.bool_(): "BOOLEAN", pa.string(): "VARCHAR",
                 pa.list_(pa.string()): "VARCHAR[]", pa.list_(pa.bool_()): "BOOLEAN[]"}
        schemas = {"nodes": NODE_SCHEMA, "trees": TREE_SCHEMA}
        ddl("nodes", [(f.name, kinds[f.type]) for f in NODE_SCHEMA])
        ddl("trees", [(f.name, kinds[f.type]) for f in schemas["trees"]])
        ddl("texts", [("text_no", "BIGINT"), ("file", "VARCHAR")] + [(a, "VARCHAR") for a in self.attributes])
        ddl("texts_legacy", [("text_no", "BIGINT")] + [(a, "VARCHAR") for a in _text_stats([])])
        if self.tree_names is not None:
            ddl("tree_attrs", [("tree_id", "BIGINT")] + [(a, "VARCHAR") for a in self.tree_names])
        for table, column in self.STRINGS.items():
            ddl(table, [(f"{column}_id", "BIGINT"), (column, "VARCHAR")])
        ddl("tokens", [(f.name, kinds[f.type]) for f in TOKEN_SCHEMA])
        if self.fingerprint:
            ddl("_progress", [("state", "VARCHAR")])

    def _insert(self, table: str, rows: pa.Table):
        order = f" ORDER BY {NODE_ORDER}" if table == "nodes" and self.fingerprint else ""
        self.con.register("_rows", rows)
        self.con.execute(f"INSERT INTO {table} SELECT * FROM _rows{order}")
        self.con.unregister("_rows")

    def _translated(self, part: _Part) -> dict[str, list[pa.Table]]:
        """A part's tables with the corpus's numbers."""
        numbers = {k: pa.array([self.ids[k](v) for v in part.strings[k]], pa.int32()) for k in self.STRINGS}
        used = {"label_id": "labels", "word_id": "words", "lemma_id": "lemmas", "token_id": "textwords"}
        out = {}
        for name, tables in part.tables.items():
            out[name] = []
            for t in tables:
                for i, c in enumerate(t.column_names):
                    if c == "tree_id":
                        t = t.set_column(i, c, pc.add(t.column(i), pa.scalar(self.trees, pa.int32())))
                    elif c in used and name in ("nodes", "tokens"):
                        t = t.set_column(i, c, pc.take(numbers[used[c]], t.column(i)))
                out[name].append(t)
        return out

    def commit(self):
        """Write the waiting parts: in a thread of its own if there is one, so
        that reading does not stop. The batch before must be in the file first."""
        self.wait()
        if not self.waiting:
            return
        create = not self.texts
        tables: dict[str, list[pa.Table]] = {}
        texts, legacy = [], []
        for part in self.waiting:
            for name, found in self._translated(part).items():
                tables.setdefault(name, []).extend(found)
            self.trees += part.trees
            texts += part.texts
            legacy += part.texts_legacy
            self.checks.merge(part.checks)
        self.nodes += self.waiting_nodes
        self.texts += len(texts)
        self.waiting, self.waiting_nodes = [], 0
        if create:
            self.attributes = [k for k in texts[0] if k not in ("text_no", "file")]
        columns = ["file"] + self.attributes
        tables["texts"] = [pa.table([pa.array([t["text_no"] for t in texts], pa.int64())]
                                    + [pa.array([t.get(k, "") for t in texts], pa.string()) for k in columns],
                                    names=["text_no"] + columns)]
        tables["texts_legacy"] = [pa.table([pa.array([t[k] for t in legacy],
                                                     pa.int64() if k == "text_no" else pa.string())
                                            for k in legacy[0]], names=list(legacy[0]))]
        tables.update(self._new_strings())
        state = None
        if self.fingerprint:
            state = json.dumps({"fingerprint": self.fingerprint, "parts": self.parts, "trees": self.trees,
                                "nodes": self.nodes, "texts": self.texts, "attributes": self.attributes,
                                "marker": self.marker, "checks": [self.checks.counts, self.checks.examples]},
                               ensure_ascii=False)
        if self.thread is None:
            self._write(tables, create, state, self.parts)
        else:
            self.pending = self.thread.submit(self._write, tables, create, state, self.parts)

    def _write(self, tables, create: bool, state: str | None, parts: int):
        """One transaction: all of it is in the file afterwards, or nothing."""
        self.con.execute("BEGIN")
        if create:
            self._create()
        for name in list(tables):
            self._insert(name, pa.concat_tables(tables.pop(name)))
        if state:
            self.con.execute("DELETE FROM _progress")
            self.con.execute("INSERT INTO _progress VALUES (?)", [state])
        self.con.execute("COMMIT")
        self.done = parts

    def wait(self):
        """Until what was given to the thread is in the file (or its error)."""
        pending, self.pending = self.pending, None
        if pending is not None:
            pending.result()

    def close(self):
        """Give up, but let a batch that is being written get there."""
        try:
            self.wait()
        except Exception:
            pass                        # the build has already failed; this is what it failed with, or no worse
        if self.thread is not None:
            self.thread.shutdown()
        self.con.close()

    def _new_strings(self) -> dict[str, list[pa.Table]]:
        """The labels, words and lemmas that are new since the last time."""
        out = {}
        for table, column in self.STRINGS.items():
            n, ids = self.written[table], self.ids[table].ids
            if len(ids) > n:
                out[table] = [pa.table([pa.array(range(n, len(ids)), pa.int64()),
                                        pa.array(list(islice(ids, n, None)), pa.string())],
                                       names=[f"{column}_id", column])]
                self.written[table] = len(ids)
        return out

    def duplicate_ids(self):
        """IDs that more than one tree has: every tree after the first."""
        [(n,)] = self.con.execute("SELECT coalesce(sum(n - 1), 0) FROM (SELECT count(*) AS n FROM trees "
                              "WHERE tree_ref IS NOT NULL GROUP BY tree_ref)").fetchall()
        if not n:
            return
        self.checks.add("duplicate_id", n=int(n))
        self.checks.examples["duplicate_id"] = [
            f"{file}:{ordinal}" + (f" {ref}" if ref else "") + f" (also {file1}:{ordinal1})"
            for file, ordinal, ref, file1, ordinal1 in self.con.execute(
                "WITH d AS (SELECT tree_ref, min(tree_id) AS first FROM trees WHERE tree_ref IS NOT NULL "
                "GROUP BY tree_ref HAVING count(*) > 1), "
                "e AS (SELECT t.tree_id, t.text_no, t.ordinal, t.tree_ref, d.first FROM trees t "
                "JOIN d ON t.tree_ref = d.tree_ref AND t.tree_id > d.first ORDER BY t.tree_id "
                f"LIMIT {self.checks.limit}) "
                "SELECT x.file, e.ordinal, e.tree_ref, x1.file, f.ordinal FROM e JOIN texts x ON x.text_no = e.text_no "
                "JOIN trees f ON f.tree_id = e.first JOIN texts x1 ON x1.text_no = f.text_no "
                "ORDER BY e.tree_id").fetchall()]

    def finish(self, info: dict, more_labels=()):
        """What needs the whole corpus, and the table info."""
        self.commit()
        self.wait()
        self.con.execute("BEGIN")
        for label in sorted(more_labels):
            self.ids["labels"](strip_index(label)[0])
        for name, found in self._new_strings().items():
            self._insert(name, found[0])
        self.duplicate_ids()
        info.update(text_attributes=self.attributes, checks=self.checks.report(),
                    slices=tree_slices(self.con), lemma_texts=lemmatized_texts(self.con),
                    trees=self.trees, nodes=self.nodes, files=self.texts)
        self.con.execute("CREATE TABLE info (key VARCHAR, value VARCHAR)")
        self.con.executemany("INSERT INTO info VALUES (?, ?)",
                             [(k, json.dumps(v, ensure_ascii=False)) for k, v in info.items()])
        self.con.execute("DROP TABLE IF EXISTS _progress")
        self.con.execute("COMMIT")
        self.con.execute("CHECKPOINT")


def delete_unfinished(path: Path):
    path.unlink(missing_ok=True)
    # its write-ahead log too: it would be read into a new file of this name
    Path(str(path) + ".wal").unlink(missing_ok=True)


SLICE_NODES = 500_000         # nodes in one slice of a very large corpus


def tree_slices(con, least: int = 40) -> list[tuple[int, int, float]]:
    """The trees in runs of about equal numbers of nodes, as (first tree_id,
    last tree_id, share of all nodes up to the last), for running a long query
    piece by piece (engine). ``least`` runs, more in a corpus so large that
    they would have more than SLICE_NODES nodes."""
    # the root's `last` is the number of its tree's nodes, less one
    rows = con.sql("SELECT tree_id, last + 1 FROM nodes WHERE pre = 0 ORDER BY tree_id").to_arrow_table()
    trees, sizes = rows.column(0).to_pylist(), rows.column(1).to_pylist()
    if not trees:
        return [(0, 0, 1.0)]
    total = sum(sizes)
    runs = max(least, -(-total // SLICE_NODES))
    out, acc, lo = [], 0, trees[0]
    for t, n in zip(trees, sizes):
        acc += n
        if acc >= total * (len(out) + 1) / runs and len(out) < runs - 1:
            out.append((lo, t, acc / total))
            lo = t + 1
    out.append((lo, trees[-1], 1.0))
    return out


def lemmatized_texts(con) -> int:
    """How many texts have a lemma on at least half of their words."""
    [(n,)] = con.execute(
        "SELECT count(*) FROM (SELECT 1 FROM nodes n JOIN trees t USING (tree_id) WHERE n.wpos IS NOT NULL "
        "GROUP BY t.text_no HAVING count(n.lemma_id) >= count(*) / 2)").fetchall()
    return n


# --- The whole build -----------------------------------------------------------------

RESUME_BYTES = 100_000_000    # a build of this much text or more can go on after it was broken off


def _parts(files: list[Path], sizes: list[int]) -> list[list[tuple[int, Path]]]:
    """The files, numbered from 1, in runs of about PART_BYTES."""
    out, size = [], PART_BYTES
    for text_no, (path, n) in enumerate(zip(files, sizes), 1):
        if size >= PART_BYTES:
            out.append([])
            size = 0
        out[-1].append((text_no, path))
        size += n
    return out


def _fingerprint(manifest: Manifest, files: list[Path], tables: list[Path]) -> str:
    """What an index is made from: the program, the corpus description and the
    files' names, sizes and times. If any of it changed, an unfinished index
    is of no use."""
    h = hashlib.sha256()
    here = Path(__file__).parent
    for p in [here / "indexer.py", here / "psd.py", here / "metadata.py"]:
        h.update(p.read_bytes())
    h.update(json.dumps([manifest.raw, manifest.split_word_marker, PART_BYTES], sort_keys=True,
                        default=str).encode())
    for p in files + tables:
        st = p.stat()
        h.update(f"{p}\0{st.st_size}\0{st.st_mtime_ns}\n".encode("utf-8", "surrogateescape"))
    return h.hexdigest()


def _room_for(size: int, out: Path):
    """An error now rather than after an hour: an index takes at least twice
    the space of its files (2.0 to 3.2 times in the corpora measured, more in
    very small ones)."""
    free = shutil.disk_usage(out.parent).free
    if size > 10_000_000 and free < 2 * size:
        raise UserError(f"the index needs about {2.5 * size / 1e9:.1f} GB, and the disk of {out.parent} has "
                        f"{free / 1e9:.1f} GB free")


def _duration(seconds: float) -> str:
    if seconds < 90:
        return f"{max(1, round(seconds / 10)) * 10:.0f} s"
    if seconds < 5400:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"


class _Progress:
    """'1200/19758 files, 890123 trees, about 25 min left' on stderr."""

    def __init__(self, sizes: list[int], show: bool):
        self.sizes, self.show, self.width = sizes, show, 0
        self.done = [0]
        for n in sizes:
            self.done.append(self.done[-1] + n)
        self.start, self.first = time.monotonic(), 0

    def __call__(self, files: int, trees: int):
        if not self.show:
            return
        line = f"{files}/{len(self.sizes)} files, {trees} trees"
        read, elapsed = self.done[files] - self.done[self.first], time.monotonic() - self.start
        if elapsed > 10 and read and files < len(self.sizes):
            line += f", about {_duration(elapsed * (self.done[-1] - self.done[files]) / read)} left"
        print("\r" + line.ljust(self.width), end="", file=sys.stderr, flush=True)
        self.width = len(line)

    def begin(self, files: int, trees: int):
        """Reading starts now, after so many files (a build that goes on)."""
        self.start, self.first = time.monotonic(), files
        self(files, trees)

    def end(self):
        if self.show:
            print(file=sys.stderr)


def build_index(manifest: Manifest, out: Path, progress=True, more_labels=(), places=None,
                processes: int | None = 1) -> dict:
    """``more_labels``: labels that the index should know although its trees
    may not have them: for an index of some of the trees of a text (check.py),
    the labels of all of them, since what a pattern means can depend on that
    (engine.Corpus.label_ids).

    ``places``: for an index of copies of other files, perhaps with only
    some of their trees (filesearch.py): {copy: (name, numbers)}, the name of
    the file it is a copy of, and for its n-th tree (from 1) the tree's
    (ordinal, position) in that file, or None if it has all the trees.

    ``processes``: how many read the files; None: as many as is sensible
    (reading_processes). More than one needs a main program that can be
    imported again (multiprocessing, "spawn"), so a script has to ask for it.

    A large build (RESUME_BYTES) that is broken off leaves its unfinished
    file, and the next one of the same files goes on with it."""
    t0 = time.perf_counter()
    files = manifest.files()
    sizes = [p.stat().st_size for p in files]
    size = sum(sizes)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    sources = MetadataSources(manifest)          # errors in the description come before any work
    tables = sources.files
    # a file is called by its name; with its folder if names occur twice
    unique = len({p.name for p in files}) == len(files)
    parts = _parts(files, sizes)
    resumable = size >= RESUME_BYTES and not places and not more_labels
    writing = _Writing(out.with_suffix(".tmp.duckdb"), sources.tree_names if sources.has_tree_level else None,
                       _fingerprint(manifest, files, tables) if resumable else None)
    reading = None
    show = _Progress(sizes, progress)
    try:
        ends = [p[-1][0] for p in parts]          # the last file of each part
        first = ends[writing.done - 1] if writing.done else 0
        if not writing.done:
            _room_for(size, out)
        elif progress:
            print(f"going on with an unfinished index: {first} of {len(files)} files are in it", file=sys.stderr)
        if processes is None:
            processes = reading_processes(size, len(parts) - writing.done,
                                          sum(p.stat().st_size for p in tables))
        if progress and size >= RESUME_BYTES and not (writing.marker or manifest.split_word_marker):
            print("looking through the files for how split words are marked ...", file=sys.stderr)
        manifest.split_word_marker = writing.marker or _find_marker(manifest, parts, processes)
        writing.marker = manifest.split_word_marker
        if processes > 1:
            writing.thread = ThreadPoolExecutor(1, thread_name_prefix="index")
        reading = _Reading(manifest, parts[writing.done:], unique, processes, places)
        del sources
        trees = writing.trees
        show.begin(first, trees)
        for part in reading:
            writing.add(part)
            trees += part.trees
            show(ends[writing.parts - 1], trees)
        show.end()
        lic = manifest.license_path()
        if lic is not None and not lic.is_file():
            writing.checks.add("license_file_missing", str(lic))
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
            "text_attributes": [],
            "lemma_separator": manifest.lemma_separator or "",
            "split_word_marker": manifest.split_marker(),
            "ignore_labels": sorted(manifest.ignore_labels),
            "tree_attributes": writing.tree_names or [],
            "checks": {},
            "manifest": manifest.raw,
            "built": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        writing.finish(info, more_labels)
    except BaseException as e:
        writing.close()
        if resumable and writing.done:
            if progress:
                print(f"\nnot finished: {ends[writing.done - 1]} of {len(files)} files are done; "
                      "the same command goes on from there", file=sys.stderr)
        else:
            delete_unfinished(writing.path)
        if isinstance(e, duckdb.Error) and "no space left" in str(e).lower():
            raise UserError(f"the disk of {out.parent} is full: the index of these files needs about "
                            f"{2.5 * size / 1e9:.1f} GB") from None
        raise
    finally:
        if reading is not None:
            reading.close()
    writing.close()
    os.replace(writing.path, out)
    info["seconds"] = round(time.perf_counter() - t0, 1)
    info["bytes"] = out.stat().st_size
    return info
