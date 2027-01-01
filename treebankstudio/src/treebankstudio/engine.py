"""Query execution: PaCQL -> SQL over the node table (see indexer.py).

Each subquery (one combination of coding values) becomes one SELECT that
joins one copy of the node table per named node, all within the same tree.
Results are unique per anchor; an anchor gets the first coding combination
that matches, in the order the values are written, as in the 2015 engine.
Label, word and lemma patterns are matched in Python against the (small)
tables of distinct values, so regex semantics are Python's, exactly as in the
2015 engine, and SQL only sees integer id lists.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import warnings
from array import array
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import accumulate
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.compute as pc

from . import pacql, psd
from .errors import IndexProblem, index_text
from .indexer import SCHEMA_VERSION, column_name, legacy_text, lemmatized_texts, plain_text, token_spans, tree_slices
from .pacql import (BINARY, LOWEST, LOWEST_STRING, EXISTS, LOCAL_WORDS, NEAR, PARENT_OPS, STRING, STRING_EXISTS, TREE_ID, near_sides, Dialect, DEFAULT, Expr,
                    PacqlError, Query, apart, bound_names, empty_category_regex, label_pattern, quoted,
                    negated_word, string_text, word_pattern)
from .treeid import TreePattern, trees_sql


class QueryCancelled(RuntimeError):
    pass


class TooManyResults(RuntimeError):
    def __init__(self, limit):
        super().__init__(f"more than {limit:,} results; narrow the query (e.g. more specific labels)")
        self.limit = limit


class TooBroad(RuntimeError):
    """A trial on a small part of the corpus shows that the search would pass
    a limit (Corpus._run_sliced): it is stopped before it does."""


@dataclass
class Estimate:
    """What a long search will come to, from a trial on a small part of the corpus."""
    left: float             # seconds from now
    results: int            # of the whole search


def about(n: float) -> str:
    """'12 million', '340,000': two figures of an estimated number."""
    if n >= 1e6:
        return f"{float(f'{n / 1e6:.2g}'):,g} million"
    return f"{float(f'{n:.2g}'):,.0f}"


def about_time(seconds: float) -> str:
    if seconds < 90:
        return f"{max(1, round(seconds / 10)) * 10} s"
    if seconds < 5400:
        return f"{round(seconds / 60)} min"
    return f"{seconds / 3600:.1f} h"


def advice(q: Query) -> str:
    """What makes a search that takes too long smaller."""
    names = bound_names(q.main + [e for block in q.blocks.values() for e in block])
    every = any(re.sub(r"^\[\w+\]", "", n) == ".*" for n in names)
    return (("The pattern .* is every node and every word: a label instead of it, such as NP.*, makes the search "
             "much smaller. " if every else "More specific labels make the search smaller. ")
            + "'where:' limits it to some of the texts.")


@dataclass
class Result:
    tree_id: int
    anchor_pre: int
    combo: int              # index into query.subqueries
    binding: list[int]      # pre of each named node, in Plan.nodes order


def _int32(col) -> array:
    """An Arrow column of whole numbers (no nulls) as array('i')."""
    if isinstance(col, pa.ChunkedArray):
        col = col.combine_chunks()
    col = col.cast(pa.int32())
    out = array("i")
    if len(col):
        if out.itemsize != 4 or col.null_count:
            return array("i", col.to_pylist())
        out.frombytes(memoryview(col.buffers()[1])[col.offset * 4:(col.offset + len(col)) * 4])
    return out


class Results(Sequence):
    """The rows of a result set, in order: a sequence of Result.

    A broad query has hundreds of thousands of rows, and a Python object for
    each costs far more time and memory than finding them did. So the rows
    are kept as arrays of 32-bit numbers (12 bytes per row, plus 4 per listed
    node), and a Result is made only for the rows someone looks at.

    t, a, c: tree, anchor and coding combination of each row. b: the listed
    nodes of all rows, one after the other, row i's being b[off[i]:off[i+1]]
    (both None if no row lists a node)."""
    __slots__ = ("t", "a", "c", "b", "off")

    def __init__(self, t=None, a=None, c=None, b=None, off=None):
        self.t = t if t is not None else array("i")
        self.a = a if a is not None else array("i")
        self.c = c if c is not None else array("i")
        self.b, self.off = b, off

    @classmethod
    def from_arrow(cls, table: pa.Table) -> "Results":
        """From the columns t, a, c, b of a query's SQL."""
        out = cls(_int32(table.column("t")), _int32(table.column("a")), _int32(table.column("c")))
        b = table.column("b")
        if b.null_count < len(b):
            out.b = _int32(pc.list_flatten(b))
            out.off = array("i", [0]) + _int32(pc.cumulative_sum(pc.list_value_length(b).fill_null(0)))
        return out

    @classmethod
    def from_rows(cls, rows) -> "Results":
        """From Result objects or (tree, anchor, combination, nodes) tuples."""
        rows = [(r.tree_id, r.anchor_pre, r.combo, r.binding) if isinstance(r, Result) else r for r in rows]
        out = cls(array("i", (r[0] for r in rows)), array("i", (r[1] for r in rows)),
                  array("i", (r[2] for r in rows)))
        if any(r[3] for r in rows):
            out.b = array("i", (x for r in rows for x in (r[3] or ())))
            out.off = array("i", accumulate((len(r[3] or ()) for r in rows), initial=0))
        return out

    def __len__(self):
        return len(self.t)

    def select(self, keep: Sequence[int]) -> "Results":
        """The rows with these numbers, in this order."""
        out = Results(array("i", (self.t[i] for i in keep)), array("i", (self.a[i] for i in keep)),
                      array("i", (self.c[i] for i in keep)))
        if self.b is not None:
            off = self.off
            out.b = array("i", (x for i in keep for x in self.b[off[i]:off[i + 1]]))
            out.off = array("i", accumulate((off[i + 1] - off[i] for i in keep), initial=0))
        return out

    def column(self, name: str) -> pa.Array:
        """t, a or c as an Arrow array of the same memory, for a query on the rows."""
        values = getattr(self, name)
        return pa.Array.from_buffers(pa.int32(), len(values), [None, pa.py_buffer(values)])

    def n_trees(self) -> int:
        """How many different trees the rows are of."""
        return pc.count_distinct(self.column("t")).as_py() if len(self) else 0

    def _row(self, i) -> Result:
        binding = list(self.b[self.off[i]:self.off[i + 1]]) if self.b is not None else []
        return Result(self.t[i], self.a[i], self.c[i], binding)

    def __getitem__(self, i):
        if isinstance(i, slice):
            return [self._row(k) for k in range(*i.indices(len(self.t)))]
        if i < 0:
            i += len(self.t)
        if not 0 <= i < len(self.t):
            raise IndexError(i)
        return self._row(i)

    def __iter__(self):
        return (self._row(i) for i in range(len(self.t)))

    def __getstate__(self):
        return (self.t, self.a, self.c, self.b, self.off)

    def __setstate__(self, state):
        self.t, self.a, self.c, self.b, self.off = state


CARET = re.compile(r"(?<=[^\[(|\\])\^")


def literal_carets(pattern: str) -> str:
    """A ``^`` that follows a character is part of a label (IPCHG morphology:
    ``N^A^SG``, ``(N|D)^D^SG``), not an anchor. Kept as regex: ``^`` at the
    start, after ``(`` or ``|``, in ``[^...]`` and after a backslash."""
    return CARET.sub(r"\^", pattern)


class Corpus:
    """An opened index. Thread-safe for concurrent queries (one cursor each)."""

    def __init__(self, path: str | Path, threads: int | None = None,
                 memory_limit: str | None = None, temp_dir: str | Path | None = None,
                 max_temp: str | None = None):
        self.path = Path(path)
        self.info = {}
        try:
            self.con = duckdb.connect(str(self.path), read_only=True)
        except duckdb.OutOfMemoryException:
            raise
        except duckdb.Error as e:
            raise self._cannot_open(e) from None
        if threads:
            self.con.execute(f"SET threads = {int(threads)}")
        # where DuckDB spills to disk when a query exceeds the memory limit
        # (default: next to the index, which may be read-only on a server);
        # the web server gives each worker process a directory of its own
        temp_dir = temp_dir or os.environ.get("TBS_TEMP_DIR")
        if temp_dir:
            self._spill_to(str(temp_dir))
        self.set_limits(memory_limit, max_temp)
        # a second wall: from here on DuckDB reads and writes no file but the
        # index and its own temporary ones, whatever the SQL says
        if self.SHUT:
            self.con.execute("SET enable_external_access = false")
        try:
            self._load()
        except duckdb.OutOfMemoryException:
            self.con.close()
            raise
        except duckdb.Error as e:              # tables that are not there, or not readable
            self.con.close()
            raise self._cannot_open(e) from None
        except IndexProblem:
            self.con.close()
            raise

    def _spill_to(self, folder: str):
        """The folder for temporary files. An index that this process has open
        already keeps the one it has (one database with one set of settings,
        whose folder is fixed once other files are shut off)."""
        try:
            self.con.execute("SET temp_directory = ?", [folder])
        except duckdb.PermissionException:
            pass

    def _load(self):
        """What is kept of the index while it is open; an IndexProblem if it
        is not one this version reads."""
        self.info = {k: json.loads(v) for k, v in self.con.execute("SELECT key, value FROM info").fetchall()}
        schema = self.info.get("schema_version")
        if schema != SCHEMA_VERSION:
            newer = isinstance(schema, int) and schema > SCHEMA_VERSION
            raise self._problem("newer" if newer else "old",
                                f"{self.path} was built by {'a newer' if newer else 'an older'} version of "
                                f"Treebank Studio (schema {schema}, need {SCHEMA_VERSION})")
        if self.info.get("synced") or self.info.get("stale_strings"):
            # changed in place by a sync (Treebank Studio 0.3.0's live
            # indexes, set aside on the branch live-index): its strings, tree
            # numbers and order are not what this version expects, so it is
            # rebuilt like an index of an older version
            raise self._problem("old", f"{self.path} was synced by Treebank Studio 0.3.0, which this "
                                "version does not read")
        self.labels = dict(self.con.execute("SELECT label_id, label FROM labels").fetchall())
        ignore = set(self.info.get("ignore_labels", []))
        self.ignored_label_ids = {i for i, l in self.labels.items() if l in ignore}
        self._words = None
        self._lemmas = None
        self._tokens = None
        self._tree_hits: dict[TreePattern, bytearray] = {}      # tree_hits: the last patterns
        self._lock = threading.Lock()
        cols = [d[0] for d in self.con.execute("SELECT * FROM texts LIMIT 0").description]
        # attributes of a text, plus attributes of single trees (e.g. a PCEEC
        # letter's author and year); a tree's own value wins over its text's
        self.tree_attributes = list(self.info.get("tree_attributes", []))
        self.text_attributes = [c for c in cols if c not in ("text_no", "file")]
        self.text_attributes += [a for a in self.tree_attributes if a not in self.text_attributes]
        self.texts = {r[0]: dict(zip(cols, r)) for r in self.con.execute("SELECT * FROM texts").fetchall()}
        self.checks = self.info.get("checks", {})
        # whether any tree has an ID: then the tables have a column for it
        self.has_tree_ids = self.con.execute(
            "SELECT 1 FROM trees WHERE tree_ref <> '' LIMIT 1").fetchone() is not None
        # the 2015 text statistics, used only with --legacy (Q9, Q10)
        lcols = [d[0] for d in self.con.execute("SELECT * FROM texts_legacy LIMIT 0").description]
        self.texts_legacy = {r[0]: {**self.texts[r[0]], **dict(zip(lcols, r))}
                             for r in self.con.execute("SELECT * FROM texts_legacy").fetchall()}

    def close(self):
        self.con.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- value lookups ------------------------------------------------------

    def tree_attrs(self, tree_ids) -> dict[int, dict[str, str]]:
        """Tree-level attributes for some trees (empty if the corpus has none)."""
        if not self.tree_attributes or not tree_ids:
            return {}
        cols = ", ".join(map(column_name, self.tree_attributes))
        out = {}
        cur = self.con.cursor()
        try:
            ids = sorted(set(tree_ids))
            for i in range(0, len(ids), 10000):
                chunk = ",".join(map(str, ids[i:i + 10000]))
                for row in cur.execute(f"SELECT tree_id, {cols} FROM tree_attrs WHERE tree_id IN ({chunk})").fetchall():
                    out[row[0]] = dict(zip(self.tree_attributes, row[1:]))
        finally:
            cur.close()
        return out

    @property
    def has_lemmas(self) -> bool:
        """Whether any word that is not punctuation or a code has a lemma.
        (FarPaHC's lemma separator only splits punctuation such as .-.)"""
        if not hasattr(self, "_has_lemmas"):
            self._has_lemmas = bool(self.con.execute(
                "SELECT 1 FROM nodes WHERE lemma_id IS NOT NULL AND NOT ignored LIMIT 1").fetchone())
        return self._has_lemmas

    @property
    def lemma_texts(self) -> tuple[int, int]:
        """(texts with lemmas, texts): a text counts if at least half of its
        words have a lemma. In the IPCHG only some texts are lemmatized
        (98 of 145), so the Lemmas checkbox can show nothing for the first
        results. As the index has it, or counted for one built before it had
        it: that reads all words, seconds in a very large corpus."""
        if not hasattr(self, "_lemma_texts"):
            stored = self.info.get("lemma_texts")
            if stored is None:
                cur = self.con.cursor()
                try:
                    stored = lemmatized_texts(cur)
                finally:
                    cur.close()
            self._lemma_texts = (stored, len(self.texts))
        return self._lemma_texts

    def where_sql(self, where, tree_id_col: str) -> str:
        """SQL condition on a tree id column for a query's where: lines. A
        text attribute is tested on the text; an attribute of single trees
        (e.g. a PCEEC letter's author_sex) on the tree's own value, or its
        text's value where the tree has none, as in the output columns.
        Patterns are Python regular expressions on the whole value, so the
        matching values are found here and the SQL lists them."""
        def ok(value, pattern, negated):
            return bool(re.fullmatch(pattern, str(value or ""))) != negated
        conds = []
        for attr, pattern, negated, n in where:
            if isinstance(pattern, TreePattern):         # 'tree id ...', 'tree treeid ...'
                conds.append(trees_sql("tr.tree_id", self.tree_hits(pattern, negated, n)))
                continue
            text_nos = [no for no, t in self.texts.items() if ok(t.get(attr), pattern, negated)]
            on_text = f"tr.text_no IN {_ids(text_nos)}"
            if attr in self.tree_attributes:
                col = column_name(attr)
                values = [v for (v,) in self.con.execute(
                    f"SELECT DISTINCT {col} FROM tree_attrs WHERE coalesce({col}, '') <> ''").fetchall()]
                keep = [v for v in values if ok(v, pattern, negated)]
                lit = "(" + ",".join("'" + str(v).replace("'", "''") + "'" for v in keep) + ")" if keep else "(NULL)"
                conds.append(f"(CASE WHEN coalesce(ta.{col}, '') <> '' THEN ta.{col} IN {lit} "
                             f"ELSE {on_text} END)")
            else:
                conds.append(on_text)
        join = " LEFT JOIN tree_attrs ta USING (tree_id)" if any(a in self.tree_attributes for a, *_ in where) else ""
        return (f"{tree_id_col} IN (SELECT tr.tree_id FROM trees tr{join} WHERE "
                + " AND ".join(conds) + ")")

    def tree_hits(self, p: TreePattern, negated: bool = False, line: int | None = None) -> bytearray:
        """1 for every tree (by number) whose ID or treeid matches a pattern
        (with ``negated``: does not match), tested once per tree. An ID
        pattern that is neither a regular expression nor an ID of this
        corpus is an error (not in checks on a few trees: HINTS)."""
        with self._lock:
            hits = self._tree_hits.get(p)
        if hits is None:
            m = p.matcher()
            cur = self.con.cursor()
            try:
                [(most,)] = cur.execute("SELECT coalesce(max(tree_id), 0) FROM trees").fetchall()
                hits = bytearray(most + 1)
                cur.execute("SELECT tree_id, tree_ref FROM trees" if p.what == "id" else
                            "SELECT tree_id, tree_id::VARCHAR FROM trees")
                while rows := cur.fetchmany(100_000):        # not all at once: there can be many millions
                    for t, ref in rows:
                        if m(ref or ""):
                            hits[t] = 1
            finally:
                cur.close()
            if p.error() and 1 not in hits and self.HINTS:
                raise PacqlError(f"invalid regular expression {p.text!r}: {p.error()} (and no tree of this "
                                 f"corpus has it as its ID){_star_hint(p.text)}", line)
            with self._lock:
                if len(self._tree_hits) >= 32:
                    self._tree_hits.clear()
                self._tree_hits[p] = hits
        if not negated:
            return hits
        # number 0 is no tree (the first is 1)
        return bytearray(1) + hits[1:].translate(bytes([1, 0]) + bytes(254))

    def where_trees(self, where) -> dict[int, tuple[int, int]] | None:
        """For the summary: per text, the number of trees and words that a
        query's where: and inid lines (pacql.searched) keep (None: no such lines)."""
        if not where:
            return None
        out = {}
        cur = self.con.cursor()
        try:
            for text_no, trees, words in cur.execute(
                    "SELECT tr.text_no, count(*), sum(tr.treewords) FROM trees tr WHERE "
                    + self.where_sql(where, "tr.tree_id") + " GROUP BY tr.text_no").fetchall():
                out[text_no] = (trees, int(words or 0))
        finally:
            cur.close()
        return out

    def tree_texts(self) -> array:
        """The text number of every tree: tree_texts()[tree_id]. Kept once
        per corpus (4 bytes per tree), for the summary."""
        with self._lock:
            if getattr(self, "_tree_texts", None) is None:
                # as arrays: a very large corpus has many millions of trees
                cur = self.con.cursor()
                try:
                    rows = cur.sql("SELECT tree_id, text_no FROM trees ORDER BY tree_id").to_arrow_table()
                finally:
                    cur.close()
                trees, text_nos = _int32(rows.column(0)), _int32(rows.column(1))
                if len(trees) and (trees[0], trees[-1]) != (1, len(trees)):     # not 1, 2, 3, ...
                    out = array("i", [0]) * (trees[-1] + 1)
                    for t, text_no in zip(trees, text_nos):
                        out[t] = text_no
                else:
                    out = array("i", [0]) + text_nos
                self._tree_texts = out
        return self._tree_texts

    def attribute(self, text_no: int, tree_attrs: dict | None, name: str, legacy=False) -> str:
        """Value of an attribute for one tree: the tree's own value if it has
        one, else its text's."""
        if tree_attrs:
            v = tree_attrs.get(name)
            if v not in (None, ""):
                return str(v)
        t = (self.texts_legacy if legacy else self.texts)[text_no]
        return str(t.get(name, "") or "")

    def _problem(self, kind: str, what: str) -> IndexProblem:
        """The problem with how to rebuild this index: a corpus the user
        added is rebuilt by its id; any other index from its manifest. The
        user's are the ones in their index folder: an index elsewhere can be of
        a corpus with the same id."""
        from . import indexfiles, local
        cid = self.info.get("corpus_id")
        mine = False
        try:
            if self.path.resolve().parent == local.index_dir().resolve():
                cid = cid or (indexfiles.parse(self.path.name) or (None,))[0]
                mine = cid in local.registry()
        except Exception:
            pass
        if mine:
            advice = f"rebuild it with: treebankstudio corpus reindex {cid} (or Rebuild on the Corpora page)"
        else:
            advice = f"rebuild it with: tbs index <manifest of {cid or 'the corpus'}>"
        if kind == "newer":
            advice = "update Treebank Studio, or " + advice
        elif kind in ("missing", "unreadable", "busy"):
            advice = "try again when it has finished" if kind == "busy" else ""
        return IndexProblem(kind, what, advice, cid if mine else None)

    def _cannot_open(self, e: Exception) -> IndexProblem:
        """DuckDB's error on opening or reading the file, as a problem with
        the index."""
        first = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
        if not self.path.exists():
            return self._problem("missing", f"no such index file: {self.path}")
        if self.path.is_dir():
            return self._problem("missing", f"{self.path} is a folder, not an index file")
        if not os.access(self.path, os.R_OK):
            return self._problem("unreadable", f"no permission to read {self.path}")
        if "could not set lock" in first.lower():
            return self._problem("busy", f"another program is writing to {self.path}")
        return self._problem("damaged", f"{self.path} is damaged or not an index of Treebank Studio ({first})")

    def _fetch(self, sql):
        cur = self.con.cursor()      # one cursor per call: safe across threads
        try:
            return cur.execute(sql).fetchall()
        finally:
            cur.close()

    @property
    def words(self):
        with self._lock:
            if self._words is None:
                self._words = dict(self._fetch("SELECT word_id, word FROM words"))
        return self._words

    @property
    def tokens(self):
        """The words of the text column (split words rejoined), by token_id."""
        with self._lock:
            if self._tokens is None:
                self._tokens = dict(self._fetch("SELECT token_id, token FROM textwords"))
        return self._tokens

    def token_ids(self, pattern, dialect, nocase=False):
        return self._vocab_ids(self.tokens, pattern, dialect, nocase)

    def _vocab_ids(self, vocab, pattern, dialect, nocase):
        """The ids of the words (tokens, lemmas) a word pattern matches; with
        '!' (pacql.negated_word) the others. As the ids are of words that
        exist, '!w' also needs a word there: a node without one never
        matches (SQL: col IN ids, never NULL)."""
        negated, pattern = negated_word(pattern, dialect)
        m = self._regex(pattern, dialect, "leaf", nocase)
        return [i for i, w in vocab.items() if bool(m(w)) != negated]

    @property
    def lemmas(self):
        with self._lock:
            if self._lemmas is None:
                self._lemmas = dict(self._fetch("SELECT lemma_id, lemma FROM lemmas"))
        return self._lemmas

    def warm(self):
        """Load what a first query would otherwise load (the word, text-word
        and lemma lists), so that it runs at full speed. The web server's
        workers do this for every corpus when they start (web/workers.py)."""
        self.words, self.tokens, self.lemmas, self.has_lemmas

    @staticmethod
    def _regex(pattern: str, dialect: Dialect, kind: str, nocase: bool = False):
        try:
            if kind == "label":
                # 2015: '^{}$'.format(p) with re.match -> top-level | not anchored (Q2)
                if not dialect.legacy:
                    pattern = literal_carets(pattern)
                rx = re.compile(f"^{pattern}$" if dialect.loose_alternation else f"^(?:{pattern})$")
                return rx.match
            # nocase: a word or string in single quotes ('lord', 'í gær')
            rx = re.compile(pattern if dialect.leaf_prefix_match else f"(?:{pattern})",
                            re.IGNORECASE if nocase else 0)
            return rx.match if dialect.leaf_prefix_match else rx.fullmatch   # Q3
        except re.error as e:
            hint = _empty_hint(pattern) or _star_hint(pattern, word=kind != "label")
            raise PacqlError(f"invalid regular expression {pattern!r}: {e}{hint}") from None

    def label_ids(self, pattern, dialect):
        """Label ids matching a pattern. Outside --legacy, ignored labels
        (punctuation, CODE) are matched only when the query names them:
        exactly (',') or with a pattern that matches nothing else ('\\.',
        '[,.]'). So '.*' skips commas but ',' finds them (Q7). Note that '.'
        is a regex for any one character: it matches the period (named
        exactly) and the labels C, P, Q, but not ',' or ';'."""
        if dialect.label_negation and pattern.startswith("!"):
            # '!PRO.*' (not CorpusSearch's '!PRO*', which means no such
            # node): a label that does not
            # match, of those '.*' matches (so not punctuation or codes,
            # unless the pattern after '!' is about them)
            rest = set(self.label_ids(pattern[1:], dialect))
            return [i for i in self.label_ids(".*", dialect) if i not in rest]
        m = self._regex(pattern, dialect, "label")
        ids = [i for i, l in self.labels.items() if m(l)]
        if dialect.skip_ignored:
            kept = [i for i in ids if i not in self.ignored_label_ids
                    or self.labels[i] == pattern]
            if any(i not in self.ignored_label_ids for i in kept):
                return kept
        return ids

    def word_ids(self, pattern, dialect, nocase=False):
        return self._vocab_ids(self.words, pattern, dialect, nocase)

    def empty_ids(self, spec):
        """Word ids for 'A idomsempty SPEC' (pacql.empty_category_regex):
        the same in every dialect, written as in the corpus."""
        rx = re.compile(f"(?:{empty_category_regex(spec)})")
        return [i for i, w in self.words.items() if rx.fullmatch(w)]

    def empty_categories(self) -> list[str]:
        """The kinds of empty category in the corpus, without indices
        ('*T*', '*ICH*', '*pro*', '0', ...), for messages."""
        if not hasattr(self, "_empty_kinds"):
            # plain kinds only: annotators' notes such as '*XXX*-laga-ath'
            # are left out of the list
            plain = re.compile(r"\*[A-Za-z]*\*|\*|0")
            kinds = {re.sub(r"[-=]\d+$", "", w) for w in self.words.values()}
            self._empty_kinds = sorted(k for k in kinds if plain.fullmatch(k))
        return self._empty_kinds

    def lemma_ids(self, pattern, dialect, nocase=False):
        return self._vocab_ids(self.lemmas, pattern, dialect, nocase)

    def has_word_with_label(self, words, labels, lemma=False) -> bool:
        """Whether some node with one of these labels has one of these words
        (ids; lemmas with ``lemma``) right under it."""
        cur = self.con.cursor()
        try:
            return cur.execute(f"SELECT 1 FROM nodes WHERE {'lemma_id' if lemma else 'word_id'} IN {_ids(words)} "
                               f"AND label_id IN {_ids(labels)} LIMIT 1").fetchone() is not None
        finally:
            cur.close()

    def set_limits(self, memory_limit: str | None = None, max_temp: str | None = None):
        """DuckDB's memory limit and the most it may spill to disk (beyond
        that a query fails with duckdb.OutOfMemoryException). Can be raised
        while a query runs on another cursor, and the running query gets the
        new limits (the web server's heavy lane, web/jobs.py)."""
        cur = self.con.cursor()
        try:
            if memory_limit:
                cur.execute("SET memory_limit = ?", [memory_limit])
            if max_temp:
                cur.execute("SET max_temp_directory_size = ?", [max_temp])
        finally:
            cur.close()

    # -- running --------------------------------------------------------------

    def parse(self, query: str, dialect: Dialect = DEFAULT, define_files=None) -> Query:
        """``define_files``: see pacql.parse (None: no 'define: FILE')."""
        return pacql.parse(query, dialect, self.text_attributes, self.info.get("text_key") or None,
                           define_files)

    def run(self, query: str | Query, dialect: Dialect = DEFAULT,
            timeout: float | None = None, on_progress=None,
            cancel: threading.Event | None = None, max_results: int | None = None,
            define_files=None, on_estimate=None) -> "ResultSet":
        """Run a query. ``timeout`` (seconds) and ``cancel`` (set it from
        another thread) stop it with QueryCancelled; ``on_progress`` gets 0-100;
        ``on_estimate`` gets an Estimate now and then if the search is a long one.
        One that would clearly pass ``timeout`` or ``max_results`` is stopped
        early with TooBroad;
        ``define_files``: see pacql.parse. A query that runs out of memory in
        one piece is run again slice by slice, which needs much less; if that
        is not enough either: duckdb.OutOfMemoryException."""
        q = query if isinstance(query, Query) else self.parse(query, dialect, define_files)
        sql, plans = compile_query(self, q, dialect, combined=self.COMBINED)
        tables = []
        # bounded inside the query, before anything is fetched
        limited = sql and sql + (f"\nLIMIT {int(max_results) + 1}" if max_results else "")
        start = time.monotonic()
        if sql and (on_progress or on_estimate and len(self._slices()) > self.SLICES):
            # most queries take well under a second: run them in one piece
            # (slicing costs 10-50%); only a query still running after
            # FIRST_TRY seconds is restarted slice by slice, with progress;
            # so is one that runs out of memory before that
            first = min(timeout, self.FIRST_TRY) if timeout else self.FIRST_TRY
            try:
                if not first:                       # FIRST_TRY = 0: always slice
                    raise QueryCancelled("sliced")
                tables = [self._run_sql(limited, first, None, cancel)]
            except QueryCancelled:
                if cancel is not None and cancel.is_set():
                    raise
                if timeout and timeout <= self.FIRST_TRY:
                    raise QueryCancelled(f"query stopped after {timeout} s") from None
                tables = self._run_sliced(q, dialect, timeout, on_progress, cancel, max_results, start, on_estimate)
            except duckdb.OutOfMemoryException:
                tables = self._run_sliced(q, dialect, timeout, on_progress, cancel, max_results, start, on_estimate)
        elif sql:
            try:
                tables = [self._run_sql(limited, timeout, None, cancel)]
            except duckdb.OutOfMemoryException:
                tables = self._run_sliced(q, dialect, timeout, None, cancel, max_results, start)
        if max_results and sum(t.num_rows for t in tables) > max_results:
            raise TooManyResults(max_results)
        results = Results.from_arrow(pa.concat_tables(tables)) if tables else Results()
        rs = ResultSet(self, q, plans, results, dialect, sql)
        if q.filter_text and len(results):
            rs.results = rs.text_filtered()
        return rs


    SLICES = 40
    # Errors that judge a pattern by the corpus's labels ("'IP*' matches no
    # label", "matches no label but matches words"). Off for checks run on a
    # few trees (check.py), where a pattern that matches nothing is normal.
    HINTS = True
    # the treeid of each tree, if not its number in the index: an index of
    # only some of the trees of files searched (filesearch.py)
    tree_numbers: dict[int, int] | None = None
    SHUT = True         # no other files for DuckDB while an index is open (off only in tests)
    COMBINED = True     # all coding combinations in one SQL (compile_combined)
    FIRST_TRY = 1.0     # seconds before a query is restarted slice by slice
    STEP = 0.7      # seconds per step of a sliced run
    TRIAL_FROM = 10.0   # seconds a sliced run should still take for a trial to be made first
    TRIAL_PLACES = 8    # parts of the corpus the trial looks at
    RETRY_STEP = 2.0    # a step that runs out of memory within this many seconds is tried again, half as long;
    SLOW_RETRIES = 2    # after more seconds, a quarter as long, and only so many times in a search

    def _slices(self) -> list[tuple[int, int, float]]:
        """The trees in runs of about equal numbers of nodes (indexer.tree_slices):
        as the index has them, or worked out for one built before it had them."""
        if getattr(self, "_slice_bounds", None) is None:
            stored = self.info.get("slices")
            self._slice_bounds = ([tuple(b) for b in stored] if stored
                                  else tree_slices(self.con.cursor(), self.SLICES))
        return self._slice_bounds

    def _run_sliced(self, q, dialect, timeout, on_progress, cancel, max_results, started=None, on_estimate=None):
        """Run a query slice by slice of the corpus, reporting the share of
        nodes done (DuckDB's own estimates are too rough for these joins).
        Each slice is a range of whole trees and results are ordered by tree,
        so the rows are the same as from a single run. A query whose first
        slice is fast runs the rest in one go. A step of several slices that
        runs out of memory is tried again with fewer (RETRY_STEP,
        SLOW_RETRIES), and no later step is longer than that. One slice is
        not divided: what fails there is mostly a single large tree. ``started``: when the timeout began (the
        first, unsliced try).

        If it turns out to take long (TRIAL_FROM), it goes on at some places
        spread over the corpus, since texts differ and the first ones say
        little about the rest. From them the time and the number of results
        are estimated, and a search that would clearly pass a limit is
        stopped. What the trial has searched is not searched again."""
        sql, _ = compile_query(self, q, dialect, ranged=True, combined=self.COMBINED)
        slices = self._slices()
        share = [0.0] + [s[2] for s in slices]                   # of the nodes before each slice, and all
        started = started or time.monotonic()
        steps: list[tuple[float, float, int]] = []               # seconds, share, rows
        tables = {}                                              # first slice -> rows
        most = len(slices)  # slices per step; fewer once a step ran out of memory
        slow = 0            # steps that did so late
        rows, done = 0, 0.0

        def step(i, last):
            """Search the slices i to last, or fewer; the first not searched."""
            nonlocal most, slow, rows, done
            if max_results and rows > max_results:
                return i                        # too many already
            while True:
                last = min(last, i + most - 1)
                left = None
                if timeout:
                    left = timeout - (time.monotonic() - started)
                    if left <= 0:
                        raise QueryCancelled(f"query stopped after {timeout} s")
                if cancel is not None and cancel.is_set():
                    raise QueryCancelled("query cancelled")
                limit = f"\nLIMIT {int(max_results) - rows + 1}" if max_results else ""
                t0 = time.monotonic()
                try:
                    found = self._run_sql(sql + limit, left, None, cancel, {"lo": slices[i][0], "hi": slices[last][1]})
                    break
                except QueryCancelled as e:
                    if "stopped after" in str(e):
                        raise QueryCancelled(f"query stopped after {timeout} s") from None
                    raise
                except duckdb.OutOfMemoryException:
                    # a slow failure has filled the disk it may use, and doing
                    # that again for every halving held a worker for minutes
                    # (a broad precedes chain: 47 s -> 244 s)
                    late = time.monotonic() - t0 > self.RETRY_STEP
                    slow += late
                    if last == i or slow > self.SLOW_RETRIES:
                        raise
                    most = max(1, (last - i + 1) // (4 if late else 2))
            tables[i] = found
            rows += found.num_rows
            steps.append((time.monotonic() - t0, share[last + 1] - share[i], found.num_rows))
            done += steps[-1][1]
            if on_progress and not (max_results and rows > max_results):
                on_progress(min(100.0 * done, 100.0))
            return last + 1

        def pace():
            """(seconds every step costs, seconds per share of the corpus).
            A step costs a fixed overhead (planning the SQL: 0.5 s for a query
            with 20 coding combinations) plus work in proportion to its share.
            The first step is one small slice, so it is mostly overhead."""
            overhead = planning if planning is not None else 0.8 * min(t for t, _, _ in steps)
            return overhead, max(sum(t for t, _, _ in steps) - len(steps) * overhead, 0.0) / done

        def estimate():
            overhead, work = pace()
            left = work * (1 - done)
            left += overhead * (len(todo) + left / max(self.STEP, 3 * overhead))
            return Estimate(left, round(rows + density * (1 - done)))

        planning = density = None       # known once there was a trial
        todo = [(0, len(slices) - 1)]   # the parts not searched yet, first and last slice
        while todo and not (max_results and rows > max_results):
            i, end = todo[0]
            last = i
            if steps:
                # Steps take about STEP seconds, or 3 times the overhead if
                # that is more, so that the overhead stays a small part of the
                # total; a query whose remaining work is small runs the rest
                # at once.
                overhead, work = pace()
                target = max(self.STEP, 3 * overhead)
                if (density is None and overhead + work * (1 - done) > self.TRIAL_FROM
                        and end - i + 1 >= 2 * self.TRIAL_PLACES):
                    before, todo = len(steps), self._trial(step, steps, i, end)
                    if max_results and rows > max_results:
                        break
                    t0 = time.monotonic()               # no trees: what a step costs before it has done anything
                    self._run_sql(sql, None, None, cancel, {"lo": 0, "hi": -1})
                    planning = min(time.monotonic() - t0, 0.9 * min(t for t, _, _ in steps))
                    density = sum(n for _, _, n in steps[before:]) / sum(x for _, x, _ in steps[before:])
                    guess = estimate()
                    self._stop_if_too_broad(q, guess, timeout, started, max_results)
                    if on_estimate:
                        on_estimate(guess)
                    continue
                if overhead + work * (share[end + 1] - share[i]) < max(1.0, target):
                    last = end
                else:
                    while last < end and overhead + (share[last + 1] - share[i]) * work < target:
                        last += 1
            i = step(i, last)
            todo[:1] = [(i, end)] if i <= end else []
            if density is not None and on_estimate and todo:
                on_estimate(estimate())
        return [tables[i] for i in sorted(tables)]

    def _trial(self, step, steps, first: int, end: int) -> list[tuple[int, int]]:
        """Search some slices at each of TRIAL_PLACES between first and end;
        the parts left between them. One slice at the first place, then more
        while that is quick: short steps say little about how fast long ones are."""
        n, size = end - first + 1, 1
        todo, at = [], first
        for k in range(self.TRIAL_PLACES):
            i = first + int((k + 0.5) * n / self.TRIAL_PLACES)
            after = step(i, i + size - 1)
            if i > at:
                todo.append((at, i - 1))
            at = after
            if steps[-1][0] < self.STEP / 2:
                size = min(2 * size, max(1, n // (8 * self.TRIAL_PLACES)))
        return todo + [(at, end)]

    @staticmethod
    def _stop_if_too_broad(q, guess: Estimate, timeout, started, max_results):
        """The number of results was at most 1.2 times too high in tests on
        real corpora; the time depends on what else the computer does."""
        time_left = timeout - (time.monotonic() - started) if timeout else None
        limits = []
        if time_left is not None and guess.left > 2 * time_left:
            limits.append(about_time(timeout))
        if max_results and guess.results > 1.5 * max_results:
            limits.append(f"{about(max_results)} results")
        if not limits:
            return
        raise TooBroad(f"This search is too broad: a trial on a small part of the corpus shows that it would take about "
                       f"{about_time(guess.left)} and have about {about(guess.results)} results. "
                       f"The limit here is {' and '.join(limits)}. {advice(q)}")

    def _run_sql(self, sql, timeout=None, on_progress=None, cancel=None, params=None):
        cur = self.con.cursor()
        if on_progress:
            # per connection; query_progress() reports only with the bar enabled.
            # DuckDB's estimates for these joins are rough (see web/static/app.js)
            cur.execute("SET enable_progress_bar = true")
            cur.execute("SET enable_progress_bar_print = false")
            cur.execute("SET progress_bar_time = 0")
        try:
            return _execute(cur, sql, timeout, on_progress, cancel, params)
        finally:
            cur.close()


def _execute(cur, sql, timeout, on_progress, cancel=None, params=None) -> pa.Table:
    """Run with optional timeout, cancel event and progress callback (0-100).
    The rows come back as an Arrow table (see Results)."""
    done = threading.Event()
    timed_out = []

    def watch():
        start = time.monotonic()
        while not done.wait(0.05):
            if cancel is not None and cancel.is_set():
                cur.interrupt()
                return
            if on_progress:
                try:
                    p = cur.query_progress()
                    if p is not None and p >= 0:
                        on_progress(p)
                except duckdb.Error:
                    pass
            if timeout and time.monotonic() - start > timeout:
                timed_out.append(True)
                cur.interrupt()
                return

    watcher = None
    if timeout or on_progress or cancel is not None:
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
    try:
        with warnings.catch_warnings():      # DuckDB: "makes an extra copy" (small here)
            warnings.simplefilter("ignore")
            return (cur.execute(sql, params) if params else cur.execute(sql)).to_arrow_table()
    except duckdb.InterruptException:
        raise QueryCancelled(f"query stopped after {timeout} s" if timed_out else "query cancelled") from None
    finally:
        done.set()
        if watcher:
            watcher.join()   # never leave a thread inside DuckDB at interpreter exit


# -- compilation ----------------------------------------------------------------
#
# Speed: a query only needs to *list* the nodes that appear in its output (the
# anchor and nodes named under 'meta: node ...'). All other named nodes only
# need to *exist*, so they are tested with nested EXISTS subqueries instead of
# being joined. DuckDB turns each EXISTS into a semi-join over distinct values,
# so a chain of n patterns costs about n scans instead of the product of all
# candidate combinations (the cause of the 2015 hangs, P3).

@dataclass
class Plan:
    nodes: list[str]          # nodes listed in the output: anchor first, then meta nodes
    sql: str | None           # None if some pattern matches nothing


LONG_NOT_IN = 30


def _ids(ids, negated: bool = False):
    """The right side of IN, or with ``negated`` of NOT IN. DuckDB hashes a
    list of constants for IN, but checks NOT IN one constant at a time for
    every row: the 35,000 word ids that a broad 'idomsleaf' pattern leaves
    out took 16 s. A longer NOT IN list is therefore given as a subquery,
    which is hashed (it has no NULLs, so NOT IN means the same). Not for
    IN: there the subquery is up to 3 times slower than the constants; and
    not for the labels of idomsmod, a list of labels being short."""
    if not ids:
        return "(NULL)"
    if negated and len(ids) > LONG_NOT_IN:
        return "(SELECT unnest([" + ",".join(map(str, ids)) + "]))"
    return "(" + ",".join(map(str, ids)) + ")"


def _idx(dialect: Dialect) -> tuple[str, str]:
    """The index columns (label, word) for sameindex and idomsviatrace. The
    default dialect reads an index as CorpusSearch does: after the last '-'
    or '=' (gapping, IP-MAT=4), and on a word only an empty category's; the
    2015 dialect read '-' only, on any word."""
    return ("idx_label", "idx_leaf") if dialect.legacy else ("idx_label_cs", "idx_leaf_cs")


def relation_sql(op: str, a: str, b: str, dialect: Dialect, n: int | None = None,
                 via_ids=None) -> str:
    """SQL condition for 'a op b' between node aliases a and b (same tree);
    n is the position for idomsnumber, via_ids the label ids allowed in
    between for idomsmod, or the word ids of the kind of trace for
    idomsviatrace."""
    if op == "idoms":
        return f"{b}.parent = {a}.pre"
    # Q7: skip ignored nodes (punctuation, CODE) as CorpusSearch does; if the
    # query asks for an ignored node itself (IP-MAT idomslast .), use its
    # plain position
    skip = dialect.skip_ignored
    if op == "idomsfirst":
        if not skip:
            return f"{b}.parent = {a}.pre AND {b}.rank = 0"
        return (f"{b}.parent = {a}.pre AND "
                f"(CASE WHEN {b}.ignored THEN {b}.rank = 0 ELSE {b}.crank = 0 END)")
    if op == "idomsnumber":
        # the n-th child, counting from 1 and skipping ignored nodes, as
        # CorpusSearch's iDomsNumber (iDomsNumber 1 = iDomsFirst)
        if not skip:
            return f"{b}.parent = {a}.pre AND {b}.rank = {n - 1}"
        return (f"{b}.parent = {a}.pre AND "
                f"(CASE WHEN {b}.ignored THEN {b}.rank = {n - 1} ELSE {b}.crank = {n - 1} END)")
    if op == "idomslast":
        if not skip:
            return f"{b}.parent = {a}.pre AND {b}.rank = {a}.nchildren - 1"
        return (f"{b}.parent = {a}.pre AND (CASE WHEN {b}.ignored THEN {b}.rank = {a}.nchildren - 1"
                f" ELSE {b}.crank = {a}.nchildren_c - 1 END)")
    if op == "idomsonly":
        if not skip:
            return f"{b}.parent = {a}.pre AND {a}.nchildren = 1"
        return (f"{b}.parent = {a}.pre AND (CASE WHEN {b}.ignored THEN {a}.nchildren = 1"
                f" ELSE {a}.nchildren_c = 1 END)")
    if op == "idomsmod":
        # a dominates b, and every node on the path between them has one of
        # the given labels (none in between: a immediately dominates b), as
        # CorpusSearch's iDomsMod
        m = f"m_{a}_{b}"
        other = f" AND {m}.label_id NOT IN {_ids(via_ids)}" if via_ids else ""
        return (f"{b}.pre > {a}.pre AND {b}.pre <= {a}.last AND NOT EXISTS (SELECT 1 FROM nodes {m} "
                f"WHERE {m}.tree_id = {a}.tree_id AND {m}.pre > {a}.pre AND {m}.pre < {b}.pre "
                f"AND {m}.last >= {b}.pre{other})")
    if op == "doms":
        return f"{b}.pre > {a}.pre AND {b}.pre <= {a}.last"
    if op == "domslocal":
        # a dominates b, and no node strictly between them has one of the
        # given labels: domslowest with the labels
        # written in the line instead of a's pattern. A label pattern that
        # matches nothing blocks nothing (IN (NULL) holds for no row)
        m = f"m_{a}_{b}"
        return (f"{b}.pre > {a}.pre AND {b}.pre <= {a}.last AND NOT EXISTS (SELECT 1 FROM nodes {m} "
                f"WHERE {m}.tree_id = {a}.tree_id AND {m}.pre > {a}.pre AND {m}.pre < {b}.pre "
                f"AND {m}.last >= {b}.pre AND {m}.label_id IN {_ids(via_ids or [])})")
    if op == "domslowest":
        # a dominates b, and no node between them matches a's pattern: a is
        # the lowest such node above b. via_ids is the
        # test for a node a's name can be (_via); as idomsmod's NOT EXISTS,
        # with a's labels instead of the ones not allowed
        m = f"m_{a}_{b}"
        block = via_ids(m)
        return (f"{b}.pre > {a}.pre AND {b}.pre <= {a}.last AND NOT EXISTS (SELECT 1 FROM nodes {m} "
                f"WHERE {m}.tree_id = {a}.tree_id AND {m}.pre > {a}.pre AND {m}.pre < {b}.pre "
                f"AND {m}.last >= {b}.pre" + (f" AND {block}" if block else "") + ")")
    if op == "idomsviatrace":
        # CorpusSearch's iDomsViaTrace (search/iDomsViaTrace.java): a
        # immediately dominates a trace of this kind that has an index, and
        # b is a child of a node with that index. That node (the antecedent)
        # is not reported, and its label is not checked against a's: the
        # code does not, though the manual says it should.
        # The trace is a's word (idx_leaf: its index); the antecedent is
        # b's mother. coalesce: a NULL must not make '!idomsviatrace' NULL.
        z = f"t_{a}_{b}"
        L, W = _idx(dialect)
        return (f"coalesce({a}.word_id IN {_ids(via_ids)} AND EXISTS (SELECT 1 FROM nodes {z} "
                f"WHERE {z}.tree_id = {b}.tree_id AND {z}.pre = {b}.parent "
                f"AND {z}.{L} = {a}.{W}), FALSE)")
    if op == "ccommands":
        # CorpusSearch's documented definition: neither node dominates the
        # other, and the first branching node above a dominates b. That
        # node dominates b unless a branching node between a and the
        # nodes' common ancestor does not; so: no node above a that is
        # branching (two or more children, terminals and ignored nodes
        # included, as CorpusSearch counts) and does not dominate b.
        # (Finding a's first branching node with scalar subqueries was 2-3
        # times faster on broad queries, but made DuckDB run out of memory
        # with ccommands in a coding value.)
        # CorpusSearch's code also finds a's non-branching ancestors below
        # that node, e.g. N ccommands its mother NP in (NP (N man)); the
        # documentation excludes them, and so does this
        m = f"c_{a}_{b}"
        return (f"({b}.pre > {a}.last OR {b}.last < {a}.pre) AND NOT EXISTS (SELECT 1 FROM nodes {m} "
                f"WHERE {m}.tree_id = {a}.tree_id AND {m}.pre < {a}.pre AND {m}.last >= {a}.pre "
                f"AND {m}.nchildren > 1 AND ({m}.pre > {b}.pre OR {m}.last < {b}.pre))")
    if op == "sprec":
        return f"{b}.parent = {a}.parent AND {a}.rank < {b}.rank"
    if op == "isprec":
        # immediately sisterwise precedes: sprec and iprecedes together, the
        # same as writing both lines
        return f"{relation_sql('sprec', a, b, dialect)} AND ({relation_sql('iprecedes', a, b, dialect)})"
    if op == "hassister":
        return f"{b}.parent = {a}.parent AND {a}.pre <> {b}.pre"
    if op == "precedes":
        if dialect.legacy_precedes:
            # 2015 index: later in pre-order and not an immediate child (B1)
            return f"{b}.pre > {a}.pre AND {b}.parent <> {a}.pre"
        return f"{a}.leaf_end < {b}.leaf_start"
    if op == "iprecedes":
        # CorpusSearch's iPrecedes: b begins right after a ends, skipping
        # ignored nodes (punctuation, CODE) unless a or b is one of them
        adjacent = f"{b}.leaf_start = {a}.leaf_end + 1"
        if not dialect.skip_ignored:
            return adjacent
        # b may not lie inside an ignored node (e.g. a PP in a CODE): it spans
        # no position, and CorpusSearch skips ignored nodes when it looks for
        # what follows. a may: CorpusSearch still finds it there, as in
        # PCEEC's (, (NEG not)) (BE bee), but then a later node in the same
        # ignored node comes first: in (CODE (NUM 16) (, ,) (NUM 17)) (NPR x),
        # 16 does not iprecede x (checked with CorpusSearch on PPCEME)
        # Only a node that CorpusSearch sees on its way up from a counts:
        # one inside another ignored node (g: an ignored node that holds m
        # but starts after a, so does not hold a) is skipped with it. In
        # (, (NEG not)) (, (NEG nor)) (VBD came) both NEGs iprecede VBD, and
        # in (CODE (IP-SUB ..) (, (NEG not))) (ADJ z) IP-SUB iprecedes ADJ
        # (checked with CorpusSearch 2.003.04)
        m, g = f"m_{a}_{b}", f"g_{a}_{b}"
        # m comes after a's subtree: an a with no words under it, such as
        # (QTP (,)), starts after it 'ends', and must not stand in its own
        # way (found by tests/fuzz.py)
        inside = (f"NOT EXISTS (SELECT 1 FROM nodes {m} WHERE {m}.tree_id = {a}.tree_id "
                  f"AND {m}.leaf_start > {a}.leaf_end AND {m}.leaf_start < {b}.leaf_start "
                  f"AND {m}.pre > {a}.last "
                  f"AND NOT {m}.ignored AND {m}.cleaf_count = 0 "
                  f"AND NOT EXISTS (SELECT 1 FROM nodes {g} WHERE {g}.tree_id = {m}.tree_id "
                  f"AND {g}.ignored AND {g}.pre > {a}.pre AND {g}.pre < {m}.pre AND {g}.last >= {m}.pre))")
        return (f"{a}.leaf_end < {b}.leaf_start AND (CASE WHEN {a}.ignored OR {b}.ignored THEN {adjacent}"
                f" ELSE {b}.cleaf_count > 0"
                f" AND {b}.cleaf_before = {a}.cleaf_before + {a}.cleaf_count"
                f" AND ({a}.cleaf_count > 0 OR {inside}) END)")
    if op == "sameindex":
        # most nodes have no index (NULL), and NULL = NULL is NULL, not
        # false: without coalesce, NOT (...) in '!sameindex' was never true
        L, W = _idx(dialect)
        return (f"coalesce({a}.{L} = {b}.{L} OR {a}.{L} = {b}.{W}"
                f" OR {a}.{W} = {b}.{L} OR {a}.{W} = {b}.{W}, FALSE)")
    raise PacqlError(f"unknown relation {op!r}")


def _unary_sql(corpus: Corpus, e: Expr, alias: str, dialect: Dialect, kinds=None) -> str:
    if e.op in STRING:
        sql = _string_sql(corpus, e, alias, dialect, kinds)
        return f"NOT ({sql})" if e.negated else sql
    sql = _unary_positive_sql(corpus, e, alias, dialect)
    # '!idomsleaf' etc.: coalesce, since a phrase has no
    # word_id and 'NULL IN (...)' is NULL, and NOT NULL would drop it
    return f"NOT coalesce(({sql}), FALSE)" if e.negated else sql


def _unary_positive_sql(corpus: Corpus, e: Expr, alias: str, dialect: Dialect) -> str:
    if e.op == "haslabel":
        return f"{alias}.label_id IN {_ids(corpus.label_ids(e.b, dialect))}"
    if e.op == "idomsempty":
        ids = corpus.empty_ids(e.b)
        if not ids:
            raise PacqlError(f"no empty category '{e.b}' in this corpus; it has: "
                             + ", ".join(corpus.empty_categories()), e.line)
        return f"{alias}.word_id IN {_ids(ids)}"
    if e.op == "hasindex":
        # the label's own index, read as CorpusSearch reads it (after the
        # last '-' or '='; _idx); a trace under the node does not count
        # (not in the 2015 dialect)
        return f"{alias}.idx_label_cs IS NOT NULL"
    if e.op in ("idomsleaf", "idomslemma"):
        # 2015: only split words, and never one split at a number (1777-1777)
        need = (f" AND {alias}.lemma_id IS NOT NULL AND {alias}.idx_leaf IS NULL"
                if dialect.leaf_needs_lemma else "")
        return _leaf_sql(corpus, e.op == "idomslemma", e.b, alias, dialect)[0] + need
    try:
        n = int(e.b)
    except ValueError:
        raise PacqlError(f"{e.op} needs a whole number, got {e.b!r}", e.line) from None
    if e.op.startswith("idomstotal"):
        # number of children, ignored nodes (punctuation, CODE) not counted,
        # as CorpusSearch's iDomsTotal; a word is a child of its preterminal
        cmp = {"idomstotal": "=", "idomstotal>": ">", "idomstotal<": "<"}[e.op]
        col = "nchildren_c" if dialect.skip_ignored else "nchildren"
        return f"{alias}.{col} {cmp} {n}"
    if e.op in LOCAL_WORDS:
        # A's words minus those of the outermost nodes inside A with one of
        # the labels; not in the 2015 dialect
        cmp = {"domswordslocal": "=", "domswordslocal>": ">", "domswordslocal<": "<"}[e.op]
        ids = _ids(corpus.label_ids(label_pattern(e.via, dialect), dialect))
        m, k = f"lw_{alias}", f"lk_{alias}"
        inner = (f"SELECT sum({m}.nodewords) FROM nodes {m} WHERE {m}.tree_id = {alias}.tree_id "
                 f"AND {m}.pre > {alias}.pre AND {m}.pre <= {alias}.last AND {m}.label_id IN {ids} "
                 f"AND NOT EXISTS (SELECT 1 FROM nodes {k} WHERE {k}.tree_id = {alias}.tree_id "
                 f"AND {k}.pre > {alias}.pre AND {k}.pre < {m}.pre AND {k}.last >= {m}.pre "
                 f"AND {k}.label_id IN {ids})")
        return f"{alias}.nodewords - coalesce(({inner}), 0) {cmp} {n}"
    cmp = {"domswords": "=", "domswords>": ">", "domswords<": "<"}[e.op]
    col = "nodewords_legacy" if dialect.legacy_words else "nodewords"
    return f"{alias}.{col} {cmp} {n}"


def _leaf_sql(corpus: Corpus, lemma: bool, pattern: str, alias: str, dialect: Dialect):
    """(SQL condition: the node's word, or lemma, matches the whole pattern;
    whether any word matches). The pattern as written: in double quotes
    the same as bare, in single quotes case is ignored (pacql.word_pattern)."""
    pattern, nocase = word_pattern(pattern, dialect)
    ids = (corpus.lemma_ids if lemma else corpus.word_ids)(pattern, dialect, nocase)
    col = "lemma_id" if lemma else "word_id"
    vocab = corpus.lemmas if lemma else corpus.words
    return _vocab_sql(ids, vocab, alias, col)


def _vocab_sql(ids, vocab, alias: str, col: str):
    """(alias.col is one of ids, out of the ids of vocab; whether any is)."""
    if len(ids) > len(vocab) // 2:
        # a broad pattern ('.{2,}|[^0]'): list the few words it does not
        # match; a list of 100,000+ ids makes the SQL slow to plan
        ids = set(ids)
        rest = [i for i in vocab if i not in ids]
        out = f"{alias}.{col} IS NOT NULL"
        return out + (f" AND {alias}.{col} NOT IN {_ids(rest, True)}" if rest else ""), bool(ids)
    return f"{alias}.{col} IN {_ids(ids)}", bool(ids)


def _string_sql(corpus: Corpus, e: Expr, alias: str, dialect: Dialect, kinds=None) -> str:
    """A domsstring "w1 w2 ..." and the other string relations (STRING).
    Each word is a
    pattern for one word in a row: a token of the text (split words
    rejoined; table tokens, numbered by tpos) or, for the lemma relations,
    a node whose first child is a word (wpos), lemma by lemma. Positions
    count words only, so punctuation, CODE and empty categories between
    them do not count. A's words are positions wbefore .. wbefore + wcount
    - 1: it dominates the string if the string lies inside them, and spans
    it if they are the same."""
    patterns = e.b.split()
    k = len(patterns)
    lemma = "lemma" in e.op
    s = [f"w{i}_{alias}" for i in range(k)]
    conds = []
    col = "wpos" if lemma else "tpos"
    tables = []
    for i, p in enumerate(patterns):
        if lemma:
            ids = corpus.lemma_ids(p, dialect, e.nocase)
            cond, any_ = _vocab_sql(ids, corpus.lemmas, s[i], "lemma_id")
        else:
            ids = corpus.token_ids(p, dialect, e.nocase)
            cond, any_ = _vocab_sql(ids, corpus.tokens, s[i], "token_id")
        if not any_:
            return "FALSE"                  # a word that is nowhere in the corpus
        if not lemma and 0 < i < k - 1 and len(ids) == len(corpus.tokens):
            # a word in the middle that may be any word: every position of a
            # tree's text has its token, so it needs no table. With four
            # such tables DuckDB chose a plan 300 times slower ('.* .* .* .*':
            # 53 s instead of 0.18 s on PCEEC). Not for the
            # lemma versions: not every position has a node with a lemma.
            continue
        tables.append(s[i])
        conds.append(f"{s[i]}.tree_id = {alias}.tree_id" if i == 0 else f"{s[i]}.tree_id = {s[0]}.tree_id")
        conds.append(cond)
        conds.append(f"{s[i]}.{col} = {s[0]}.{col} + {i}" if i else f"{s[0]}.{col} IS NOT NULL")
    first, last = (f"{s[0]}.wpos", f"{s[-1]}.wpos") if lemma else (f"{s[0]}.wfirst", f"{s[-1]}.wlast")
    if e.op.startswith("spans"):
        conds.append(f"{first} = {alias}.wbefore AND {last} = {alias}.wbefore + {alias}.wcount - 1")
        size = f"{alias}.wcount = {k}" if lemma else f"{alias}.wcount >= {k}"
    else:
        conds.append(f"{first} >= {alias}.wbefore AND {last} < {alias}.wbefore + {alias}.wcount")
        size = f"{alias}.wcount >= {k}"
    if e.op in LOWEST_STRING:
        # no node inside A that A's name can be holds the same words: A is
        # the lowest such node around this occurrence
        m = f"m_{alias}"
        block = _closer(corpus, e, dialect, kinds)(m)
        conds.append(f"NOT EXISTS (SELECT 1 FROM nodes {m} WHERE {m}.tree_id = {alias}.tree_id "
                     f"AND {m}.pre > {alias}.pre AND {m}.pre <= {alias}.last "
                     f"AND {m}.wbefore <= {first} AND {last} < {m}.wbefore + {m}.wcount"
                     + (f" AND {block}" if block else "") + ")")
    table = "nodes" if lemma else "tokens"
    return (f"{size} AND EXISTS (SELECT 1 FROM " + ", ".join(f"{table} {x}" for x in tables)
            + " WHERE " + " AND ".join(conds) + ")")


def _near_pairs(corpus: Corpus, name: str, p: str, dialect: Dialect, tree: str):
    """The tables and conditions of a near line's pairs in the tree
    tree.tree_id, with the word
    positions (as wbefore counts them: parts of a split word apart) of the
    pair's first and last word: (tables, conds, lo, hi), or None if a word
    is nowhere in the corpus.

    Each side is a run of words: tokens (split words rejoined; tpos) for
    near, nodes with a lemma (wpos) for lemmanear. Distance is in tokens,
    the words between the two runs; for lemmanear each lemma is placed on
    its token (tokens.wfirst..wlast), so two lemmas of one split word are
    0 apart. The runs must not share a word (near: a token; lemmanear: a
    lemma)."""
    op, dist, *sides = near_sides(name)
    lemma = op == "lemmanear"
    tables, conds, spans = [], [], []
    for j, (patterns, nocase) in enumerate(sides):
        s = [f"{p}s{j}w{i}" for i in range(len(patterns))]
        for i, pat in enumerate(patterns):
            if lemma:
                ids = corpus.lemma_ids(pat, dialect, nocase)
                cond, any_ = _vocab_sql(ids, corpus.lemmas, s[i], "lemma_id")
                tables.append(f"nodes {s[i]}")
            else:
                ids = corpus.token_ids(pat, dialect, nocase)
                cond, any_ = _vocab_sql(ids, corpus.tokens, s[i], "token_id")
                tables.append(f"tokens {s[i]}")
            if not any_:
                return None
            conds.append(f"{s[i]}.tree_id = {tree}.tree_id")
            conds.append(cond)
            col = "wpos" if lemma else "tpos"
            conds.append(f"{s[i]}.{col} = {s[0]}.{col} + {i}" if i else f"{s[0]}.{col} IS NOT NULL")
        if lemma:
            # the tokens of the first and last lemma, for the distance
            kf, kl = f"{p}s{j}kf", f"{p}s{j}kl"
            tables += [f"tokens {kf}", f"tokens {kl}"]
            conds += [f"{kf}.tree_id = {tree}.tree_id", f"{s[0]}.wpos BETWEEN {kf}.wfirst AND {kf}.wlast",
                      f"{kl}.tree_id = {tree}.tree_id", f"{s[-1]}.wpos BETWEEN {kl}.wfirst AND {kl}.wlast"]
            spans.append((f"{s[0]}.wpos", f"{s[-1]}.wpos", f"{kf}.tpos", f"{kl}.tpos"))
        else:
            spans.append((f"{s[0]}.wfirst", f"{s[-1]}.wlast", f"{s[0]}.tpos", f"{s[-1]}.tpos"))
    (alo, ahi, atf, atl), (blo, bhi, btf, btl) = spans
    # B after A, or A after B, sharing no word, at most dist words between
    # (for lemmas in one split word the difference is -1: 0 words between)
    conds.append(f"(({blo} > {ahi} AND {btf} - {atl} - 1 <= {dist}) OR "
                 f"({alo} > {bhi} AND {atf} - {btl} - 1 <= {dist}))")
    return tables, conds, f"least({alo}, {blo})", f"greatest({ahi}, {bhi})"


def _near_node_sql(corpus: Corpus, name: str, alias: str, dialect: Dialect) -> str:
    """A near line's node: the lowest node holding a pair, i.e. one that
    holds the pair's words and has no child that holds them all."""
    pairs = _near_pairs(corpus, name, f"{alias}_", dialect, alias)
    if pairs is None:
        return "FALSE"
    tables, conds, lo, hi = pairs
    c = f"{alias}_c"
    conds += [f"{alias}.wbefore <= {lo}", f"{hi} < {alias}.wbefore + {alias}.wcount",
              f"NOT EXISTS (SELECT 1 FROM nodes {c} WHERE {c}.tree_id = {alias}.tree_id "
              f"AND {c}.parent = {alias}.pre AND {c}.wbefore <= {lo} AND {hi} < {c}.wbefore + {c}.wcount)"]
    return f"{alias}.wcount >= 1 AND EXISTS (SELECT 1 FROM " + ", ".join(tables) + " WHERE " + " AND ".join(conds) + ")"


def _found(corpus: Corpus, kind: str, pattern: str, dialect: Dialect):
    """How an exists line of this kind finds a node: (label ids the node can
    have, function alias -> SQL condition or None for none), or None if no
    node can match. 'exists': the label or the word matches."""
    every = list(corpus.labels)
    if kind in NEAR:
        # 'góður near 2 maður': the lowest node holding both (pattern: the
        # line, its name), of the nodes '.*' can be, as for stringexists
        labels = _found(corpus, "labelexists", ".*", dialect)
        sql = _near_node_sql(corpus, pattern, "{a}", dialect)
        if labels is None or sql == "FALSE":
            return None
        keep = labels[1]
        return labels[0], lambda a: " AND ".join(x for x in (keep(a), sql.replace("{a}", a)) if x)
    if kind in STRING_EXISTS:
        # "'í gær' stringexists": the lowest node that holds the words, as
        # '.* domsstringlowest' (pattern: the phrase as written, its name)
        words, q = quoted(pattern)
        op = "domslemmastringlowest" if kind == "lemmastringexists" else "domsstringlowest"
        e = Expr(op, ".*", " ".join(words.split()), nocase=q == "'")
        labels = _found(corpus, "labelexists", ".*", dialect)
        if labels is None:
            return None
        sql = _string_sql(corpus, e, "{a}", dialect, {".*": "labelexists"})
        if sql == "FALSE":
            return None
        keep = labels[1]
        return labels[0], lambda a: " AND ".join(x for x in (keep(a), sql.replace("{a}", a)) if x)
    if kind == "labelexists":
        ids = corpus.label_ids(pattern, dialect)
        if not ids:
            return None
        if len(ids) == len(every):          # '.*' needs no filter
            return ids, lambda a: None
        return ids, lambda a: f"{a}.label_id IN {_ids(ids)}"
    leaf = _leaf_sql(corpus, kind == "lemmaexists", pattern, "{a}", dialect)
    if kind != "exists":
        return (every, lambda a: leaf[0].replace("{a}", a)) if leaf[1] else None
    ids = corpus.label_ids(pattern, dialect)
    if not ids and not leaf[1]:
        return None
    if len(ids) == len(every):
        return every, lambda a: None
    parts = ([f"{{a}}.label_id IN {_ids(ids)}"] if ids else []) + ([f"({leaf[0]})"] if leaf[1] else [])
    return every, lambda a: "(" + " OR ".join(parts).replace("{a}", a) + ")"


def _name_found(corpus: Corpus, name: str, kinds, dialect: Dialect):
    """_found for a node name: its pattern, found as its exists line says
    (by label if it has none). The tree itself (pacql.TREE_NODE) is its top
    node; with no labels of its own, it need not differ from the query's
    other nodes ('IP-MAT idoms NP' in a coding value can be about the top
    node)."""
    if name == pacql.TREE_NODE:
        return (), lambda a: f"{a}.pre = 0"
    return _found(corpus, (kinds or {}).get(name, "labelexists"), label_pattern(name, dialect), dialect)


def _tree_has_sql(corpus: Corpus, e: Expr, alias: str, dialect: Dialect) -> str:
    """A stringexists line: the anchor's tree has the words (pacql,
    Expr.tree_only). The root (pre 0) holds every word, so it is enough to
    ask whether the root dominates them: the cheap form of the condition,
    without the search for the lowest node. An inid line: its ID matches."""
    if e.op in TREE_ID:
        negated, p = pacql.tree_pattern("id", e.a, e.line)
        return trees_sql("n0.tree_id", corpus.tree_hits(p, negated, e.line))
    if e.op in NEAR:
        pairs = _near_pairs(corpus, e.a, f"{alias}_", dialect, "n0")
        if pairs is None:
            return "FALSE"
        tables, conds, _, _ = pairs
        return "EXISTS (SELECT 1 FROM " + ", ".join(tables) + " WHERE " + " AND ".join(conds) + ")"
    words, q = quoted(e.a)
    op = "domslemmastring" if e.op == "lemmastringexists" else "domsstring"
    sql = _string_sql(corpus, Expr(op, ".*", " ".join(words.split()), nocase=q == "'"), alias, dialect)
    if sql == "FALSE":
        return "FALSE"
    return (f"EXISTS (SELECT 1 FROM nodes {alias} WHERE {alias}.tree_id = n0.tree_id "
            f"AND {alias}.pre = 0 AND {sql})")


def _no_node_sql(corpus: Corpus, e: Expr, alias: str, dialect: Dialect) -> str:
    """'X !exists' (etc.): no node in the anchor's tree matches X."""
    if e.op in STRING_EXISTS or e.op in TREE_ID:
        return f"NOT {_tree_has_sql(corpus, e, alias, dialect)}"
    f = _found(corpus, e.op, label_pattern(e.a, dialect), dialect)
    if f is None:
        return "TRUE"
    cond = f[1](alias)
    return (f"NOT EXISTS (SELECT 1 FROM nodes {alias} WHERE {alias}.tree_id = n0.tree_id"
            + (f" AND {cond}" if cond else "") + ")")


def _via(corpus, e: Expr, dialect, kinds=None):
    """Label ids of idomsmod's in-between pattern (empty: nothing in between);
    for idomsviatrace the word ids of the kind of trace; for domslowest
    and the lowest strings, _closer."""
    if e.op in LOWEST:
        return _closer(corpus, e, dialect, kinds)
    if e.op == "idomsviatrace":
        ids = corpus.empty_ids(e.via)
        if not ids:
            raise PacqlError(f"no empty category '{e.via}' in this corpus; it has: "
                             + ", ".join(corpus.empty_categories()), e.line)
        return ids
    return corpus.label_ids(label_pattern(e.via, dialect), dialect) if e.via else None


def _closer(corpus, e: Expr, dialect, kinds):
    """For domslowest and the lowest strings: alias -> SQL condition that
    the node is one A's name can be (found as A is: by label, or as its
    exists line says), or None if any node can. Such a node between A and
    B, or around the string inside A, means A is not the lowest."""
    f = _name_found(corpus, e.a, kinds, dialect)
    if f is None:
        return lambda m: "FALSE"        # A matches nothing; nothing is in the way
    return f[1]


def _negated_labels(corpus, e: Expr, dialect, kinds=None):
    """The label ids the new node of 'A !rel B' can have (B not bound)."""
    if kinds and e.b in kinds:
        f = _name_found(corpus, e.b, kinds, dialect)
        return set(f[0]) if f else set()
    return set(corpus.label_ids(label_pattern(e.b, dialect), dialect))


def _negation_sql(corpus, e: Expr, alias, dialect, kinds=None, avoid=()) -> str:
    """``avoid``: aliases of named nodes that the new node B must not be
    (different names, different nodes, as in a none: block)."""
    a = alias[e.a]
    if e.b in alias:                       # both nodes bound: relation must not hold
        return f"NOT ({relation_sql(e.op, a, alias[e.b], dialect, e.n, _via(corpus, e, dialect, kinds))})"
    x = f"x_{a}"
    if kinds and e.b in kinds:             # a name that an exists line finds
        f = _name_found(corpus, e.b, kinds, dialect)
        if f is None:
            return "TRUE"
        cond = f[1](x)
        test = f" AND {cond}" if cond else ""
    else:
        ids = corpus.label_ids(label_pattern(e.b, dialect), dialect)
        if not ids:
            return "TRUE"
        test = f" AND {x}.label_id IN {_ids(ids)}"
    test += "".join(f" AND {x}.pre <> {o}.pre" for o in avoid if o != a)
    if e.op == "idomsviatrace":
        # the same condition, written from the antecedent: DuckDB then joins
        # on (tree, index) instead of trying every node of the tree for every
        # A (5.9 s -> 0.13 s for 'IP.* idoms [1].*' + '[1].* !idomsviatrace
        # T|ICH [2].*' on IcePaHC 2024.03)
        z = f"t_{x}"
        L, W = _idx(dialect)
        return (f"NOT (coalesce({a}.word_id IN {_ids(_via(corpus, e, dialect, kinds))}, FALSE) AND EXISTS "
                f"(SELECT 1 FROM nodes {z}, nodes {x} WHERE {z}.tree_id = {a}.tree_id "
                f"AND {z}.{L} = {a}.{W} AND {x}.tree_id = {z}.tree_id AND {x}.parent = {z}.pre"
                f"{test} AND {x}.pre <> {a}.pre))")
    return (f"NOT EXISTS (SELECT 1 FROM nodes {x} WHERE {x}.tree_id = {a}.tree_id"
            f"{test} AND {x}.pre <> {a}.pre"
            f" AND {relation_sql(e.op, a, x, dialect, e.n, _via(corpus, e, dialect, kinds))})")


def _existential_order(names, needed, positive):
    """Order the remaining nodes so that each comes right after a node it is
    related to (depth-first from the output nodes); this keeps chains of
    relations nested inside one another."""
    adj = {n: [] for n in names}
    for e in positive:
        adj[e.a].append(e.b)
        adj[e.b].append(e.a)
    order, seen = [], set(needed)

    def visit(n):
        for m in adj[n]:
            if m not in seen:
                seen.add(m)
                order.append(m)
                visit(m)

    for n in needed:
        visit(n)
    for n in names:                       # parts not connected to the output nodes
        if n not in seen:
            seen.add(n)
            order.append(n)
            visit(n)
    return order


def _conditions(corpus: Corpus, exprs, dialect: Dialect, from_names, outer=None,
                distinct_from=None, ranged: bool = False, prefix: str = "n", kinds=None,
                none=(), none_main=None, views=None):
    """The conditions of ``exprs`` as SQL. ``from_names`` are listed in the
    FROM clause (aliases prefix0, prefix1, ...); the other nodes are checked
    with nested EXISTS. ``outer``: name -> alias of nodes bound outside (for
    a coding value evaluated on the rows of the main section); ``n0`` must
    then be the anchor's alias. ``kinds``: the names that exists lines
    find (Query.kinds). ``distinct_from``: name -> label ids of the
    bound nodes that new nodes must differ from (S2). Returns (aliases of
    from_names, conditions at the top level, ending with the EXISTS chain),
    or None if some pattern matches nothing. ``views``: what each section
    sees (Subquery.views): which names must be different nodes; None: all
    of them."""
    outer = outer or {}
    positive = [e for e in exprs if e.op in BINARY and not e.negated]
    names = bound_names(exprs)
    local = [n for n in names if n not in outer]
    needed = list(from_names)
    inner_names = [n for n in local if n not in needed]
    order = needed + [n for n in _existential_order(names, needed + [n for n in names if n in outer],
                                                     positive) if n in inner_names]
    alias = dict(outer)
    alias.update({n: f"{prefix}{i}" for i, n in enumerate(order)})
    pos = {n: -1 for n in outer}
    pos.update({n: i for i, n in enumerate(order)})
    found = {n: _name_found(corpus, n, kinds, dialect) for n in local}
    if any(f is None for f in found.values()):
        return None
    label_sets = {n: f[0] for n, f in found.items()}

    # every condition, with the names it mentions; it is placed at the level
    # of its last-ordered name, where all its names are in scope
    conds: list[tuple[int, str]] = []
    for n in order:
        cond = found[n][1](alias[n])
        if cond:
            conds.append((pos[n], cond))
        if alias[n] != "n0":
            conds.append((pos[n], f"{alias[n]}.tree_id = n0.tree_id"))
        if ranged:      # on every node table, so that each scan skips other slices
            conds.append((pos[n], f"{alias[n]}.tree_id BETWEEN $lo AND $hi"))
    for e in positive:
        conds.append((max(pos[e.a], pos[e.b]),
                      relation_sql(e.op, alias[e.a], alias[e.b], dialect, e.n, _via(corpus, e, dialect, kinds))))
        if e.op == "idomsviatrace":
            # the trace on A once more, at A's own level: A is filtered before
            # it is paired with every node of its tree (4.3 s -> 0.1 s for
            # '.* idomsviatrace T|ICH [2].*' on IcePaHC 2024.03)
            conds.append((pos[e.a], f"{alias[e.a]}.word_id IN {_ids(_via(corpus, e, dialect, kinds))}"
                                    f" AND {alias[e.a]}.{_idx(dialect)[1]} IS NOT NULL"))
    # children of one node share a parent; said where both are in scope, so
    # that a parent checked in an EXISTS does not leave its children joined
    # by tree only (every aux x verb x object of a tree)
    kids: dict[str, list[str]] = {}
    for e in positive:
        if e.op in PARENT_OPS:
            kids.setdefault(e.a, []).append(e.b)
    for x, bs in kids.items():
        bs = [b for b in dict.fromkeys(bs) if pos[b] < pos[x]]
        for b in bs[1:]:
            conds.append((max(pos[bs[0]], pos[b]), f"{alias[b]}.parent = {alias[bs[0]]}.parent"))
    # distinct names bind distinct nodes (S2), if some section sees both,
    # when their label sets overlap
    for i, x in enumerate(names):
        for y in names[i + 1:]:
            if x in outer and y in outer:
                continue                           # already checked outside
            if not apart(views, x, y):
                continue                           # nodes of two coding variables
            lx = label_sets.get(x) or (distinct_from or {}).get(x, ())
            ly = label_sets.get(y) or (distinct_from or {}).get(y, ())
            if set(lx) & set(ly):
                conds.append((max(pos[x], pos[y]), f"{alias[x]}.pre <> {alias[y]}.pre"))
    for x, lx in (distinct_from or {}).items():    # bound nodes this block does not mention
        if x in names:
            continue
        for y in local:
            if set(lx) & set(label_sets[y]):
                conds.append((pos[y], f"{outer[x]}.pre <> {alias[y]}.pre"))
    for k, e in enumerate(exprs):
        if e.op in EXISTS:
            if e.negated:      # on the anchor's tree (n0, bound here or outside)
                conds.append((-1 if outer else 0, _no_node_sql(corpus, e, f"{prefix}e{k}", dialect)))
            elif e.tree_only:  # "'í gær' stringexists" after the first line
                conds.append((-1 if outer else 0, _tree_has_sql(corpus, e, f"{prefix}e{k}", dialect)))
        elif e.op not in BINARY:
            conds.append((pos[e.a], _unary_sql(corpus, e, alias[e.a], dialect, kinds)))
        elif e.negated:
            level = max(pos[e.a], pos.get(e.b, -1))
            avoid = []
            if e.b not in alias and dialect.negation_distinct:
                # B is a new node: not one of the named nodes in scope (those
                # of this section and the ones it must differ from), when
                # their labels overlap; tested where they are all bound. Of
                # a coding value's line: those that value and the main
                # section name
                lb = _negated_labels(corpus, e, dialect, kinds)
                scope = {n: label_sets[n] for n in local}
                scope.update(distinct_from if distinct_from is not None
                             else {n: () for n in outer})
                seen = None if views is None else next(s for s, lines in views if any(x is e for x in lines))
                for n, ln in scope.items():
                    if n != e.a and (seen is None or n in seen) and lb & set(ln):
                        avoid.append(alias[n])
                        level = max(level, pos[n])
            conds.append((level, _negation_sql(corpus, e, alias, dialect, kinds, avoid)))

    # none: blocks: NOT (the block's conditions), with
    # the nodes bound here as outer nodes, at the innermost level, where all
    # of them are in scope: the main section's nodes are chosen first, and
    # the block must fail for that choice. The block's new nodes differ from
    # the main section's (none_main: those names; None: all bound here), the
    # only nodes it knows: a name it shares with a coding value is a node of
    # its own
    for j, block in enumerate(none):
        distinct = {n: tuple(label_sets[n]) for n in local if none_main is None or n in none_main}
        known = {n: a for n, a in alias.items() if none_main is None or n in none_main}
        b = _conditions(corpus, block, dialect, [], outer=known, distinct_from=distinct,
                        ranged=ranged, prefix=f"{prefix}z{j}_", kinds=kinds)
        if b is None:
            continue           # a pattern of the block matches nothing: it never holds
        # coalesce: a condition on a column that can be NULL (idomsempty on a
        # node without a word) makes the AND NULL, and NOT NULL is NULL too
        # (found by tests/fuzz.py)
        conds.append((len(order) - 1, "NOT coalesce(" + " AND ".join(b[1] or ["TRUE"]) + ", FALSE)"))

    def at(level):
        return [c for lv, c in conds if lv == level]

    inner = None
    for level in range(len(order) - 1, len(needed) - 1, -1):
        parts = at(level) + ([inner] if inner else [])
        inner = (f"EXISTS (SELECT 1 FROM nodes {alias[order[level]]} WHERE "
                 + " AND ".join(parts or ["TRUE"]) + ")")
    top = [c for lv, c in conds if lv < len(needed)] + ([inner] if inner else [])
    return [alias[n] for n in needed], top


def compile_subquery(corpus: Corpus, sq, dialect: Dialect, output_nodes=(),
                     anchors_sql: str | None = None, ranged: bool = False,
                     where_trees: str | None = None) -> Plan:
    """SQL for one subquery. ``output_nodes``: names to list (besides the
    anchor). ``anchors_sql``: optional table expression with columns (t, a)
    restricting the anchors, used to fetch full bindings for display.
    ``ranged``: only trees with $lo <= tree_id <= $hi (parameters), for
    running a query slice by slice."""
    names = _positive_names(sq.exprs)
    needed = [names[0]] + [n for n in names[1:] if n in output_nodes]
    built = _conditions(corpus, sq.exprs, dialect, needed, ranged=ranged, kinds=sq.kinds,
                        none=sq.none, none_main=sq.main_names, views=sq.views())
    if built is None:
        return Plan(needed, None)
    aliases, where = built
    if where_trees:
        where.insert(0, where_trees)
    if anchors_sql:
        where.insert(0, f"(n0.tree_id, n0.pre) IN (SELECT t, a FROM {anchors_sql})")
    binding = ("[" + ", ".join(f"{a}.pre" for a in aliases[1:]) + "]"
               if len(needed) > 1 else "NULL::INTEGER[]")
    frm = ", ".join(f"nodes {a}" for a in aliases)
    sql = (f"SELECT n0.tree_id AS t, n0.pre AS a, min({binding}) AS b\n"
           f"FROM {frm}\nWHERE " + "\n  AND ".join(where or ["TRUE"]) + "\nGROUP BY n0.tree_id, n0.pre")
    return Plan(needed, sql)


def _positive_names(exprs) -> list[str]:
    return bound_names(exprs)


def _expr_names(e: Expr, known) -> set[str]:
    """The node names an expression refers to (the second name of a negated
    relation only if it is a node bound elsewhere, else it is a pattern; a
    negated exists line names no node)."""
    if e.op in EXISTS:
        return set() if e.negated or e.tree_only else {e.a}
    out = {e.a}
    if e.op in BINARY and (not e.negated or e.b in known):
        out.add(e.b)
    return out


SAME_PARENT = {"sprec", "isprec", "hassister"}


def implied_children(q: Query, listed=()) -> dict[str, tuple[str, str]]:
    """New names of coding values that are in every result the child of one
    known node: name -> (the parent's name, the variable that says so).
    'clause idoms modal' in the main section with 'modal sprec object' in
    each value of a variable means 'clause idoms object': sisters have one
    parent. Every value has to say it, with the same parent, so there can
    be no "otherwise" value. Only the names that need it: those that
    another variable or the main section also mentions. ``listed``: names
    that meta: lists; for these the variable is the first that names them,
    which decides their place among the listed nodes."""
    main = bound_names(q.main)
    groups = q.coding + q.hidden
    lines = {v: [q.blocks[(v, val)] for val in q.values[v]] for v in groups}
    found: dict[str, tuple[str, str]] = {}

    def parents(exprs) -> dict[str, list[str]]:
        """name -> the known nodes that these lines make its parent."""
        family: dict[str, set[str]] = {}           # name -> itself and its sisters (one set for all)
        for e in exprs:
            if e.op in SAME_PARENT and not e.negated:
                both = family.get(e.a, {e.a}) | family.get(e.b, {e.b})
                family.update((n, both) for n in both)
        above: dict[str, set[str]] = {}
        for e in exprs:
            if e.op in PARENT_OPS and not e.negated:
                for n in family.get(e.b, {e.b}):
                    above.setdefault(n, set()).add(e.a)
        return {n: [p for p in main + list(found) if p in ps] for n, ps in above.items()}

    more = True
    while more:                 # a child of an implied child, in turn
        more = False
        for i, v in enumerate(groups):
            if not all(lines[v]):
                continue
            each = [parents(q.main + exprs) for exprs in lines[v]]
            for name in bound_names(lines[v][0]):
                if name in main or name in found or not all(name in bound_names(exprs) for exprs in lines[v]):
                    continue
                if name in listed and any(name in bound_names(exprs) for w in groups[:i] for exprs in lines[w]):
                    continue
                shared = [p for p in each[0].get(name, ()) if p != name and all(p in x.get(name, ()) for x in each)]
                if shared:
                    found[name] = (shared[0], v)
                    more = True

    def mentioned(exprs):
        return {n for e in exprs for n in pacql._line_names(e)}
    users = [mentioned(q.main)] + [set().union(*map(mentioned, lines[v])) for v in groups]
    needed = {n for n in found if n in users[0] or sum(n in names for names in users) > 1}
    while more_parents := {found[n][0] for n in needed} & found.keys() - needed:
        needed |= more_parents
    return {n: x for n, x in found.items() if n in needed}


def compile_combined(corpus: Corpus, q: Query, dialect: Dialect, ranged: bool = False):
    """One SQL for all coding combinations (_combined). If that fails because
    variables share a new name, once more with the parents that the coding
    values imply (implied_children) written into the main section."""
    sql = _combined(corpus, q, dialect, ranged)
    if sql is None and dialect.names_by_section:
        implied = implied_children(q, {n for names in q.node_meta.values() for n in names})
        if implied:
            sql = _combined(corpus, q, dialect, ranged, implied)
    return sql


def _combined(corpus: Corpus, q: Query, dialect: Dialect, ranged: bool = False, implied=None):
    """One SQL for all coding combinations: the main section is evaluated
    once, enumerating the nodes that coding values refer to, and each coding
    value is a condition on those rows. The anchor's combination is, as with
    one subquery per combination, the first one (in subquery order) that
    some binding satisfies, so the results are the same. Returns None when
    the query cannot be split like this (a node outside the main section
    shared between variables); the caller then uses one subquery per
    combination.

    A listed node that only a coding value has is found by that value's
    condition: instead of whether the value holds, a subquery gives its
    listed nodes, the first in document order (NULL: it does not hold). With
    the nodes of the main section given, no variable depends on another's
    nodes, so these lists one after the other are the first binding of the
    combination.

    ``implied``: names that every combination makes children of a node of
    the main section (implied_children). They are found together with the
    main section's nodes, since such a line changes nothing. For everything
    else they stay the coding values' own: which names must be different
    nodes (Subquery.views), what a none: block knows, and the order of the
    listed nodes."""
    implied = implied or {}
    output_nodes = {n for names in q.node_meta.values() for n in names}
    mnames = main_names = _positive_names(q.main)
    if not mnames:
        return None
    main = list(q.main)
    if implied:
        extra = [Expr("idoms", parent, n) for n, (parent, _) in implied.items()]
        main, mnames = main + extra, mnames + list(implied)
        # what the main section sees, and each section with it
        main_sees = set(main_names) | {n for e in q.main for n in pacql._line_names(e)} & implied.keys()
        views = [(main_sees, q.main)] + [(set(main_names) | {e.b}, [e]) for e in extra]
    if any(n not in mnames for e in q.main for n in _expr_names(e, set(mnames)) if e.op not in BINARY or e.negated):
        return None          # a condition in the main section on a node bound in a coding value
    # "A !rel B" means "A does not have the relation to the node B" when B is
    # bound in the same combination, else "to no node matching B". If B is
    # bound only by some coding value, a negation outside that value changes
    # meaning from one combination to the next: one SQL per combination
    all_vars = q.coding + q.hidden
    block_names = {key: set(_positive_names(exprs)) for key, exprs in q.blocks.items()}
    for (var, val), exprs in [((None, None), q.main)] + list(q.blocks.items()):
        here = set(mnames) | block_names.get((var, val), set())
        for e in exprs:
            if e.op in BINARY and e.negated and e.b not in here and any(
                    e.b in names for (v, _), names in block_names.items() if v != var):
                return None
    labels = {}

    def lab(n):
        if n not in labels:
            if n in q.kinds:
                f = _name_found(corpus, n, q.kinds, dialect)
                labels[n] = set(f[0]) if f else set()
            else:
                labels[n] = set(corpus.label_ids(label_pattern(n, dialect), dialect))
        return labels[n]

    # nodes only in coding values, per variable: they may not be shared
    # between variables by name, which would tie the variables together. In
    # the 2015 dialect not by overlapping labels either: there the nodes of
    # different variables differ (S2; otherwise only within a section)
    block_only = {}
    for var in q.coding + q.hidden:
        ns = set()
        for val in q.values[var]:
            exprs = q.blocks[(var, val)]
            pos_names = set(_positive_names(exprs))
            for e in exprs:     # every node a line refers to, also in conditions
                ns.update(n for n in _expr_names(e, pos_names | set(mnames) | {e.a}) if n not in mnames)
        block_only[var] = ns
    all_vars = q.coding + q.hidden
    for i, v in enumerate(all_vars):
        for w in all_vars[i + 1:]:
            for x in block_only[v]:
                for y in block_only[w]:
                    if x == y or not dialect.names_by_section and lab(x) & lab(y):
                        return None
    # the new node of a negated line ('A !rel B', B not bound) is none of the
    # nodes its section sees
    negated_new = {}       # variable (None: the main section) -> label sets
    if dialect.negation_distinct:
        for (var, val), exprs in [((None, None), q.main)] + list(q.blocks.items()):
            here = set(mnames) | block_names.get((var, val), set())
            for e in exprs:
                if e.op in BINARY and e.negated and e.b not in here:
                    negated_new.setdefault(var, []).append(lab(e.b))
    known = set(mnames)
    referenced = set()
    for exprs in q.blocks.values():
        for e in exprs:
            referenced |= _expr_names(e, known) & known
    for var, sets in negated_new.items():
        if var is not None:          # main nodes a value's negated line must keep apart from
            referenced |= {n for n in mnames if any(lb & lab(n) for lb in sets)}
    every_block_only = set().union(*block_only.values()) if block_only else set()
    for n in mnames:     # main nodes that a node of a coding value must differ from
        if any(lab(n) & lab(x) for x in every_block_only):
            referenced.add(n)
    bound = [mnames[0]] + [n for n in mnames[1:] if n in output_nodes or n in referenced]

    built = _conditions(corpus, main, dialect, bound, ranged=ranged, kinds=q.kinds, none=q.none,
                        **({"none_main": set(main_names), "views": views} if implied else {}))
    if built is None:
        return "NONE"
    aliases, where = built
    if q.where:
        where.insert(0, corpus.where_sql(q.where, "n0.tree_id"))
    outer = dict(zip(bound, aliases))
    distinct = {n: tuple(lab(n)) for n in bound}

    def block(exprs, names, prefix):
        """The conditions of a coding value on the rows of the main section."""
        if not implied:
            return _conditions(corpus, exprs, dialect, names, outer=outer, distinct_from=distinct,
                               ranged=ranged, prefix=prefix, kinds=q.kinds)
        sees = main_sees | {n for e in exprs for n in pacql._line_names(e)}
        b = _conditions(corpus, exprs, dialect, names, outer=outer,
                        distinct_from={n: ids for n, ids in distinct.items() if n in sees},
                        ranged=ranged, prefix=prefix, kinds=q.kinds)
        if b is not None:        # two implied nodes that this value is the one to name together
            seen = [n for n in implied if n in sees]
            b[1].extend(f"{outer[x]}.pre <> {outer[y]}.pre" for i, x in enumerate(seen) for y in seen[i + 1:]
                        if not {x, y} <= main_sees and lab(x) & lab(y))
        return b

    # the listed nodes of each value that are not in the main section (an
    # implied one with the variable that implies it)
    listed = {key: [n for n in _positive_names(exprs) if n in output_nodes and n not in main_names
                    and (n not in implied or implied[n][1] == key[0])]
              for key, exprs in q.blocks.items()}
    parts, lists = [], []       # columns of the inner query; the lists of the variables, last first
    terms, weight = [], 1
    for vi in range(len(all_vars) - 1, -1, -1):
        var = all_vars[vi]
        whens = []
        nodes_of = []           # WHEN ... THEN the listed nodes of the value
        with_nodes = any(listed.get((var, val)) for val in q.values[var])
        for k, val in enumerate(q.values[var]):
            exprs = q.blocks[(var, val)]
            names = listed.get((var, val))
            if not exprs:
                flag = "TRUE"
            elif names:
                own = [n for n in names if n not in implied]
                b = block(exprs, own, f"v{vi}_{k}_")
                if b is None:
                    flag = "FALSE"
                else:
                    alias = {**outer, **dict(zip(own, b[0]))}
                    nodes = f"[{', '.join(f'{alias[n]}.pre' for n in names)}]"
                    holds = " AND ".join(b[1] or ["TRUE"])
                    flag = (f"(SELECT min({nodes}) FROM {', '.join(f'nodes {x}' for x in b[0])} WHERE {holds})"
                            if own else f"(CASE WHEN {holds} THEN {nodes} END)")
            else:
                b = block(exprs, [], f"v{vi}_{k}_")
                flag = "FALSE" if b is None else "(" + " AND ".join(b[1] or ["TRUE"]) + ")"
            if with_nodes:
                parts.append(f"{flag} AS x{vi}_{k}")
                flag = f"x{vi}_{k}" + (" IS NOT NULL" if names and flag != "FALSE" else "")
                nodes_of.append(f"WHEN {flag} THEN " + (f"x{vi}_{k}" if flag.endswith("NULL") else "[]::INTEGER[]"))
            whens.append(f"WHEN {flag} THEN {k * weight}")
        terms.append("CASE " + " ".join(whens) + " END")
        if with_nodes:
            lists.append("CASE " + " ".join(nodes_of) + " END")
        elif any(listed.values()):          # worked out in the inner query, where the nodes are
            parts.append(f"{terms[-1]} AS x{vi}")
            terms[-1] = f"x{vi}"
        weight *= len(q.values[var])
    combo = " + ".join(reversed(terms)) if terms else "0"

    out = [outer[n] for n in main_names[1:] if n in output_nodes]
    binding = "[" + ", ".join(f"{a}.pre" for a in out) + "]" if out else "NULL::INTEGER[]"
    frm = ", ".join(f"nodes {a}" for a in aliases)
    if parts:
        main_list = binding if out else "[]::INTEGER[]"
        inner = (f"SELECT n0.tree_id AS t, n0.pre AS a, {main_list} AS m, {', '.join(parts)}\n"
                 f"FROM {frm}\nWHERE " + "\n  AND ".join(where or ["TRUE"]))
        return (f"SELECT t, a, c, b FROM (\nSELECT t, a, {combo} AS c, {' || '.join(['m'] + lists[::-1])} AS b "
                f"FROM (\n{inner}\n)\n) WHERE c IS NOT NULL\n"
                "QUALIFY row_number() OVER (PARTITION BY t, a ORDER BY c, b) = 1\n"
                "ORDER BY t, a")
    return (f"SELECT t, a, c, b FROM (\n"
            f"SELECT n0.tree_id AS t, n0.pre AS a, {combo} AS c, {binding} AS b\n"
            f"FROM {frm}\nWHERE " + "\n  AND ".join(where or ["TRUE"]) + "\n) WHERE c IS NOT NULL\n"
            "QUALIFY row_number() OVER (PARTITION BY t, a ORDER BY c, b) = 1\n"
            "ORDER BY t, a")


EMPTY_KIND = re.compile(r"\*[^\W\d_]*\*|0")


def _typed_kind(pattern: str) -> str | None:
    """The empty category a pattern was probably meant to be, as written
    with backslashes or a trailing '.*' (CorpusSearch's '\\*T*', '\\*T\\*.*'):
    '*T*'; None if it does not look like one."""
    kind = re.sub(r"(?:[-=]\d+)?(?:\.\*)?$", "", pattern.replace("\\", ""), count=1)
    return kind if EMPTY_KIND.fullmatch(kind) else None


# A '*' as CorpusSearch uses it, standing for any characters: at the start of
# a pattern or after a letter, digit or '-' ('NP*', 'IP-MAT*', '*-SBJ', '*').
# In a regular expression it repeats the character before it, so 'NP*' is N
# followed by any number of P. Not after '.', '\\', ']'
# or ')', where it is meant as a regular expression ('.*', '\\*', '(N|D)*').
STAR = re.compile(r"(?:^|(?<=[^\W_]|-))\*")
EMPTY_LIKE = re.compile(r"\*[^\W\d_]*\*")      # '*T*', '*con*': an empty category, not a wildcard


def star_pattern(pattern: str, word: bool = False) -> str | None:
    """The pattern with CorpusSearch's '*' written as '.*', if it has one;
    None otherwise. For words, empty categories ('*con*') are left out."""
    if "\\*" in pattern or (word and EMPTY_LIKE.search(pattern)):
        return None       # an empty category ('\\*T*', CorpusSearch's trace): its own hints
    return STAR.sub(".*", pattern) if STAR.search(pattern) else None


def _star_hint(pattern: str, word: bool = False) -> str:
    suggestion = star_pattern(pattern, word)
    if suggestion is None:
        return ""
    return (f". In patterns, * repeats the character before it (CorpusSearch's * is .* here): "
            f"write '{suggestion}'")


def _check_star_names(corpus: Corpus, q: Query, dialect: Dialect):
    """A node name with CorpusSearch's '*' that matches no label ('IP*'):
    an error that says what the '*' means here (before, the error was that
    it matched words, 'e.g. I'). One that matches labels runs, with a notice
    (unmatched_notes)."""
    exprs = q.main + [e for es in q.blocks.values() for e in es] + [e for b in q.none for e in b]
    for e in exprs:
        if e.op in EXISTS and e.op != "labelexists":
            continue
        names = [e.a, e.b] if e.op in BINARY else [e.a, e.b] if e.op == "haslabel" else [e.a]
        for name in names:
            if name in q.kinds and q.kinds[name] != "labelexists":
                continue
            pattern = label_pattern(name, dialect)
            pattern = pattern[1:] if dialect.label_negation and pattern.startswith("!") else pattern
            suggestion = star_pattern(pattern)
            if suggestion is None:
                continue
            try:
                if corpus.label_ids(pattern, dialect):
                    continue
            except PacqlError:
                continue
            raise PacqlError(f"'{name}' matches no label. In patterns, * repeats the character before "
                             f"it (CorpusSearch's * is .* here): write '{suggestion}'", e.line)


def _empty_hint(pattern: str) -> str:
    """For an invalid pattern that looks like an empty category ('*T*',
    unescaped): how to find one."""
    kind = _typed_kind(pattern)
    if not kind or kind == "0":
        return ""
    short = f" (or without the stars: 'idomsempty {kind[1:-1]}')" if len(kind) > 2 else ""
    return (f". Empty categories are matched on the node above them with idomsempty, e.g. "
            f"'NP.* idomsempty {kind}'{short}")


def check_form(q: Query, dialect: Dialect = DEFAULT):
    """Mistakes seen in the query itself, whatever the trees: a node whose
    pattern is an empty category ('NP-OB1.* idoms \\*T\\*.*', as one writes
    a trace in CorpusSearch). No label has a '*' in it (none in any corpus
    on the site, 10 December 2026), so the line could never hold; in a
    check on a few trees that would go unnoticed. In a search,
    _check_words_as_labels usually says it first, with an example."""
    exprs = q.main + [e for es in q.blocks.values() for e in es] + [e for b in q.none for e in b]
    for e in exprs:
        if e.op in EXISTS and not e.marked:
            continue
        names = [e.a, e.b] if e.op in BINARY else [e.a]
        for name in names:
            if name in q.kinds and name not in q.implicit and not e.marked:
                continue
            pattern = label_pattern(name, dialect)
            pattern = pattern[1:] if dialect.label_negation and pattern.startswith("!") else pattern
            kind = _typed_kind(pattern)
            if not kind or kind == "0":
                continue
            other = e.a if name == e.b and e.op in BINARY else "NP.*"
            short = f" (or without the stars: '{other} idomsempty {kind[1:-1]}')" if len(kind) > 2 else ""
            raise PacqlError(f"'{name}' is written as an empty category ({kind}), which is not a node: "
                             f"nodes are found by their labels. Name the node above it and use idomsempty, "
                             f"e.g. '{other} idomsempty {kind}'{short}", e.line)


def form_notes(q: Query, dialect: Dialect = DEFAULT) -> list[str]:
    """The notes of query_notes that hold whatever the trees: former
    relation names, definitions, CorpusSearch's '*' (without what it
    matches), logic values that can never hold."""
    if dialect.legacy:
        return []
    return (list(q.rename_notes) + list(q.define_notes) + unmatched_notes(None, q, dialect, limit=None)
            + define_notes(q) + number_notes(q, dialect) + list(q.logic_notes))


def _check_words_as_labels(corpus: Corpus, q: Query, dialect: Dialect):
    """A node in a relation is found by its label. A pattern that matches no
    label but does match words, such as '\\*T\\*.*' (a trace, as one writes
    it in CorpusSearch: 'NP-SBJ iDoms \\*T*'), would silently find nothing:
    say so, and how to write it. Terminals are not nodes in PaCQL: a word or
    an empty category is matched on the node right above it."""
    exprs = q.main + [e for es in q.blocks.values() for e in es] + [e for b in q.none for e in b]
    for e in exprs:
        if e.op in EXISTS and not e.marked:
            continue
        names = [e.a, e.b] if e.op in BINARY else [e.a]
        for name in names:
            if name in q.kinds and name not in q.implicit and not e.marked:
                continue
            pattern = label_pattern(name, dialect)
            if corpus.label_ids(pattern, dialect):
                continue
            try:
                words = corpus.word_ids(pattern, dialect)
            except PacqlError:
                continue
            typed = _typed_kind(pattern)
            if typed and corpus.empty_ids(typed):
                example = typed          # '\\*T*' matches '*' (or nothing), not '*T*': show what was meant
            elif words:
                example = corpus.words[words[0]]
            else:
                continue
            empty = example == "0" or example.startswith("*")
            if empty:
                kind = re.sub(r"[-=]\d+$", "", example)
                how = (f"name the node above it and use idomsempty, e.g. 'NP.* idomsempty {kind}'"
                       + (f" (or without the stars: 'idomsempty {kind[1:-1]}')"
                          if len(kind) > 2 and kind[0] == kind[-1] == "*" else "")
                       + (" and then 'X sameindex NP.*' (sameindex also compares the index of a trace "
                          "under a node)" if e.op == "sameindex" else ""))
            else:
                how = (f"name the node above it and use idomsleaf, e.g. 'N.* idomsleaf {pattern}', "
                       f"or '{pattern} wordexists'")
            raise PacqlError(f"'{name}' matches no label but matches words (e.g. '{example}'). "
                             f"Words and empty categories are matched on the node above them: {how}",
                             e.line)


def unmatched_notes(corpus: Corpus | None, q: Query, dialect: Dialect = DEFAULT, limit: int | None = 3,
                    where_found: str = "in this corpus", stars: bool = True,
                    starred_out: list | None = None) -> list[str]:
    """Sentences about patterns that match nothing in this corpus (a typo,
    or a label another corpus has), for a notice under the query box. A
    positive line with one never holds, which shows as few or no results;
    a negated line, a '!' pattern or a none: block with one holds for
    everything, which does not show at all, so a typo there would go
    unnoticed. Not in the 2015 dialect.

    Last, one note about patterns with CorpusSearch's '*' that match
    something (``stars``: False leaves it out). ``corpus`` None: only that
    note, judged by the query alone (form_notes). ``where_found``: how
    the notes name what was searched. ``starred_out``: a list that gets
    (pattern, what it matches or None, kind, pattern meant) for that note."""
    if dialect.legacy:
        return []
    lines = q.text.splitlines()

    def written(e):
        return lines[e.line - 1].strip() if e.line and e.line <= len(lines) else ""

    # patterns with CorpusSearch's '*' that do match something: (pattern,
    # what it matches, "label"/"word"/"lemma", the pattern meant)
    starred: list[tuple[str, list[str] | None, str, str]] = []
    star_seen = set()

    def star_note(pattern, ids, names, what, word=False):
        suggestion = star_pattern(pattern, word)
        if suggestion is None or pattern in star_seen:
            return
        star_seen.add(pattern)
        shown = None if ids is None else sorted(names[i] or "(none: the tree's outer bracket)" for i in ids)
        starred.append((pattern, shown, what, suggestion))

    def label_none(name):
        """(the positive pattern, whether written with '!') if it matches no label."""
        pattern = label_pattern(name, dialect)
        neg = dialect.label_negation and pattern.startswith("!")
        pattern = pattern[1:] if neg else pattern
        if corpus is None:
            star_note(pattern, None, None, "label")
            return None
        try:
            ids = corpus.label_ids(pattern, dialect)
        except PacqlError:
            return None
        if ids:
            star_note(pattern, ids, corpus.labels, "label")
            return None
        return pattern, neg

    def word_none(pattern, lemma=False, nocase=False, tokens=False):
        neg, rest = negated_word(pattern, dialect)
        if corpus is None:
            star_note(rest, None, None, "lemma" if lemma else "word", word=True)
            return None
        vocab = corpus.lemma_ids if lemma else corpus.token_ids if tokens else corpus.word_ids
        try:
            ids = vocab(rest, dialect, nocase)
        except PacqlError:
            return None
        if ids:
            names = corpus.lemmas if lemma else corpus.tokens if tokens else corpus.words
            star_note(rest, ids, names, "lemma" if lemma else "word", word=True)
            return None
        return rest, neg

    def hint(pattern, what):
        """Why a pattern may match nothing: '[x]' read as part of it, or
        CorpusSearch's '*'."""
        m = re.match(r"\[([^\]]*)\](.+)$", pattern)
        if m and not m.group(1).isdecimal():
            return (f" [{m.group(1)}] is read as part of the pattern (one of the characters between "
                    f"the brackets); a prefix that makes a second node is a number: [1]{m.group(2)}, "
                    f"[2]{m.group(2)}.")
        suggestion = star_pattern(pattern, word=what != "label")
        if suggestion:
            return (f" In patterns, * repeats the character before it (CorpusSearch's * is .* here): "
                    f"write {suggestion}.")
        return ""

    notes: list[str] = []
    seen = set()

    def note(e, found, what, where):
        pattern, neg = found
        if (pattern, e.line) in seen:
            return
        seen.add((pattern, e.line))
        line = f"line {e.line} ({written(e)})" if e.line else "a line"
        before = len(notes)
        if neg:
            notes.append(f"'{pattern}' matches no {what} {where_found}, so '!{pattern}' on {line} "
                         f"matches every {what}.")
        elif where[0] == "none":
            notes.append(f"'{pattern}' matches no {what} {where_found}, so {line} never holds, and "
                         "its none: block rules out nothing.")
        elif e.negated:
            notes.append(f"'{pattern}' matches no {what} {where_found}, so {line} holds every time "
                         "it is tested.")
        else:
            notes.append(f"'{pattern}' matches no {what} {where_found}, so {line} never holds.")
        if len(notes) > before:
            notes[-1] += hint(pattern, what)

    def check(e, bound, where):
        if e.op in TREE_ID or e.a == pacql.TREE_NODE:
            return                          # tree_id_notes
        names = []
        if e.op in BINARY:
            names = [e.a, e.b]
        elif e.op in STRING_EXISTS:
            if e.op in NEAR:
                try:
                    _, _, left, right = near_sides(e.a)
                except PacqlError:
                    return
                sides = [left, right]
            else:
                words, quote = quoted(e.a)
                sides = [(words.split(), quote == "'")]
            for ps, nocase in sides:
                for p in ps:
                    found = word_none(p, "lemma" in e.op, nocase, tokens=True)
                    if found:
                        note(e, found, "word" if "lemma" not in e.op else "lemma", where)
            return
        elif e.op in EXISTS:
            if e.op == "labelexists":
                names = [e.a]
            elif e.op in ("wordexists", "lemmaexists"):
                pattern, nocase = word_pattern(label_pattern(e.a, dialect), dialect)
                found = word_none(pattern, e.op == "lemmaexists", nocase)
                if found:
                    note(e, found, "lemma" if e.op == "lemmaexists" else "word", where)
                return
            else:                 # exists: a label or a word
                pattern = label_pattern(e.a, dialect)
                if label_none(e.a) and word_none(pattern):
                    note(e, label_none(e.a), "label or word", where)
                return
        else:
            names = [e.a]
            if e.op == "haslabel":
                names.append(e.b)
            elif e.op in ("idomsleaf", "idomslemma"):
                pattern, nocase = word_pattern(e.b, dialect)
                found = word_none(pattern, e.op == "idomslemma", nocase)
                if found:
                    note(e, found, "lemma" if e.op == "idomslemma" else "word", where)
            elif e.op in STRING:
                for p in e.b.split():
                    found = word_none(p, "lemma" in e.op, e.nocase, tokens=True)
                    if found:
                        note(e, found, "lemma" if "lemma" in e.op else "word", where)
        for name in names:
            if name in q.kinds and name not in q.implicit and e.op != "labelexists":
                continue                    # its exists line is checked
            found = label_none(name)
            if not found:
                continue
            if found[1]:
                note(e, found, "label", where)
            elif e.op in BINARY and e.negated and name == e.b and name not in bound:
                note(e, found, "label", where)
            elif e.op == "haslabel" and name == e.b:
                note(e, found, "label", where)
            else:
                # a node that has to be found: the line never holds (also a
                # negated one, whose node A must be there)
                note(Expr(e.op, e.a, e.b, False, e.line), found, "label", where)

    main_bound = set(bound_names(q.main))
    for e in q.main:
        check(e, main_bound, ("main",))
    for key, exprs in q.blocks.items():
        bound = main_bound | set(bound_names(exprs))
        for e in exprs:
            check(e, bound, ("value", key))
    for block in q.none:
        bound = main_bound | set(bound_names(block))
        for e in block:
            if e.op in BINARY and e.negated or e.op in EXISTS and e.negated:
                check(e, bound, ("main",))      # a negated line in a block: as anywhere
            else:
                check(e, bound, ("none",))
    # in the order written (a node marked with '@' has its labelexists line first)
    starred.sort(key=lambda x: (q.text.find(x[0]) % (len(q.text) + 1)))
    if starred_out is not None:
        starred_out.extend(starred)
    return (notes + ([star_sentence(starred)] if stars and starred else []))[:limit]


def star_sentence(starred: list[tuple[str, list[str] | None, str, str]]) -> str:
    """One note about the patterns written with CorpusSearch's '*' (see
    unmatched_notes): what they match here, if known, and what to write."""
    if len(starred) == 1:
        pattern, shown, what, suggestion = starred[0]
        if shown is None:
            return (f"'{pattern}' is a regular expression, where * repeats the character before it. "
                    f"For CorpusSearch's {pattern}, write {suggestion}.")
        some = ", ".join(shown[:5]) + (", ..." if len(shown) > 5 else "")
        return (f"'{pattern}' is a regular expression, where * repeats the character before it, "
                f"so here it matches the {what}{'s' if len(shown) > 1 else ''} {some}. "
                f"For CorpusSearch's {pattern}, write {suggestion}.")
    names = _names_list([p for p, *_ in starred])
    known = [x for _, shown, _, _ in starred if shown is not None for x in shown]
    here = ""
    if known:
        known = list(dict.fromkeys(known))
        listed = (", ".join(known[:8]) + ", ...") if len(known) > 8 else \
            ", ".join(known[:-1]) + " and " + known[-1] if len(known) > 1 else known[0]
        here = ", so here they match only " + listed
    return (f"{names} are regular expressions, where * repeats the character before it{here}. "
            f"For CorpusSearch's meaning, write {', '.join(s for *_, s in starred)}.")


def _names_list(names: list[str]) -> str:
    quoted_names = [f"'{n}'" for n in names]
    return " and ".join(quoted_names) if len(names) < 3 else ", ".join(quoted_names[:-1]) + " and " + quoted_names[-1]


def define_notes(q: Query) -> list[str]:
    """define: words that become one name, and so one node: two defined
    words with the same replacement, or a defined word whose replacement is
    also written out; and a defined word left as written outside a label
    slot."""
    if not q.defines:
        return []
    replacement_of = {name: replacement for name, replacement, _ in q.defines}
    skipped_notes = []
    for word, n in dict.fromkeys(q.define_skipped):
        skipped_notes.append(f"line {n}: '{word}' is defined (as {replacement_of.get(word, '?')}), but a "
                             "definition stands only for a label pattern, so here it is read as written.")
    define_lines = {n for _, _, n in q.defines}
    lines = q.text.splitlines()
    used: dict[str, int] = {}             # name as written, in a label slot -> first line
    header, start = None, True
    for n, line in enumerate(lines, 1):
        if line.startswith("#"):
            continue
        if not line.strip():
            header, start = None, True
            continue
        words = line.split()
        if start and ((len(words) == 1 and ":" in line) or words[0] == "define:"):
            header, start = ("define:" if words[0] == "define:" else line.strip()), False
            continue
        start = False
        if n in define_lines or header == "define:":
            continue
        for k in pacql._label_slots(words, header):
            token = re.sub(r"^@?!?(?:\[\d+\])?!?", "", words[k])
            used.setdefault(token, n)
    by_replacement: dict[str, list[str]] = {}
    for name, replacement, _ in q.defines:
        if name in used and name not in by_replacement.get(replacement, []):
            by_replacement.setdefault(replacement, []).append(name)
    notes = []
    for replacement, names in by_replacement.items():
        if len(names) > 1:
            both = "both" if len(names) == 2 else "all"
            notes.append(f"{_names_list(names)} are {both} defined as {replacement}, so they are one node. "
                         f"For different nodes, write " + _names_list([f"[{i}]{x}" for i, x in
                                                                       enumerate(names, 1)]).replace("'", "")
                         + ".")
        elif replacement in used:
            name = names[0]
            notes.append(f"'{name}' is defined as {replacement}, which line {used[replacement]} also writes "
                         f"out, so both stand for one node. For two nodes, write [1]{name} and "
                         f"[2]{replacement}.")
    return notes + skipped_notes


def tree_id_notes(corpus: Corpus, q: Query) -> list[str]:
    """Patterns for a tree's ID (inid, where:, logic lines) that match no
    tree, with one that does if it is easy to guess: CorpusSearch's '*', or
    a part of the ID where the whole is needed."""
    notes = []
    for p, line in dict.fromkeys(pacql.tree_patterns(q)):
        if 1 in corpus.tree_hits(p, line=line):
            continue
        if p.what != "id":
            notes.append(f"'{p.text}' (line {line}) matches no treeid in this corpus. treeid counts the trees of "
                         f"the whole corpus, from 1 to {corpus.info['trees']}.")
            continue
        note = f"'{p.text}' (line {line}) matches no tree ID in this corpus."
        starred = star_pattern(p.text)
        for guess in ([starred] if starred else []) + [f".*{(starred or p.text).strip('.*')}.*"]:
            g = TreePattern("id", guess, p.nocase)
            if g.error() is None and p.text and 1 in corpus.tree_hits(g):
                note += (" In patterns, CorpusSearch's * is .*" if guess == starred
                         else " The pattern has to match the whole ID") + f": write {guess}."
                break
        notes.append(note)
    return notes


def _section_lines(q: Query) -> list[list[Expr]]:
    """The lines each section is read with: the main section alone, then
    each coding value, alternative and none: block with the main section."""
    return [q.main] + [q.main + exprs for exprs in list(q.blocks.values()) + q.none if exprs]


def number_notes(q: Query, dialect: Dialect) -> list[str]:
    """One number on two patterns within a section: '[1]NEG' and '[1]MD.*'
    look like one node, but the number is only a part of the name. Between
    alternatives, or two values of a variable, a number can well stand for
    the same role."""
    found: dict[tuple[str, str], None] = {}
    for lines in _section_lines(q):
        by_number: dict[str, list[str]] = {}
        for name in dict.fromkeys(n for e in lines for n in pacql._line_names(e)):
            m = pacql.NODE_PREFIX.match(name.lstrip("!"))
            if m:
                by_number.setdefault(m.group(1), []).append(name)
        for names in by_number.values():
            if len({label_pattern(n, dialect) for n in names}) > 1:
                found.setdefault((names[0], names[1]))
    return [f"'{a}' and '{b}' are two different nodes: a number keeps names with the same pattern apart, and does "
            "not say which node is meant. For one node, write one name in every line, and haslabel for another "
            "label pattern." for a, b in found]


def tag_notes(corpus: Corpus, q: Query, dialect: Dialect) -> list[str]:
    """A word (or lemma) and a label pattern named as daughters of one node,
    where the pattern matches the word's own tag: 'NP-SBJ idoms konungur',
    'konungur lemmaexists', 'NP-SBJ idoms N-N' asks for two nodes, and the
    tag of the word was probably meant. Not when a line relates the two."""
    notes, seen = [], set()
    for lines in _section_lines(q):
        lines = [e for e in lines if e.op in pacql.BINARY]
        parents: dict[str, set[str]] = {}
        for e in lines:
            if e.op in PARENT_OPS and not e.negated:
                parents.setdefault(e.b, set()).add(e.a)
        words = [n for n in parents if q.kinds.get(n) in ("wordexists", "lemmaexists")]
        for word in words:
            for tag in parents:
                if (word, tag) in seen or tag in q.kinds or not parents[word] & parents[tag] \
                        or any({e.a, e.b} == {word, tag} for e in lines):
                    continue
                seen.add((word, tag))
                lemma = q.kinds[word] == "lemmaexists"
                try:
                    pattern, nocase = word_pattern(label_pattern(word, dialect), dialect)
                    neg, pattern = negated_word(pattern, dialect)
                    ids = (corpus.lemma_ids if lemma else corpus.word_ids)(pattern, dialect, nocase)
                    labels = corpus.label_ids(label_pattern(tag, dialect), dialect)
                except PacqlError:
                    continue
                if neg or not ids or not labels or not corpus.has_word_with_label(ids, labels, lemma):
                    continue
                notes.append(f"'{word}' and '{tag}' are two different nodes here, a word and another node beside it. "
                             f"To say what the label of '{word}' is, write '{word} haslabel "
                             f"{label_pattern(tag, dialect)}' instead.")
    return notes


def query_notes(corpus: Corpus, q: Query, dialect: Dialect = DEFAULT, limit: int = 4,
                contents: bool = True) -> list[str]:
    """The notices under the query box, most important first: former
    relation names (pacql.RENAMED), patterns that
    match nothing, CorpusSearch's '*', a word and a tag that look like one
    node, names that are one node, a number on two patterns, logic values
    that can never hold (the lemma notice is added by the server). ``contents``: False leaves out those about what the
    index holds (an index of only some trees of the files searched)."""
    if dialect.legacy:
        return []
    held = (unmatched_notes(corpus, q, dialect, limit=None) + tree_id_notes(corpus, q)) if contents else []
    held += tag_notes(corpus, q, dialect) if contents else []
    return (list(q.rename_notes) + list(q.define_notes) + held + define_notes(q) + number_notes(q, dialect)
            + list(q.logic_notes))[:limit]


def compile_query(corpus: Corpus, q: Query, dialect: Dialect, ranged: bool = False,
                  combined: bool = True):
    for e in q.main + [e for exprs in q.blocks.values() for e in exprs] + [e for b in q.none for e in b]:
        if e.op in ("lemmaexists", "idomslemma", "domslemmastring", "spanslemmastring",
                    "domslemmastringlowest", "lemmastringexists", "lemmanear") \
                and not corpus.has_lemmas:
            neg = "!" if e.negated else ""
            if e.op == "lemmanear":
                raise PacqlError(f"'{e.a.replace(' lemmanear ', f' {neg}lemmanear ')}': this corpus has "
                                 "no lemmas; use near for words", e.line)
            line = (f"{e.a} {neg}{e.op}" if e.op in ("lemmaexists", "lemmastringexists")
                    else f'{e.a} {neg}{e.op} {string_text(e)}' if e.op in STRING else f"{e.a} {neg}idomslemma {e.b}")
            other = {"lemmaexists": "wordexists", "idomslemma": "idomsleaf",
                     "lemmastringexists": "stringexists"}.get(
                e.op, e.op.replace("lemma", ""))
            raise PacqlError(f"'{line}': this corpus has no lemmas; use {other} for words", e.line)
    if q.node_meta.get("lemmastring") and not corpus.has_lemmas:
        raise PacqlError(f"'node lemmastring {q.node_meta['lemmastring'][0]}': this corpus has no lemmas; "
                         "use nodestring for words", q.meta_lines[("node", "lemmastring", 0)])
    for p, line in pacql.tree_patterns(q):
        corpus.tree_hits(p, line=line)       # a pattern that is an error is one before the search
    if not dialect.legacy and corpus.HINTS:
        _check_star_names(corpus, q, dialect)
        _check_words_as_labels(corpus, q, dialect)
    if not dialect.legacy:
        check_form(q, dialect)
    output_nodes = {n for names in q.node_meta.values() for n in names}
    where_trees = corpus.where_sql(q.where, "n0.tree_id") if q.where else None
    plans = [compile_subquery(corpus, sq, dialect, output_nodes, ranged=ranged, where_trees=where_trees)
             for sq in q.subqueries]
    if q.dropped and len(q.dropped) == len(q.subqueries):
        return None, plans          # a filter removes every combination
    if combined and len(q.subqueries) > 1 and q.main:
        sql = compile_combined(corpus, q, dialect, ranged=ranged)
        if sql == "NONE":
            return None, plans
        if sql is not None:
            return _filtered(sql, q.dropped), plans
    # combinations after the last one a filter leaves are not needed: they
    # could only take results that are then removed
    last = max(i for i in range(len(plans)) if i not in q.dropped)
    parts = [f"SELECT t, a, {i} AS c, b FROM ({p.sql})" for i, p in enumerate(plans) if p.sql and i <= last]
    if not parts:
        return None, plans
    union = "\nUNION ALL\n".join(parts)
    sql = (f"SELECT t, a, c, b FROM (\n{union}\n)\n"
           "QUALIFY row_number() OVER (PARTITION BY t, a ORDER BY c) = 1\n"
           "ORDER BY t, a")
    return _filtered(sql, q.dropped), plans


def _filtered(sql: str, dropped: set[int]) -> str:
    """The results of the SQL without those whose combination a filter
    ('?!:') removes. Applied after each anchor has got its first combination,
    so that a removed result does not go on to a later combination it also
    matches."""
    if not dropped:
        return sql
    end = "\nORDER BY t, a"
    assert sql.endswith(end)
    gone = ", ".join(str(i) for i in sorted(dropped))
    return f"SELECT t, a, c, b FROM (\n{sql[:-len(end)]}\n) WHERE c NOT IN ({gone}){end}"


# -- results --------------------------------------------------------------------

_DISPLAY_POOL = None
_DISPLAY_LOCK = threading.Lock()


def _display_pool():
    """Threads for the per-combination lookups of ResultSet.matched_nodes
    (DuckDB plans and runs them outside Python's lock)."""
    global _DISPLAY_POOL
    with _DISPLAY_LOCK:
        if _DISPLAY_POOL is None:
            from concurrent.futures import ThreadPoolExecutor
            _DISPLAY_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="tbs-display")
        return _DISPLAY_POOL


def word_positions(words, mask, marker: str = "$"):
    """The words of a tree as the text column has them (split words
    rejoined): ([(first terminal, last terminal)] in order, {terminal: word
    number from 1}), terminals counted from 0 as leaf_start and leaf_end
    are. For 'meta: node firstwordposition / lastwordposition /
    wordsbetween'."""
    terminal = [i for i, m in enumerate(mask) if m]
    parts = [words[i] for i in terminal]
    spans, number = [], {}
    for k, (_, a, b) in enumerate(token_spans(parts, marker), 1):
        spans.append((terminal[a], terminal[b]))
        for j in range(a, b + 1):
            number[terminal[j]] = k
    return spans, number


def word_measure(kind: str, nds, positions) -> int | None:
    """The value of a word position column for its node(s) (tuples as
    ResultSet.details gives them), or None for no value.

    firstwordposition, lastwordposition: the number (from 1) of the word
        holding the node's first or last word; none for a node without words
    wordsbetween: the words wholly between the two nodes, in either order
        (an empty node, e.g. a trace, has its place in the string and counts
        as a point); none if one node dominates the other or they are one node"""
    spans, number = positions
    if kind == "wordsbetween":
        a, b = nds
        if a[5] == b[5] or a[5] < b[5] <= a[6] or b[5] < a[5] <= b[6]:
            return None
        if b[3] < a[3]:
            a, b = b, a
        return sum(1 for first, last in spans if first > a[4] and last < b[3])
    inside = [number[t] for t in range(nds[0][3], nds[0][4] + 1) if t in number]
    if not inside:
        return None
    return inside[0] if kind == "firstwordposition" else inside[-1]


class ResultSet:
    """The results of a query, and what is shown of them: the table of the
    TSV export, the keys used in tests, the nodes to highlight. Only the
    rows are kept (Results); labels, words and tree texts are read from the
    index for the rows asked for, a page or a chunk at a time, so that a
    large result set costs little to keep."""

    CHUNK = 50_000      # rows read from the index at a time for the whole table

    def __init__(self, corpus: Corpus, query: Query, plans, results, dialect, sql):
        self.corpus, self.query, self.plans = corpus, query, plans
        self.results = results if isinstance(results, Results) else Results.from_rows(results)
        self.dialect, self.sql = dialect, sql

    def __len__(self):
        return len(self.results)

    def codes(self, combo: int, text_no: int | None = None, tree_attrs: dict | None = None,
              tree_id: int | None = None) -> dict[str, str]:
        """The coding values of a result, logic variables included (pacql
        Query.columns). Without text attributes in logic variables they were
        worked out per combination when the query was read; with them (or the
        tree's ID), here, once per combination, attribute values and outcome
        of the comparisons with the tree's ID."""
        q = self.query
        base = q.subqueries[combo].codes
        if not q.logic_text:
            return base
        legacy = self.dialect.legacy_words

        def attr(name):
            return self.corpus.attribute(text_no, tree_attrs, name, legacy) if text_no is not None else ""
        names = self._logic_attrs()
        outcome = self.tree_outcome(tree_id)
        key = (combo, tuple(attr(a) for a in names), outcome)
        cache = self.__dict__.setdefault("_codes_cache", {})
        if key not in cache:
            from .logic import logic_codes
            cache[key] = logic_codes(q.logic, base, attr, self.tree_truth(outcome))
        return cache[key]

    def _tree_tests(self) -> dict[tuple, int]:
        """The comparisons with tree.id and tree.treeid in logic variables
        and filters, numbered."""
        if not hasattr(self, "_tree_tests_used"):
            from .logic import compare, tree_tests
            q = self.query
            exprs = [e for lv in q.logic for _, es, _ in lv.values for e in es] + [e for f in q.filters for e in f.exprs]
            tests = list(dict.fromkeys(t for e in exprs for t in tree_tests(e)))

            def holds(test):
                _, _, op, rhs = test
                if op not in ("==", "!="):
                    return lambda t: compare(t, op, rhs)
                hits = self.corpus.tree_hits(rhs[0], rhs[1] != (op == "!="))
                return lambda t: hits[t] == 1
            self._tree_holds = [holds(t) for t in tests]
            self._tree_tests_used = {t: i for i, t in enumerate(tests)}
        return self._tree_tests_used

    def tree_outcome(self, tree_id: int | None) -> tuple[bool, ...]:
        """Which of the comparisons with the tree's ID hold for a tree."""
        if not self._tree_tests() or tree_id is None:
            return ()
        return tuple(h(tree_id) for h in self._tree_holds)

    def tree_truth(self, outcome: tuple[bool, ...]):
        """logic.evaluate's ``tree`` for an outcome."""
        tests = self._tree_tests()
        return (lambda e: outcome[tests[e]]) if outcome else None

    def text_filtered(self) -> "Results":
        """The results without those that a filter using a text attribute
        or the tree's ID removes ('?!:'), tested with each result's own
        values and its text's (or tree's) attributes."""
        from .logic import removed
        q, corpus, res = self.query, self.corpus, self.results
        filters = [f for f in q.filters if f.uses_text]
        legacy = self.dialect.legacy_words
        tree_text = corpus.tree_texts()
        attrs = {}
        cache: dict[tuple, bool] = {}
        keep = array("i")
        last, outcome = None, ()
        for i, (tree_id, combo) in enumerate(zip(res.t, res.c)):
            if i % self.CHUNK == 0 and corpus.tree_attributes:
                # not those of all trees at once: there can be millions
                attrs = corpus.tree_attrs(set(res.t[i:i + self.CHUNK]))
                cache.clear()
            text_no, tree_attrs = tree_text[tree_id], attrs.get(tree_id)
            if tree_id != last:              # the rows are in tree order
                last, outcome = tree_id, self.tree_outcome(tree_id)
            key = (combo, text_no, tree_id if tree_attrs else None, outcome)
            if key not in cache:
                codes = self.codes(combo, text_no, tree_attrs, tree_id)
                cache[key] = removed(filters, codes,
                                     lambda a: corpus.attribute(text_no, tree_attrs, a, legacy),
                                     self.tree_truth(outcome))
            if not cache[key]:
                keep.append(i)
        return res.select(keep)

    def _logic_attrs(self) -> list[str]:
        if not hasattr(self, "_attrs_used"):
            from .logic import uses
            self._attrs_used = sorted({r[1] for lv in self.query.logic for _, exprs, _ in lv.values
                                       for e in exprs for r in uses(e) if r[0] == "text"})
        return self._attrs_used

    def details(self, results, words: bool = False):
        """What the index says about some result rows (a list of Result):

        nodes        {(tree, pre): (label_id, pos, nodewords, leaf_start, leaf_end,
                     pre, last)}
                     for the anchor and the listed nodes
        trees        {tree: (text_no, ordinal, tree_ref, text, treewords, words, mask, position)};
                     words and mask (every terminal, and which are words)
                     only with ``words``, else None
        tree_attrs   {tree: {attribute: value}} for corpora with attributes
                     of single trees"""
        nodes, trees = {}, {}
        if not results:
            return nodes, trees, {}
        legacy = self.dialect.legacy_words
        want = set()
        for r in results:
            want.add((r.tree_id, r.anchor_pre))
            want.update((r.tree_id, p) for p in r.binding)
        t, p = zip(*want)
        _want = pa.table({"t": pa.array(t, pa.int32()), "p": pa.array(p, pa.int32())})
        nodewords = "n.nodewords_legacy" if legacy else "n.nodewords"
        text, treewords = ("tr.text_legacy", "tr.treewords_legacy") if legacy else ("tr.text", "tr.treewords")
        more = "tr.words, tr.wordmask" if words else "NULL, NULL"
        con = self.corpus.con.cursor()
        con.register("_want", _want)
        try:
            for row in con.execute(
                    f"SELECT n.tree_id, n.pre, n.label_id, n.pos, {nodewords}, n.leaf_start, n.leaf_end, "
                    "n.pre, n.last FROM nodes n JOIN _want w ON n.tree_id = w.t AND n.pre = w.p").fetchall():
                nodes[(row[0], row[1])] = row[2:]
            for row in con.execute(
                    f"SELECT tr.tree_id, tr.text_no, tr.ordinal, tr.tree_ref, {text}, {treewords}, {more}, "
                    "tr.position "
                    "FROM trees tr SEMI JOIN (SELECT DISTINCT t FROM _want) w ON tr.tree_id = w.t").fetchall():
                trees[row[0]] = row[1:]
        finally:
            con.unregister("_want")
            con.close()
        return nodes, trees, self.corpus.tree_attrs(list(trees))

    NO_LEMMA = "_"      # in 'meta: node lemmastring', for a word without a lemma

    def _lemmas(self, trees) -> dict[int, list[tuple[int, str]]]:
        """{tree: [(terminal number, lemma)]} of every word of the trees, in
        order. The words are those of nodestring, but the parts of a split
        word have a lemma each, as in spanslemmastring."""
        out: dict[int, list] = {t: [] for t in trees}
        if not out:
            return out
        cur = self.corpus.con.cursor()
        cur.register("_trees", pa.table({"t": pa.array(out, pa.int32())}))
        try:
            for t, at, lemma in cur.execute(
                    "SELECT n.tree_id, n.leaf_start, l.lemma FROM nodes n SEMI JOIN _trees w ON n.tree_id = w.t "
                    "LEFT JOIN lemmas l USING (lemma_id) WHERE n.wpos IS NOT NULL ORDER BY 1, 2").fetchall():
                out[t].append((at, lemma or self.NO_LEMMA))
        finally:
            cur.unregister("_trees")
            cur.close()
        return out

    def _chunks(self):
        for i in range(0, len(self.results), self.CHUNK):
            yield self.results[i:i + self.CHUNK]

    def _node(self, r: Result, name: str, nodes):
        """(label_id, pos, nodewords, leaf_start, leaf_end, pre, last) of an
        output node, or None."""
        names = self.plans[r.combo].nodes
        if name not in names:
            return None
        i = names.index(name)
        pre = r.anchor_pre if i == 0 else r.binding[i - 1]
        return nodes[(r.tree_id, pre)]

    def places(self, offset: int = 0, count: int | None = None,
               label: bool = False, penn: bool = False) -> list[list]:
        """[file, position, ref, path] of each result row from ``offset`` (all,
        or ``count``): the tree's place in its file (trees.position) and
        the anchor's path, the child numbers from the tree's top node as the
        index reads it (nodes.pos; [] for that node itself). One join in the
        index for all rows (/api/jobs/{id}/places).

        ``label``: then also the anchor's label as written, its index
        included (``NP-1``; the index has it as label + idx_label).
        ``penn``: then also the anchor's subtree on one line, as in the
        file but for line breaks and spaces (from trees.penn, each tree
        parsed once). Both are for Annotald."""
        res = self.results
        end = len(res) if count is None else min(len(res), offset + count)
        if offset >= end:
            return []
        want = pa.table({"i": pa.array(range(end - offset), pa.int32()),
                         "t": pa.array(res.t[offset:end], pa.int32()),
                         "a": pa.array(res.a[offset:end], pa.int32())})
        cols = "tr.text_no, tr.position, tr.tree_ref, n.pos, w.t"
        joins = ""
        if label:
            cols += ", l.label, n.idx_label, n.idx_label_cs"
            joins += " JOIN labels l ON l.label_id = n.label_id"
        if penn or label:
            cols += ", tr.penn"
        cur = self.corpus.con.cursor()
        cur.register("_want", want)
        try:
            rows = cur.execute(
                f"SELECT {cols} FROM _want w "
                "JOIN trees tr ON tr.tree_id = w.t "
                f"JOIN nodes n ON n.tree_id = w.t AND n.pre = w.a{joins} ORDER BY w.i").fetchall()
        finally:
            cur.unregister("_want")
            cur.close()
        texts = self.corpus.texts
        parsed: dict[int, list] = {}
        out = []
        for row in rows:
            t, p, ref, pos, tid = row[:5]
            path = [int(x) for x in pos.split(".")] if pos else []
            item = [texts[t]["file"], p, ref, path]
            node = None

            def subtree():
                tree = parsed.get(tid)
                if tree is None:
                    tree = parsed[tid] = next(psd.parse_trees(row[-1]))
                node = tree
                for k in path:
                    node = node[1 + k]
                return node
            if label:
                # the index as written: '-00' is idx_label 0 but idx_label_cs -100;
                # a malformed one ('-001') has no value, so it is read from the tree
                lab, idx, value = row[5], row[6], row[7]
                if idx is None:
                    item.append(lab)
                elif value is not None:
                    item.append(f"{lab}-{index_text(value)}")
                else:
                    node = subtree()
                    item.append(node[0])
            if penn:
                node = node or subtree()
                item.append(psd.to_string(node))
            out.append(item)
        return out

    def matched_nodes(self, results: list[Result]) -> dict[tuple[int, int], dict[str, int]]:
        """For display: every named node of each given result (first binding
        in document order), as {(tree, anchor): {name: pre}}. Runs the full
        enumeration, but only for these anchors: one SQL per coding
        combination among them, each reading only the nodes of its trees
        (``nodes`` is redefined as those, so the conditions on other nodes
        and the NOT EXISTS lines read no other trees either), and the
        combinations at the same time. Most of the time of each is DuckDB
        planning a join of many nodes, not reading (IPCHG
        "OV/VO with auxiliaries", 8 combinations on the first page, 1.2 s ->
        0.2 s on the server)."""
        by_combo: dict[int, list[Result]] = {}
        for r in results:
            by_combo.setdefault(r.combo, []).append(r)

        def one(combo, rs):
            sq = self.query.subqueries[combo]
            names = set(bound_names(sq.exprs))
            plan = compile_subquery(self.corpus, sq, self.dialect, names, anchors_sql="_anchors")
            if not plan.sql:
                return {}
            trees = ",".join(str(t) for t in sorted({r.tree_id for r in rs}))
            sql = f"WITH nodes AS (SELECT * FROM main.nodes WHERE tree_id IN ({trees}))\n{plan.sql}"
            _want = pa.table({"t": pa.array([r.tree_id for r in rs], pa.int32()),
                              "a": pa.array([r.anchor_pre for r in rs], pa.int32())})
            cur = self.corpus.con.cursor()
            cur.register("_anchors", _want)
            try:
                return {(t, a): dict(zip(plan.nodes, [a] + list(b or [])))
                        for t, a, b in cur.execute(sql).fetchall()}
            finally:
                cur.unregister("_anchors")
                cur.close()

        out: dict[tuple[int, int], dict[str, int]] = {}
        if len(by_combo) == 1:
            for combo, rs in by_combo.items():
                out.update(one(combo, rs))
            return out
        for part in _display_pool().map(lambda kv: one(*kv), by_combo.items()):
            out.update(part)
        return out

    def keys(self):
        """Engine-independent result keys, as in tests/reference."""
        return (["file", "tree", "anchor_pos", "anchor_label"] + self.query.columns,
                [row for rows in self._key_rows() for row in rows])

    def iter_keys(self):
        """The same as text, piece by piece (as iter_tsv)."""
        yield "\t".join(["file", "tree", "anchor_pos", "anchor_label"] + self.query.columns) + "\n"
        for rows in self._key_rows():
            yield "".join("\t".join(row) + "\n" for row in rows)

    def _key_rows(self):
        for chunk in self._chunks():
            rows = []
            nodes, trees, tree_attrs = self.details(chunk)
            for r in chunk:
                text_no, ordinal = trees[r.tree_id][:2]
                lid, pos = nodes[(r.tree_id, r.anchor_pre)][:2]
                codes = self.codes(r.combo, text_no, tree_attrs.get(r.tree_id), r.tree_id)
                rows.append([self.corpus.texts[text_no]["file"], str(ordinal), pos,
                             self.corpus.labels[lid]] + [codes.get(k, "") for k in self.query.columns])
            yield rows

    def _text_cols(self):
        q = self.query
        key = self.corpus.info.get("text_key")
        if not self.dialect.legacy:
            # Q8: as written in the query, after the text id
            return ([key] if key else []) + [a for a in q.text_meta if a != key]
        return [a for a in self.corpus.text_attributes if a in q.text_meta or a == key]

    def _id_column(self) -> str | None:
        """The name of the tables' column with the trees' IDs, after treeid.
        If the query asks for it (meta: tree id), it is that column, with the
        name given there; else 'id', or 'id2' if another column has that name.
        None: no tree of the corpus has an ID, or --legacy."""
        q = self.query
        if self.dialect.legacy:
            return None
        if "id" in q.tree_meta:
            return q.meta_names.get(("tree", "id"), "id")
        if not self.corpus.has_tree_ids:
            return None
        taken, name, n = set(self.header()), "id", 2
        while name in taken:
            name, n = f"id{n}", n + 1
        return name

    def header(self, export: bool = False) -> list[str]:
        """The columns of the results: what the query asks for, treeid and
        text. ``export``: those of the tables to download (TSV, XLSX), which
        have the trees' IDs after treeid, asked for or not."""
        if export and (name := self._id_column()):
            header = self.header()
            if "id" in self.query.tree_meta:
                del header[-3]                  # it comes right before treeid
            return header[:-1] + [name, header[-1]]
        q = self.query
        header = list(q.columns)
        # column names chosen in meta: ('node objectwords:nodewords X'), or
        # the kind's name (pacql.node_columns)
        header += [column for _, _, column in pacql.node_columns(q)]
        header += [q.meta_names.get(("text", a), a) for a in self._text_cols()]
        if "treewords" in q.tree_meta:
            header.append(q.meta_names.get(("tree", "treewords"), "treewords"))
        if "id" in q.tree_meta:
            header.append(q.meta_names.get(("tree", "id"), "id"))
        return header + list(pacql.FIXED_COLUMNS)

    def rows(self, results, details=None, export: bool = False) -> list[list[str]]:
        """The table rows of some result rows (a list of Result), e.g. a
        page: self.rows(self.results[40:60]). ``details``: what
        self.details(results, words) returned, if the caller has it already
        (words are needed for 'meta: node nodestring'). ``export``: as in
        header()."""
        q = self.query
        id_last = export and self._id_column() is not None
        legacy = self.dialect.legacy_words
        strings = any(q.node_meta.get(k) for k in ("nodestring",) + pacql.WORD_POSITIONS)
        nodes, trees, tree_attrs = details or self.details(results, words=strings)
        text_cols = self._text_cols()
        marker = self.corpus.info.get("split_word_marker") or "$"
        rows = []
        positions = {}                # tree -> word positions (see word_positions)
        node_cols = pacql.node_columns(q)
        lemmas = self._lemmas(trees) if q.node_meta.get("lemmastring") else {}
        for r in results:
            text_no, _ordinal, ref, text, treewords, words, mask = trees[r.tree_id][:7]
            codes = self.codes(r.combo, text_no, tree_attrs.get(r.tree_id), r.tree_id)
            row = [codes.get(k, "") for k in q.columns]
            for kind, name, _column in node_cols:
                if kind in pacql.WORD_POSITIONS:
                    if r.tree_id not in positions:
                        positions[r.tree_id] = word_positions(words, mask, marker)
                    nds = [self._node(r, n, nodes) for n in (name if kind == "wordsbetween" else [name])]
                    v = None if None in nds else word_measure(kind, nds, positions[r.tree_id])
                    row.append("-" if v is None else str(v))
                    continue
                nd = self._node(r, name, nodes)
                if nd is None:
                    row.append("-")
                elif kind == "label":
                    row.append(self.corpus.labels[nd[0]])
                elif kind == "nodewords":
                    row.append(str(nd[2]))
                elif kind == "lemmastring":
                    row.append(" ".join(lemma for at, lemma in lemmas[r.tree_id] if nd[3] <= at <= nd[4]))
                else:
                    span = slice(nd[3], nd[4] + 1)
                    row.append(legacy_text(list(words[span])) if legacy
                               else plain_text(words[span], mask[span], marker))
            ta = tree_attrs.get(r.tree_id)
            row += [self.corpus.attribute(text_no, ta, a, legacy) for a in text_cols]
            if "treewords" in q.tree_meta:
                row.append(str(treewords))
            if "id" in q.tree_meta and not id_last:
                row.append(ref or "")
            treeid = self.corpus.tree_numbers[r.tree_id] if self.corpus.tree_numbers else r.tree_id
            row += [str(treeid), ref or "", text] if id_last else [str(treeid), text]
            rows.append(row)
        return rows

    def table(self):
        """Columns and all rows of the TSV export."""
        rows = []
        for chunk in self._chunks():
            rows += self.rows(chunk, export=True)
        return self.header(export=True), rows

    def iter_tsv(self):
        """The TSV export piece by piece (the header, then CHUNK rows at a
        time), so that a large one is never in memory as a whole."""
        yield "\t".join(self.header(export=True)) + "\n"
        for chunk in self._chunks():
            yield "".join("\t".join(row) + "\n" for row in self.rows(chunk, export=True))

    def tsv(self) -> str:
        return "".join(self.iter_tsv())
