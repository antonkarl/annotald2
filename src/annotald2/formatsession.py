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
from dataclasses import dataclass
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


@dataclass
class FileIds:
    """The IDs of a file with the edits so far, a place for each tree."""
    have: list[str | None]
    wants: list[bool]  # whether it gets one
    starts: dict[int, int]  # by id(group): its first tree
    choices: dict[int, ids.Choice]  # what was chosen for trees without an ID of their own
    new: list[str | None]  # `have`, with these choices made
    done: set[int]  # the choices that could be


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
        # a sentence that became two trees is 72a and 72b in some corpora: then
        # that is offered in all the files
        self.letters = any(ids.uses_letters(list(f.first)) for f in report.facts.values())
        self.files_with: dict[str, set[Path]] | None = None  # see _elsewhere
        self._find_words()
        self._open()
        self.ntrees = len(self.groups)

    # ------------------------------------------------------------------

    def _hits(self, trees: dict[int, list[Tree]], wrapped: set[int],
              choices: dict[int, list] | None = None, id_state: dict[int, FileIds] | None = None) -> list[dict]:
        """What is wrong in the trees of some results, as the page has them:
        {"tree": which of them, "path": the node, "check": kind, "text"}, and
        "fix": what the button does, if there is one answer, or "note": why
        there is none. `wrapped`: the
        results that are to get the outer bracket; `choices`: what was chosen
        for the IDs of their trees. `id_state` is filled with the files looked at."""
        hits = []
        n = 0
        id_state = {} if id_state is None else id_state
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
                        id_state[id(g.doc)] = self._ids_now(g.doc, trees, choices or {})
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

    def _ids_now(self, doc: SearchedFile, page: dict[int, list[Tree]], chosen: dict[int, list]) -> FileIds:
        """`page`: the trees of the page, which may be newer than the pending
        ones, and `chosen` what was chosen for their IDs."""
        now = {id(self.groups[gi]): ts for gi, ts in page.items()}
        made = {id(self.groups[gi]): chosen.get(gi, []) for gi in page}
        have, wants, starts = [], [], {}
        choices: dict[int, ids.Choice] = {}
        disk, k = doc.document.trees, 0
        for g in sorted(self.by_file[id(doc)], key=lambda g: g.start):
            starts[id(g)] = len(have) + g.start - k
            choices |= {starts[id(g)] + i: c for i, c in enumerate(made.get(id(g), g.choices)) if c}
            for t in [*disk[k:g.start], *now.get(id(g), g.pending)]:
                have.append(ids.id_text(t))
                wants.append(ids.wants_id(t))
            k = g.start + g.count
        for t in disk[k:]:
            have.append(ids.id_text(t))
            wants.append(ids.wants_id(t))
        new, done = have, set()
        if choices:
            how = self._file_ids(doc)[1]
            new, done = ids.choose(have, wants, how, choices) if how else (have, set())
        return FileIds(have, wants, starts, choices, new, done)

    def _elsewhere(self, doc: SearchedFile, new: list[str | None], old: list[str | None]) -> Path | None:
        """Another of the files that has one of the new IDs already: a text
        may be divided into several files and numbered through."""
        if self.files_with is None:
            self.files_with = collections.defaultdict(set)
            for path, known in self.report.facts.items():
                for x in known.first:
                    self.files_with[x].add(path)
        for x in set(new) - set(old) - {None}:
            if others := self.files_with.get(x, set()) - {doc.path}:
                return min(others)
        return None

    def _file_ids(self, doc: SearchedFile) -> tuple:
        """(pages, scheme) of the file as last saved."""
        if id(doc) not in self.schemes:
            d = doc.document
            self.schemes[id(doc)] = ((ids.pages(d.trees), None) if d.id_mode == "positional" else
                                     ([], ids.scheme([ids.id_text(t) for t in d.trees])))
        return self.schemes[id(doc)]

    def _id_fix(self, g: Group, k: int, t: Tree, state: FileIds) -> tuple[dict | None, str]:
        """What to do about the ID of the k-th tree of a result, or why
        nothing; (None, "") if it is as saving will have it."""
        have, wants = state.have, state.wants
        at = state.starts[id(g)] + k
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
        if at in state.done and state.new.count(state.new[at]) == 1:
            return None, ""
        now = [*state.new[:at], None, *state.new[at + 1:]]
        wants = [*wants[:at], True, *wants[at + 1:]]
        out = []
        new, guess = ids.suggest(now, wants, at, how)
        taken = new and self._elsewhere(g.doc, [new], have)
        if new and not taken:
            out.append({"do": "id", "id": new, "ask": guess, "say": f"give the tree the ID {new}"})

        def planned(choice: ids.Choice) -> tuple[list, list[int]] | None:
            """The IDs, and which other trees get a new one."""
            nonlocal taken
            rest = {i: c for i, c in state.choices.items() if i != at}
            new, done = ids.choose([*have[:at], None, *have[at + 1:]], wants, how, {**rest, at: choice})
            if at not in done or state.done - {at} - done:
                return None
            if other := self._elsewhere(g.doc, new, have):
                taken = other
                return None
            return new, [i for i, (a, b) in enumerate(zip(now, new)) if i != at and a and a != b]

        short = lambda x: ids.short(x, how)
        for kind in ("before", "after") if self.letters else ():
            if found := planned(ids.Choice(kind)):
                new, others = found
                shown = [f"{short(now[i])} → {short(new[i])}, " for i in others]
                if len(shown) > 3:
                    shown[3:] = [f"{len(others) - 3} more, "]
                out.append({"do": "ids", "kind": kind,
                            "say": f"Same sentence as the tree {kind}: {''.join(shown)}this tree {short(new[at])}"})
        if not any(x["do"] == "id" for x in out) and (found := planned(ids.Choice("file"))):
            new, others = found
            near = min(others, key=lambda i: (abs(i - at), i < at), default=None)
            if near is not None:
                around = lambda x: ids.around(x, how)
                out.append({"do": "ids", "kind": "file", "ask": any(
                    x and around(x) != around(new[at]) for x in new[max(0, at - 5):at + 6]), "id": new[at],
                    "file": g.doc.path.name, "changes": len(others), "example": [now[near], new[near]],
                    "say": f"Reid the whole file: {len(others):,} other ID{'s' * (len(others) != 1)}, "
                           f"this tree {short(new[at])} …"})
        if not out:
            return None, (f"its new ID would be that of a tree in {taken.name}" if taken else "no number is free for it")
        if len(out) == 1:
            return out[0], ""
        if out[0]["do"] == "id":
            out[0]["say"] = f"A sentence of its own: this tree {short(out[0]['id'])}" + (" …" if guess else "")
        return {"do": "choose", "say": "choose its ID", "choices": out}, ""

    def _with_ids(self, doc: SearchedFile, trees: list[Tree], mine: list[Group]) -> list[Tree]:
        if not any(any(g.choices) for g in mine):
            return trees
        state = self._ids_now(doc, {}, {})
        if set(state.choices) - state.done:
            raise PsdError(f"{doc.path.name} is not saved: an ID chosen in it is not possible any more, because of "
                           "other changes. Undo it, or choose again.")
        if other := self._elsewhere(doc, state.new, state.have):
            raise PsdError(f"{doc.path.name} is not saved: one of its new IDs is that of a tree in {other.name}.")
        out = [Tree(t.label, list(t.children), t.text, t.span) for t in trees]
        for t, x in zip(out, state.new):
            leaf = ids.id_leaf(t)
            if x and leaf and leaf.text != x:
                t.children[t.children.index(leaf)] = Tree("ID", text=x)
            elif x and not leaf:
                t.children.append(Tree("ID", text=x))
        return out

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

    def _choices(self, form: dict | None, trees: dict[int, list[Tree]]) -> dict[int, list]:
        """What was chosen for the ID of each tree of the page."""
        n = sum(len(ts) for ts in trees.values())
        try:
            given = json.loads((form or {}).get("newids", ["null"])[0]) or [None] * n
            flat = [x and ids.Choice(x["kind"], x.get("like")) for x in given]
        except (ValueError, TypeError, KeyError, AttributeError):
            flat = None
        if flat is None or len(flat) != n or not all(
                c is None or c.kind in ("before", "after", "file") and isinstance(c.like, (str, type(None))) for c in flat):
            raise PsdError("the page did not say which trees get new IDs")
        each = iter(flat)
        return {gi: [next(each) for _ in ts] for gi, ts in trees.items()}

    def _checked(self, trees: dict[int, list[Tree]], wrapped: set[int], choices: dict[int, list]) -> dict:
        """What the page is told: the problems, and the trees whose ID will be another one."""
        state: dict[int, FileIds] = {}
        result = self._result(self._hits(trees, wrapped, choices, state))
        new_ids, n = {}, 0
        for gi, ts in trees.items():
            g = self.groups[gi]
            if g.doc.id_mode == "kept" and (id(g.doc) in state or any(choices.get(gi, [])) or any(
                    any(x.choices) for x in self.by_file[id(g.doc)]) or any(
                    any(choices.get(j, [])) for j in trees if self.groups[j].doc is g.doc)):
                if id(g.doc) not in state:
                    state[id(g.doc)] = self._ids_now(g.doc, trees, choices)
                s = state[id(g.doc)]
                at = s.starts[id(g)]
                new_ids |= {str(n + k): s.new[at + k] for k in range(len(ts)) if s.new[at + k] != s.have[at + k]}
            n += len(ts)
        return {**result, "newIds": new_ids}

    def check_trees(self, payload: str, form: dict | None = None) -> dict:
        """The problems of a page after an edit, in the form of Checker.run."""
        try:
            with self.lock:
                trees = self._from_page(payload, form)
                return self._checked(trees, self._wrapped(form), self._choices(form, trees))
        except (PsdError, InputError) as e:
            return {"error": str(e)}

    def stage(self, payload: str, form: dict | None = None) -> dict:
        wrapped = self._wrapped(form)
        choices = self._choices(form, self._from_page(payload, form))
        result = super().stage(payload, form)
        for gi in range(*self._range(page_number(form))):
            self.groups[gi].rewrite = gi in wrapped
            self.groups[gi].choices = choices[gi] if any(choices[gi]) else []
        return result

    def _page_choices(self, k: int) -> list[dict | None]:
        return [c and {"kind": c.kind, "like": c.like} for gi in range(*self._range(k))
                for c in (self.groups[gi].choices or [None] * len(self.groups[gi].pending))]

    def save(self, payload: str, form: dict | None = None) -> dict:
        # what is still chosen: that of files that could not be saved
        return {**super().save(payload, form), "newids": self._page_choices(page_number(form))}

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
            "newids": self._page_choices(k),
            "found": self._checked({gi: self.groups[gi].pending for gi in range(lo, hi)},
                                   {gi for gi in range(lo, hi) if self.groups[gi].rewrite},
                                   {gi: self.groups[gi].choices for gi in range(lo, hi)}),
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
        self.report.facts[doc.path] = self.facts[id(doc)]
        self.files_with = None
        for gi, g in enumerate(self.groups):
            if g.doc is doc and gi in self.no_wrapper and (
                    not g.count or d.bare or _WRAPPED.match(d.disk[g.start][2])):
                self.no_wrapper.discard(gi)
