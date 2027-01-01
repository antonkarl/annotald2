"""annotald2 --format-check without --list: the trees with problems, from all
the files, to correct in the browser.

The rules are in formatcheck.py and the pages and saving in results.py. The
page asks for a new check after each edit, so the rules for what is flagged
are not written twice. What a tree's check must know of the rest of its file
(Facts) is as last saved.
"""

from __future__ import annotations

import collections
import json
import re
from pathlib import Path

from . import ids
from .errors import InputError, reason
from .formatcheck import KINDS, WARNINGS, Facts, Report, facts, own_id, tree_problems
from .formatfix import index_choices, lemma_choices, split_choices
from .psd import PsdError, Tree, canon, walk
from .results import Group, ResultSession
from .server import page_number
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
        self.by_file: dict[int, list[Group]] = collections.defaultdict(list)
        for g in self.groups:
            self.by_file[id(g.doc)].append(g)
        self.schemes: dict[int, tuple] = {}  # see _file_ids
        self._find_words()
        self._open()
        self.ntrees = len(self.groups)

    # ------------------------------------------------------------------

    def _hits(self, trees: dict[int, list[Tree]], wrapped: set[int]) -> list[dict]:
        """What is wrong in the trees of some results, as the page has them:
        {"tree": which of them, "path": the node, "check": kind, "text"}, and
        "fix": what the button does, if there is one answer, or "note": why
        there is none. `wrapped`: the
        results that are to get the outer bracket."""
        hits = []
        n = 0
        id_state: dict[int, tuple] = {}  # of the files on the page, if needed
        for gi, ts in trees.items():
            g = self.groups[gi]
            known = self.facts[id(g.doc)]
            first = g.start + 1
            around = (known.around.get(first, (False, False))[0], known.around.get(g.start + g.count, (False, False))[1])
            bare = g.doc.path in self.report.bare
            # any change to the tree writes the bracket
            if (gi in self.no_wrapper and "no-wrapper" in self.kinds and gi not in wrapped and len(ts) == 1
                    and canon(ts[0]) == canon(g.saved()[0])):
                hits.append({"tree": n, "path": [0], "check": "no-wrapper", "text": f"({ts[0].children[0].label} ...)",
                             "fix": {"do": "wrap", "say": "write the outer bracket"}})
            paths, numbered = {}, []
            for k, t in enumerate(ts):
                # as it is in the file, without the bracket that Annotald adds
                inner = bare and len(t.children) == 1 and bool(t.children[0].label)
                numbered.append((first + k, t.children[0] if inner else t))
                paths[first + k] = (n + k, t, _paths(t))
            for num, node, kind, text in tree_problems(numbered, known, around):
                if kind not in self.kinds or kind == "no-wrapper":
                    continue
                at, t, path = paths[num]
                hit = {"tree": at, "path": path[id(node)], "check": kind, "text": text}
                if kind == "low-punctuation":
                    hit["fix"] = {"do": "push", "say": "move it up"}
                elif kind == "misplaced-id" and not own_id(t) and not bare:
                    hit["fix"] = {"do": "lift", "say": "move the ID to the top of the tree"}
                elif kind in ("lone-index", "no-index", "malformed-index"):
                    on_text = node.is_leaf and f"({node.label} {node.text})" in text
                    self._offer(hit, index_choices(kind, node, hit["path"], on_text))
                elif kind == "lone-split-word":
                    top = numbered[num - first][1]
                    self._offer(hit, split_choices(top, node, known, path))
                elif kind in ("malformed-lemma", "no-lemma"):
                    self._offer(hit, lemma_choices(node, known.sep))
                elif kind in ("no-id", "repeated-id") and not bare and not any(
                        x.is_leaf and x.label == "ID" and x is not own_id(t) for x in walk(t)):
                    if id(g.doc) not in id_state:
                        id_state[id(g.doc)] = self._ids_now(g.doc, trees)
                    fix, note = self._id_fix(g, num - first, t, id_state[id(g.doc)])
                    if fix is None and not note:
                        continue  # the ID that saving gives it
                    if fix:
                        hit["fix"] = fix
                    else:
                        hit["note"] = note
                hits.append(hit)
            n += len(ts)
        return hits

    @staticmethod
    def _offer(hit: dict, choices: list[dict]) -> None:
        if len(choices) == 1:
            hit["fix"] = choices[0]
        elif choices:
            hit["fix"] = {"do": "choose", "say": "choose what to do", "choices": choices}

    # --- IDs

    def _ids_now(self, doc: SearchedFile, page: dict[int, list[Tree]]) -> tuple[list, list, dict]:
        """The ID of each tree of a file with the edits so far, whether it
        gets one, and where each result starts. `page`: the trees of the page,
        which may be newer than the pending ones."""
        now = {id(self.groups[gi]): ts for gi, ts in page.items()}
        have, wants, starts = [], [], {}
        disk, k = doc.document.trees, 0
        for g in sorted(self.by_file[id(doc)], key=lambda g: g.start):
            starts[id(g)] = len(have) + g.start - k
            for t in [*disk[k:g.start], *now.get(id(g), g.pending)]:
                have.append(ids.id_text(t))
                wants.append(ids.wants_id(t))
            k = g.start + g.count
        for t in disk[k:]:
            have.append(ids.id_text(t))
            wants.append(ids.wants_id(t))
        return have, wants, starts

    def _file_ids(self, doc: SearchedFile) -> tuple:
        """(pages, scheme) of the file as last saved."""
        if id(doc) not in self.schemes:
            d = doc.document
            self.schemes[id(doc)] = ((ids.pages(d.trees), None) if d.id_mode == "positional" else
                                     ([], ids.scheme([ids.id_text(t) for t in d.trees])))
        return self.schemes[id(doc)]

    def _id_fix(self, g: Group, k: int, t: Tree, state: tuple) -> tuple[dict | None, str]:
        """What to do about the ID of the k-th tree of a result, or why
        nothing; (None, "") if it is as saving will have it."""
        have, wants, starts = state
        at = starts[id(g)] + k
        page_of, how = self._file_ids(g.doc)
        d = g.doc.document
        if d.id_mode == "positional":
            new = f"{d.id_name},{page_of[min(g.start + k, len(page_of) - 1)]}.{at + 1}"
            if have[at] == new:
                was = [ids.id_text(x) for x in g.saved()]
                # the other tree has the wrong one, unless this is what Fix gave
                return None, "saving an edit to this file gives the other tree its own" if new in was else ""
            return (
                {"do": "id", "id": new, "say": f"give the tree the ID it gets when saved, {new}"}, "")
        if how is None:
            return None, "the IDs of this file follow no order that Annotald can go on with"
        new, guess = ids.suggest([*have[:at], None, *have[at + 1:]], [*wants[:at], True, *wants[at + 1:]], at, how)
        if new is None:
            return None, "no number is free for it"
        return {"do": "id", "id": new, "ask": guess, "say": f"give the tree the ID {new}"}, ""

    # ------------------------------------------------------------------

    def _wrapped(self, form: dict | None) -> set[int]:
        """The results on the page that are to get the outer bracket."""
        try:
            given = json.loads((form or {}).get("wrapped", ["[]"])[0])
        except ValueError:
            given = None
        if not isinstance(given, list) or not all(isinstance(x, int) for x in given):
            raise PsdError("the page did not say which trees get a bracket")
        return set(given) & self.no_wrapper

    def check_trees(self, payload: str, form: dict | None = None) -> dict:
        """The problems of a page after an edit, in the form of Checker.run."""
        try:
            with self.lock:
                return self._result(self._hits(self._from_page(payload, form), self._wrapped(form)))
        except (PsdError, InputError) as e:
            return {"error": str(e)}

    def stage(self, payload: str, form: dict | None = None) -> dict:
        wrapped = self._wrapped(form)
        result = super().stage(payload, form)
        for gi in range(*self._range(page_number(form))):
            self.groups[gi].rewrite = gi in wrapped
        return result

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
            "wrapped": [gi for gi in range(lo, hi) if self.groups[gi].rewrite],
            "found": self._result(self._hits({gi: self.groups[gi].pending for gi in range(lo, hi)},
                                             {gi for gi in range(lo, hi) if self.groups[gi].rewrite})),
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
        self.schemes.pop(id(doc), None)
        # in a file without outer brackets, as it is there
        trees = [t.children[0] if d.bare and len(t.children) == 1 and t.children[0].label else t for t in d.trees]
        self.facts[id(doc)] = facts(list(enumerate(trees, 1)), self.labels, self.marker_given, self.lemma_given,
                                    self.escape_dash)
        for gi, g in enumerate(self.groups):
            if g.doc is doc and gi in self.no_wrapper and (
                    not g.count or d.bare or _WRAPPED.match(d.disk[g.start][2])):
                self.no_wrapper.discard(gi)
