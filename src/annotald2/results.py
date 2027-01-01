"""Trees from several files on one page: what a query finds, or the format
check.

Each result tree is a *group*: its file, where it starts in the file, and
how many trees it has become (2 after a split, 0 if deleted). The browser
sends, with the trees, which group each belongs to.
"""

from __future__ import annotations

import collections
import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import ids
from .config import DEFAULT_FORMAT_CHECKS
from .errors import reason
from .psd import PsdError, Tree, canon, format_tree, word_count
from .server import (node_count, page_number, page_starts, render_page, settings_js,
                     tree_json, trees_from_client, word_note)
from .textfile import SearchedFile

CONTEXT = 3  # trees of context on each side of a result


@dataclass
class Group:
    doc: SearchedFile
    start: int  # index of its first tree in the file
    count: int  # how many trees it is now
    matches: list[list[int]] = field(default_factory=list)  # paths to the matched nodes
    first_position: int = 0  # the tree's position in the file when found (1-based)
    pending: list[Tree] = field(default_factory=list)  # as edited in the browser, not yet saved
    rewrite: bool = False  # to be written anew, though nothing in it has changed
    choices: list[ids.Choice | None] = field(default_factory=list)  # what each pending tree's ID is to be

    def saved(self) -> list[Tree]:
        return self.doc.saved(self.start, self.count)

    @property
    def changed(self) -> bool:
        return self.rewrite or any(self.choices) or [canon(t) for t in self.pending] != [canon(t) for t in self.saved()]


class ResultSession:
    """The results, page by page, and saving them. A subclass fills `docs` and
    `groups`, and calls `_find_words` and `_open`."""

    unit = "trees"  # what the page bar counts

    def __init__(self, name: str, settings_path: Path | None, lemma_given: str | None = None,
                 show_lemmas: bool = False, marker_given: str | None = None):
        self.name = name
        self.title = f"{name} (query)"
        self.settings_path = settings_path
        self.inject_js = ""
        self.checker = None
        self.tipper = None  # tips.Tipper, set by the command line
        self.format_checks: list[str] = list(DEFAULT_FORMAT_CHECKS)  # what is marked red in the trees
        self.punctuation: list[str] = []  # labels the reading settings say are punctuation
        self.show_lemmas = show_lemmas
        self.lemma_given = lemma_given
        self.marker_given = marker_given
        self.lock = threading.Lock()
        self.docs: list[SearchedFile] = []
        self.groups: list[Group] = []

    def _find_words(self) -> None:
        # one way of writing lemmas for all the files: the most common one
        # (a corpus may have lemmas in some of its files only)
        found = collections.Counter(d.lemma_found for d in self.docs if d.lemma_found)
        self.lemma_sep = (self.lemma_given if self.lemma_given is not None else
                          found.most_common(1)[0][0] if found else "-" if self.show_lemmas else "")
        markers = collections.Counter(d.marker for d in self.docs if d.marker)
        self.marker = markers.most_common(1)[0][0] if markers else ""
        self.word_note = word_note(self.lemma_sep, self.lemma_given, self.marker)

    def _open(self) -> None:
        for g in self.groups:
            g.pending = list(g.saved())
        self.starts = page_starts([sum(node_count(t) for t in g.pending) for g in self.groups])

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
        return any(g.changed for g in self.groups)

    def page_data(self, k: int) -> dict:
        lo, hi = self._range(k)
        toks = self._tokens(k)
        return {
            "file": self.name,
            "trees": [tree_json(t) for _, t in toks],
            "groups": [gi for gi, _ in toks],
            "sources": {str(gi): {"file": self.groups[gi].doc.path.name, "tree": self.groups[gi].first_position,
                                  "idMode": self.groups[gi].doc.id_mode,
                                  # its file's; if that has no split words, what most of the files have
                                  "splitMarker": (self.marker_given or self.groups[gi].doc.marker
                                                  or self.marker or "@")} for gi in range(lo, hi)},
            # the matched nodes are in the first tree of each result
            "matches": [self.groups[gi].matches if k == 0 or toks[k - 1][0] != gi else []
                        for k, (gi, _) in enumerate(toks)],
            "ids": None,
            "idProblems": {},
            "page": {"index": k, "count": len(self.starts), "first": lo + 1, "last": hi,
                     "total": len(self.groups), "unit": self.unit},
            "unsaved": self.staged,
            "lemmaToggle": self.show_lemmas,
            "lemmaSep": self.lemma_sep,
            "formatChecks": self.format_checks,
            "punctuation": self.punctuation,
            "wordNote": self.word_note,
            **self._page_data(k),
        }

    def _page_data(self, k: int) -> dict:
        """What else the page is told: its "mode", and what belongs to that."""
        raise NotImplementedError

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
            doc = g.doc.document
            trees = doc.trees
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
                        "text": format_tree(trees[i], False, doc.layout.inline)}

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
        return render_page(self.title, self.settings_js(), self.page_data(k), self.inject_js)

    def stage(self, payload: str, form: dict | None = None) -> dict:
        """Hold the edits of a page."""
        new = self._from_page(payload, form)
        with self.lock:
            for gi, ts in new.items():
                self.groups[gi].pending = ts
        return {"ok": True}

    def _from_page(self, payload: str, form: dict | None) -> dict[int, list[Tree]]:
        """Each result's trees, as the browser has them."""
        k = page_number(form)
        lo, hi = self._range(k)
        # a tree that is empty in the file may stay so
        empty = sum(not t.children for g in self.groups[lo:hi] for t in g.saved())
        trees = trees_from_client(payload, empty) if payload.strip() else []
        try:
            group_of = json.loads((form or {}).get("groups", ["null"])[0])
        except ValueError:
            group_of = None
        if not isinstance(group_of, list) or len(group_of) != len(trees):
            raise PsdError("the page did not say where each tree belongs")
        new: dict[int, list[Tree]] = {gi: [] for gi in range(lo, hi)}
        last = lo
        for gi, t in zip(group_of, trees):
            if not isinstance(gi, int) or not lo <= gi < hi or gi < last:
                raise PsdError("trees out of order (a tree moved between results?)")
            new[gi].append(t)
            last = gi
        return new

    def _with_ids(self, doc: SearchedFile, trees: list[Tree], mine: list[Group]) -> list[Tree]:
        """The trees of a file to be saved, with new IDs where some were
        chosen. `mine`: its results."""
        return trees

    def _written(self, doc: SearchedFile) -> None:
        """A file was saved."""

    def save(self, payload: str, form: dict | None = None) -> dict:
        k = page_number(form)
        self.stage(payload, form)
        with self.lock:
            written, changed_trees = 0, 0
            failed: list[str] = []  # a file that cannot be saved does not hold up the others
            for d in self.docs:
                mine = [g for g in self.groups if g.doc is d]
                if not any(g.changed for g in mine):
                    continue
                file_trees = list(d.document.trees)
                for g in sorted(mine, key=lambda g: -g.start):
                    file_trees[g.start:g.start + g.count] = g.pending
                rewrite = frozenset(i for g in mine if g.rewrite for i in range(g.start, g.start + g.count))
                try:
                    had = [ids.id_text(t) for t in file_trees]
                    changed_trees += d.document.write_trees(self._with_ids(d, file_trees, mine), rewrite, had)
                except PsdError as e:
                    failed.append(str(e))
                    continue
                except OSError as e:
                    failed.append(f"{d.path.name} cannot be written: {reason(e)}. Your edits to it are still "
                                  "in Annotald: save again when the file can be written.")
                    continue
                written += 1
                # where the groups are now
                shift = 0
                for g in sorted(mine, key=lambda g: g.start):
                    g.start += shift
                    shift += len(g.pending) - g.count
                    g.count = len(g.pending)
                for g in mine:
                    g.pending, g.rewrite, g.choices = list(g.saved()), False, []
                self._written(d)
        if failed and not written:
            raise PsdError("\n\n".join(failed))
        toks = self._tokens(k)
        return {
            "notSaved": failed,
            "message": (f"Saved {written} file{'s' if written != 1 else ''} ({changed_trees} trees changed) "
                        f"at {time.strftime('%H:%M:%S')}" if written else "Nothing to save"),
            "ids": [(ids.id_leaf(t).text if ids.id_leaf(t) else None) for _, t in toks],
            "idProblems": {},
        }
