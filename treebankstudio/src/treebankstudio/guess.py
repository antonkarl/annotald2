"""A first description of a corpus from its files, for `tbs corpus add`.

Reads the .psd files once and guesses what a manifest needs: the label of
the ID node, which labels hold punctuation and which codes, whether words
carry lemmas (word-lemma), and whether trees that consist only of a code
are bookkeeping. From the file names it fills a starting table of texts
(texts.tsv): the file name, a text id and, where the names show them, a
year and a genre. The user corrects the table; from then on it, not the
file names, is the source of the text attributes. Nothing here is specific
to one corpus: what cannot be guessed is left empty.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from . import psd

WORDISH = re.compile(r"\w")
EMPTY = re.compile(r"^(\*|0$|\{|<)")       # traces, empty categories, markup


@dataclass
class Guess:
    files: list[Path]
    id_label: str = "ID"
    punctuation_labels: list[str] = field(default_factory=list)
    code_labels: list[str] = field(default_factory=list)
    lemma_separator: str | None = None
    skip_root_labels: list[str] = field(default_factory=list)
    trees: int = 0
    notes: list[str] = field(default_factory=list)


def _leaves(node):
    if len(node) == 2 and isinstance(node[1], str):
        yield node[0], node[1]
        return
    for c in node[1:]:
        if isinstance(c, list):
            yield from _leaves(c)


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
    """Up to `sample` trees per file are looked at."""
    g = Guess(files=list(files))
    raws = []
    for f in files:
        text = f.read_text(encoding="utf-8", errors="replace")
        try:
            trees = list(psd.parse_trees(text, str(f)))
        except psd.PsdError as e:
            g.notes.append(f"{f.name}: {e} (the index will leave out the trees it cannot read)")
            continue
        g.trees += len(trees)
        raws += trees[:sample]
    g.id_label = _id_label(raws)
    words_by_label: dict[str, Counter] = {}
    roots = Counter()
    for raw in raws:
        t = psd.normalize(raw, g.id_label)
        root = t.root
        kids = [c for c in root[1:] if isinstance(c, list)] if root and root[0] == "" else [root]
        if len(kids) == 1 and isinstance(kids[0], list):
            roots[kids[0][0]] += 1
        for label, word in _leaves(root):
            words_by_label.setdefault(label, Counter())[word] += 1

    # codes: labels whose words are mostly markup ({COM:...}, <P_12>)
    for label, words in words_by_label.items():
        total = sum(words.values())
        markup = sum(n for w, n in words.items() if w[:1] in "{<")
        if label.upper().startswith("CODE") or (total >= 5 and markup / total > 0.8):
            g.code_labels.append(label)
    if not g.code_labels:
        g.code_labels = ["CODE"]
    # punctuation: labels whose words have no letter or digit (".", ",", "PUNC")
    for label, words in words_by_label.items():
        if label in g.code_labels:
            continue
        total = sum(words.values())
        plain = sum(n for w, n in words.items() if not WORDISH.search(w.split("-")[0] or w))
        if total >= 3 and plain / total > 0.95:
            g.punctuation_labels.append(label)
    g.punctuation_labels.sort()

    # lemmas: nearly every real word has the form word-lemma
    real = [(w, n) for label, words in words_by_label.items()
            if label not in g.code_labels and label not in g.punctuation_labels
            for w, n in words.items() if not EMPTY.match(w)]
    total = sum(n for _, n in real)
    dashed = sum(n for w, n in real if re.fullmatch(r"[^-]+-[^-]+", w))
    if total and dashed / total > 0.9:
        g.lemma_separator = "-"

    # trees that are only a code (<BEGIN ...>, page numbers): left out
    code_roots = sum(n for label, n in roots.items() if label in g.code_labels)
    if code_roots:
        g.skip_root_labels = [l for l in g.code_labels if roots.get(l)]
    return g


# -- texts from file names -------------------------------------------------------------

YEAR = re.compile(r"^(\d{4}|\d{2}x{2}|\d{3}x)")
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
    return row


COLUMNS = ["file", "textid", "year", "genre", "subgenre"]


def write_texts(path: Path, files: list[Path], keep: dict[str, dict] | None = None,
                keep_columns: bool = False) -> int:
    """Write texts.tsv for these files. Rows already in `keep` (by file name)
    stay as they are, with any columns the user added; new files get a
    guessed row. Returns the number of new rows. `keep_columns`: also
    columns no row fills (texts.removed.tsv keeps rows as they were)."""
    keep = keep or {}
    columns = list(COLUMNS)
    for row in keep.values():
        for c in row:
            if c not in columns:
                columns.append(c)
    new = 0
    rows = []
    for f in files:
        if f.name in keep:
            rows.append(keep[f.name])
        else:
            rows.append(text_row(f.name))
            new += 1
    # columns no row fills are left out, except the first two
    used = [c for c in columns if keep_columns or c in ("file", "textid") or any(r.get(c) for r in rows)]
    lines = ["\t".join(used)] + ["\t".join((r.get(c) or "").replace("\t", " ") for c in used) for r in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return new


def read_texts(path: Path) -> dict[str, dict]:
    import csv
    with open(path, encoding="utf-8", newline="") as f:
        return {r["file"]: r for r in csv.DictReader(f, delimiter="\t") if r.get("file")}
