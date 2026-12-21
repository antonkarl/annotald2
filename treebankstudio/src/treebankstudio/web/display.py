"""What the web interface shows of a finished query: a page of results, the
summary, the places, the downloads, the notes under the query box.

All of it matches the patterns of the query again (the nodes to highlight,
conditions on tree IDs, where: lines, notes about patterns that match
nothing), and a pattern is a regular expression a visitor wrote: some take
time that doubles with every repetition in them, and Python does nothing else
while one is matched. So a public server never matches them in the web
process. It asks processes of its own (workers.WorkerPool), which are stopped
at a time limit, as queries are; reading a query while it is typed
(reading.py) is done the same way, since a condition on a coding variable is
tested there against the values the query gives it. The number of these
processes also bounds the memory large answers take.

``show`` does the work, in such a process or, on a user's own computer, in the
web process itself (no waiting for processes; the only one who can be made to
wait is the user).
"""
from __future__ import annotations

import asyncio
import dataclasses
import pickle
import threading
from collections import OrderedDict, deque
from concurrent.futures import Future

from ..display import subtree, text_edges, text_tokens, tree_json
from ..engine import Corpus, Results, ResultSet, query_notes
from ..pacql import DEFAULT, LEGACY, lemma_relations
from ..summary import summarize
from ..xlsx import rows_piece


def lemma_notice(query, corpus) -> str | None:
    """A query that matches or lists lemmas, on a corpus with lemmas in some
    texts only (IPCHG: 98 of 145): say that the other texts can hardly match,
    or what the column has there. None otherwise."""
    if corpus is None or not getattr(query, "main", None):
        return None
    ops = lemma_relations(query)
    listed = bool(query.node_meta.get("lemmastring"))
    if not (ops or listed) or not corpus.has_lemmas:
        return None
    with_lemmas, texts = corpus.lemma_texts
    if with_lemmas >= texts:
        return None
    rest = texts - with_lemmas
    column = f"In a lemmastring column, a word without a lemma is {ResultSet.NO_LEMMA}."
    if not ops:
        return (f"Only {with_lemmas:,} of the {texts:,} texts in this corpus are lemmatized. {column}")
    return (f"This query matches lemmas ({', '.join(ops)}), but only {with_lemmas:,} of the {texts:,} "
            f"texts in this corpus are lemmatized. In the other {rest:,} "
            f"{'text' if rest == 1 else 'texts'} almost no word has a lemma, so lemma lines "
            f"hardly ever match there." + (f" {column}" if listed else ""))


def query_notice(query, corpus, legacy: bool = False) -> str:
    """What the page shows under the query box when a query is done:
    engine.query_notes (patterns that match nothing, CorpusSearch's '*',
    names), then the lemma notice. One per line; "" if none."""
    parts = []
    if corpus is not None and getattr(query, "main", None) and not legacy:
        try:
            parts += query_notes(corpus, query, DEFAULT)
        except Exception:        # a notice must never break a finished query
            pass
    note = lemma_notice(query, corpus)
    if note:
        parts.append(note)
    return "\n".join(parts)


def results_page(rs: ResultSet, offset: int, anchor_only: bool, lookups=None) -> dict:
    """One page of results as the interface shows them: all rows of ``rs``,
    the first of which is number ``offset`` of the query's. ``lookups``: a
    thread pool for lookups in the index at the same time."""
    page = rs.results[:]
    header = rs.header()
    ids = sorted({r.tree_id for r in page})

    def penn_of():      # penn strings for the page's trees
        if not ids:
            return {}
        cur = rs.corpus.con.cursor()
        try:
            return dict(cur.execute(
                f"SELECT tree_id, penn FROM trees WHERE tree_id IN ({','.join(map(str, ids))})").fetchall())
        finally:
            cur.close()

    # three lookups in the index, at the same time (each has its own
    # cursor, and the database works outside Python's lock)
    if lookups is not None:
        f_matched, f_penn = lookups.submit(rs.matched_nodes, page), lookups.submit(penn_of)
    # labels, words and texts of this page only
    details = rs.details(page, words=True)
    nodes, trees, _ = details
    rows = rs.rows(page, details)
    matched, penn = ((f_matched.result(), f_penn.result()) if lookups is not None
                     else (rs.matched_nodes(page), penn_of()))
    sep = rs.corpus.info.get("lemma_separator") or None
    marker = rs.corpus.info.get("split_word_marker") or "$"
    items = []
    for k, r in enumerate(page):
        text_no, ordinal, ref, _text, _tw, words, mask, position = trees[r.tree_id]
        lid, pos, _nw, ls, le = nodes[(r.tree_id, r.anchor_pre)][:5]
        tree = tree_json(penn[r.tree_id], sep)
        shown = subtree(tree, r.anchor_pre) if anchor_only else tree
        named = matched.get((r.tree_id, r.anchor_pre), {"": r.anchor_pre})
        index: list = []
        tokens = text_tokens(words, mask, (ls, le), marker, index)
        items.append({
            "n": offset + k + 1, "tid": r.tree_id,
            "file": rs.corpus.texts[text_no]["file"], "tree": ordinal, "ref": ref,
            # the tree's place in the file, counting every tree (also
            # CODE-only trees a manifest leaves out, which "tree" does not)
            "position": position,
            "meta": dict(zip(header[:-1], rows[k][:-1])),
            "tokens": tokens,
            # labels at the left edges of matched nodes in the text
            "edges": text_edges(tree, index, mask, set(named.values()), r.anchor_pre),
            "anchor": r.anchor_pre,
            "matched": sorted(set(named.values())),
            "parse": shown,
        })
    return {"offset": offset, "columns": header[:-1], "items": items,
            "corpus": rs.corpus.info["corpus_id"]}


def tsv_piece(rs: ResultSet, first: bool) -> str:
    """The rows of ``rs`` as TSV; with ``first``, the header before them."""
    head = "\t".join(rs.header(export=True)) + "\n" if first else ""
    return head + "".join("\t".join(row) + "\n" for row in rs.rows(rs.results[:], export=True))


def show(corpus: Corpus, what: str, query, plans, results: Results, legacy: bool, args: dict, lookups=None):
    """One thing to show of a query's results (``results``: the rows it is
    about), as plain data."""
    if what == "notice":
        return query_notice(query, corpus, legacy)
    rs = ResultSet(corpus, query, plans, results, LEGACY if legacy else DEFAULT, None)
    if what == "page":
        return results_page(rs, lookups=lookups, **args)
    if what == "places":
        return rs.places(0, None, **args)
    if what == "summary":
        return summarize(rs, **args)
    if what == "tsv":
        return tsv_piece(rs, **args)
    if what == "xlsx":
        return rows_piece(rs, **args)
    raise ValueError(f"nothing to show: {what!r}")


def packed(query, plans) -> bytes:
    """A query and its plans for another process: without the plans' SQL,
    which showing results does not use and which can be long."""
    return pickle.dumps((query, [dataclasses.replace(p, sql="") for p in plans]))


class Busy(Exception):
    """Too many requests of one network are waiting (HTTP 429)."""


class Turns:
    """Tasks for a WorkerPool, one per worker at a time. Networks take
    turns, so that one that asks for much waits for itself; at most
    ``waiting`` tasks of one network wait."""

    def __init__(self, pool, timeout: float, waiting: int = 40):
        self.pool, self.timeout, self.waiting = pool, timeout, waiting
        self.queues: OrderedDict[str, deque] = OrderedDict()
        self.cond = threading.Condition()
        self.closed = False
        self.threads = [threading.Thread(target=self._loop, daemon=True, name=f"show-{i}") for i in range(pool.size)]
        for t in self.threads:
            t.start()

    async def run(self, network: str, task) -> tuple:
        """The worker's answer (WorkerPool.run), e.g. ('killed', 'timeout')."""
        future: Future = Future()
        with self.cond:
            queue = self.queues.setdefault(network, deque())
            if len(queue) >= self.waiting:
                raise Busy
            queue.append((future, task))
            self.cond.notify()
        return await asyncio.wrap_future(future)

    def _loop(self):
        while True:
            with self.cond:
                while not self.queues and not self.closed:
                    self.cond.wait()
                if self.closed:
                    return
                network, queue = self.queues.popitem(last=False)
                future, task = queue.popleft()
                if queue:
                    self.queues[network] = queue        # behind the other networks
            if not future.set_running_or_notify_cancel():   # the visitor is gone
                continue
            try:
                future.set_result(self.pool.run(task, self.timeout))
            except Exception as e:
                future.set_exception(e)

    def shutdown(self):
        with self.cond:
            self.closed = True
            for queue in self.queues.values():
                for future, _ in queue:
                    future.cancel()
            self.queues.clear()
            self.cond.notify_all()
        self.pool.shutdown()
        for t in self.threads:
            t.join(timeout=5)
