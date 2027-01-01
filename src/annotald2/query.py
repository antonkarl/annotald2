"""Editing the trees a query finds, across files.

`annotald2 --query QUERY PATH...` searches the .psd files (Treebank Studio,
on the files as they are now) and opens only the trees with a match. Each
tree keeps its place: saving writes it back into its own file, where every
other tree stays as it was. The files are searched as text (textfile.py),
and only the trees found are opened. A tree may be split (the new tree goes
next to it in the same file) but not merged with a tree from elsewhere.

Showing and saving the trees found is in results.py.
"""

from __future__ import annotations

import collections
import re
import time
from pathlib import Path

from .checks import TbsError, TbsWorker
from .errors import reason
from .files import file_order
from .psd import PsdError
from .results import Group, ResultSession
from .textfile import SearchedFile, Words


BAD_SHOWN = 20  # unreadable files listed


class QueryError(Exception):
    pass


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


class QuerySession(ResultSession):
    unit = "results"

    def __init__(self, name: str, query: str, paths: list[Path], settings_path: Path | None,
                 worker: TbsWorker, renumber: bool = True, progress=print, base: Path | None = None,
                 lemma_given: str | None = None, show_lemmas: bool = False, marker_given: str | None = None,
                 recursive: bool = False):
        super().__init__(name, settings_path, lemma_given, show_lemmas, marker_given)
        self.query = query
        self.base = base or Path.cwd()  # where 'define: FILE' is read from
        self.worker = worker
        self.notes: list[str] = []  # about the query, from the search: shown in the terminal and the page
        files = psd_files(paths, progress, recursive)
        if not files:
            raise QueryError("no .psd files, or .txt files with trees, in " + ", ".join(map(str, paths)))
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
        self._find_words()
        worker.word_format = word_format(self)
        if getattr(worker, "settings_file", "") is None:
            # how Treebank Studio reads them, as `tbs query` on these files would
            worker.settings_file = self.docs[0].path
        self.ntrees = sum(len(d.texts) for d in self.docs)
        t0 = time.monotonic()
        progress(f"Searching {len(self.docs)} files ({self.ntrees} trees) ...")
        self.groups = self._search()
        self._open()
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

    def _page_data(self, k: int) -> dict:
        nfiles = len({id(g.doc) for g in self.groups})
        return {
            "mode": "query",
            "query": self.query,
            "summary": f"{len(self.groups)} trees in {nfiles} of {len(self.docs)} files "
                       f"({self.ntrees} trees searched)",
            "unread": self.unread,
            "notes": self.notes,
            "checks": self.checker is not None and self.checker.status is None,
            "tips": [c for c in self.tipper.corpora] if self.tipper else None,
            "checksStatus": self.checker.status if self.checker else None,
        }
