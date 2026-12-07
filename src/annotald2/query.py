"""Editing the trees a query finds, across files.

`annotald2 --query QUERY PATH...` searches the .psd files (Treebank Studio,
on the files as they are now) and opens only the trees with a match. Each
tree keeps its place: saving writes it back into its own file, where every
other tree stays as it was. A tree may be split (the new tree goes next to
it in the same file) but not merged with a tree from elsewhere.

Each result tree is a *group*: its file, where it starts in the file, and
how many trees it has become (2 after a split, 0 if deleted). The browser
sends, with the trees, which group each belongs to.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import ids
from .checks import TbsError, TbsWorker
from .errors import reason
from .psd import PsdError, Tree, canon, format_tree, word_count
from .server import (Document, node_count, page_number, page_starts, render_page, settings_js,
                     tree_json, trees_from_client)


CONTEXT = 3  # trees of context on each side of a result


class QueryError(Exception):
    pass


@dataclass
class Group:
    doc: Document
    start: int  # index of its first tree in the file
    count: int  # how many trees it is now
    matches: list[list[int]] = field(default_factory=list)  # paths to the matched nodes
    first_position: int = 0  # the tree's position in the file when found (1-based)
    pending: list[Tree] = field(default_factory=list)  # as edited in the browser, not yet saved

    def saved(self) -> list[Tree]:
        return self.doc.trees[self.start:self.start + self.count]


def psd_files(paths: list[Path]) -> list[Path]:
    out: list[Path] = []
    for p in paths:
        if p.is_dir():
            out.extend(sorted(q for q in p.rglob("*.psd") if q.is_file()))
        elif p.is_file():
            out.append(p)
        else:
            raise QueryError(f"no such file or folder: {p}")
    seen, unique = set(), []
    for p in out:
        r = p.resolve()
        if r not in seen:
            seen.add(r)
            unique.append(r)
    return unique


class QuerySession:
    def __init__(self, name: str, query: str, paths: list[Path], settings_path: Path | None,
                 worker: TbsWorker, renumber: bool = True, progress=print, base: Path | None = None):
        self.name = name
        self.query = query
        self.base = base or Path.cwd()  # where 'define: FILE' is read from
        self.settings_path = settings_path
        self.worker = worker
        self.inject_js = ""
        self.checker = None
        self.tipper = None  # tips.Tipper, set by the command line
        self.show_lemmas = False
        self.lock = threading.Lock()
        files = psd_files(paths)
        if not files:
            raise QueryError("no .psd files found")
        self.docs: list[Document] = []
        for f in files:
            try:
                self.docs.append(Document(f, settings_path, renumber))
            except (PsdError, UnicodeDecodeError) as e:
                raise QueryError(f"cannot read {f}: {e}") from None
            except OSError as e:
                raise QueryError(f"cannot read {f}: {reason(e)}") from None
        self.ntrees = sum(len(d.trees) for d in self.docs)
        t0 = time.monotonic()
        progress(f"Searching {len(self.docs)} files ({self.ntrees} trees) ...")
        self.groups = self._search()
        for g in self.groups:
            g.pending = list(g.saved())
        self.starts = page_starts([sum(node_count(t) for t in g.pending) for g in self.groups])
        self.seconds = time.monotonic() - t0

    def _search(self) -> list[Group]:
        where: list[tuple[Document, int]] = []
        parts = []
        for d in self.docs:
            for i, t in enumerate(d.trees):
                where.append((d, i))
                parts.append(canon(t))
        try:
            res = self.worker.request("\n\n".join(parts), [("query", self.query)], base=self.base)
        except TbsError as e:
            raise QueryError(str(e)) from None
        if res.get("errors"):
            raise QueryError("the query has an error: " + "; ".join(res["errors"].values()))
        by_tree: dict[int, list[list[int]]] = {}
        for h in res["hits"]:
            paths = by_tree.setdefault(h["tree"], [])
            if h["path"] not in paths:
                paths.append(h["path"])
        groups = []
        for g in sorted(by_tree):
            d, i = where[g]
            groups.append(Group(d, i, 1, by_tree[g], i + 1))
        return groups

    # ------------------------------------------------------------------

    def settings_js(self) -> str:
        return settings_js(self.settings_path)

    def reload_if_changed(self) -> None:
        pass  # the result list is fixed for the session; saving checks the files

    def _range(self, k: int) -> tuple[int, int]:
        """The groups on page k."""
        k = max(0, min(k, len(self.starts) - 1))
        lo = self.starts[k]
        hi = self.starts[k + 1] if k + 1 < len(self.starts) else len(self.groups)
        return lo, hi

    def _tokens(self, k: int) -> list[tuple[int, Tree]]:
        lo, hi = self._range(k)
        return [(gi, t) for gi in range(lo, hi) for t in self.groups[gi].pending]

    @property
    def staged(self) -> bool:
        return any([canon(t) for t in g.pending] != [canon(t) for t in g.saved()] for g in self.groups)

    def page_data(self, k: int) -> dict:
        lo, hi = self._range(k)
        toks = self._tokens(k)
        nfiles = len({id(g.doc) for g in self.groups})
        return {
            "mode": "query",
            "file": self.name,
            "query": self.query,
            "summary": f"{len(self.groups)} trees in {nfiles} of {len(self.docs)} files "
                       f"({self.ntrees} trees searched)",
            "trees": [tree_json(t) for _, t in toks],
            "groups": [gi for gi, _ in toks],
            "sources": {str(gi): {"file": self.groups[gi].doc.path.name, "tree": self.groups[gi].first_position,
                                  "idMode": self.groups[gi].doc.id_mode} for gi in range(lo, hi)},
            # the matched nodes are in the first tree of each result
            "matches": [self.groups[gi].matches if k == 0 or toks[k - 1][0] != gi else []
                        for k, (gi, _) in enumerate(toks)],
            "ids": None,
            "idProblems": {},
            "page": {"index": k, "count": len(self.starts), "first": lo + 1, "last": hi,
                     "total": len(self.groups), "unit": "results"},
            "unsaved": self.staged,
            "lemmaToggle": self.show_lemmas,
            "checks": self.checker is not None and self.checker.status is None,
            "tips": [c for c in self.tipper.corpora] if self.tipper else None,
            "checksStatus": self.checker.status if self.checker else None,
        }

    def context(self, gi: int, n: int = CONTEXT) -> dict:
        """The trees around result gi in its file, as last saved, to be read
        only: {"before": [...], "after": [...], "start": bool, "end": bool},
        each tree {"tree": its number, "text": the bracketing, "result": is
        it one of the query's results too?, "split": split off from that
        result?}. Trees without words (page numbers, comments) are shown but
        not counted."""
        if not 0 <= gi < len(self.groups):
            raise ValueError("no such result")
        with self.lock:
            g = self.groups[gi]
            trees = g.doc.trees
            mine = [x for x in self.groups if x.doc is g.doc]

            def describe(i: int) -> dict:
                # numbered as when the query ran, like the results' headings
                number, result, split = i + 1, False, False
                for x in mine:
                    if x.start <= i < x.start + x.count:
                        number, result, split = x.first_position, True, i > x.start
                        break
                    if x.start + x.count <= i:
                        number -= x.count - 1
                return {"tree": number, "result": result, "split": split,
                        "text": format_tree(trees[i], False, g.doc.layout.inline)}

            def walk(indices: range) -> tuple[list[int], bool]:
                out, words = [], 0
                for i in indices:
                    if words == n:
                        return out, False
                    out.append(i)
                    words += word_count([trees[i]]) > 0
                return out, True

            before, at_start = walk(range(g.start - 1, -1, -1))
            after, at_end = walk(range(g.start + g.count, len(trees)))
            return {"before": [describe(i) for i in reversed(before)], "start": at_start,
                    "after": [describe(i) for i in after], "end": at_end}

    def page(self, k: int = 0) -> str:
        return render_page(f"{self.name} (query)", self.settings_js(), self.page_data(k), self.inject_js)

    def stage(self, payload: str, form: dict | None = None) -> dict:
        """Hold the edits of a page: each result's trees, as the browser has them."""
        k = page_number(form)
        lo, hi = self._range(k)
        trees = trees_from_client(payload) if payload.strip() else []
        try:
            group_of = json.loads((form or {}).get("groups", ["null"])[0])
        except ValueError:
            group_of = None
        if not isinstance(group_of, list) or len(group_of) != len(trees):
            raise PsdError("the page did not say where each tree belongs; not saved")
        new: dict[int, list[Tree]] = {gi: [] for gi in range(lo, hi)}
        last = lo
        for gi, t in zip(group_of, trees):
            if not isinstance(gi, int) or not lo <= gi < hi or gi < last:
                raise PsdError("trees out of order (a tree moved between results?); not saved")
            new[gi].append(t)
            last = gi
        with self.lock:
            for gi, ts in new.items():
                self.groups[gi].pending = ts
        return {"ok": True}

    def save(self, payload: str, form: dict | None = None) -> dict:
        k = page_number(form)
        self.stage(payload, form)
        with self.lock:
            written, changed_trees = 0, 0
            for d in self.docs:
                mine = [g for g in self.groups if g.doc is d]
                if not mine or all([canon(t) for t in g.pending] == [canon(t) for t in g.saved()] for g in mine):
                    continue
                file_trees = list(d.trees)
                for g in sorted(mine, key=lambda g: -g.start):
                    file_trees[g.start:g.start + g.count] = g.pending
                changed_trees += d.write_trees(file_trees)
                written += 1
                # where the groups are now
                shift = 0
                for g in sorted(mine, key=lambda g: g.start):
                    g.start += shift
                    shift += len(g.pending) - g.count
                    g.count = len(g.pending)
                for g in mine:
                    g.pending = list(g.saved())
        toks = self._tokens(k)
        return {
            "message": (f"Saved {written} file{'s' if written != 1 else ''} ({changed_trees} trees changed) "
                        f"at {time.strftime('%H:%M:%S')}" if written else "Nothing to save"),
            "ids": [(ids.id_leaf(t).text if ids.id_leaf(t) else None) for _, t in toks],
            "idProblems": {},
        }
