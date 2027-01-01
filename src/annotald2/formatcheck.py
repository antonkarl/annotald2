"""The format check (annotald2 --format-check): problems with how files of
trees are written, not with the analysis.

The rules for indexes and punctuation are those of the red marks in the
browser (model.js: indexProblems, lowPunctuation); the tests run both on
tests/fixtures/format_cases.json. Where Treebank Studio counts the same
problem when it indexes a corpus, it means the same here.
"""

from __future__ import annotations

import collections
import csv
import itertools
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from . import ids
from .errors import InputError, reason
from .psd import (LABEL_INDEX, TEXT_INDEX, Layout, PsdError, Tree, walk, format_tree,
                  id_on_last_line, index_series, is_word_leaf, lemma_separator, parse, split_marker)
from .server import read_text

# the kinds of problems, in the order they are listed; the names are those of
# the flags in the browser
KINDS = {
    "brackets": "text that cannot be read as trees",
    "no-wrapper": "trees without the outer bracket, (IP-MAT ...) for ( (IP-MAT ...))",
    "no-label": "nodes without a label inside a tree",
    "empty-node": "nodes with nothing in them",
    "no-id": "trees without an ID",
    "repeated-id": "IDs that another tree in the file has too",
    "misplaced-id": "ID nodes that are not at the top of a tree, or a second one",
    "malformed-index": "indexes that are neither 1, 2, 3, ... nor 0, 00, 000, ..., and traces with two",
    "lone-index": "indexes that nothing else in the tree has",
    "no-index": "traces (*T*, *ICH*, *CL*) without an index",
    "low-punctuation": "punctuation that could be attached higher",
    "lone-split-word": "parts of a split word without the other part",
    "malformed-lemma": "words that cannot be divided into a word and its lemma",
    "no-lemma": "words without a lemma, in a file where nearly all words have one",
    "unescaped-dash": "hyphens in a word or lemma that are not written <dash/> (only with --escape-dash)",
    "indentation": "files with trees indented unlike the others",
    # warnings: these may be as they should
    "possible-low-punctuation": "punctuation with only empty categories between it and the edge of its phrase",
    "mixed-layouts": "files in different layouts",
}
WARNINGS = ("possible-low-punctuation", "mixed-layouts")

SHOWN = 200  # with more problems than this, only some of each kind are shown
SHOWN_OF_KIND = 10

COLUMNS = ("file", "line", "tree", "id", "kind", "description")


@dataclass
class Problem:
    kind: str
    path: Path | None  # None: about all the files
    line: int
    tree: int  # its number in the file; 0: about the file
    id: str
    text: str


# --------------------------------------------------------------------------
# reading a file, also one with errors

_COMMENT = re.compile(r"/\*.*?\*/|/~\*.*?\*~/", re.S)
_START = re.compile(r"^\ufeff?\(", re.M)
_WRAPPED_START = re.compile(r"^\ufeff?\(\s*\(", re.M)


def read(src: str) -> tuple[list[tuple[int, Tree]], list[tuple[int, int, str]], int]:
    """The trees of a file that can be read, each with its number in the
    file; what cannot be read: (line, tree number, why); how many trees
    there are in all.

    If the file as a whole cannot be parsed, it is taken apart where a line
    starts as a tree does, and each part is parsed by itself, so that an
    error does not hide the trees and the errors after it."""
    try:
        trees = parse(src)
        return list(enumerate(trees, 1)), [], len(trees)
    except (PsdError, RecursionError):
        pass
    comments = [m.span() for m in _COMMENT.finditer(src)]
    starts = {rx: [m.start() for m in rx.finditer(src)] for rx in (_START, _WRAPPED_START)}
    wrapped = len(starts[_WRAPPED_START]) * 2 > len(starts[_START])
    cuts, k = [], 0
    for at in starts[_WRAPPED_START if wrapped else _START]:
        while k < len(comments) and comments[k][1] <= at:
            k += 1
        if k == len(comments) or at < comments[k][0]:
            cuts.append(at)
    good: list[tuple[int, Tree]] = []
    bad: list[tuple[int, int, str]] = []
    n = 0
    # what comes before the first tree is a part too, but not a tree
    for part, (a, b) in enumerate(zip([0, *cuts], [*cuts, len(src)])):
        try:
            trees = parse(src, a, b)
        except (PsdError, RecursionError) as e:
            n += part > 0
            known = isinstance(e, PsdError)
            bad.append(((known and e.line) or src.count("\n", 0, a) + 1, n if part else 0,
                        e.what if known else "a tree has too many levels (are closing brackets missing?)"))
        else:
            for t in trees:
                n += 1
                good.append((n, t))
    return good, bad, n


# --------------------------------------------------------------------------
# the rules for one tree

_LETTER_INDEX = re.compile(r"[^-=][-=](o+)$")
_BARE_TRACE = re.compile(r"\*(T|ICH|CL)\*$")
_INDEXES = re.compile(r"\*[^-]*((?:-\d+){2,})$")  # *T*-1-2


def bare_trace(text: str) -> bool:
    return bool(_BARE_TRACE.match(text))


def is_punctuation(t: Tree, labels: set[str]) -> bool:
    """As model.js has it: a label the corpus's settings name, PUNC, or one
    without a letter or digit, but not $, the possessive of the Penn corpora;
    LB is a line break."""
    return t.is_leaf and t.label != "LB" and (
        t.label == "PUNC" or t.label in labels
        or t.label != "$" and not any(unicodedata.category(c)[0] in "LN" for c in t.label))


def _tops(t: Tree) -> list[Tree]:
    return [t] if t.label else t.children


def _base(label: str) -> str:
    m = LABEL_INDEX.match(label)
    return (m.group(1) if m else label).split("-")[0]


def _is_empty(t: Tree) -> bool:
    """An empty category, or a phrase with nothing else in it. CODE is not
    empty here."""
    if t.is_leaf:
        return t.label != "ID" and not t.label.startswith("CODE") and (t.text == "0" or t.text.startswith("*"))
    return bool(t.children) and all(_is_empty(c) for c in t.children)


def low_punctuation(t: Tree, labels: set[str]):
    """(mark, its phrase, "start" or "end", certain) for each mark at the
    edge of a phrase below the top one; not certain: empty categories stand
    between it and the edge. Not in META."""
    def look(n: Tree, top: bool):
        kids = n.children
        if not top and _base(n.label) != "META":
            for side, seq in (("start", kids), ("end", kids[::-1])):
                found = []
                past = False  # an empty category
                for c in seq:
                    if is_punctuation(c, labels):
                        found.append((c, n, side, not past))
                    elif _is_empty(c):
                        past = True
                    else:
                        break
                else:  # nothing else in it: only the marks before any empty one
                    found = [f for f in found if f[3]] if past else []
                yield from found if side == "start" else found[::-1]
        for c in kids:
            if not c.is_leaf:
                yield from look(c, False)
    for c in _tops(t):
        if not c.is_leaf:
            yield from look(c, True)


def index_problems(t: Tree):
    """(node, kind, description) for malformed and lone indexes, and traces
    without one."""
    places: dict[str, list[tuple[Tree, str]]] = {}
    for n in walk(t):
        if n.label == "ID" and n.is_leaf:
            continue
        m = LABEL_INDEX.match(n.label)
        letters = None if m else _LETTER_INDEX.search(n.label)
        trace = TEXT_INDEX.match(n.text) if n.is_leaf else None
        several = _INDEXES.match(n.text) if n.is_leaf else None
        if several:
            yield n, "malformed-index", f"({n.label} {n.text}) has more than one index"
            for index in several.group(1)[1:].split("-"):  # what it is linked to is not alone
                places.setdefault(index, []).extend([(n, "")] * 2)
        if n.is_leaf and not m and not letters and _BARE_TRACE.match(n.text):
            yield n, "no-index", f"({n.label} {n.text})"
        for index, shown in ((m.group(3) if m else letters.group(1) if letters else None, n.label),
                             (trace.group(2) if trace else None, f"({n.label} {n.text})")):
            if index is None:
                continue
            if index[0] != "o" and index_series(index) is None:
                yield n, "malformed-index", shown
            else:
                places.setdefault(index, []).append((n, shown))
    for index, found in places.items():
        if len(found) == 1:
            yield found[0][0], "lone-index", f"nothing else has the index {index} of {found[0][1]}"


def split_parts(trees: list[tuple[int, Tree]], mark: str) -> list[tuple[int, Tree, bool, bool]]:
    """The words: (tree number, leaf, is it a first part as mál$, is it a
    second part as $inu)."""
    ends = re.compile(re.escape(mark) + r"(?:[-=^].*)?$")  # zu@, zu@-zu, zu@=zu, and u@^and with a gloss
    return [(num, n, mark in n.text and len(n.text) > 1 and bool(ends.search(n.text)),
             len(n.text) > 1 and n.text.startswith(mark))
            for num, t in trees for n in walk(t) if n.is_leaf and n.label not in ("ID", "LB")
            and not n.label.startswith("CODE") and not _is_empty(n) and not n.text.startswith("{")]


def split_word_problems(trees: list[tuple[int, Tree]], mark: str, around: tuple[bool, bool] = (False, False)):
    """{tree number: [(leaf, description)]} for the words marked as a part of
    a split word, mál$ or $inu, that have no other part next to them, also not
    in the next tree (a dash written together with a word may end a tree).
    `around`: is the word before these trees a first part, the one after them
    a second part?"""
    words = split_parts(trees, mark)
    out = collections.defaultdict(list)
    for i, (num, w, first, second) in enumerate(words):
        if second and not (words[i - 1][2] if i else around[0]):
            out[num].append((w, f"{w.text}: the word before it does not end in {mark}"))
        elif first and not (words[i + 1][3] if i + 1 < len(words) else around[1]):
            out[num].append((w, f"{w.text}: the word after it does not start with {mark}"))
    return out


def even_halves(text: str, sep: str) -> tuple[str, str] | None:
    """Word and lemma, divided at the middle separator: a word with a hyphen
    has a lemma with one too, Ytri-Tungu-ytri-tunga, and --- is a hyphen
    with its lemma. None if there is no middle one, or nothing on one side."""
    parts = text.split(sep)
    half = len(parts) // 2
    word, lemma = sep.join(parts[:half]), sep.join(parts[half:])
    return (word, lemma) if len(parts) % 2 == 0 and word and lemma else None


NEARLY_ALL = 0.95  # of a file's words with a lemma: one without is a mistake


def nearly_all_lemmas(trees: list[Tree], sep: str) -> bool:
    """Is a word without a lemma a mistake in these trees?"""
    words = [n.text for t in trees for n in walk(t) if n.is_leaf and n.text[0] != "{" and is_word_leaf(n)]
    return sum(sep not in w for w in words) <= len(words) * (1 - NEARLY_ALL)


def lemma_problems(trees: list[tuple[int, Tree]], sep: str, escape_dash: bool, every_word: bool):
    """{tree number: [(leaf, kind, description)]} for how words and lemmas are
    written, word-lemma or word=lemma. `every_word`: each should have one."""
    out = collections.defaultdict(list)
    for num, t in trees:
        for n in walk(t):
            if not n.is_leaf or n.label == "ID" or n.label.startswith("CODE") or _is_empty(n) or n.text[0] == "{":
                continue
            if sep not in n.text:
                if every_word and is_word_leaf(n):
                    out[num].append((n, "no-lemma", f"({n.label} {n.text})"))
            elif n.text != sep and even_halves(n.text, sep) is None:
                count = n.text.count(sep)
                out[num].append((n, "malformed-lemma", f"({n.label} {n.text}) " + (
                    f"has {count} {sep}, which do not divide it evenly" if count > 1 else
                    f"has no {'word before' if n.text.startswith(sep) else 'lemma after'} the {sep}")))
            elif escape_dash and sep == "-" and (n.text == "-" or n.text.count("-") > 1):
                out[num].append((n, "unescaped-dash", f"({n.label} {n.text})"))
    return out


@dataclass
class Facts:
    """What the check of a tree must know about its file."""
    labels: set[str]  # of punctuation
    mark: str  # of split words; "": none
    sep: str  # between word and lemma; "": none
    escape_dash: bool
    with_ids: bool
    every_word: bool  # nearly all words have lemmas
    first: dict[str, int]  # ID: the first tree that has it
    around: dict[int, tuple[bool, bool]]  # tree: see split_word_problems


def own_id(t: Tree) -> Tree | None:
    return next((c for c in t.children if c.is_leaf and c.label == "ID"), None)


def facts(trees: list[tuple[int, Tree]], labels: set[str], marker: str | None = None, lemmas: str | None = None,
          escape_dash: bool = False) -> Facts:
    """`marker` and `lemmas` (the separator, "" for none) as configured; None: as the trees show."""
    plain = [t for _, t in trees]
    mark = marker or split_marker(plain)
    sep = lemma_separator(plain) if lemmas is None else lemmas
    first: dict[str, int] = {}
    for num, t in trees:
        if leaf := own_id(t):
            first.setdefault(leaf.text, num)
    around = {}
    if mark:
        words = split_parts(trees, mark)
        k = 0
        for num, _ in trees:
            before = k > 0 and words[k - 1][2]
            while k < len(words) and words[k][0] == num:
                k += 1
            around[num] = (before, k < len(words) and words[k][3])
    return Facts(labels, mark, sep, escape_dash, ids.uses_ids(plain),
                 bool(sep) and nearly_all_lemmas(plain, sep), first, around)


def tree_problems(trees: list[tuple[int, Tree]], known: Facts, around: tuple[bool, bool] = (False, False)):
    """(tree number, node, kind, description) for the problems in some trees
    of a file that follow each other."""
    split = split_word_problems(trees, known.mark, around) if known.mark else {}
    lemma = lemma_problems(trees, known.sep, known.escape_dash, known.every_word) if known.sep else {}
    numbers = {num for num, _ in trees}
    here: dict[str, int] = {}  # ID: the first of these trees that has it
    for num, t in trees:
        found: list[tuple[Tree, str, str]] = []
        if t.label:
            found.append((t, "no-wrapper", f"({t.label} ...)"))
        own = own_id(t)
        for n in walk(t):
            if n is not t and not n.label:
                found.append((n, "no-label", "a bracket without a label (is a ')' missing before it?)"))
            if not n.is_leaf and not n.children:
                found.append((n, "empty-node", f"({n.label} )"))
            if n.is_leaf and n.label == "ID" and n is not t and n is not own:
                found.append((n, "misplaced-id", f"(ID {n.text}) " + (
                    "is a second ID" if any(n is c for c in t.children) else "is inside the tree")))
        if known.with_ids and not own and _wants_id(t):
            found.append((t, "no-id", "no ID"))
        if own:
            first = here.setdefault(own.text, num)
            if first == num and known.first.get(own.text, num) not in numbers:
                first = known.first[own.text]
            if first != num:
                found.append((own, "repeated-id", f"tree {first} has the same ID"))
        found += index_problems(t)
        for leaf, phrase, side, certain in low_punctuation(t, known.labels):
            found.append((leaf, "low-punctuation" if certain else "possible-low-punctuation",
                          f"{leaf.text} at the {side} of {phrase.label or '( )'}"))
        found += [(w, "lone-split-word", why) for w, why in split.get(num, ())]
        found += lemma.get(num, ())
        for n, kind, text in found:
            yield num, n, kind, text


# --------------------------------------------------------------------------
# a file, and all of them


def _wants_id(t: Tree) -> bool:
    return not t.is_leaf if t.label else ids.wants_id(t)


def _lines(src: str, t: Tree):
    """The line of each node of the tree, by id(node)."""
    line, pos = src.count("\n", 0, t.span[0]) + 1, t.span[0]
    out = {}
    brackets = re.compile(r"\(").finditer(src, *t.span)
    for n, m in zip(walk(t), brackets):
        line += src.count("\n", pos, m.start())
        pos = m.start()
        out[id(n)] = line
    return out


_EMPTY_NODE = re.compile(r"\(([^\s()]+)\s+\)")  # a problem of its own, not of the layout


def _layout_problem(src: str, trees: list[tuple[int, Tree]], layout: Layout) -> tuple[int, str] | None:
    """The line of the first tree that is not indented as Annotald would
    write it in this file, and how many there are."""
    first = None
    n = different = 0
    for _, t in trees:
        if t.label or not t.children:
            continue
        n += 1
        text = format_tree(t, layout.tabs, layout.inline)
        if layout.id_inline:
            text = id_on_last_line(text)
        if text != _EMPTY_NODE.sub(r"(\1)", src[t.span[0]:t.span[1]]):
            different += 1
            first = first or t
    if first is None:
        return None
    line = src.count("\n", 0, first.span[0]) + 1
    if different * 2 > n:
        return line, (f"{different:,} of {n:,} trees are not indented as CorpusSearch or Annotald would" if n > 1
                      else "the tree is not indented as CorpusSearch or Annotald would")
    return line, f"{different:,} of {n:,} trees {'is' if different == 1 else 'are'} indented unlike the rest of the file"


def _layout_name(trees: list[tuple[int, Tree]], layout: Layout) -> str | None:
    """"CorpusSearch" or "expanded" (Annotald 1.x); None if the trees do not
    show it: no phrase with two words in it."""
    if layout.inline:
        return "CorpusSearch"
    for _, t in trees:
        for n in walk(t):
            if n.label and len(n.children) > 1 and all(c.is_leaf and not c.text.startswith("*")
                                                       and not c.label.startswith("CODE") for c in n.children):
                return "expanded"
    return None


def check_text(src: str, path: Path, labels: set[str], marker: str | None = None, lemmas: str | None = None,
               escape_dash: bool = False):
    """(problems, number of trees, how many of them cannot be read, layout,
    Facts) for the text of a file. `lemmas` is the separator, "" for a corpus
    without lemmas; None: as the file shows."""
    src = src.replace("\r\n", "\n")
    trees, bad, total = read(src)
    out = [Problem("brackets", path, line, n, "", why) for line, n, why in bad]
    known = facts(trees, labels, marker, lemmas, escape_dash)
    if not known.with_ids and any(_wants_id(t) for _, t in trees):
        out.append(Problem("no-id", path, 1, 0, "", "no tree in this file has an ID"))
    by_number = dict(trees)
    found = itertools.groupby(tree_problems(trees, known), key=lambda x: x[0])
    for num, problems in found:
        t = by_number[num]
        lines, own = _lines(src, t), own_id(t)
        out += [Problem(kind, path, lines[id(n)], num, own.text if own else "", text) for _, n, kind, text in problems]
    layout = Layout.detect(src)
    if problem := _layout_problem(src, trees, layout):
        out.append(Problem("indentation", path, problem[0], 0, "", problem[1]))
    return out, total, sum(1 for _, n, _ in bad if n), _layout_name(trees, layout), known


@dataclass
class Report:
    problems: list[Problem] = field(default_factory=list)
    files: int = 0
    trees: int = 0
    broken: int = 0  # trees that cannot be read
    unread: int = 0  # files that cannot be read at all
    facts: dict[Path, Facts] = field(default_factory=dict)
    bare: set[Path] = field(default_factory=set)  # files whose trees mostly have no outer bracket

    @property
    def found(self) -> bool:
        """Is there anything that is not only a warning?"""
        return any(p.kind not in WARNINGS for p in self.problems)

    def by_kind(self) -> list[tuple[str, list[Problem]]]:
        groups = collections.defaultdict(list)
        for p in self.problems:
            groups[p.kind].append(p)
        return [(k, groups[k]) for k in KINDS if k in groups]

    def write(self, path: Path) -> None:
        """All the problems as a table: tabs between the columns, and a byte
        order mark, without which Excel does not read it as UTF-8."""
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                out = csv.writer(f, delimiter="\t", lineterminator="\n", quoting=csv.QUOTE_MINIMAL)
                out.writerow(COLUMNS)
                for p in self.problems:
                    out.writerow([shown(p.path) if p.path else "", p.line or "", p.tree or "", p.id, p.kind, p.text])
        except OSError as e:
            raise InputError(f"cannot write {path}: {reason(e)}") from None

    def show(self, full: bool, output: Path | None = None) -> None:
        kinds = self.by_kind()
        cut = not full and len(self.problems) > SHOWN
        for kind, found in kinds if not output else ():
            print(f"{kind}: {KINDS[kind]}" + (" (a warning: may be as it should)" if kind in WARNINGS else ""))
            # one more line is no longer than saying that there is one more
            listed = found[:SHOWN_OF_KIND] if cut and len(found) > SHOWN_OF_KIND + 1 else found
            where = [f"{shown(p.path)}:{p.line}" if p.path else "all files" for p in listed]
            names = [p.id or (f"(tree {p.tree})" if p.tree else "") for p in listed]
            w1, w2 = (max(map(len, x)) for x in (where, names))
            for p, a, b in zip(listed, where, names):
                print(f"  {a:{w1}}  " + (f"{b:{w2}}  " if w2 else "") + p.text)
            if len(listed) < len(found):
                print(f"  ... and {len(found) - len(listed):,} more")
            print()
        self.show_counts(output)
        if kinds and cut and not output:
            print("\nTo see them all: --output problems.tsv writes them to a file, --all lists them here.")
            if len(kinds) > 1:
                most = max(kinds, key=lambda k: len(k[1]))[0]
                print(f"To see one kind: --only {most}")

    def show_counts(self, output: Path | None = None) -> None:
        kinds = self.by_kind()
        total = f"{self.files:,} file{'s' * (self.files != 1)} ({self.trees:,} tree{'s' * (self.trees != 1)})"
        if not kinds:
            print(f"No problems in {total}.")
            return
        n, nfiles = len(self.problems), len({p.path for p in self.problems if p.path})
        print(f"{n:,} problem{'s' * (n != 1)} in {nfiles:,} of {total}")
        width = max(len(k) for k, _ in kinds)
        for kind, found in kinds:
            inside = len({p.path for p in found if p.path})
            print(f"  {kind:{width}}  {len(found):8,}" + (f"  in {inside:,} file{'s' * (inside != 1)}" if inside else "")
                  + ("  (warning)" if kind in WARNINGS else ""))
        if self.broken:
            print(f"{self.broken:,} tree{'s' * (self.broken != 1)} cannot be read, and "
                  f"{'was' if self.broken == 1 else 'were'} not checked for anything else.")
        if self.unread:
            print(f"{self.unread:,} file{'s' * (self.unread != 1)} cannot be read at all.")
        if output:
            print(f"\nAll of them are in {output}")


def shown(path: Path) -> str:
    """The path from the current folder, if it is below it."""
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return str(path)


def kinds_option(given: list[str] | None) -> set[str] | None:
    names = [x.strip() for g in given or [] for x in g.split(",") if x.strip()]
    for x in names:
        if x not in KINDS:
            raise InputError(f"--only: there is no kind {x!r}. The kinds are: {', '.join(KINDS)}")
    return set(names) or None


def check_output(path: Path) -> None:
    """Nothing is overwritten but an earlier list: '--output *.psd' would
    name a file of trees."""
    if path.is_dir():
        raise InputError(f"--output: {path} is a folder; give the name of a file to write")
    if not path.parent.is_dir():
        raise InputError(f"--output: there is no folder {path.parent}")
    if path.exists():
        try:
            with open(path, encoding="utf-8-sig", errors="replace") as f:
                ours = f.readline().rstrip("\n") == "\t".join(COLUMNS)
        except OSError as e:
            raise InputError(f"--output: cannot read {path}: {reason(e)}") from None
        if not ours:
            raise InputError(f"--output: {path} exists and is not a list from --format-check; "
                             "it is not overwritten: give another name")


def check_files(files: list[Path], labels: list[str] = (), marker: str | None = None,
                only: set[str] | None = None, lemmas: str | None = None, escape_dash: bool = False) -> Report:
    report = Report(files=len(files))
    layouts: dict[str, list[Path]] = {}
    progress = sys.stderr.isatty() and len(files) > 1
    for i, path in enumerate(files, 1):
        if progress:
            print(f"\rChecking file {i:,} of {len(files):,} ", end="", file=sys.stderr, flush=True)
        try:
            found, trees, broken, layout, known = check_text(read_text(path), path, set(labels), marker, lemmas,
                                                              escape_dash)
            report.facts[path] = known
        except (PsdError, OSError) as e:
            why = reason(e) if isinstance(e, OSError) else str(e)
            found, trees, broken, layout = [Problem("brackets", path, 1, 0, "", why)], 0, 0, None
            report.unread += 1
        report.trees += trees
        if sum(p.kind == "no-wrapper" for p in found) * 2 > trees:
            report.bare.add(path)
        report.broken += broken
        if layout:
            layouts.setdefault(layout, []).append(path)
        report.problems += [p for p in sorted(found, key=lambda p: p.line) if only is None or p.kind in only]
    if progress:
        print("\r" + " " * 50 + "\r", end="", file=sys.stderr, flush=True)
    if len(layouts) > 1 and (only is None or "mixed-layouts" in only):
        text = ", ".join(f"{len(f):,} in the {name} layout" + (" (Annotald 1.x)" if name == "expanded" else "")
                         + f", such as {f[0].name}" for name, f in sorted(layouts.items()))
        report.problems.append(Problem("mixed-layouts", None, 0, 0, "", text))
    return report
