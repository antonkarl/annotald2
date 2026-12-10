"""Searching files that have no index: `tbs query QUERY FILES...`.

The files are given after the query: files, folders (read as `corpus add`
reads one) and patterns such as somefolder/*.psd. They are searched in
`file_order`, so the results come in the same order as from an index of the
same files, and with the same file names and tree numbers.

How the files are read (punctuation, CODE, lemmas, the ID label) comes from,
in this order: a corpus description (-m), a corpus that has an index
(--like), the header of a file that `tbs query` wrote (its format: line),
or a guess from the files themselves.

A whole index of the files is not built if it can be helped. As in
Annotald's query mode (check.py), prefilter.py first leaves out the trees
that cannot match; the rest are indexed and searched as always, so the
engine alone decides what matches. The index is told which file and tree
each one came from. When the small index cannot answer as the full one
would (an error such as "this corpus has no lemmas" may only hold of the
trees kept), all the trees are indexed instead.
"""
from __future__ import annotations

import glob
import json
import os
import re
import tomllib
from contextlib import ExitStack
from pathlib import Path

from . import cleanup, psd
from .engine import Corpus, compile_query
from .errors import UserError, read_text
from .files import expand, file_order
from .indexer import _text_stats, build_index, strip_index
from .manifest import Manifest
from .pacql import DEFAULT, PacqlError, parse
from .prefilter import Filter, NoFilter

# the filter is used on at least this many characters in all (about 1,000
# trees); fewer are indexed at once
FILTER_FROM = 500_000
# trees of the first file that are always indexed with those the filter
# keeps: words and lemmas of the usual kind, so that the small index has
# lemmas if the files do
SAMPLE = 50
# what a file's format: line holds, in this order
FORMAT_KEYS = ("id_label", "punctuation_labels", "code_labels", "ignore_labels", "skip_root_labels",
               "lemma_separator", "split_word_marker")


class FileSearchError(UserError):
    pass


# --- Which files --------------------------------------------------------------

def gather(args: list[str], recursive: bool = False,
           not_read: list[Path] | None = None) -> tuple[list[Path], list[Path]]:
    """(the files, in file_order and each once; the folders given). A folder
    gives its files with trees as `corpus add` finds them; a file is taken
    as it is, whatever its name (CorpusSearch's .out files too).
    ``not_read`` gets the folders with trees that are left out: below a
    folder that has trees itself (older versions, drafts), as `corpus add`
    leaves them; --recursive reads them."""
    from .local import LocalError, find_files
    found: dict[Path, Path] = {}
    folders = []
    for arg in expand(args):
        p = Path(arg).expanduser()
        if p.is_dir():
            folders.append(p.resolve())
            try:
                per_folder = find_files(p, recursive)[0]
                if not recursive and not_read is not None:
                    every = find_files(p, True)[0]
                    not_read.extend(d for d in sorted(every, key=file_order) if d not in per_folder)
            except LocalError as e:
                raise FileSearchError(str(e)) from None
            for files in per_folder.values():
                for f in files:
                    found.setdefault(f.resolve(), f)
        elif p.is_file():
            found.setdefault(p.resolve(), p)
        elif any(c in arg for c in "*?["):
            raise FileSearchError(f"no files match {arg}")
        else:
            raise FileSearchError(f"no such file or folder: {arg}")
    return [found[k] for k in sorted(found, key=file_order)], folders


def not_read_note(folders: list[Path]) -> str:
    """The note about the folders gather left out."""
    shown = ", ".join(str(f) for f in folders[:5]) + (f" and {len(folders) - 5} more" if len(folders) > 5 else "")
    one = len(folders) == 1
    return (f"not read: {shown} ({'a folder' if one else 'folders'} with trees below one that has trees "
            f"itself, such as older versions; --recursive reads {'it' if one else 'them'})")


def manifest_of(settings: dict):
    """A Manifest that reads files as ``settings`` say (for check.py)."""
    from .manifest import Manifest
    s = settings
    return Manifest(path=Path("files.toml"), id="files", name="files", version="", license="", files_glob="",
                    lemma_separator=s["lemma_separator"], split_word_marker=s["split_word_marker"],
                    id_label=s["id_label"], skip_root_labels=s["skip_root_labels"],
                    punctuation_labels=s["punctuation_labels"], code_labels=s["code_labels"],
                    ignore_labels=s["ignore_labels"])


def file_names(paths: list[Path]) -> list[str]:
    """What results call each file: its name, as in an index; if two have
    the same name, the path from the folder they all are in, with '/'
    between folders. Never the computer's own folders (/home/..., C:\\Users\\...),
    so that the output is the same on every computer."""
    if len({p.name for p in paths}) == len(paths):
        return [p.name for p in paths]
    full = [p.resolve() for p in paths]
    common = Path(os.path.commonpath([str(p.parent) for p in full]))
    return [p.relative_to(common).as_posix() for p in full]


# --- How the files are read ---------------------------------------------------

def _complete(s: dict) -> dict:
    out = {"id_label": s.get("id_label") or "ID",
           "punctuation_labels": list(s.get("punctuation_labels") or []),
           "code_labels": list(s.get("code_labels", ["CODE"]) or []),
           "skip_root_labels": list(s.get("skip_root_labels") or []),
           "lemma_separator": s.get("lemma_separator") or None,
           "split_word_marker": s.get("split_word_marker") or None}
    ignore = s.get("ignore_labels")
    out["ignore_labels"] = list(ignore) if ignore is not None else out["punctuation_labels"] + out["code_labels"]
    return {k: out[k] for k in FORMAT_KEYS}


def of_manifest(m: Manifest) -> dict:
    return _complete({k: getattr(m, k) for k in FORMAT_KEYS})


def of_index(info: dict) -> dict:
    """The format of an indexed corpus, as its index records it."""
    fmt = dict((info.get("manifest") or {}).get("format", {}))
    fmt["lemma_separator"] = info.get("lemma_separator") or None
    fmt["split_word_marker"] = info.get("split_word_marker") or fmt.get("split_word_marker")
    if "ignore_labels" in info:
        fmt["ignore_labels"] = info["ignore_labels"]
    return _complete(fmt)


def of_guess(g) -> dict:
    return _complete({"id_label": g.id_label, "punctuation_labels": g.punctuation_labels,
                      "code_labels": g.code_labels, "skip_root_labels": g.skip_root_labels,
                      "lemma_separator": g.lemma_separator,
                      "split_word_marker": None if g.split_word_marker == "$" else g.split_word_marker})


def format_line(settings: dict) -> str:
    """The settings as one line of TOML (an inline table), for the header of
    the output, so that a search of the output reads it the same way."""
    parts = []
    for k in FORMAT_KEYS:
        v = settings.get(k)
        if v is None:
            continue
        # JSON strings are TOML strings; "*/" would end the comment
        val = json.dumps(v, ensure_ascii=False).replace("*/", "*\\u002f")
        parts.append(f"{k} = {val}")
    return "{" + ", ".join(parts) + "}"


HEADER = re.compile(r"\A\s*/\*\s*\nTreebank Studio [^\n]*\n(.*?)\*/", re.S)
FORMAT = re.compile(r"^format:\s+(\{.*\})\s*$", re.M)


def read_format(text: str) -> dict | None:
    """The settings in the header of a file `tbs query` wrote, if it is one."""
    m = HEADER.match(text[:20_000])
    f = m and FORMAT.search(m.group(1))
    if not f:
        return None
    try:
        return _complete(tomllib.loads("f = " + f.group(1))["f"])
    except (tomllib.TOMLDecodeError, TypeError, AttributeError):
        return None


def of_folder(paths: list[Path], folders: list[Path]) -> tuple[dict, Path] | None:
    """The settings of a corpus folder searched: the folders given, then
    those the files are in. A folder's own treebankstudio.toml (corpus add
    writes one), or the description of a corpus Treebank Studio recognizes."""
    from .local import CONFIG_NAME, KNOWN_DIR, known_corpus
    seen = []
    for f in list(folders) + [p.parent.resolve() for p in paths]:
        if f in seen:
            continue
        seen.append(f)
        config = f / CONFIG_NAME
        if not config.is_file():
            cid = known_corpus(f)
            config = KNOWN_DIR / f"{cid}.toml" if cid else None
        if config:
            return of_manifest(Manifest.load(config)), config
    return None


def describe(settings: dict) -> str:
    """The settings in a few words, for a note."""
    sep = settings["lemma_separator"]
    punct = settings["punctuation_labels"]
    return (f"lemmas: {f'word{sep}lemma' if sep else 'none'}; "
            f"punctuation: {' '.join(punct[:8]) + (' ...' if len(punct) > 8 else '') if punct else 'none'}; "
            f"ID label: {settings['id_label']}")


# --- The search ---------------------------------------------------------------

def _spans(text: str):
    """Where each tree of a text whose brackets balance starts and ends."""
    depth = start = 0
    for x in re.finditer(r"[()]", text):
        if x.group() == "(":
            if not depth:
                start = x.start()
            depth += 1
        else:
            depth -= 1
            if not depth:
                yield start, x.end()


class Search:
    """An index of the files for one query, in a scratch folder that goes
    away on close(). ``corpus``: the opened index; ``totals``: trees per
    file as an index of the files would count them; ``searched``: trees in
    the index (fewer than the total if the filter left some out)."""

    def __init__(self, paths: list[Path], settings: dict, query_text: str, dialect=DEFAULT,
                 define_files=None, threads=None, memory_limit=None, quiet=False):
        self.paths, self.settings, self.names = paths, settings, file_names(paths)
        self.query_text, self.dialect, self.define_files = query_text, dialect, define_files
        self.corpus_settings = {"threads": threads, "memory_limit": memory_limit}
        self.notes: list[str] = []
        self._stack = ExitStack()
        try:
            self._open(quiet)
        except BaseException:
            self._stack.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self._stack.close()

    def _open(self, quiet):
        self.texts = [read_text(p, FileSearchError) for p in self.paths]
        s = self.settings
        marker = s["split_word_marker"] or psd.marker_in(self.texts)
        self.manifest_settings = dict(s, split_word_marker=marker)
        # a mistake in the query is one in any files: said at once
        q = parse(self.query_text, self.dialect, list(_text_stats([])), None, self.define_files)
        self.folder = Path(self._stack.enter_context(cleanup.scratch_dir()))
        plan = self._plan(q)
        self.filtered = plan is not None
        if plan is not None:
            self.corpus = self._build(*plan)
            try:
                compile_query(self.corpus, self.corpus.parse(self.query_text, self.dialect, self.define_files),
                              self.dialect)
            except PacqlError:
                # perhaps only so in the trees kept: all of them answer
                self.corpus.close()
                self.filtered = False
        if not self.filtered:
            self.corpus = self._build({}, set())
        self._stack.callback(self.corpus.close)
        self.searched = self.corpus.info.get("trees", 0)
        counted = dict(self.corpus.con.execute("SELECT text_no, count(*) FROM trees GROUP BY text_no").fetchall())
        self.totals = {name: self._kept_totals.get(k, counted.get(k + 1, 0)) if self.filtered
                       else counted.get(k + 1, 0) for k, name in enumerate(self.names)}
        self.total = sum(self.totals.values())
        if self.filtered:
            # treeid counts the trees of all the files
            before, n = {}, 0
            for k, name in enumerate(self.names):
                before[k + 1] = n
                n += self.totals[name]
            self.corpus.tree_numbers = {t: before[text_no] + ordinal for t, text_no, ordinal in
                                        self.corpus.con.execute("SELECT tree_id, text_no, ordinal FROM trees").fetchall()}
        self._report_bad(quiet)

    def _plan(self, q):
        """(file -> (kept spans, places), labels) for a filtered index, or
        None if all the trees are to be indexed."""
        self._kept_totals: dict[int, int] = {}
        # treeid in a condition: the number of a tree among all of them
        if self.dialect.legacy or q.text_meta or sum(map(len, self.texts)) < FILTER_FROM \
                or re.search(r"\btreeid\b", self.query_text):
            return None
        s = self.settings
        try:
            flt = Filter(q, s["ignore_labels"], s["lemma_separator"], s["id_label"])
        except NoFilter:
            return None
        kept: dict[int, tuple] = {}
        labels: set[str] = set()
        sample_left = SAMPLE
        for k, text in enumerate(self.texts):
            try:
                found = flt.run(text)
            except NoFilter:
                continue                     # this file is indexed whole
            labels |= found.labels
            spans = list(_spans(found.text))
            if len(spans) != found.total:
                continue
            keep = {n for n, _, _ in found.trees}
            if sample_left and spans:
                keep |= set(range(min(sample_left, len(spans))))
                sample_left = 0
            places, skipped = self._numbers(found.text, spans)
            self._kept_totals[k] = len(spans) - skipped
            numbers = sorted(keep)
            kept[k] = ([spans[n] for n in numbers], [places[n] for n in numbers], found.text)
        return kept, labels

    def _numbers(self, text: str, spans) -> tuple[list[tuple[int, int]], int]:
        """(ordinal, position) of each tree as an index of the whole file
        numbers it (ordinal: not counting skipped trees), and how many are
        skipped (skip_root_labels)."""
        skip = set(self.settings["skip_root_labels"])
        idl = self.settings["id_label"]
        places, ordinal, skipped = [], 0, 0
        for n, (a, b) in enumerate(spans):
            chunk = text[a:b]
            if skip and any(f"({x}" in chunk for x in skip) and \
                    strip_index(psd.normalize(next(psd.parse_trees(chunk)), idl).root[0])[0] in skip:
                skipped += 1
                places.append((0, n + 1))
                continue
            ordinal += 1
            places.append((ordinal, n + 1))
        return places, skipped

    def _build(self, kept: dict, labels: set) -> Corpus:
        """An index of every file: of the trees kept where `kept` has the
        file, else of all its trees."""
        run = self.folder / f"run{len(list(self.folder.glob('run*')))}"
        copies, places = [], {}
        for k, (path, text) in enumerate(zip(self.paths, self.texts)):
            copy = run / "files" / f"{k:06d}" / path.name
            copy.parent.mkdir(parents=True)
            if k in kept:
                spans, numbers, blank = kept[k]
                copy.write_text("\n\n".join(blank[a:b] for a, b in spans) + "\n", encoding="utf-8")
                places[copy] = (self.names[k], numbers)
            else:
                copy.write_text(text, encoding="utf-8")
                places[copy] = (self.names[k], None)
            copies.append(copy)
        s = self.manifest_settings
        m = Manifest(path=run / "files.toml", id="files", name="files", version="", license="",
                     files_glob=[glob.escape(str(c)) for c in copies],
                     lemma_separator=s["lemma_separator"], split_word_marker=s["split_word_marker"],
                     id_label=s["id_label"], skip_root_labels=s["skip_root_labels"],
                     punctuation_labels=s["punctuation_labels"], code_labels=s["code_labels"],
                     ignore_labels=s["ignore_labels"])
        build_index(m, run / "files.duckdb", progress=False, places=places,
                    more_labels=labels - {"", s["id_label"]})
        return Corpus(run / "files.duckdb", **self.corpus_settings)

    def _report_bad(self, quiet):
        """Trees that could not be read (bracket errors) are left out, as in
        an index; say which."""
        bad = (self.corpus.info.get("checks") or {}).get("malformed_tree")
        if bad and not quiet:
            self.notes.append(f"{bad['count']:,} trees could not be read and are left out:")
            self.notes += [f"  {x}" for x in bad.get("examples", [])]
