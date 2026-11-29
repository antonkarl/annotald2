"""Turn stored trees and texts into display data for the web interface."""
from __future__ import annotations

import unicodedata

from . import psd

OPENING = set("„«‘([{")             # punctuation that goes with the next word
STANDING = set("/§·")               # marks that stand on their own, between spaces


def tree_json(penn: str, lemma_separator: str | None) -> dict:
    """Nested dict for one stored tree. Nodes get the same pre-order numbers
    as in the index (non-terminals only), so matches can be highlighted.

    node:     {"l": label, "p": pre, "c": [children]}
    terminal: {"w": word, "m": lemma or None}
    """
    raw = next(psd.parse_trees(penn))
    counter = [0]

    def conv(node):
        out = {"l": node[0], "p": counter[0], "c": []}
        counter[0] += 1
        for child in node[1:]:
            if isinstance(child, list):
                out["c"].append(conv(child))
            else:
                word, lemma = psd.split_leaf(child, lemma_separator)
                out["c"].append({"w": word, "m": lemma})
        return out

    return conv(raw)


def subtree(tree: dict, pre: int) -> dict | None:
    if tree.get("p") == pre:
        return tree
    for c in tree.get("c", []):
        if "p" in c:
            found = subtree(c, pre)
            if found:
                return found
    return None


def is_punctuation(term: str) -> bool:
    """A terminal that is a punctuation mark (not an empty category such as
    0, *T*-1 or {COM:...}, and not a CODE text)."""
    return bool(term) and term[0] not in "0*{<" and all(
        ch in STANDING or unicodedata.category(ch).startswith("P") for ch in term)


def _glue(mark: str, open_quotes: set) -> str:
    """How a punctuation mark sits in running text: "l" right after the word
    before (commas, stops), "r" right before the next word (opening quotes
    and brackets), "" between spaces (dashes, virgules). Straight quotes
    (" ') alternate between opening and closing."""
    if mark in ('"', "'"):
        if mark in open_quotes:
            open_quotes.discard(mark)
            return "l"
        open_quotes.add(mark)
        return "r"
    if mark[0] in OPENING or unicodedata.category(mark[0]) == "Ps":
        return "r"
    if mark[0] in STANDING or all(unicodedata.category(ch) == "Pd" for ch in mark):
        return ""
    return "l"


def text_tokens(words, mask, span: tuple[int, int] | None, marker: str = "$",
                index: list | None = None) -> list[list]:
    """Words and punctuation of a tree as [text, in_anchor, glue] (glue as in
    ``_glue``; "" for words), with split words (``mál$ $inu``) rejoined.
    ``span`` = (leaf_start, leaf_end) of the anchor. ``index``, if given, is
    filled with the token of every terminal: its own, or for an empty
    category or other non-word the next word's (the number of tokens if
    none follows)."""
    out: list[list] = []
    where = [0] * len(words)
    pending: list[int] = []         # terminals waiting for the next word
    open_quotes: set = set()
    for i, (w, m) in enumerate(zip(words, mask)):
        inside = span is not None and span[0] <= i <= span[1]
        if not m:
            if is_punctuation(w):
                where[i] = len(out)
                out.append([w, inside, _glue(w, open_quotes)])
            else:
                pending.append(i)
            continue
        if out and not out[-1][2] and out[-1][0].endswith(marker) and w.startswith(marker):
            out[-1][0] = out[-1][0][:-1] + w[1:]
            out[-1][1] = out[-1][1] or inside
        else:
            out.append([w, inside, ""])
        for j in pending + [i]:
            where[j] = len(out) - 1
        pending = []
    for j in pending:
        where[j] = len(out)
    if index is not None:
        index.extend(where)
    return out


def sentence_text(words, mask, marker: str = "$") -> str:
    """The plain text of a tree with its punctuation, as a reader expects it
    (see ``_glue``)."""
    return join_tokens(text_tokens(words, mask, None, marker))


def join_tokens(tokens) -> str:
    out = []
    for k, (w, _in, glue) in enumerate(tokens):
        if k and glue != "l" and tokens[k - 1][2] != "r":
            out.append(" ")
        out.append(w)
    return "".join(out)


def text_edges(tree: dict, index: list, mask, pres, anchor: int) -> list[list]:
    """Where the matched nodes begin in the sentence, as on the 2015 site:
    [token, label, kind] for each node in ``pres``, kind "a" (the anchor),
    "m" (another matched node) or "e" (a node with no words, such as an
    empty subject: placed before the next word). In order of tokens, and at
    one token from the outermost node in."""
    want, found = set(pres), {}
    leaf = [0]

    def walk(node):
        first = leaf[0]
        for c in node["c"]:
            if "w" in c:
                leaf[0] += 1
            else:
                walk(c)
        if node["p"] in want:
            found[node["p"]] = (node["l"], first, leaf[0] - 1)

    walk(tree)
    out = []
    for pre, (label, first, last) in found.items():
        words = [i for i in range(first, last + 1) if i < len(mask) and mask[i]]
        if words:
            tok, kind = index[words[0]], "a" if pre == anchor else "m"
        else:
            tok, kind = (index[first] if first < len(index) else (index[-1] + 1 if index else 0)), "e"
        out.append((tok, pre, label, kind))
    return [[t, label, kind] for t, _pre, label, kind in sorted(out)]
