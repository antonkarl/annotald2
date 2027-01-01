"""Reader for Penn-style bracketed treebank files (.psd).

Handles the conventions of the Penn historical corpora and IcePaHC:

- ``/* ... */`` comment blocks (e.g. the license header in IcePaHC 2024.03)
- an unlabeled wrapper ``( (IP-MAT ...) (ID ...))`` around each tree
- ``ID`` nodes, which hold the tree's reference and are not part of the tree
- leaves of the form ``word-lemma`` (IcePaHC); traces such as ``*T*-1`` are
  not lemmatized

A tree is returned as nested lists ``[label, child, child, ...]`` where a
child is either another such list or a terminal string. Tokenization matches
NLTK's (which the 2015 engine used): a leaf is any run of characters other
than whitespace and parentheses.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from .errors import UserError, read_text

TOKEN = re.compile(r"\(|\)|[^\s()]+")
# brackets inside one another: far more than in any annotated sentence (and
# less than Python's limit on calls inside calls, which the indexer would meet)
MAX_DEPTH = 300
# CorpusSearch's comments: /* ... */, and /~* ... *~/ (the sentence in its
# output, and in tbs query's)
COMMENT = re.compile(r"/\*.*?\*/|/~\*.*?\*~/", re.S)


class PsdError(UserError, ValueError):
    pass


@dataclass
class ParsedTree:
    root: list                    # [label, *children]
    tree_ref: str | None = None   # content of the ID node, if any
    extra: dict = field(default_factory=dict)


def parse_trees(text: str, source: str = "<string>") -> Iterator[list]:
    """Yield the raw top-level trees in ``text`` (wrapper still on)."""
    text = COMMENT.sub(" ", text)
    stack: list[list] = []
    for m in TOKEN.finditer(text):
        tok = m.group()
        if tok == "(":
            if len(stack) == MAX_DEPTH:
                raise PsdError(f"{source}: more than {MAX_DEPTH} brackets inside one another at offset {m.start()} "
                               "(closing brackets missing?)")
            stack.append([""])
        elif tok == ")":
            if not stack:
                raise PsdError(f"{source}: unbalanced ')' at offset {m.start()}")
            node = stack.pop()
            if stack:
                stack[-1].append(node)
            else:
                yield node
        else:
            if not stack:
                raise PsdError(f"{source}: text outside a tree at offset {m.start()}: {tok!r}")
            cur = stack[-1]
            if len(cur) == 1 and cur[0] == "":
                cur[0] = tok          # first token after '(' is the label
            else:
                cur.append(tok)
    if stack:
        raise PsdError(f"{source}: {len(stack)} unclosed '(' at end of file")


def normalize(raw: list, id_label: str = "ID") -> ParsedTree:
    """Take the ID node out of the wrapper, then unwrap an unlabeled root with
    a single child, as NLTK's BracketParseCorpusReader does. This makes node
    positions identical to the 2015 index, so results line up with it."""
    tree_ref = None
    root = raw
    if root[0] == "":
        kept = [root[0]]
        for child in root[1:]:
            if isinstance(child, list) and child[0] == id_label:
                tree_ref = " ".join(c for c in child[1:] if isinstance(c, str))
            else:
                kept.append(child)
        root = kept
        if len(root) == 2:
            root = root[1] if isinstance(root[1], list) else root
    return ParsedTree(root=root, tree_ref=tree_ref)


WRAPPED = re.compile(r"^\(\s*\([^\s()]+[\s(]", re.M)      # "( (IP-MAT ..." at the start of a line
BARE = re.compile(r"\s*\([^\s()]+\s*\([^\s()]+[\s(]")     # "(IP-MAT (NP ..." at the start of the file


def has_trees(path: str | Path) -> bool:
    """Whether a file holds trees, for files whose name does not say so
    (.txt): notes and readmes do not."""
    try:
        with open(path, "rb") as f:
            text = f.read(1 << 20).decode("utf-8-sig", errors="replace")     # enough to see one
    except OSError:
        return False
    text = COMMENT.sub(" ", text)
    return bool(WRAPPED.search(text) or BARE.match(text))


def split_word_marker(files) -> str:
    """How the files mark a word split in two: "@" (tsu@ @m) or "$" (við$ $skila,
    also if there are none). A lemma or gloss may follow the marker (zu@=zu)."""
    return marker_in(Path(f).read_text(encoding="utf-8-sig", errors="replace") for f in files)


def marker_in(texts) -> str:
    """The same for the texts of files."""
    return marker_of(count_markers(texts))


def count_markers(texts) -> list[int]:
    """How many words are split with "$" and with "@"."""
    pairs = []
    for m in "$@":
        q = re.escape(m)
        pairs.append(re.compile(rf"[^\s()]{q}(?:[-=^][^\s()]*)?\)[\s)]*(?:\([^\s()]+\s*)+{q}[^\s()]"))
    n = [0, 0]
    for text in texts:
        for k, pair in enumerate(pairs):
            n[k] += sum(1 for _ in pair.finditer(text))
    return n


def marker_of(counts) -> str:
    return "@" if counts[1] > counts[0] else "$"


TREE_START = re.compile(r"^\((?=\s)", re.M)    # a tree's "( " at the start of a line


def read_file(path: Path, id_label: str = "ID", encoding: str = "utf-8",
              errors: list[str] | None = None) -> list[ParsedTree]:
    """Trees of a file. A bracketing error stops with PsdError, unless
    ``errors`` is given: then the file is read again tree by tree (a tree
    starts with "( " at the start of a line), trees that cannot be parsed
    are left out, and a message for each goes to ``errors``.
    Every tree has its place in the file, counting every tree (also those
    left out here or later, e.g. CODE-only trees), as ``extra["position"]``,
    from 1 (Annotald addresses trees by file and position)."""
    text = read_text(path, PsdError, encoding)
    try:
        out = [normalize(t, id_label) for t in parse_trees(text, str(path))]
        for k, t in enumerate(out, 1):
            t.extra["position"] = k
        return out
    except PsdError:
        if errors is None:
            raise
    starts = [m.start() for m in TREE_START.finditer(text)]
    if not starts or COMMENT.sub(" ", text[:starts[0]]).strip():
        starts.insert(0, 0)
    out = []
    for k, (a, b) in enumerate(zip(starts, starts[1:] + [len(text)]), 1):
        chunk = text[a:b]
        line = text.count("\n", 0, a) + 1
        try:
            trees = list(parse_trees(chunk, f"line {line}"))
        except PsdError as e:
            ref = re.search(r"\(" + re.escape(id_label) + r" ([^\s()]+)\)", chunk)
            errors.append(f"{Path(path).name} line {line}" + (f" {ref.group(1)}" if ref else "")
                          + f": {str(e).split(': ', 1)[-1]}")
            continue
        if len(trees) != 1:
            ref = re.search(r"\(" + re.escape(id_label) + r" ([^\s()]+)\)", chunk)
            errors.append(f"{Path(path).name} line {line}" + (f" {ref.group(1)}" if ref else "")
                          + f": {len(trees)} top-level trees where one was expected")
            continue
        t = normalize(trees[0], id_label)
        t.extra["position"] = k             # malformed trees before it count too
        out.append(t)
    return out


def _numeral(word: str, number: str, separator: str) -> bool:
    """A word with a number as its lemma (``1777-1777``, ``iii-3``), not an
    index. Traces keep their index (anything with ``*``, also a trace with a
    star missing), and so does ``0``. With ``-``, two different numbers
    (``1770-71``) are read as a range without a lemma."""
    if "*" in word or word == "0":
        return False
    return not (separator == "-" and word.isdecimal() and word != number)


def split_leaf(leaf: str, separator: str | None) -> tuple[str, str | None]:
    """Split a terminal into (word, lemma).

    Split only when there are exactly two parts, the first not empty; a
    second part that is all digits is an index (``*T*-1``) unless the
    terminal is a numeral with its number as the lemma (_numeral). A bare
    ``-`` is kept as the word ``-`` (it is punctuation, so word counts are
    unaffected). The 2015 engine never split at a number (create_idomsleaf);
    --legacy keeps its results (indexer: idx_leaf; engine: idomsleaf)."""
    if not separator or separator not in leaf:
        return leaf, None
    parts = leaf.split(separator)
    if len(parts) == 2 and parts[0] and (not parts[1].isdecimal() or _numeral(*parts, separator)):
        return parts[0], parts[1]
    return leaf, None


def to_string(node, indent: int = 0) -> str:
    """Render a tree in compact one-line Penn format."""
    if isinstance(node, str):
        return node
    return "(" + " ".join([node[0]] + [to_string(c) for c in node[1:]]) + ")"
