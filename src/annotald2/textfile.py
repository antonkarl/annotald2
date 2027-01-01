"""Files read as text, for query mode.

A query searches whole corpora and opens a few of their trees, and only
those can be edited. Building `Tree` objects for all the trees takes longer
than most searches, so here a file stays text: `read_trees` cuts it into
trees, checks the brackets and where the labels stand, and gives each tree on
one line, exactly as `psd.canon` writes it. Only the trees the query finds
become objects.

Two rules keep this from changing what Annotald does:

* `read_trees` takes only ordinary files. At anything else (an error, a
  comment between trees, an empty node, two trees on a line) it returns None
  and the file is read in full, as in normal editing: what is allowed, and
  every error message, comes from `psd.parse`.
* Nothing is saved from here. The first time a file is saved, or its context
  trees are asked for, `SearchedFile` makes the whole `Document`, from the
  text that was searched.
"""

from __future__ import annotations

import collections
import re
from pathlib import Path

from . import ids, server
from .psd import MARKERS, Tree, canon, ends_with_marker, is_word_leaf, lemma_kind, marker_kind, parse
from .server import Document, disk_sig

MAX_DEPTH = 200  # levels; files with deeper trees are read in full

# a byte order mark and comments before the first tree
_HEAD = re.compile(r"﻿?\s*(?:(?:/\*.*?\*/|/~\*.*?\*~/)\s*)*", re.S)
_START = re.compile(r"^\(", re.M)
# what no tree on one line has, if each "(" starts "( (", "(LABEL (" or
# "(LABEL word)", and each ")" is followed by another, by a sister, or by nothing
_WRONG = re.compile(r"\((?! \(|[^\s()]+ \(|[^\s()]+ [^\s()]+\))|\)(?! \(|\)|\n|\Z)")
_NOT_BRACKETS = bytes(c for c in range(256) if c not in b"()\n")


def _one_tree_per_line(text: str) -> bool:
    """Is each line one tree, its first bracket closed by its last one?"""
    brackets = text.encode("utf-8", "surrogatepass").translate(None, _NOT_BRACKETS)
    # without those two, the brackets of each line must still balance:
    # take out "()" until nothing is left
    rest = b"\n".join(line[1:-1] for line in brackets.split(b"\n"))
    for _ in range(MAX_DEPTH):
        shorter = rest.replace(b"()", b"")
        if len(shorter) == len(rest):
            break
        rest = shorter
    return not rest.strip(b"\n")


def read_trees(src: str) -> list[str] | None:
    """The trees of a file, each as `psd.canon` writes it, or None if the
    file has to be read in full."""
    head = _HEAD.match(src).end()
    if src.find("/*", head) >= 0 or src.find("/~*", head) >= 0:
        return None
    starts = [m.start() for m in _START.finditer(src, head)]
    if not starts or starts[0] != head:
        return None
    trees = [" ".join(src[a:b].split()).replace("((", "( (").replace("((", "( (").replace(")(", ") (").replace(" )", ")")
             for a, b in zip(starts, starts[1:] + [len(src)])]
    text = "\n".join(trees)
    if _WRONG.search(text) or not _one_tree_per_line(text):
        return None
    bare = sum(t[1] != " " for t in trees)
    if 0 < bare * 2 <= len(trees):
        return None  # only some trees without the outer bracket: Document._wrap
    # (IP-MAT ...) gets the outer bracket that ( (IP-MAT ...)) has, as in
    # Document; only now, since it would hide two trees on a line
    return [t if t[1] == " " else f"( {t})" for t in trees]


# --------------------------------------------------------------------------
# what is found out about a whole file: the same answers as
# psd.lemma_separator, psd.split_marker, ids.text_name and Document.id_mode

_LEAF = re.compile(r"\([^\s()]+ [^\s()]+\)")
_DOLLAR_FIRST = re.compile(r"\([^\s()]+ \$[^\s()]*\)")  # $inu
_FIRST_HALF = re.compile(r"\([^\s()]+ [^\s()]*[$@](?:[-=][^\s()]*)?\)")  # mál$, zu@=zu


class Words:
    """Looks at the words of files. Each different leaf is looked at once,
    however often it occurs."""

    def __init__(self):
        self.seen: dict[str, str | None] = {}

    def word(self, leaf: str) -> str | None:
        """The word of a leaf "(N word)", or None if it has none."""
        try:
            return self.seen[leaf]
        except KeyError:
            label, text = leaf[1:-1].split(" ")
            self.seen[leaf] = word = text if is_word_leaf(Tree(label, text=text)) else None
            return word

    def lemma_separator(self, text: str) -> str:
        n = dash = equals = 0
        for leaf, times in collections.Counter(_LEAF.findall(text)).items():
            word = self.word(leaf)
            if word:
                inside = word[1:-1]
                n += times
                dash += times * ("-" in inside)
                equals += times * ("=" in inside)
        return lemma_kind(n, dash, equals)

    def split_marker(self, text: str) -> str:
        pairs = dict.fromkeys(MARKERS, 0)
        dollars = 0
        for m in _FIRST_HALF.finditer(text):
            first = self.word(m.group())
            if not first:
                continue
            dollars += ends_with_marker(first, "$")
            # the next word of the same tree (line)
            pos = m.end()
            while (leaf := _LEAF.search(text, pos)) and "\n" not in text[pos:leaf.start()]:
                second = self.word(leaf.group())
                if second:
                    mark = second[0]
                    if mark in pairs and ends_with_marker(first, mark):
                        pairs[mark] += 1
                    break
                pos = leaf.end()
        # the words that start with $: " $" is at least as frequent, and quick to
        # count, so they are looked at only if that leaves it open
        if pairs["$"] and pairs["$"] * 4 <= dollars + text.count(" $"):
            dollars += sum(1 for leaf in _DOLLAR_FIRST.findall(text) if self.word(leaf))
        return marker_kind(pairs, dollars)


_LAST_ID = re.compile(r" (\(ID [^\s()]+\))\)$")
_PHRASE_FIRST = re.compile(r"\( \([^\s()]* \(")
_PAGE = re.compile(r"<P_[^>\s()]+>")


def id_mode(trees: list[str], path: Path) -> str | None:
    """ids.mode, for trees as text. It needs of each tree only its ID, its
    page code, and whether it has a phrase."""
    short = []
    for t in trees:
        last = _LAST_ID.search(t)
        if t.count("(ID ") != (1 if last else 0) or not _PHRASE_FIRST.match(t):
            short.append(parse(t)[0])  # an ID elsewhere, or a tree that starts with a word
            continue
        page = _PAGE.search(t) if "<P_" in t else None
        children = [Tree("X", [Tree("CODE", text=page.group() if page else "x")])]
        if last:
            children.append(Tree("ID", text=last.group(1)[4:-1]))
        short.append(Tree("", children))
    return ids.mode(short, ids.text_name(short, path))


# --------------------------------------------------------------------------


class SearchedFile:
    """A file a query searches: text, until its `document` is needed."""

    def __init__(self, path: Path, settings_path, renumber: bool, words: Words):
        self.path = path
        self._options = (settings_path, renumber)
        # before reading: if the file changes meanwhile, saving notices
        self._sig = disk_sig(path)
        self._src: str | None = server.read_text(path)
        self._document: Document | None = None
        self._found: dict[int, Tree] = {}
        self.texts = read_trees(self._src)  # the trees for the search, until `found`
        if self.texts is None:
            d = self.document
            self.texts = [canon(t) for t in d.trees]
            self.lemma_found, self.marker, self.id_mode = d.lemma_found, d.marker, d.id_mode
        else:
            text = "\n".join(self.texts)
            self.lemma_found = words.lemma_separator(text)
            self.marker = words.split_marker(text)
            self.id_mode = id_mode(self.texts, path)

    def found(self, indices: list[int]) -> None:
        """The search is over, and found these trees: the others are not
        needed on their own any more."""
        if self._document is None:
            self._found = {i: parse(self.texts[i])[0] for i in indices}
        self.texts = None

    @property
    def document(self) -> Document:
        """The whole file, as it was when it was searched."""
        if self._document is None:
            d = Document(self.path, *self._options, read=(self._src, self._sig))
            d.to_reload = "Your edits to the trees of this file are not in it; start Annotald again to edit the new version."
            # the trees found are in the browser already: the same objects
            for i, t in self._found.items():
                d.trees[i] = t
            self._document, self._src, self._found = d, None, {}
        return self._document

    def saved(self, start: int, count: int) -> list[Tree]:
        """Trees as last saved. Until the file is saved, only those found are
        asked for."""
        found = self._found  # (another thread may be making the document)
        if self._document is None and count == 1 and start in found:
            return [found[start]]
        return self.document.trees[start:start + count]
