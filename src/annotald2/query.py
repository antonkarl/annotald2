"""Editing the trees a query finds, across files.

`annotald2 --query QUERY PATH...` searches the .psd files (Treebank Studio,
on the files as they are now) and opens only the trees with a match. Each
tree keeps its place: saving writes it back into its own file, where every
other tree stays as it was. The files are searched as text (textfile.py),
and only the trees found are opened. A tree may be split (the new tree goes
next to it in the same file) but not merged with a tree from elsewhere.

Each result tree is a *group*: its file, where it starts in the file, and
how many trees it has become (2 after a split, 0 if deleted). The browser
sends, with the trees, which group each belongs to.
"""

from __future__ import annotations

import collections
import json
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import ids
from .checks import TbsError, TbsWorker
from .config import DEFAULT_FORMAT_CHECKS
from .errors import reason
from .files import file_order
from .psd import PsdError, Tree, canon, format_tree, word_count
from .server import (node_count, page_number, page_starts, render_page, settings_js,
                     tree_json, trees_from_client, word_note)
from .textfile import SearchedFile, Words


CONTEXT = 3  # trees of context on each side of a result
BAD_SHOWN = 20  # unreadable files listed


class QueryError(Exception):
    pass


@dataclass
class Group:
    doc: SearchedFile
    start: int  # index of its first tree in the file
    count: int  # how many trees it is now
    matches: list[list[int]] = field(default_factory=list)  # paths to the matched nodes
    first_position: int = 0  # the tree's position in the file when found (1-based)
    pending: list[Tree] = field(default_factory=list)  # as edited in the browser, not yet saved

    def saved(self) -> list[Tree]:
        return self.doc.saved(self.start, self.count)


_WRAPPED = re.compile(r"^\(\s*\([^\s()]+[\s(]", re.M)  # "( (IP-MAT ..." at the start of a line
_BARE = re.compile(r"[\s\ufeff]*\([^\s()]+\s*\([^\s()]+[\s(]")  # "(IP-MAT (NP ..." at the start of the file
_COMMENT = re.compile(r"/\*.*?\*/|/~\*.*?\*~/", re.S)


def has_trees(path: Path) -> bool:
    """Does a .txt file hold trees (and not notes)?"""
    try:
        text = _COMMENT.sub("", path.read_text(encoding="utf-8-sig", errors="replace"))
    except OSError:
        return False
    return bool(_WRAPPED.search(text) or _BARE.match(text))


def tree_files(folder: Path, suffix: str) -> list[Path]:
    """The files with trees directly in a folder: every .psd file, or the .txt
    files that hold trees (capitals in the ending count too)."""
    try:
        found = sorted((p for p in folder.iterdir() if p.suffix.lower() == suffix and p.is_file()), key=file_order)
    except OSError:
        return []
    return found if suffix == ".psd" else [p for p in found if has_trees(p)]


def own_files(folder: Path) -> list[Path]:
    """The files with trees directly in a folder: its .psd files, or, if it has
    none, its .txt files with trees."""
    return tree_files(folder, ".psd") or tree_files(folder, ".txt")


def _tree_folders(folder: Path, suffix: str, nested: bool = False, seen: set | None = None):
    """(folder, its files with trees, whether a folder above it has trees
    too), for the folder and every folder below it. Hidden folders are left
    out, and a link back up is followed once."""
    seen = set() if seen is None else seen
    real = folder.resolve()
    if real in seen:
        return
    seen.add(real)
    files = tree_files(folder, suffix)
    if files:
        yield folder, files, nested
    try:
        below = sorted((d for d in folder.iterdir() if d.is_dir() and not d.name.startswith(".")), key=file_order)
    except OSError:
        return
    for d in below:
        yield from _tree_folders(d, suffix, nested or bool(files), seen)


def folder_files(folder: Path, note=lambda text: None, recursive: bool = False) -> list[Path]:
    """Which files of a folder are searched, by Treebank Studio's rule: the
    files with trees in the folder itself; if it has none, those in its
    subfolders, down to the first folder with trees in each branch and not
    below it (older versions, drafts). `recursive`: in every folder below.
    .psd files, or, if there are none, .txt files with trees. What is left out
    that may have been meant goes to ``note``."""
    suffix = next((x for x in (".psd", ".txt") if tree_files(folder, x)), None)
    found = []
    for x in [suffix] if suffix else [".psd", ".txt"]:
        found = list(_tree_folders(folder, x))
        if found:
            suffix = x
            break
    used = [(d, files) for d, files, nested in found if recursive or not nested]
    below = [d for d, files, nested in found if nested and not recursive]
    if below:
        note(f"Left out, since they are below folders with trees ({len(below)}; --recursive searches them too): "
             + _names(below, folder))
    out = [p for d, files in used for p in files]
    if suffix == ".psd":
        trees = [p for d, files in used for p in tree_files(d, ".txt")]
        if trees:
            note(f"Using the {len(out)} .psd files; {len(trees)} .txt files with trees are left out "
                 f"(name them to use them too): {_names(trees)}")
    elif suffix == ".txt":
        other = [p for d, files in used for p in sorted(d.iterdir(), key=file_order)
                 if p.suffix.lower() == ".txt" and p.is_file() and p not in files]
        if other:
            note(f"Left out, since there are no trees in them: {_names(other)}")
    return out


def _names(files: list[Path], root: Path | None = None) -> str:
    shown = [(q.relative_to(root).as_posix() if root else q.name) for q in files[:5]]
    return ", ".join(shown) + (f" and {len(files) - 5} more" if len(files) > 5 else "")


def psd_files(paths: list[Path], note=lambda text: None, recursive: bool = False) -> list[Path]:
    """The files to search, in `file_order` however they were given: whether
    they were typed one by one or come from *.psd cannot be seen."""
    out: list[Path] = []
    for p in paths:
        if p.is_dir():
            out.extend(folder_files(p, note, recursive))
        elif p.is_file():
            out.append(p)
        else:
            raise QueryError(f"no such file or folder: {p}")
    return sorted({p.resolve() for p in out}, key=file_order)


# relations whose second part is a word, a lemma or an empty category, not a label
_WORD_RELATIONS = re.compile(r"word|lemma|empty|text", re.I)


def star_notes(query: str) -> list[str]:
    """Patterns written with CorpusSearch's * ('NP-SBJ*', where PaCQL needs
    'NP-SBJ.*'): a * right after a letter or digit in a label pattern. Only
    a guess, for when a search finds nothing and Treebank Studio says
    nothing about the query."""
    found: list[str] = []
    for line in query.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.lower().startswith("define:"):
            continue
        tokens = line.split()
        for k, tok in enumerate(tokens):
            if k and _WORD_RELATIONS.search(tokens[k - 1]):
                continue
            t = re.sub(r"^[@!]*(\[\d+\])?", "", tok)
            if t.startswith("*") or not re.search(r"[A-Z]", t):
                continue
            if re.search(r"[A-Za-z0-9]\*", t) and t not in found:
                found.append(t)
    if not found:
        return []
    fixed = [re.sub(r"(?<=[A-Za-z0-9])\*", ".*", t) for t in found]
    return [f"In PaCQL, * repeats the character before it (as in regular expressions). If CorpusSearch's "
            f"{', '.join(found)} was meant, write {', '.join(fixed)}."]


def word_format(doc) -> dict[str, str]:
    """What Treebank Studio must know about the words of a document or a
    query session that has no manifest to say it. Detected '-' is not in it:
    queries written without a manifest have the words as word-lemma."""
    out = {}
    if doc.lemma_sep == "=" or doc.lemma_given:
        out["lemma_separator"] = doc.lemma_sep
    if (doc.marker or doc.marker_given) == "@":
        out["split_word_marker"] = "@"
    return out


class QuerySession:
    def __init__(self, name: str, query: str, paths: list[Path], settings_path: Path | None,
                 worker: TbsWorker, renumber: bool = True, progress=print, base: Path | None = None,
                 lemma_given: str | None = None, show_lemmas: bool = False, marker_given: str | None = None,
                 recursive: bool = False):
        self.name = name
        self.query = query
        self.base = base or Path.cwd()  # where 'define: FILE' is read from
        self.settings_path = settings_path
        self.worker = worker
        self.inject_js = ""
        self.checker = None
        self.tipper = None  # tips.Tipper, set by the command line
        self.format_checks: list[str] = list(DEFAULT_FORMAT_CHECKS)  # what is marked red in the trees
        self.punctuation: list[str] = []  # labels the reading settings say are punctuation
        self.show_lemmas = show_lemmas
        self.lemma_given = lemma_given
        self.marker_given = marker_given
        self.notes: list[str] = []  # about the query, from the search: shown in the terminal and the page
        self.lock = threading.Lock()
        files = psd_files(paths, progress, recursive)
        if not files:
            raise QueryError("no .psd files, or .txt files with trees, in " + ", ".join(map(str, paths)))
        self.docs: list[SearchedFile] = []
        words = Words()
        bad: list[tuple[Path, str]] = []
        for f in files:
            try:
                self.docs.append(SearchedFile(f, settings_path, renumber, words))
            except PsdError as e:
                bad.append((f, str(e)))
            except OSError as e:
                bad.append((f, reason(e)))
        # a file in a folder that cannot be read is left out, and the user is
        # told so here and in the page; a file that was named must be read
        self.unread = [f"{f.name}: {why}" for f, why in bad]
        if bad:
            named = {p.resolve() for p in paths if not p.is_dir()}
            stop = not self.docs or any(f in named for f, _ in bad)
            if stop and len(bad) == 1:
                raise QueryError(f"cannot read {bad[0][0]}: {bad[0][1]}")
            lines = [f"{len(bad)} of the {len(files)} files cannot be read" + (":" if stop else " and are left out:")]
            lines += [f"  {f}: {why}" for f, why in bad[:BAD_SHOWN]]
            lines += [f"  ... and {len(bad) - BAD_SHOWN} more"] if len(bad) > BAD_SHOWN else []
            if stop:
                raise QueryError("\n".join(lines))
            progress("\n".join(lines))
        # one way of writing lemmas for all the files: the most common one
        # (a corpus may have lemmas in some of its files only)
        found = collections.Counter(d.lemma_found for d in self.docs if d.lemma_found)
        self.lemma_sep = (lemma_given if lemma_given is not None else
                          found.most_common(1)[0][0] if found else "-" if show_lemmas else "")
        markers = collections.Counter(d.marker for d in self.docs if d.marker)
        self.marker = markers.most_common(1)[0][0] if markers else ""
        self.word_note = word_note(self.lemma_sep, lemma_given, self.marker)
        worker.word_format = word_format(self)
        if getattr(worker, "settings_file", "") is None:
            # how Treebank Studio reads them, as `tbs query` on these files would
            worker.settings_file = self.docs[0].path
        self.ntrees = sum(len(d.texts) for d in self.docs)
        t0 = time.monotonic()
        progress(f"Searching {len(self.docs)} files ({self.ntrees} trees) ...")
        self.groups = self._search()
        for g in self.groups:
            g.pending = list(g.saved())
        self.starts = page_starts([sum(node_count(t) for t in g.pending) for g in self.groups])
        self.seconds = time.monotonic() - t0

    def _search(self) -> list[Group]:
        where = [(d, i) for d in self.docs for i in range(len(d.texts))]
        text = "\n\n".join(t for d in self.docs for t in d.texts)
        try:
            res = self.worker.request(text, [("query", self.query)], base=self.base, hints=True)
        except TbsError as e:
            raise QueryError(str(e)) from None
        if res.get("errors"):
            raise QueryError("the query has an error: " + "; ".join(res["errors"].values()))
        if "notes" in res:
            self.notes = [str(n) for n in (res["notes"] or {}).get("query", [])]
        elif not res["hits"]:
            # a Treebank Studio that gives no notes: say what is most often
            # meant when nothing is found
            self.notes = star_notes(self.query)
        by_tree: dict[int, list[list[int]]] = {}
        for h in res["hits"]:
            paths = by_tree.setdefault(h["tree"], [])
            if h["path"] not in paths:
                paths.append(h["path"])
        groups = []
        found: dict[Path, list[int]] = collections.defaultdict(list)
        for g in sorted(by_tree):
            d, i = where[g]
            groups.append(Group(d, i, 1, by_tree[g], i + 1))
            found[d.path].append(i)
        for d in self.docs:
            d.found(found[d.path])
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
                     "total": len(self.groups), "unit": "results"},
            "unsaved": self.staged,
            "lemmaToggle": self.show_lemmas,
            "lemmaSep": self.lemma_sep,
            "formatChecks": self.format_checks,
            "punctuation": self.punctuation,
            "wordNote": self.word_note,
            "unread": self.unread,
            "notes": self.notes,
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
            failed: list[str] = []  # a file that cannot be saved does not hold up the others
            for d in self.docs:
                mine = [g for g in self.groups if g.doc is d]
                if not mine or all([canon(t) for t in g.pending] == [canon(t) for t in g.saved()] for g in mine):
                    continue
                file_trees = list(d.document.trees)
                for g in sorted(mine, key=lambda g: -g.start):
                    file_trees[g.start:g.start + g.count] = g.pending
                try:
                    changed_trees += d.document.write_trees(file_trees)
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
                    g.pending = list(g.saved())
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
