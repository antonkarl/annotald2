"""A first description of a corpus from its files, for `tbs corpus add`.

Reads the files once and guesses what a manifest needs: the label of
the ID node, which labels hold punctuation and which codes, whether words
carry lemmas (word-lemma, word=lemma), how a word split in two is marked
(zu@ @m), whether trees that consist only of a code are bookkeeping, and
which codes count pages or lines (<P_12>). From the file names it fills a starting table of texts
(texts.tsv): the file name, a text id and, where the names show them, a
year, a genre and the like; some corpora have more in their tree IDs
(ipchg.py). The user corrects the table; from then on it, not the
file names, is the source of the text attributes. It does not matter which
corpus it is: each text is looked at by itself, and what cannot be guessed is
left empty.
"""
from __future__ import annotations

import os
import re
from collections import Counter
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path

from . import ipchg, psd
from .errors import read_text

WORDISH = re.compile(r"\w")
EMPTY = re.compile(r"^(\*|0$|\{|<)")       # traces, empty categories, markup


@dataclass
class Guess:
    files: list[Path]
    id_label: str = "ID"
    punctuation_labels: list[str] = field(default_factory=list)
    code_labels: list[str] = field(default_factory=list)
    lemma_separator: str | None = None
    split_word_marker: str = "$"
    skip_root_labels: list[str] = field(default_factory=list)
    code_markers: list[tuple[str, str, str]] = field(default_factory=list)      # name, pattern, example
    notes: list[str] = field(default_factory=list)


# Codes that say where in a text a tree is, each in force until the next one.
# What the letters of the last two mean is a convention of few corpora, so
# they have to look like it: numbers that go up.
MARKERS = [("page", "P", False), ("ms_page", "MS", False), ("fitt", "F", True), ("line", "R", True)]
MARK = re.compile(r"\(CODE[^\s()]*\s+<(P|MS|F|R)_([^\s()<>]+)>\s*\)")
# leaves whose label is itself punctuation
# labels named for punctuation
PUNCT_NAME = re.compile(r"PUNC|PON")
SIGN = re.compile(r"\(([^\w\s()]+) ([^\s()]+)\)")


def _code_markers(values: list[dict[str, list[str]]]) -> list[tuple[str, str, str]]:
    """The markers of MARKERS to use; `values`: for each file, letter -> values in order."""
    out = []
    for name, letter, counts in MARKERS:
        found = [v[letter] for v in values if letter in v]
        n = sum(map(len, found))
        if n < 3 or sum(bool(re.search(r"\d", x)) for v in found for x in v) < 0.9 * n:
            continue
        if counts:
            numbers = [[int(x) for x in v if x.isdecimal()] for v in found]
            steps = [a <= b for v in numbers for a, b in zip(v, v[1:])]
            if sum(map(len, numbers)) < 0.9 * n or not steps or sum(steps) < 0.9 * len(steps):
                continue
        out.append((name, f"^<{letter}_([^>]+)>$", f"<{letter}_{found[0][0]}>"))
    return out


def _leaves(node):
    if len(node) == 2 and isinstance(node[1], str):
        yield node[0], node[1]
        return
    for c in node[1:]:
        if isinstance(c, list):
            yield from _leaves(c)


def _phrases(node):
    """The categories (NP, IP) of the nodes over other nodes."""
    kids = [c for c in node[1:] if isinstance(c, list)]
    if kids:
        yield node[0].split("-")[0]
        for c in kids:
            yield from _phrases(c)


def _id_label(raw_trees) -> str:
    """The label of the wrapper's child that holds one word, such as
    (ID 1918E-HIRSHBEYN.NAR-BIO.YID,.1), most often."""
    seen = Counter()
    for raw in raw_trees:
        if raw and raw[0] == "":
            for c in raw[1:]:
                if isinstance(c, list) and len(c) == 2 and isinstance(c[1], str):
                    seen[c[0]] += 1
    return seen.most_common(1)[0][0] if seen else "ID"


def guess(files: list[Path], sample: int = 400) -> Guess:
    """Up to `sample` trees per file are looked at; only for rare punctuation
    and for markers (<P_12>) the whole file."""
    g = Guess(files=list(files))
    raws = []
    per_file = []                    # the trees looked at, per file
    lemmatized = False
    signs = Counter()                # (label, word) of labels like ";"
    marks = []
    for f in files:
        text = f.read_text(encoding="utf-8-sig", errors="replace")
        signs.update(SIGN.findall(text))
        marks.append({})
        for letter, value in MARK.findall(text):
            marks[-1].setdefault(letter, []).append(value)
        trees = []
        try:
            for t in islice(psd.parse_trees(text, f.name), sample):
                trees.append(t)
        except psd.PsdError as e:
            g.notes.append(f"{e} (the index will leave out the trees it cannot read)")
        raws += trees
        per_file.append(trees)
        # word=lemma: a file has lemmas or it does not, and a corpus can be
        # lemmatized in part; "=" inside words (y=e=) is another thing
        words = [w for raw in trees for _, w in _leaves(raw) if WORDISH.search(w) and not EMPTY.match(w)]
        both = sum(1 for w in words if re.fullmatch(r"[^=]+=[^=]+", w))
        lemmatized = lemmatized or (both >= 3 and both / len(words) > 0.5)
    g.code_markers = _code_markers(marks)
    g.id_label = _id_label(raws)
    if lemmatized:
        g.lemma_separator = "="
    words_by_label: dict[str, Counter] = {}
    roots = Counter()
    phrases = Counter()
    for raw in raws:
        t = psd.normalize(raw, g.id_label)
        root = t.root
        kids = [c for c in root[1:] if isinstance(c, list)] if root and root[0] == "" else [root]
        if len(kids) == 1 and isinstance(kids[0], list):
            roots[kids[0][0]] += 1
        phrases.update(_phrases(root))
        for label, word in _leaves(root):
            words_by_label.setdefault(label, Counter())[word] += 1
    for label in {label for label, _ in signs} - set(words_by_label):
        words_by_label[label] = Counter({w: n for (x, w), n in signs.items() if x == label})
    g.split_word_marker = psd.split_word_marker(files)

    def phrase(label):               # more than a stray bracketing error
        return phrases[label.split("-")[0] or label] >= sum(words_by_label[label].values())

    # codes: CODE, and labels with nothing but markup ({COM:...}, <P_12>). A label
    # that also has text is none (its markup does not count as words anyway);
    # nor is a phrase with a remark in place of its words (NP {COM:omitted})
    for label, words in words_by_label.items():
        total = sum(words.values())
        markup = sum(n for w, n in words.items() if w[:1] in "{<")
        if label.upper().startswith("CODE") or (total >= 5 and markup == total
                                                and not phrase(label)):
            g.code_labels.append(label)
    if not g.code_labels:
        g.code_labels = ["CODE"]
    # punctuation: labels whose words have no letter or digit (".", ",", "PUNC")
    for label, words in words_by_label.items():
        if label in g.code_labels or phrase(label):
            continue
        words = {w: n for w, n in words.items() if not EMPTY.match(w)}
        total = sum(words.values())
        plain = sum(n for w, n in words.items() if not WORDISH.search(w.split(g.lemma_separator or "-")[0] or w))
        # a label that is itself punctuation (";") needs no three examples; one
        # named for it (PUNC, PON) may have a few marks written as words (para)
        named = PUNCT_NAME.match(label) is not None
        if total >= (1 if not WORDISH.search(label) else 3) and plain / total > (0.8 if named else 0.95):
            g.punctuation_labels.append(label)
    g.punctuation_labels.sort()

    # word-lemma: as with "=", per file, since a corpus can be lemmatized in
    # part (some texts only); in a lemmatized file most real words have the
    # form, in others few do (hyphenated compounds)
    if not g.lemma_separator:
        skip = set(g.code_labels) | set(g.punctuation_labels)
        for trees in per_file:
            words = [w for raw in trees for label, w in _leaves(psd.normalize(raw, g.id_label).root)
                     if label not in skip and WORDISH.search(w) and not EMPTY.match(w)]
            dashed = sum(1 for w in words if re.fullmatch(r"[^-]+-[^-]+", w))
            if dashed >= 3 and dashed / len(words) > 0.5:
                g.lemma_separator = "-"
                break

    # trees that are only a code (<BEGIN ...>, page numbers): left out
    code_roots = sum(n for label, n in roots.items() if label in g.code_labels)
    if code_roots:
        g.skip_root_labels = [l for l in g.code_labels if roots.get(l)]
    return g


# -- texts from file names -------------------------------------------------------------

YEAR = re.compile(r"^(\d{4}|\d{2}x{2}|\d{3}x)")
DIALECT = re.compile(r"^[\dx]{4}([we])[a-z]{0,2}-")      # 1507w-bovo: Western, Eastern Yiddish
VERSION = re.compile(r"\.(v(?:er)?\d\w*)")            # 1376_rotesbuch_swabia.ver0_7b
PART = re.compile(r"\.(\d{2,4})$")              # .000, .020: parts of one text


def text_row(filename: str) -> dict[str, str]:
    """file, textid, year, genre, subgenre as far as the name shows them:
    1918e-hirshbeyn.nar-bio.yid.psd -> textid 1918e-hirshbeyn, year 1918,
    genre nar, subgenre bio; 1250.thetubrot.nar-sag.psd -> textid
    thetubrot, year 1250; parts .000, .001 share a text id."""
    stem = filename.rsplit(".", 1)[0] if filename.lower().endswith((".psd", ".txt")) else filename
    stem = re.sub(r"\.interim$", "", stem)
    stem = PART.sub("", stem)
    parts = stem.split(".")
    row = {"file": filename, "textid": "", "year": "", "genre": "", "subgenre": ""}
    m = YEAR.match(parts[0])
    if m and len(parts) > 1 and parts[0] == m.group(1):        # 1250.thetubrot.nar-sag
        row["year"] = m.group(1)
        row["textid"] = parts[1]
        rest = parts[2:]
    else:                                                        # 1918e-hirshbeyn.nar-bio.yid
        row["textid"] = parts[0]
        if m:
            row["year"] = m.group(1)
        rest = parts[1:]
    for p in rest:
        g = re.fullmatch(r"([a-z]{2,6})(?:-([a-z]{2,6}))?", p)
        if g and not row["genre"] and p not in ("yid", "psd", "txt", "ver"):
            row["genre"], row["subgenre"] = g.group(1), g.group(2) or ""
            break
    for column, rx in (("dialect", DIALECT), ("version", VERSION)):
        if m := rx.search(filename):
            row[column] = m.group(1)
    return row


def full_row(f: Path, name: str, folder: str = "") -> dict[str, str]:
    """text_row, with what the file's tree IDs say, and its folder."""
    row = text_row(f.name)
    row["file"] = name
    if f.is_file():
        more = ipchg.attributes(f, row["textid"])
        more.pop("id_year", None)
        row.update(more)
    if folder:
        row["folder"] = folder
    return row


COLUMNS = ["file", "textid", "year", "genre", "subgenre"]


def write_texts(path: Path, files: dict[str, Path], keep: dict[str, dict] | None = None,
                keep_columns: bool = False, add_columns: bool = True) -> int:
    """Write texts.tsv for these files (name in the table -> file). Rows already
    in `keep` stay as they are, with any columns the user added; new files
    get a guessed row. Returns the number of new rows. `keep_columns`: also
    columns no row fills (texts.removed.tsv keeps rows as they were).
    `add_columns`: a guessed column the table does not have yet (folder) is
    added and filled for all rows; otherwise the table keeps its columns,
    apart from the usual ones (a user may have deleted the others)."""
    keep = keep or {}
    columns = list(COLUMNS)
    for row in keep.values():
        columns += [c for c in row if c not in columns]
    theirs = {c for row in keep.values() for c in row}
    folders = _folders(files.values())
    guessed = {}
    if add_columns or any(name not in keep for name in files):
        guessed = {name: full_row(f, name, folders.get(f.parent, "")) for name, f in files.items()}
    # a column of the user's own (dialect: "eastern") is not mixed with ours ("e")
    own = {c for c in theirs if c not in COLUMNS
           and not any(r.get(c) and r[c] == guessed.get(name, {}).get(c) for name, r in keep.items())}
    new = 0
    rows = []
    for name in files:
        if name in keep and not add_columns:
            rows.append(keep[name])
            continue
        row = {c: v for c, v in guessed[name].items() if c not in own}
        if name in keep:
            row = {**{c: v for c, v in row.items() if c not in theirs}, **keep[name]}
        else:
            new += 1
        if keep and not add_columns:
            row = {c: v for c, v in row.items() if c in columns}
        columns += [c for c in row if c not in columns]
        rows.append(row)
    # columns no row fills are left out, except the first two
    used = [c for c in columns if keep_columns or c in ("file", "textid") or any(r.get(c) for r in rows)]
    lines = ["\t".join(used)] + ["\t".join((r.get(c) or "").replace("\t", " ") for c in used) for r in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return new


def _folders(files) -> dict[Path, str]:
    """What to call the folders of a corpus that has several: their path from the
    folder they share (helsinki, penn1 for .../corpus/psd/helsinki ...)."""
    parents = {f.parent for f in files}
    if len(parents) < 2:
        return {}
    top = Path(os.path.commonpath(parents))
    return {p: "" if p == top else p.relative_to(top).as_posix() for p in parents}


def read_texts(path: Path) -> dict[str, dict]:
    import csv
    import io
    rows = csv.DictReader(io.StringIO(read_text(path), newline=""), delimiter="\t")
    return {r["file"]: r for r in rows if r.get("file")}
