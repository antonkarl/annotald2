"""annotald2 --format-check without --list: the trees with problems, from all
the files, to correct in the browser.

The rules are in formatcheck.py and the pages and saving in results.py. The
page asks for a new check after each edit, so the rules for what is flagged
are not written twice. What a tree's check must know of the rest of its file
(Facts) is as last saved.
"""

from __future__ import annotations

import collections
import re
from pathlib import Path

from .errors import InputError, reason
from .formatcheck import KINDS, WARNINGS, Facts, Report, facts, tree_problems
from .psd import PsdError, Tree
from .results import Group, ResultSession
from .textfile import SearchedFile, Words

# what belongs to a file and not to a tree, or may be as it should
NOT_OPENED = {"brackets", "indentation", *WARNINGS}

_WRAPPED = re.compile(r"\(\s*[()]")


def _paths(t: Tree) -> dict[int, list[int]]:
    """The way down to each node, by id(node)."""
    out = {id(t): []}
    stack = [t]
    while stack:
        n = stack.pop()
        for i, c in enumerate(n.children):
            out[id(c)] = [*out[id(n)], i]
            stack.append(c)
    return out


class FormatSession(ResultSession):
    def __init__(self, name: str, report: Report, settings_path, labels: set[str], only: set[str] | None = None,
                 escape_dash: bool = False, renumber: bool = True, lemma_given: str | None = None,
                 show_lemmas: bool = False, marker_given: str | None = None):
        super().__init__(name, settings_path, lemma_given, show_lemmas, marker_given)
        self.title = f"{name} (format check)"
        self.kinds = (only or set(KINDS)) - NOT_OPENED
        self.labels = labels
        self.escape_dash = escape_dash
        self.report = report
        # the red marks go with the flags, whatever format_checks says
        self.format_checks = [x for x, kind in (("indexes", "lone-index"), ("punctuation", "low-punctuation"))
                              if kind in self.kinds]
        broken = {p.path for p in report.problems if p.kind == "brackets"}
        numbers: dict[Path, set[int]] = collections.defaultdict(set)
        bare: dict[Path, set[int]] = collections.defaultdict(set)
        for p in report.problems:
            if p.path in broken or not p.tree or p.kind not in self.kinds:
                continue
            if p.kind == "no-wrapper":
                if p.path in report.bare:  # most of its trees are so: its way of writing them
                    continue
                bare[p.path].add(p.tree)
            numbers[p.path].add(p.tree)
        words = Words()
        self.unopened: list[str] = []
        self.facts: dict[int, Facts] = {}  # by id(file)
        self.no_wrapper: set[int] = set()  # groups without the outer bracket in their file
        for path, trees in numbers.items():
            try:
                d = SearchedFile(path, settings_path, renumber, words)
            except (PsdError, OSError) as e:
                self.unopened.append(f"{path.name}: {reason(e) if isinstance(e, OSError) else e}")
                continue
            if max(trees) > len(d.texts):
                self.unopened.append(f"{path.name} changed while it was checked")
                continue
            d.found([n - 1 for n in trees])
            own = [Group(d, n - 1, 1, [], n) for n in sorted(trees)]
            # a tree with nothing in it cannot be shown
            own = [g for g in own if any(not c.is_leaf or c.label != "ID" for c in g.saved()[0].children)]
            if own:
                self.no_wrapper |= {len(self.groups) + k for k, g in enumerate(own) if g.start + 1 in bare[path]}
                self.docs.append(d)
                self.groups += own
                self.facts[id(d)] = report.facts[path]
        self._find_words()
        self._open()
        self.ntrees = len(self.groups)

    # ------------------------------------------------------------------

    def _hits(self, trees: dict[int, list[Tree]]) -> list[dict]:
        """What is wrong in the trees of some results, as the page has them:
        {"tree": which of them, "path": the node, "check": kind, "text"}."""
        hits = []
        n = 0
        for gi, ts in trees.items():
            g = self.groups[gi]
            known = self.facts[id(g.doc)]
            first = g.start + 1
            around = (known.around.get(first, (False, False))[0], known.around.get(g.start + g.count, (False, False))[1])
            bare = gi in self.no_wrapper
            paths, numbered = {}, []
            for k, t in enumerate(ts):
                # as it is in the file, without the bracket that Annotald adds
                inner = bare and len(t.children) == 1 and bool(t.children[0].label)
                numbered.append((first + k, t.children[0] if inner else t))
                paths[first + k] = (n + k, _paths(t))
            for num, node, kind, text in tree_problems(numbered, known, around):
                if kind in self.kinds:
                    at, path = paths[num]
                    hits.append({"tree": at, "path": path[id(node)], "check": kind, "text": text})
            n += len(ts)
        return hits

    def check_trees(self, payload: str, form: dict | None = None) -> dict:
        """The problems of a page after an edit, in the form of Checker.run."""
        try:
            with self.lock:
                return self._result(self._hits(self._from_page(payload, form)))
        except (PsdError, InputError) as e:
            return {"error": str(e)}

    def _result(self, hits: list[dict]) -> dict:
        return {"checks": [{"name": k, "description": v} for k, v in KINDS.items() if k in self.kinds], "hits": hits}

    def _page_data(self, k: int) -> dict:
        lo, hi = self._range(k)
        files = len(self.docs)
        n = len(self.groups)
        return {
            "mode": "format",
            "summary": f"{n:,} tree{'s' * (n != 1)} with problems in {files:,} of {self.report.files:,} "
                       f"file{'s' * (self.report.files != 1)}",
            "notes": self.warnings(),
            "checks": True,
            "found": self._result(self._hits({gi: self.groups[gi].pending for gi in range(lo, hi)})),
        }

    def warnings(self) -> list[str]:
        """The files that are not opened, and why."""
        out = []
        by_file: dict[Path, list] = collections.defaultdict(list)
        for p in self.report.problems:
            if p.kind == "brackets":
                by_file[p.path].append(p)
        for path, found in by_file.items():
            shown = "; ".join(f"line {p.line}: {p.text}" for p in found[:3])
            more = f"; and {len(found) - 3} more" if len(found) > 3 else ""
            out.append(f"{path.name} is not opened, because it cannot be read: {shown}{more}. Correct it in a text "
                       "editor and start the format check again. Other problems in this file are not shown here.")
        return out + [f"Not opened: {x}" for x in self.unopened]

    def _written(self, doc: SearchedFile) -> None:
        d = doc.document
        self.facts[id(doc)] = facts(list(enumerate(d.trees, 1)), self.labels, self.marker_given, self.lemma_given,
                                    self.escape_dash)
        for gi, g in enumerate(self.groups):
            if g.doc is doc and gi in self.no_wrapper and (
                    not g.count or d.bare or _WRAPPED.match(d.disk[g.start][2])):
                self.no_wrapper.discard(gi)
